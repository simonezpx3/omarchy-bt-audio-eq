"""RBJ biquad frequency response and composite Auto-Preamp calculation."""

import math

_ISO_BAND_SPECS = [
    ("LSC", 31.0, 0.707),
    ("PK", 62.0, 1.4),
    ("PK", 125.0, 1.4),
    ("PK", 250.0, 1.4),
    ("PK", 500.0, 1.4),
    ("PK", 1000.0, 1.4),
    ("PK", 2000.0, 1.4),
    ("PK", 4000.0, 1.4),
    ("PK", 8000.0, 1.4),
    ("HSC", 16000.0, 0.707),
]


def _biquad_mag_db(
    ftype: str,
    f0: float,
    q: float,
    gain_db: float,
    freqs: list[float],
    fs: float = 48000.0,
) -> list[float]:
    """Compute biquad magnitude response in dB across `freqs` (RBJ cookbook)."""
    if abs(gain_db) < 1e-4 or f0 <= 0.0 or f0 >= fs / 2.0:
        return [0.0] * len(freqs)

    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * f0 / fs
    cos_w0 = math.cos(w0)
    sin_w0 = math.sin(w0)
    q_safe = max(0.1, q)

    ft = ftype.upper()
    if ft in ("LSC", "BQ_LOWSHELF"):
        alpha = sin_w0 / 2.0 * math.sqrt(max(1e-6, (A + 1.0 / A) * (1.0 / q_safe - 1.0) + 2.0))
        two_sqrt_a_alpha = 2.0 * math.sqrt(A) * alpha
        b0 = A * ((A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha)
        b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cos_w0)
        b2 = A * ((A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha)
        a0 = (A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha
        a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cos_w0)
        a2 = (A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha
    elif ft in ("HSC", "BQ_HIGHSHELF"):
        alpha = sin_w0 / 2.0 * math.sqrt(max(1e-6, (A + 1.0 / A) * (1.0 / q_safe - 1.0) + 2.0))
        two_sqrt_a_alpha = 2.0 * math.sqrt(A) * alpha
        b0 = A * ((A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha)
        b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cos_w0)
        b2 = A * ((A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha)
        a0 = (A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha
        a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cos_w0)
        a2 = (A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha
    else:  # PK / bq_peaking
        alpha = sin_w0 / (2.0 * q_safe)
        b0 = 1.0 + alpha * A
        b1 = -2.0 * cos_w0
        b2 = 1.0 - alpha * A
        a0 = 1.0 + alpha / A
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha / A

    bsum2 = (b0 + b1 + b2) ** 2
    asum2 = (a0 + a1 + a2) ** 2
    bmid = 4.0 * (b0 * b1 + 4.0 * b0 * b2 + b1 * b2)
    amid = 4.0 * (a0 * a1 + 4.0 * a0 * a2 + a1 * a2)
    bprod = 16.0 * b0 * b2
    aprod = 16.0 * a0 * a2

    out: list[float] = []
    for f in freqs:
        phi = math.sin(math.pi * f / fs) ** 2
        num = bsum2 - bmid * phi + bprod * (phi * phi)
        den = asum2 - amid * phi + aprod * (phi * phi)
        out.append(10.0 * math.log10(max(1e-12, num / max(1e-12, den))))
    return out


def compute_auto_preamp_db(state: dict) -> float:
    """Return negative headroom dB from the composite 20 Hz - 20 kHz EQ curve peak."""
    if not state.get("enabled") or not state.get("preampEnabled", True):
        return 0.0

    freqs = [20.0 * (1000.0 ** (i / 63.0)) for i in range(64)]
    total_db = [0.0] * len(freqs)

    aeq_on = bool(state.get("autoeqActive"))
    if aeq_on:
        for f in state.get("autoeqFilters", []):
            mags = _biquad_mag_db(
                str(f.get("type", "PK")),
                float(f.get("freq", 1000.0)),
                float(f.get("q", 1.0)),
                float(f.get("gain", 0.0)),
                freqs,
            )
            for i in range(len(freqs)):
                total_db[i] += mags[i]

    bands = state.get("bands", [0.0] * 10)
    base_bands = state.get("autoeqBaseBands", [0.0] * 10) if aeq_on else [0.0] * 10
    for idx, (ftype, freq, q_val) in enumerate(_ISO_BAND_SPECS):
        g = float(bands[idx]) - float(base_bands[idx]) if idx < len(bands) else 0.0
        if abs(g) >= 1e-4:
            mags = _biquad_mag_db(ftype, freq, q_val, g, freqs)
            for i in range(len(freqs)):
                total_db[i] += mags[i]

    peak_db = min(15.0, max(0.0, max(total_db)))
    return round(-peak_db, 2)
