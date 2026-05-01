# UFL Laser Tool (`keyence-pi-bridge`)

Polls Keyence IL-series displacement lasers and emits CSV files that the **AVEVA PI Interface for Universal File and Stream Loading (UFL)** ingests into the PI Data Archive.

## Hardware

- **Sensor heads**: any mix of `IL-S600`, `IL-S100`, `IL-S065`. The wire protocol is identical across heads; only the measurement range differs (used for PI Zero/Span metadata).
- **Amplifier**: `IL-1050` (one per laser, daisy-chained on the IL-1000 connector bus).
- **Network gateway**: `DL-EN1` Ethernet module in "no-protocol" TCP mode (default port `64000`). One gateway per chain.
- **Target deployment**: 2 gateways × 5 lasers = 10 lasers in a single bridge process. Gateways run in parallel worker threads — one offline gateway can't stop the others.

## Slot → channel mapping (important)

The DL-EN1 returns one line per `MS` poll containing all amplifiers' readings as `(unit_id, value)` pairs:

```
MS,01,+000036820,01,+000008172\r\n
```

The bridge walks the pairs **left-to-right** and stamps each one with an incrementing `channel`, starting at **1** ([keyence_client.py:123-148](src/keyence_pi_bridge/keyence_client.py#L123-L148)). That `channel` is what the `GW{n}_LASER{i}_TAG` keys in `.env` map to PI tag names — `LASER1` is slot 1, `LASER2` is slot 2, and so on.

> **Slot N = the N-th `(unit_id, value)` pair in the DL-EN1's `MS` response, indexed from 1.**

With the IL-1050s at their factory-default unit_id (all `01`, which the bridge assumes), the response order is the **physical chain order outward from the DL-EN1**:

| Physical chain position | `Reading.channel` / `LASER{i}` |
|---|---|
| Amplifier directly attached to the DL-EN1 | `1` |
| Next amplifier in the chain | `2` |
| ... | ... |
| Far end of the chain | last `i` |

So in the current install — **IL-S065 next to the DL-EN1, IL-S600 further down the chain** — the S065 is `channel=1` (`LASER1`) and the S600 is at the highest `LASER{i}` of the populated slots.

**Caveat:** if anyone has used IL-Navigator to assign distinct unit IDs to the amplifiers, the response may sort by unit_id rather than chain position. The 30-second sanity check after wiring: cover one laser at a time and watch which `channel` goes empty — the bridge logs missing channels at `WARNING` level ([main.py:125](src/keyence_pi_bridge/main.py#L125)).

## Repository layout

```
.
├── .env.example                  template for local .env (gateways, lasers, ranges)
├── pyproject.toml                package metadata, CLI entry point
├── requirements.txt
├── plans/
│   ├── 01-bridge-csv-refactor.md multi-gateway + .env + UFL-friendly CSV (DONE)
│   └── 02-ufl-interface-node-setup.md operator runbook for the PI side
├── samples/
│   ├── pi_ufl_laser.ini          PI UFL interface .ini for the long-format CSV
│   ├── PI_UFL.bat_new            startup bat (copy as PI_UFL_laser.bat on the node)
│   └── laser_GW1_example.csv     example output the bridge writes
├── scripts/
│   └── benchmark_sampling.py     measure achievable poll rate vs. real DL-EN1
├── src/keyence_pi_bridge/
│   ├── main.py                   per-gateway worker threads, signal handling
│   ├── keyence_client.py         DL-EN1 TCP client, MS response parser
│   ├── csv_writer.py             long-format writer, atomic .tmp -> .csv rotation
│   └── config.py                 .env loader, frozen dataclasses
└── tests/                        unit + integration tests (FakeKeyenceServer)
```

## Configuration

All deployment values live in a `.env` file at the repo root (loaded via `python-dotenv`). Copy [.env.example](.env.example) and edit. The shape:

- `CSV_OUTPUT_DIR` — inbox the UFL interface watches (e.g. `C:/PIData/UFL_Inbox`).
- `ROTATION_SECONDS` — how often the writer closes the current `*.csv.tmp` and atomically renames it to `*.csv`. Default `60`.
- `SAMPLING_INTERVAL_S` — polling cadence per gateway (default `0.020` = 50 Hz).
- `IL_S{600,100,065}_RANGE_MIN_MM` / `_MAX_MM` — measurement range per **model** (defined once, shared by every laser of that model). Used to set PI tag Zero/Span; never used for runtime filtering.
- `GW{n}_HOST` / `GW{n}_PORT` — DL-EN1 IP and TCP port per gateway. The loader iterates `n=1,2,...` until the first `GW{n}_HOST` is missing.
- `GW{n}_LASER{i}_TAG` / `_MODEL` — per-laser PI tag and sensor-head model. Iterates `i=1,2,...` until the first gap. `_MODEL` must be one of `IL-S600`, `IL-S100`, `IL-S065`.

The bridge fails fast at startup on missing required vars, unknown models, or a model with no range block defined.

## Running

```powershell
# install (editable for development)
python -m pip install -e .[dev]

# run against the configured gateways (default --env-file is .env)
keyence-pi-bridge

# point at a different env file
keyence-pi-bridge --env-file .env.staging

# or without installing
$env:PYTHONPATH = "src"; python -m keyence_pi_bridge.main
```

The bridge runs until SIGINT / Ctrl-C (and SIGTERM where the platform delivers it — see "Windows service deployment" below). On a sensor error the affected gateway closes its socket, backs off `RECONNECT_BACKOFF_S` seconds, and reconnects on the next cycle. Other gateways keep running.

## Windows service deployment

The Windows Service Control Manager does **not** translate service-stop into a POSIX `SIGTERM` for Python — `services.exe` will hard-kill the bridge on every stop, leaving in-flight `*.csv.tmp` files behind. Two mitigations:

1. **Deploy under [NSSM](https://nssm.cc)** (or another service wrapper that sends `CTRL_BREAK_EVENT` on stop). NSSM-wrapped services run the graceful shutdown path.
2. The writer **sweeps orphaned `*.csv.tmp` at startup** ([csv_writer.py:48-52](src/keyence_pi_bridge/csv_writer.py#L48-L52)), so a hard kill loses at most the last `ROTATION_SECONDS` of buffered data — it doesn't accumulate junk in the inbox.

## How readings reach PI

```
Lasers → IL-1050 chain → DL-EN1 (TCP :64000) → keyence-pi-bridge → CSV file
                                                                      ↓
                                                          [PI Interface Node]
                                                                      ↓
                                                          PI Interface for UFL
                                                            (.ini parses CSV)
                                                                      ↓
                                                              PI Data Archive
```

The bridge is decoupled from PI — it only writes CSV. The UFL interface, configured per [plans/02-ufl-interface-node-setup.md](plans/02-ufl-interface-node-setup.md), polls the CSV directory, parses each row, and writes events to PI tags. The committed [samples/pi_ufl_laser.ini](samples/pi_ufl_laser.ini) is the long-format INI to install on the interface node; it is self-describing (every CSV row carries its own tag name) so adding lasers or gateways requires no INI change.

## Tests

```powershell
pytest -q
```

40 tests cover wire-protocol parsing, env loading edge cases, atomic rotation, orphan-`.tmp` sweep, multi-gateway threading, and end-to-end CSV output against a `FakeKeyenceServer` ([tests/fakes.py](tests/fakes.py)). No real hardware required.

## Benchmarking against the real DL-EN1

```powershell
$env:PYTHONPATH = "src"; python scripts/benchmark_sampling.py `
    --host 10.1.1.101 --port 64000 --target-ms 20 --duration 10
```

Reports achieved rate, per-cycle interval distribution, read latency, and overrun count. Use this to verify a target sampling rate is realistic on your network before committing to it in `SAMPLING_INTERVAL_S`.

## Status

- **Plan 1** ([plans/01-bridge-csv-refactor.md](plans/01-bridge-csv-refactor.md)) — `.env`-driven config, multi-gateway threading, atomic UFL-friendly rotation. **Done.**
- **Plan 2** ([plans/02-ufl-interface-node-setup.md](plans/02-ufl-interface-node-setup.md)) — operator runbook for the PI interface node. INI is committed at [samples/pi_ufl_laser.ini](samples/pi_ufl_laser.ini); the rest is hands-on install / ICU / SMT work that lives off this repo.
