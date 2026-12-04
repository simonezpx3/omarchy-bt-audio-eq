#!/usr/bin/env python3
"""Stream 20-band log-spaced spectrum levels (0.0..1.0) from PipeWire default monitor."""

import json
import math
import signal
import subprocess
import sys

import numpy as np

RATE = 48000
CHUNK_SAMPLES = 2048
CHUNK_BYTES = CHUNK_SAMPLES * 4  # float32le mono
NUM_BARS = 32


def _band_bin_ranges(rate: int, n_fft: int) -> list[tuple[int, int]]:
    freqs = np.fft.rfftfreq(n_fft, 1.0 / rate)
    edges = [28.0 * ((18000.0 / 28.0) ** (i / NUM_BARS)) for i in range(NUM_BARS + 1)]
    ranges: list[tuple[int, int]] = []
    for i in range(NUM_BARS):
        idx = np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0]
        if len(idx) == 0:
            center = math.sqrt(edges[i] * edges[i + 1])
            nearest = int(np.argmin(np.abs(freqs - center)))
            ranges.append((nearest, nearest + 1))
        else:
            ranges.append((int(idx[0]), int(idx[-1]) + 1))
    return ranges


def main() -> int:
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
    )

    def _cleanup(*_args: object) -> None:
        if proc.poll() is None:
            proc.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _cleanup)
    signal.signal(signal.SIGINT, _cleanup)

    window = np.hanning(CHUNK_SAMPLES).astype(np.float32)
    win_norm = float(np.sum(window)) / 2.0
    bin_ranges = _band_bin_ranges(RATE, CHUNK_SAMPLES)
    smoothed = [0.0] * NUM_BARS
    min_db, max_db = -55.0, -3.0

    try:
        assert proc.stdout is not None
        while True:
            raw = proc.stdout.read(CHUNK_BYTES)
            if not raw or len(raw) < CHUNK_BYTES:
                break
            samples = np.frombuffer(raw, dtype=np.float32)
            mag = np.abs(np.fft.rfft(samples * window)) / win_norm
            for i, (lo, hi) in enumerate(bin_ranges):
                band_mag = float(np.max(mag[lo:hi]))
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
