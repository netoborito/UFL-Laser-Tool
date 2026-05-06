# Plan 1 — Refactor bridge CSV output for UFL ingestion

## Context

The `keyence-pi-bridge` polls Keyence IL-series distance lasers (mix of **IL-S600**, **IL-S100**, and **IL-S065** sensor heads) chained on an IL-1050 amplifier (DL-EN1 Ethernet module) and writes CSV. Mixed-model chains are supported transparently — the wire protocol is identical across heads; only the measurement range and Zero/Span differ per laser, which the `.env` captures per-laser. Today: **1 gateway at `10.1.1.101`, 2 lasers physically present, 4 channels configured** in [../config.yaml](../config.yaml). Final: **2 gateways × 5 lasers = 10 lasers**. The CSV is consumed by AVEVA **PI Interface for Universal File and Stream Loading (UFL)** running on the PI interface node (configured per [02-ufl-interface-node-setup.md](02-ufl-interface-node-setup.md)).

UFL technical references confirmed against:
- [Example 1 SimpleTimeSeries (osisoft samples)](https://github.com/osisoft/PI-Connector-for-UFL-Samples/blob/master/INI_FILE_EXAMPLES/Example1_SimpleTimeSeries.ini) — the long-format `tag,timestamp,value` pattern with `StoreInPI(...)`.
- [Example 2 MultipleColumns](https://github.com/osisoft/PI-Connector-for-UFL-Samples/blob/master/INI_FILE_EXAMPLES/Example2_MultipleColumns.ini) — `[FIELD]` + `[MSG]` + FILTER syntax and `SECONDS_GMT` timestamps.
- [`[FIELD]` section docs](https://docs.aveva.com/bundle/pi-interface-for-universal-file-and-stream-loading-ufl/page/1012393.html) — field types, FORMAT specifiers, reserved words.

User-confirmed decisions: **single multi-gateway process**, **long-format CSV** (`tag,timestamp,value`), **short rotation + atomic rename**, **range = PI Zero/Span metadata only** (no runtime filtering).

## 1. Goal

Produce one append-only stream of UFL-friendly CSV files (every row self-describing), rotated frequently and atomically, with all 10 lasers across 2 gateways flowing into a single watched directory. Configuration moves to `.env`.

## 2. Final CSV format

One file is written per gateway, per minute. **Long layout**, header on every file, comma delimiter, UTF-8, LF line endings:

```
tag,timestamp,value
BUILDING.GW1.LASER01.DISTANCE_MM,2026-05-01 14:00:00.020,5.5220
BUILDING.GW1.LASER02.DISTANCE_MM,2026-05-01 14:00:00.020,3.1100
BUILDING.GW1.LASER01.DISTANCE_MM,2026-05-01 14:00:00.040,5.5221
...
```

Decisions:

- **Three columns: `tag,timestamp,value`** — adding lasers never changes the INI.
- **Timestamp format**: `yyyy-MM-dd HH:mm:ss.fff` (3-digit milliseconds, local time). Matches the bridge's clock and is parsed in UFL with `FIELD(2).FORMAT="yyyy-MM-dd hh:mm:ss.nnn"` — UFL uses `n` (count = digit count) for fractional seconds, not the .NET-style `f`.
- **Out-of-range / sensor sentinel**: write empty value (already implemented in [../src/keyence_pi_bridge/csv_writer.py:61](../src/keyence_pi_bridge/csv_writer.py#L61)). UFL's `Number` parser will skip empty fields, so no Bad event is written — same effect as the current behavior.
- **Decimal precision**: 4 dp (current, unchanged).

## 3. File naming and atomic rotation

Files land in the configured CSV inbox (e.g. `C:/PIData/UFL_Inbox/`):

- While being written: `laser_GW{n}_YYYYMMDD_HHMMSS.csv.tmp`
- When closed: atomically renamed to `laser_GW{n}_YYYYMMDD_HHMMSS.csv` via `os.replace()`.
- Rotation cadence: every `ROTATION_SECONDS` (default 60). On rotation, the writer:
  1. flushes & closes the `.tmp` handle,
  2. `os.replace()` to drop the `.tmp` extension (UFL only matches `*.csv`),
  3. opens the next `.tmp` and writes the header.
- On graceful shutdown (SIGINT/SIGTERM), close+rename the current file so nothing is left as `.tmp`.

UFL's directory mask will be `laser_*.csv`, so partial `.tmp` files are invisible to it.

## 4. Multi-gateway in one process

Replace the single-sensor loop with one worker thread per gateway, sharing a single `CsvWriter` per gateway (separate files per gateway by design — UFL ingests them all from the same inbox).

- Use `threading.Thread` with a stop event; reuses existing per-cycle interruption pattern from [../src/keyence_pi_bridge/main.py:124](../src/keyence_pi_bridge/main.py#L124).
- Keep the existing reconnect/back-off loop ([../src/keyence_pi_bridge/main.py:67-91](../src/keyence_pi_bridge/main.py#L67-L91)) per thread.
- One missing/offline gateway must not stop the other.

## 5. Configuration via `.env`

Move all deployment values out of YAML and into `.env`. Use `python-dotenv` (add to dependencies). Keep existing dataclass config but populate it from env at startup. Example `.env`:

```
# --- Output ---
CSV_OUTPUT_DIR=C:/PIData/UFL_Inbox
ROTATION_SECONDS=60
TIMESTAMP_FORMAT=%Y-%m-%d %H:%M:%S.%3f
LOG_LEVEL=INFO

# --- PI server (documentation/templating only; bridge does not talk to PI) ---
PI_SERVER=PISRV01

# --- Polling ---
SAMPLING_INTERVAL_S=0.020
SENSOR_TIMEOUT_S=2.0
RECONNECT_BACKOFF_S=5.0
VALUE_SCALE=0.001

# --- Per-model ranges (apply to every laser of that model) ---
# IL-S600: reference 600 mm, range ±400 mm
IL_S600_RANGE_MIN_MM=200
IL_S600_RANGE_MAX_MM=1000
# IL-S100: reference 100 mm, range ±35 mm
IL_S100_RANGE_MIN_MM=65
IL_S100_RANGE_MAX_MM=135
# IL-S065: reference 65 mm, range ±10 mm
IL_S065_RANGE_MIN_MM=55
IL_S065_RANGE_MAX_MM=75

# --- Gateway 1 (5 lasers, mixed heads) ---
GW1_HOST=10.1.1.101
GW1_PORT=64000
GW1_LASER1_TAG=BUILDING.GW1.LASER01.DISTANCE_MM
GW1_LASER1_MODEL=IL-S600
GW1_LASER2_TAG=BUILDING.GW1.LASER02.DISTANCE_MM
GW1_LASER2_MODEL=IL-S100
GW1_LASER3_TAG=BUILDING.GW1.LASER03.DISTANCE_MM
GW1_LASER3_MODEL=IL-S065
# ... LASER4..LASER5 ...

# --- Gateway 2 (5 lasers, mixed heads) ---
GW2_HOST=10.1.1.102
GW2_PORT=64000
GW2_LASER1_TAG=BUILDING.GW2.LASER01.DISTANCE_MM
GW2_LASER1_MODEL=IL-S600
# ... LASER2..LASER5 ...
```

Loader rules:

- A gateway is "active" if `GW{n}_HOST` is set; iterate `n=1,2,...` until missing.
- Within a gateway, lasers are active if `GW{n}_LASER{i}_TAG` is set; iterate `i=1..N` until missing.
- Each laser declares `..._MODEL` ∈ {`IL-S600`, `IL-S100`, `IL-S065`}. The bridge resolves its measurement range from the matching `IL_S{xxx}_RANGE_MIN_MM` / `IL_S{xxx}_RANGE_MAX_MM` block — ranges are defined **once per model**, not per laser. Startup fails fast if a laser references a model with no range block defined.
- The resolved range is logged at startup and used for templating PI tag Zero/Span only; it is **not** used at runtime to filter readings. All three heads share the same DL-EN1 wire protocol.
- `.env.example` committed; `.env` added to `.gitignore` (already excluded).

## 6. Files to create / modify

| File | Change |
|---|---|
| [../src/keyence_pi_bridge/config.py](../src/keyence_pi_bridge/config.py) | Add `GatewayConfig` dataclass holding `host/port/lasers`. Replace YAML loader with `load_from_env()` using `python-dotenv` + `os.environ`. Keep frozen dataclasses. Add `LaserConfig(index, pi_tag, model, range_min_mm, range_max_mm)` where `model ∈ {"IL-S600", "IL-S100", "IL-S065"}`; `range_min_mm` / `range_max_mm` are resolved at load time from the `IL_S{xxx}_RANGE_*` model registry, not stored per-laser in env. |
| [../src/keyence_pi_bridge/csv_writer.py](../src/keyence_pi_bridge/csv_writer.py) | (1) Fix the existing typo `@dataclassg` -> `@dataclass` at [csv_writer.py:19](../src/keyence_pi_bridge/csv_writer.py#L19). (2) Replace hourly/daily rotation with seconds-based rotation. (3) Write to `*.csv.tmp`, atomic-rename on rotate/close. (4) Drop the `wide` format (no longer needed). (5) New filename pattern `laser_{gw_id}_%Y%m%d_%H%M%S.csv`. (6) Constructor takes `gw_id` and `rotation_seconds`. |
| [../src/keyence_pi_bridge/main.py](../src/keyence_pi_bridge/main.py) | Replace single-sensor loop with: parse env -> spawn one `Thread` per `GatewayConfig`, each running the existing connect/read/write loop and using its own `CsvWriter`. Shared stop event for SIGINT/SIGTERM. Log the configured tag list and PI Zero/Span ranges at startup. |
| [../config.yaml](../config.yaml) | Delete (replaced by `.env`). |
| `../.env.example` | New — template above, committed to repo. |
| `../.gitignore` | Already excludes `.env` — verify, no change expected. |
| [../requirements.txt](../requirements.txt) | Add `python-dotenv>=1.0`. |
| [../pyproject.toml](../pyproject.toml) | Add `python-dotenv>=1.0` to `[project] dependencies`. |
| [../tests/test_config.py](../tests/test_config.py) | Replace YAML fixtures with `monkeypatch.setenv(...)` blocks. Cover: 1 gateway / 2 gateways / partial laser numbering / missing required env / range parsing. |
| [../tests/test_end_to_end.py](../tests/test_end_to_end.py) | Add: rotation produces `.tmp` then renames to `.csv`; on shutdown the `.tmp` is renamed; parallel two-gateway run produces two distinct file streams. |
| `../samples/laser_GW1_example.csv` | Replace stale `keyence_20260430_15.csv` with a small example matching the new format and naming. |

Reuse where possible:
- Keep [../src/keyence_pi_bridge/keyence_client.py](../src/keyence_pi_bridge/keyence_client.py) entirely — wire protocol unchanged.
- Keep the per-cycle missing-laser warning logic ([../src/keyence_pi_bridge/main.py:100-120](../src/keyence_pi_bridge/main.py#L100-L120)); just move it inside the per-gateway thread.
- Keep [../tests/fakes.py](../tests/fakes.py) `FakeKeyenceServer` — used unchanged for the multi-thread test.

## 7. The UFL INI that consumes this CSV

Lives on the interface node (see [02-ufl-interface-node-setup.md](02-ufl-interface-node-setup.md)). Install path matches the existing site convention: `C:\Program Files\PIPC\Interfaces\PI_UFL\INI\pi_ufl_laser.ini`. Companion startup bat is at [../samples/PI_UFL.bat_new](../samples/PI_UFL.bat_new).

```ini
[Setting]
DataSource    = File
DataFolder    = C:\PIData\UFL_Inbox
DataMask      = laser_*.csv
AfterScan     = Delete
' Set AfterScan = Archive and ArchiveFolder = C:\PIData\UFL_Archive if you
' want a forensic trail of every CSV the interface processed.

[FIELD]
FIELD(1).NAME = "TagName"
FIELD(1).TYPE = "String"
FIELD(2).NAME = "Timestamp"
FIELD(2).TYPE = "DateTime"
FIELD(2).FORMAT = "yyyy-MM-dd hh:mm:ss.nnn"
FIELD(3).NAME = "Value"
FIELD(3).TYPE = "Number"

[MSG]
MSG(1).NAME = "Header"
MSG(2).NAME = "Data"

[Header]
Header.FILTER = C1=="tag,*"
' header row -- ignore

[Data]
Data.FILTER = C1=="*,*,*"
TagName   = ["(*),*,*"]
Timestamp = ["*,(*),*"]
Value     = ["*,*,(*)"]
StoreInPI(TagName, , Timestamp, Value)
```

The `[Data]` block is mechanically identical to [Example 1 SimpleTimeSeries](https://github.com/osisoft/PI-Connector-for-UFL-Samples/blob/master/INI_FILE_EXAMPLES/Example1_SimpleTimeSeries.ini), with the timestamp format and a header-skip clause adjusted. The `[Setting]` block keeps the file-monitoring config in the INI to match the existing `PI_UFL.bat` style on this site (the bat carries only `/host`, `/PS`, `/ID`, `/f`, `/cf`). Adding lasers 3-10 requires **no INI change** — UFL just sees more rows.

## 8. Verification

1. Start two `FakeKeyenceServer` instances on `localhost:6400{1,2}`. Set `.env` `GW1_HOST=127.0.0.1`, `GW1_PORT=64001`, `GW2_HOST=127.0.0.1`, `GW2_PORT=64002`. Run `keyence-pi-bridge`.
2. After 65s, `ls` the inbox: expect ≥1 finished `laser_GW1_*.csv`, ≥1 `laser_GW2_*.csv`, **no** `*.tmp`.
3. `head` one file → header + rows like `BUILDING.GW1.LASER01.DISTANCE_MM,2026-05-01 14:00:00.020,5.5220`.
4. `Ctrl-C` mid-rotation → the in-progress `.tmp` is renamed to `.csv` cleanly.
5. Pytest: `pytest -q` — all existing tests pass plus new ones for env loading, atomic rotation, multi-gateway threading.
6. Manual UFL parse test: copy one finished file to the interface node, point `UFLDesigner.exe` at it with the INI above, confirm three rows produce three events for `BUILDING.GW1.LASER01.DISTANCE_MM`.
