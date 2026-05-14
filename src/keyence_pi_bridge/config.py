"""Environment-driven configuration loader.

All deployment values come from environment variables (typically loaded from
`.env` via python-dotenv). Two-tier shape:

    AppConfig
      - output, sampling, sensor (process-wide)
      - gateways: tuple[GatewayConfig, ...]  (one per IL-1050 amplifier chain)
          - lasers: tuple[LaserConfig, ...]   (one per laser on that chain)

Per-laser measurement range is resolved at load time from the model registry
(`IL_S{xxx}_RANGE_MIN_MM` / `_MAX_MM`); ranges are defined once per model, not
per laser. Used only for PI tag Zero/Span templating, never for runtime
filtering — every head shares the same DL-EN1 wire protocol.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

SUPPORTED_MODELS = ("IL-S600", "IL-S100", "IL-S065")

# mm per raw count emitted by the IL-1050 amplifier. The IL-S600 head has 10x
# coarser native resolution than the S100/S065, so a chain that mixes models
# cannot share a single global scale -- it has to be looked up per head.
MODEL_VALUE_SCALE = {
    "IL-S600": 0.01,
    "IL-S100": 0.001,
    "IL-S065": 0.001,
}


@dataclass(frozen=True)
class LaserConfig:
    index: int            # 1-based position on the IL-1050 chain
    pi_tag: str
    model: str            # one of SUPPORTED_MODELS
    range_min_mm: float
    range_max_mm: float
    value_scale: float    # mm per raw count, from MODEL_VALUE_SCALE[model]


@dataclass(frozen=True)
class GatewayConfig:
    gw_id: str            # e.g. "GW1" — used in CSV filenames and logs
    host: str
    port: int
    lasers: tuple[LaserConfig, ...]


@dataclass(frozen=True)
class SensorConfig:
    timeout_s: float
    reconnect_backoff_s: float


@dataclass(frozen=True)
class SamplingConfig:
    interval_s: float


@dataclass(frozen=True)
class OutputConfig:
    directory: Path
    rotation_seconds: int
    timestamp_format: str


@dataclass(frozen=True)
class AppConfig:
    sensor: SensorConfig
    sampling: SamplingConfig
    output: OutputConfig
    gateways: tuple[GatewayConfig, ...]
    log_level: str


def load_from_env(env_file: str | Path | None = ".env") -> AppConfig:
    if env_file is not None and Path(env_file).exists():
        load_dotenv(env_file, override=False)

    output = OutputConfig(
        directory=Path(_required("CSV_OUTPUT_DIR")),
        rotation_seconds=int(_get("ROTATION_SECONDS", "60")),
        timestamp_format=_get("TIMESTAMP_FORMAT", "%Y-%m-%d %H:%M:%S.%3f"),
    )
    sampling = SamplingConfig(interval_s=float(_get("SAMPLING_INTERVAL_S", "0.020")))
    sensor = SensorConfig(
        timeout_s=float(_get("SENSOR_TIMEOUT_S", "2.0")),
        reconnect_backoff_s=float(_get("RECONNECT_BACKOFF_S", "5.0")),
    )
    log_level = _get("LOG_LEVEL", "INFO")

    model_ranges = _load_model_ranges()
    gateways = _load_gateways(model_ranges)

    if not gateways:
        raise ValueError("no gateways configured (set GW1_HOST=...)")
    if output.rotation_seconds <= 0:
        raise ValueError(f"ROTATION_SECONDS must be > 0, got {output.rotation_seconds}")

    return AppConfig(sensor, sampling, output, gateways, log_level)


def _load_model_ranges() -> dict[str, tuple[float, float]]:
    ranges: dict[str, tuple[float, float]] = {}
    for model in SUPPORTED_MODELS:
        prefix = "IL_S" + model.split("-")[1].lstrip("S")  # IL-S600 -> IL_S600
        lo = os.environ.get(f"{prefix}_RANGE_MIN_MM")
        hi = os.environ.get(f"{prefix}_RANGE_MAX_MM")
        if lo is None or hi is None:
            continue
        ranges[model] = (float(lo), float(hi))
    return ranges


def _load_gateways(model_ranges: dict[str, tuple[float, float]]) -> tuple[GatewayConfig, ...]:
    gateways: list[GatewayConfig] = []
    n = 1
    while True:
        host_key = f"GW{n}_HOST"
        host = os.environ.get(host_key)
        if host is None:
            break
        port = int(os.environ.get(f"GW{n}_PORT", "64000"))
        lasers = _load_lasers(n, model_ranges)
        if not lasers:
            raise ValueError(f"gateway GW{n} has no lasers (set GW{n}_LASER1_TAG=...)")
        gateways.append(GatewayConfig(gw_id=f"GW{n}", host=host, port=port, lasers=lasers))
        n += 1
    return tuple(gateways)


def _load_lasers(
    gw_n: int, model_ranges: dict[str, tuple[float, float]]
) -> tuple[LaserConfig, ...]:
    lasers: list[LaserConfig] = []
    i = 1
    while True:
        tag_key = f"GW{gw_n}_LASER{i}_TAG"
        tag = os.environ.get(tag_key)
        if tag is None:
            break
        model_key = f"GW{gw_n}_LASER{i}_MODEL"
        model = os.environ.get(model_key)
        if model is None:
            raise ValueError(f"missing {model_key} (required when {tag_key} is set)")
        if model not in SUPPORTED_MODELS:
            raise ValueError(
                f"{model_key}={model!r} is not one of {SUPPORTED_MODELS}"
            )
        if model not in model_ranges:
            raise ValueError(
                f"{model_key}={model} has no range block defined "
                f"(set IL_S{model.split('-')[1].lstrip('S')}_RANGE_MIN_MM and _MAX_MM)"
            )
        lo, hi = model_ranges[model]
        lasers.append(
            LaserConfig(
                index=i,
                pi_tag=tag,
                model=model,
                range_min_mm=lo,
                range_max_mm=hi,
                value_scale=MODEL_VALUE_SCALE[model],
            )
        )
        i += 1
    return tuple(lasers)


def _required(key: str) -> str:
    v = os.environ.get(key)
    if v is None or v == "":
        raise ValueError(f"required env var {key} is not set")
    return v


def _get(key: str, default: str) -> str:
    v = os.environ.get(key)
    return default if v is None or v == "" else v
