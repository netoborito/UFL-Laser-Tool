"""Generate synthetic UFL-format CSVs for manual interface testing.

Produces one file per gateway in `samples/test_data/`, matching the
shape that `keyence_pi_bridge.csv_writer` emits in production:
    laser_GW{n}_YYYYMMDD_HHMMSS.csv  (header + long rows)

Reads tag names and per-laser model assignments from the project `.env`.
Values are a slow sinusoid centered on each model's reference distance
plus 1% Gaussian noise; ~1% of rows are emitted empty to exercise the
sensor-out-of-range path that UFL turns into skipped events.

Run:
    python samples/generate_test_data.py [--seconds 5] [--hz 50]
"""
from __future__ import annotations

import argparse
import math
import random
import re
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = REPO_ROOT / ".env"
OUT_DIR = REPO_ROOT / "samples" / "test_data"

MODEL_REF = {"IL-S600": 600.0, "IL-S100": 100.0, "IL-S065": 65.0}
MODEL_AMPLITUDE = {"IL-S600": 50.0, "IL-S100": 5.0, "IL-S065": 1.5}
DEFAULT_MODEL = "IL-S100"  # fallback when .env omits a laser's _MODEL

TS_FMT = "%Y-%m-%d %H:%M:%S"
START = datetime(2026, 5, 1, 14, 0, 0)
EMPTY_PROB = 0.01
RNG_SEED = 20260501


def parse_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        out[key.strip()] = val.strip()
    return out


def lasers_for_gateway(env: dict[str, str], gw: int) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for i in range(1, 100):
        tag = env.get(f"GW{gw}_LASER{i}_TAG")
        if not tag:
            break
        model = env.get(f"GW{gw}_LASER{i}_MODEL", DEFAULT_MODEL)
        out.append((tag, model))
    return out


def synth_value(model: str, t: float, rng: random.Random) -> float | None:
    if rng.random() < EMPTY_PROB:
        return None
    ref = MODEL_REF.get(model, MODEL_REF[DEFAULT_MODEL])
    amp = MODEL_AMPLITUDE.get(model, MODEL_AMPLITUDE[DEFAULT_MODEL])
    drift = amp * math.sin(2 * math.pi * 0.2 * t)
    noise = rng.gauss(0, amp * 0.01)
    return ref + drift + noise


def write_gateway_csv(gw: int, lasers: list[tuple[str, str]], seconds: int, hz: int) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stem = START.strftime(f"laser_GW{gw}_%Y%m%d_%H%M%S")
    out = OUT_DIR / f"{stem}.csv"
    interval = 1.0 / hz
    ticks = seconds * hz
    rng = random.Random(RNG_SEED + gw)
    with out.open("w", encoding="utf-8", newline="") as f:
        f.write("tag,timestamp,value\n")
        for k in range(ticks):
            t = k * interval
            ts = START + timedelta(seconds=t)
            ms = ts.microsecond // 1000
            ts_str = f"{ts.strftime(TS_FMT)}.{ms:03d}"
            for tag, model in lasers:
                v = synth_value(model, t, rng)
                v_str = "" if v is None else f"{v:.4f}"
                f.write(f"{tag},{ts_str},{v_str}\n")
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=int, default=5)
    p.add_argument("--hz", type=int, default=50)
    args = p.parse_args()

    env = parse_env(ENV_PATH)
    for gw in (1, 2):
        lasers = lasers_for_gateway(env, gw)
        if not lasers:
            continue
        path = write_gateway_csv(gw, lasers, args.seconds, args.hz)
        rows = args.seconds * args.hz * len(lasers)
        print(f"GW{gw}: {len(lasers)} lasers, {rows} rows -> {path}")


if __name__ == "__main__":
    main()
