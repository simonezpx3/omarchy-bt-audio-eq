#!/usr/bin/env python3
"""Stream 32-band log-spaced spectrum levels (0.0..1.0) from PipeWire default monitor."""

import cmath
import json
import math
import os
import signal
import subprocess
import sys
from array import array

try:
    import numpy as np
except ImportError:
    np = None

RATE = 48000
CHUNK_SAMPLES = 2048
CHUNK_BYTES = CHUNK_SAMPLES * 4  # float32le mono
NUM_BARS = 32


def _band_bin_ranges(rate: int, n_fft: int) -> list[tuple[int, int]]:
    num_bins = n_fft // 2 + 1
    df = rate / n_fft
    freqs = [k * df for k in range(num_bins)]
    edges = [28.0 * ((18000.0 / 28.0) ** (i / NUM_BARS)) for i in range(NUM_BARS + 1)]
    ranges: list[tuple[int, int]] = []
    for i in range(NUM_BARS):
        lo_edge, hi_edge = edges[i], edges[i + 1]
        idx = [k for k, f in enumerate(freqs) if lo_edge <= f < hi_edge]
        if not idx:
            center = math.sqrt(lo_edge * hi_edge)
            nearest = min(range(num_bins), key=lambda k: abs(freqs[k] - center))
            ranges.append((nearest, nearest + 1))
        else:
            ranges.append((idx[0], idx[-1] + 1))
    return ranges


class _PurePyFFT:
    """Iterative radix-2 Cooley-Tukey FFT fallback when NumPy is unavailable."""

    def __init__(self, n_fft: int = 1024) -> None:
        self.n_fft = n_fft
        self.n_bytes = n_fft * 4
        self.window = [
            0.5 * (1.0 - math.cos(2.0 * math.pi * k / (n_fft - 1)))
            for k in range(n_fft)
        ]
        self.win_norm = sum(self.window) / 2.0

        bits = n_fft.bit_length() - 1
        self._bitrev = [
            int(f"{k:0{bits}b}"[::-1], 2) for k in range(n_fft)
        ]
        self._stages: list[tuple[int, int, list[complex]]] = []
        size = 2
        while size <= n_fft:
            half = size // 2
            twiddles = [
                cmath.exp(-2j * math.pi * j / size) for j in range(half)
            ]
            self._stages.append((size, half, twiddles))
            size *= 2

    def magnitudes(self, raw: bytes) -> list[float]:
        samples = array("f")
        samples.frombytes(raw[: self.n_bytes])
        if sys.byteorder != "little":
            samples.byteswap()

        win = self.window
        buf = [complex(samples[idx] * win[idx], 0.0) for idx in self._bitrev]

        n_fft = self.n_fft
        for size, half, twiddles in self._stages:
            for start in range(0, n_fft, size):
                for j in range(half):
                    a = buf[start + j]
                    b = twiddles[j] * buf[start + j + half]
                    buf[start + j] = a + b
                    buf[start + j + half] = a - b

        inv_norm = 1.0 / self.win_norm
        return [abs(buf[k]) * inv_norm for k in range(n_fft // 2 + 1)]


def main() -> int:
    try:
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        proc = subprocess.Popen(
            [
                "parec",
                "--format=float32le",
                f"--rate={RATE}",
                "--channels=1",
                "--latency-msec=40",
                "--device=@DEFAULT_MONITOR@",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
        )
    except FileNotFoundError:
        return 0

    def _cleanup(*_args: object) -> None:
        if proc.poll() is None:
            proc.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _cleanup)
    signal.signal(signal.SIGINT, _cleanup)

    if np is not None:
        window = np.hanning(CHUNK_SAMPLES).astype(np.float32)
        win_norm = float(np.sum(window)) / 2.0
        bin_ranges = _band_bin_ranges(RATE, CHUNK_SAMPLES)
        pure_fft = None
    else:
        window = None
        win_norm = 1.0
        pure_fft = _PurePyFFT(1024)
        bin_ranges = _band_bin_ranges(RATE, pure_fft.n_fft)

    smoothed = [0.0] * NUM_BARS
    min_db, max_db = -55.0, -3.0

    try:
        assert proc.stdout is not None
        while True:
            raw = proc.stdout.read(CHUNK_BYTES)
            if not raw or len(raw) < CHUNK_BYTES:
                break
            if np is not None:
                samples = np.frombuffer(raw, dtype=np.float32)
                mag = np.abs(np.fft.rfft(samples * window)) / win_norm
                band_mags = [float(np.max(mag[lo:hi])) for lo, hi in bin_ranges]
            else:
                assert pure_fft is not None
                mag = pure_fft.magnitudes(raw)
                band_mags = [max(mag[lo:hi]) for lo, hi in bin_ranges]

            for i, band_mag in enumerate(band_mags):
                db = 20.0 * math.log10(max(1e-7, band_mag))
                norm = max(0.0, min(1.0, (db - min_db) / (max_db - min_db)))
                alpha = 0.55 if norm > smoothed[i] else 0.22
                smoothed[i] = smoothed[i] * (1.0 - alpha) + norm * alpha
            sys.stdout.write(json.dumps([round(v, 3) for v in smoothed], separators=(",", ":")) + "\n")
            sys.stdout.flush()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
