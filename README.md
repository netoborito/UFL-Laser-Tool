# UFL Laser Tool (`keyence-pi-bridge`)

Polls Keyence IL-series displacement lasers and emits CSV files that the **AVEVA PI Interface for Universal File and Stream Loading (UFL)** ingests into the PI Data Archive.

## Hardware

- **Sensor heads**: any mix of `IL-S600`, `IL-S100`, `IL-S065`. The wire protocol is identical across heads; only the measurement range differs.
- **Amplifier**: `IL-1050` (one per laser, daisy-chained on the IL-1000 connector bus).
- **Network gateway**: `DL-EN1` Ethernet module in "no-protocol" TCP mode (default port `64000`). One gateway per chain.
- **Target deployment**: 2 gateways × 5 lasers = 10 lasers. The bridge today runs against a single gateway; multi-gateway support is in [plans/01-bridge-csv-refactor.md](plans/01-bridge-csv-refactor.md).

## Slot → channel mapping (important)

The DL-EN1 returns one line per `MS` poll containing all amplifiers' readings as `(unit_id, value)` pairs:

```
MS,01,+000036820,01,+000008172\r\n
```

The bridge walks the pairs **left-to-right** and stamps each one with an incrementing `channel`, starting at **1** ([keyence_client.py:132-147](src/keyence_pi_bridge/keyence_client.py#L132-L147)). That `channel` is what `config.yaml` (and the planned `.env` `POS{i}` keys) map to PI tag names.

> **Slot N = the N-th `(unit_id, value)` pair in the DL-EN1's `MS` response, indexed from 1.**

With the IL-1050s at their factory-default unit_id (all `01`, which the bridge assumes), the response order is the **physical chain order outward from the DL-EN1**:

| Physical chain position | `Reading.channel` / `POS{i}` |
|---|---|
| Amplifier directly attached to the DL-EN1 | `1` |
| Next amplifier in the chain | `2` |
| ... | ... |
| Far end of the chain | last `i` |

So in the current install — **IL-S065 next to the DL-EN1, IL-S600 further down the chain** — the S065 is `channel=1` (`POS1`) and the S600 is at the highest `POS{i}` of the populated slots.

**Caveat:** if anyone has used IL-Navigator to assign distinct unit IDs to the amplifiers, the response may sort by unit_id rather than chain position. The 30-second sanity check after wiring: cover one laser at a time and watch which `channel` goes empty — the bridge logs missing channels at `WARNING` level ([main.py:111-114](src/keyence_pi_bridge/main.py#L111-L114)).

## Repository layout

```
.
├── config.yaml                    current single-gateway config (YAML)
├── pyproject.toml                 package metadata, CLI entry point
├── requirements.txt
├── plans/
│   ├── 01-bridge-csv-refactor.md  multi-gateway + .env + UFL-friendly CSV
│   └── 02-ufl-interface-node-setup.md  operator runbook for the PI side
├── samples/
│   ├── pi_ufl_laser.ini           sample PI UFL interface .ini for long-format CSV
│   └── (example CSV output)
├── scripts/
│   └── benchmark_sampling.py      measure achievable poll rate vs. real DL-EN1
├── src/keyence_pi_bridge/
│   ├── main.py                    polling loop + signal handling
│   ├── keyence_client.py          DL-EN1 TCP client, MS response parser
│   ├── csv_writer.py              long/wide CSV writer, hourly/daily rotation
│   └── config.py                  YAML loader, frozen dataclasses
└── tests/                         unit + integration tests (FakeKeyenceServer)
```

## Configuration (current)

Edit [config.yaml](config.yaml). Key fields:

- `sensor.host` / `sensor.port` — DL-EN1 IP and TCP port.
- `sampling.interval_s` — polling cadence (default `0.020` = 50 Hz).
- `channels[].index` — the **slot/channel number from the rule above** (1-based).
- `channels[].pi_tag` — PI tag name for that slot.
- `output.format` — `long` (`tag,timestamp,value`, recommended for UFL) or `wide` (one column per tag).
- `output.directory` — where CSV files land.
- `output.rotation` — `hourly` or `daily`.

## Running

```powershell
# install (editable for development)
python -m pip install -e .[dev]

# run against the configured gateway
keyence-pi-bridge -c config.yaml

# or without installing
$env:PYTHONPATH = "src"; python -m keyence_pi_bridge.main -c config.yaml
```

The bridge runs until SIGINT/SIGTERM. On a sensor error it closes the socket, backs off `sensor.reconnect_backoff_s` seconds, and reconnects on the next cycle.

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

The bridge is decoupled from PI — it only writes CSV. The UFL interface, configured per [plans/02-ufl-interface-node-setup.md](plans/02-ufl-interface-node-setup.md), polls the CSV directory, parses each row with an `.ini` rule, and writes events to PI tags. A working `.ini` for long-format CSV is in [samples/pi_ufl_laser.ini](samples/pi_ufl_laser.ini); it is self-describing (every row carries its own tag name) so adding lasers or gateways requires no INI change.

## Tests

```powershell
pytest -q
```

Tests cover wire-protocol parsing, end-to-end CSV output, reconnection, and chunked TCP responses against a `FakeKeyenceServer` ([tests/fakes.py](tests/fakes.py)). No real hardware required.

## Benchmarking against the real DL-EN1

```powershell
$env:PYTHONPATH = "src"; python scripts/benchmark_sampling.py `
    --host 10.1.1.101 --port 64000 --target-ms 20 --duration 10
```

Reports achieved rate, per-cycle interval distribution, read latency, and overrun count. Use this to verify a target sampling rate is realistic on your network before committing to it in `sampling.interval_s`.

## Roadmap

The two markdown files in [plans/](plans/) capture the next two pieces of work:

1. **[plans/01-bridge-csv-refactor.md](plans/01-bridge-csv-refactor.md)** — switch config to `.env`, support both gateways in one process, write UFL-friendly CSV with atomic rotation, consolidate range definitions per laser model.
2. **[plans/02-ufl-interface-node-setup.md](plans/02-ufl-interface-node-setup.md)** — operator runbook for installing and configuring the PI UFL interface to consume the bridge's CSV output.
