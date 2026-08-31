# Architecture — UFL Laser Tool

## What this is

Ten Keyence displacement lasers watch the calender/press gaps on two machines. Their
readings need to end up in the plant historian so they can be trended and alarmed like
any other measurement. This tool sits in the middle: it asks each laser gateway for its
readings fifty times a second, converts the raw counts to millimetres, and drops the
results into a folder as small CSV files. The historian's file-loading interface picks
those files up and stores them against the right tags. Nothing here talks to the
historian directly — the folder is the handover point, which means either side can be
restarted, upgraded or broken without taking the other down with it.

## The diagram

```mermaid
flowchart TD
  subgraph plant["Plant floor — hardware, not our code"]
    heads["Laser heads<br/>IL-S600 / IL-S100 / IL-S065<br/>5 per chain"]
    amps["IL-1050 amplifiers<br/>one per head, daisy-chained"]
    gw["DL-EN1 gateway<br/>2 of them, TCP :64000"]
  end

  subgraph node["Interface node — the bridge, our code"]
    svc["Windows service<br/>KeyencePIBridge via NSSM"]
    env[".env file<br/>gateways, tags, models"]
    worker["Gateway worker<br/>one thread per DL-EN1"]
    client["DL-EN1 client<br/>MS poll + parse"]
    writer["CSV writer<br/>rotate + atomic rename"]
  end

  inbox[("UFL inbox folder<br/>laser_GW*.csv")]

  subgraph pi["AVEVA PI — not our code"]
    ufl["PI Interface for UFL<br/>pi_ufl_laser.ini"]
    archive[("PI Data Archive")]
  end

  heads -- "distance to target" --> amps
  amps -- "raw counts on the IL-1000 bus" --> gw
  svc -- "starts, and Ctrl+C on stop" --> worker
  env -- "host, port, PI tag and head model per slot" --> worker
  worker -- "MS command every 20 ms" --> client
  client -- "TCP: MS + CRLF" --> gw
  gw -- "MS,01,+000036820,01,+000008172" --> client
  client -- "raw counts, one per chain position" --> worker
  worker -- "mm value + PI tag + timestamp" --> writer
  writer -- "a finished CSV every 60 s" --> inbox
  inbox -- "tag,timestamp,value rows, scanned every 5 s" --> ufl
  ufl -- "timestamped events per PI tag" --> archive
```

## The parts

| Box | What it does | Where it lives |
|---|---|---|
| Laser heads | Measure distance to the target. Three models, different ranges and different counts-per-mm (S600 = 0.01 mm/count, S100 and S065 = 0.001). | hardware |
| IL-1050 amplifiers | One per head, chained on the IL-1000 connector bus. Turns the head signal into a signed integer count. | hardware |
| DL-EN1 gateway | Ethernet module in "no-protocol" mode. Answers an `MS` command with one line holding every amplifier on its chain, in chain order. | hardware, `GW{n}_HOST` in `.env` |
| Windows service | NSSM wrapper so the bridge starts at boot, restarts on crash, and gets a real Ctrl+C on stop so the open CSV is closed properly. | `samples/install_service.bat` |
| .env file | The whole deployment: inbox path, poll interval, and for each gateway slot the PI tag and head model. Loaded once at startup; the process fails immediately if anything is missing. | `.env`, loader in `src/keyence_pi_bridge/config.py` |
| Gateway worker | One thread per gateway, so one dead gateway can't stall the others. Polls, applies the per-head mm scale, hands samples to the writer, backs off and reconnects on error. | `src/keyence_pi_bridge/main.py` |
| DL-EN1 client | Opens the TCP socket, sends `MS`, splits the reply into (unit id, count) pairs. Position in the reply is the laser slot — the unit id is *not* unique, every amplifier ships as `01`. Over-range sentinels become empty values. | `src/keyence_pi_bridge/keyence_client.py` |
| CSV writer | Writes `tag,timestamp,value` rows to `*.csv.tmp`, then renames to `*.csv` every 60 s so UFL never reads a half-written file. Sweeps orphaned `.tmp` left by a hard kill. | `src/keyence_pi_bridge/csv_writer.py` |
| UFL inbox folder | The handover point. Files live here until UFL consumes and deletes them. | `CSV_OUTPUT_DIR` in `.env` |
| PI Interface for UFL | AVEVA's file loader. Scans the inbox every 5 s, parses each row per the INI, deletes the file afterwards. | `samples/pi_ufl_laser.ini`, `samples/PI_UFL.bat_new` |
| PI Data Archive | The historian the tags live in. | `PI_SERVER` — reachable from the interface node |

## What it depends on

Hardware and network:

- Two DL-EN1 gateways reachable on TCP 64000 from the interface node, each with its
  IL-1050 chain powered and its heads at **factory output settings** — a "scaling",
  "span" or user-zero set on an amplifier menu silently invalidates the mm scale the
  bridge applies in code.
- The physical chain order matters. Slot 1 is the amplifier nearest the DL-EN1. If the
  chain is re-ordered, or if someone assigns distinct unit IDs in IL-Navigator, the
  `GW{n}_LASER{i}_*` mapping in `.env` must be re-checked.

On the interface node:

- Python 3.12.x (3.13 will not run on Server 2012 R2) and NSSM 2.24+.
- The bridge installed as a wheel into `C:\Apps\keyence-pi-bridge\.venv` — source edits
  on the target do nothing on their own. See `PATCHING.md`.
- A `.env` with `CSV_OUTPUT_DIR`, at least `GW1_HOST`, and a `_TAG` **and** `_MODEL` for
  every laser slot, plus a range block for every model in use.
- One service account with write+rename on the inbox for the bridge, read+delete for the
  UFL interface, and network reach to both gateway IPs.

On the PI side:

- PI Interface for UFL and ICU installed, PI Buffer Subsystem started, the INI installed
  at `C:\Program Files\PIPC\Interfaces\PI_UFL\INI\pi_ufl_laser.ini`, and the ten tags
  created. `CSV_OUTPUT_DIR` and the INI's `DataFolder` must be the same folder — the
  whole design hinges on that one string matching.

Only Python dependency is `python-dotenv`; `pytest` and `pytest-mock` for the tests,
which run entirely against a fake gateway and need no hardware.

## A note on the config files in this repo

The interface node is airgapped. Its `.env` and its installed
`pi_ufl_laser.ini` were edited on the node and have never come back here, so
**the copies in this repo are development scaffolding, not the deployed
configuration.** The running system is correct; the files below are the ones
that drifted.

Do not "fix" these to match each other, and do not read them to find out how the
plant is set up. Read the node.

| Here | On the node | Why it looks wrong |
|---|---|---|
| `.env` has `GW1_LASER5_TAG` but no `GW1_LASER5_MODEL` | Both are set | A dev copy that would fail `config._load_lasers` at startup. The node's does not. |
| `.env` sets `CSV_OUTPUT_DIR=D:/PIData/PI_UFL_Inbox` | Matches the INI's `DataFolder` | The committed `samples/pi_ufl_laser.ini` still says `C:\PIData\UFL_Inbox`. Both are stale in different directions; the node has them agreeing, which is all that matters. |
| `.env` still carries `VALUE_SCALE=0.001` | Removed | Dead since per-head scaling landed. Nothing reads it. `PATCHING.md` covers deleting it. |

The one invariant worth restating, because it is the whole design: **whatever
`CSV_OUTPUT_DIR` is on the node, the UFL interface's `DataFolder` must be the
same folder.** Everything else can differ between here and there without
consequence.

Chain order is the other thing this repo cannot tell you. `README.md` says the
S065 sits nearest the DL-EN1; `.env` maps slot 1 to an S600. The parser only
ever assumes *slot 1 = the amplifier nearest the gateway* — the physical order
at the install is the authority, and it is not recorded here.
