# Plan 2 — Configure UFL on the interface node (operator runbook)

This is a step-by-step you (or whoever owns the interface node) follows once. No code involved. Pairs with [01-bridge-csv-refactor.md](01-bridge-csv-refactor.md) — that plan defines the CSV format and INI file referenced below.

## 0. Prerequisites

- A Windows machine designated as the PI Interface Node, on the same network as the PI Data Archive.
- Admin rights on that machine.
- **PI Interface for Universal File and Stream Loading (UFL)** installer (from AVEVA download portal, requires a customer account).
- **PI Interface Configuration Utility (ICU)** already installed.
- **PI Buffer Subsystem (PIBufss)** already installed and configured against your PI Data Archive (so events survive PI server restarts).
- A network share or local path readable by the interface node where the bridge writes CSVs (the `CSV_OUTPUT_DIR` from `.env`). On a single-machine deployment, point the bridge at a local folder like `C:\PIData\UFL_Inbox`.
- Decide a PI Point Source code (e.g. `LASER_UFL`). UFL-created tags will carry this value.

## 1. Install the UFL interface

1. Run the UFL installer — accept defaults. Default install path: `C:\Program Files (x86)\PIPC\Interfaces\UFL\` (32-bit) or `C:\Program Files\PIPC\Interfaces\UFL\`.
2. Reboot if prompted.

## 2. Place the INI and bat files

1. The UFL installer creates `C:\Program Files\PIPC\Interfaces\PI_UFL\INI\` (matches the existing site `PI_UFL.bat` convention). Use it.
2. Save the INI from [01-bridge-csv-refactor.md §7](01-bridge-csv-refactor.md#7-the-ufl-ini-that-consumes-this-csv) as `C:\Program Files\PIPC\Interfaces\PI_UFL\INI\pi_ufl_laser.ini`.
3. Copy [../samples/PI_UFL.bat_new](../samples/PI_UFL.bat_new) into the UFL install dir **as `PI_UFL_laser.bat`** (alongside the existing `PI_UFL.bat`, **not replacing it**). Edit the `/host=` line to point at the actual `PI_SERVER` value from the bridge's `.env`. Confirm `/PS=LASER_UFL` and `/ID=1` are not already in use by another UFL interface on this node — if they are, pick unique ones. ICU will manage this file going forward; the committed copy is the source of truth for disaster recovery and review.

### Why a separate bat (not combined with PI_UFL.bat)

Each `PI_UFL.EXE` invocation is one interface instance with one `/PS`, `/ID`, and `/cf`. ICU registers each bat as its **own Windows Service** with its own log file, buffering stats, restart controls, and health checks. Combining two interfaces into one bat (via `start "" .\PI_UFL.EXE ...`) breaks that model: one crash takes both down, ICU's per-instance controls stop working cleanly, and `pipc.log` interleaves both streams.

If you want a single "start everything" command for operational convenience, write a wrapper that hits the **service layer**, not the EXEs:

```bat
REM start_all_ufl.bat
net start PI_UFL_Orig
net start PI_UFL_Laser
```

That keeps each interface independently managed by ICU while giving you one button to push.

## 3. Create the inbox

1. Create the directory the bridge writes to (and UFL reads from), e.g. `C:\PIData\UFL_Inbox`.
2. Make sure the account that runs the UFL service has **read + delete** on it. Make sure the account/host running the bridge has **write + rename** on it. If they're different machines, share the folder over SMB and use a UNC path everywhere.

## 4. Register the interface in ICU

1. Open **PI Interface Configuration Utility (ICU)**.
2. **Interface → New Windows Interface Instance from EXE…** Browse to `PI_UFL.EXE` in the install folder and **point ICU at the new `PI_UFL_laser.bat`** (use ICU's "Use existing batch file" option, or let ICU generate a fresh bat keyed off `pi_ufl_laser.ini`). Click **Add**. Do NOT register this against the existing `PI_UFL.bat` — that's the other interface.
3. Fill the **General** tab:
   - **Point Source**: `LASER_UFL`.
   - **Interface ID**: `1` (or any unused integer).
   - **PI Host Information** → **Host**: name of your PI Data Archive (the value of `PI_SERVER` in the bridge's `.env`).
   - **Scan classes**: `00:00:01,00:00:00` (1-second class — the bridge writes ≥10 rows per second per laser, so a 1s scan is plenty).
4. Switch to the **UFL** tab (interface-specific). Most of these come pre-filled from the bat copied in §2.3, but verify each:
   - **INI File**: `C:\Program Files\PIPC\Interfaces\PI_UFL\INI\pi_ufl_laser.ini`
   - **Data Source Type**: `Files` *(set in INI `[Setting].DataSource = File`)*
   - **Data Folder**: `C:\PIData\UFL_Inbox` *(set in INI `[Setting].DataFolder`)*
   - **Data Mask**: `laser_*.csv` *(set in INI `[Setting].DataMask`)*
   - **File polling interval**: `5` seconds *(set in bat `/f=00:00:05`)*
   - **After file processed**: `Delete` (keeps the inbox clean) or `Archive` to `C:\PIData\UFL_Archive` if you want a forensic trail. Pick one and stick with it. *(set in INI `[Setting].AfterScan`)*
5. **Service** tab → click **Create**. Set startup type **Automatic**. Run as a domain or local service account that has both PI write permissions and folder read access.

## 5. Wire up buffering

In ICU, **Tools → Buffering…**. Verify the interface is using `PIBufss` and that it is **Started**. If not, run the buffering wizard before continuing — without buffering, every PI restart drops in-flight events.

## 6. Pre-create the 10 PI tags (recommended)

In **PI System Management Tools (SMT) → Points → Point Builder**, create one tag per laser:

| Attribute | Value |
|---|---|
| Name | `BUILDING.GW1.LASER01.DISTANCE_MM` (etc., from `.env`) |
| Point Source | `LASER_UFL` |
| Point Type | `Float32` |
| Engineering Units | `mm` |
| Zero | `IL_S{xxx}_RANGE_MIN_MM` for the laser's model (IL-S600 ≈ 200, IL-S100 ≈ 65, IL-S065 ≈ 55) |
| Span | `IL_S{xxx}_RANGE_MAX_MM − IL_S{xxx}_RANGE_MIN_MM` for the laser's model (IL-S600 ≈ 800, IL-S100 ≈ 70, IL-S065 ≈ 20) |
| Compressing | `Off` (or tune later for archive size) |
| Step | `0` |
| Shutdown | `0` (don't write SHUTDOWN events) |

Repeat for all 10 lasers. UFL can auto-create them, but pre-creating means Zero/Span come from your `.env` rather than UFL defaults.

## 7. Start the interface

1. Back in ICU, click the green **Start** button. The status should go to **Running**.
2. Open the log viewer (ICU **Stats / pipc.log**) and watch for `Connection to PI server established` and `INI file loaded`.

## 8. End-to-end verification

1. Drop one finished `laser_GW1_*.csv` file (from the bridge or hand-crafted) into `C:\PIData\UFL_Inbox`.
2. Within ~5 s the file should disappear (deleted) or move to the archive folder.
3. In SMT → **Current Values**, the 5 GW1 tags should show fresh values matching the file's last row.
4. Right-click a tag → **Trends** → confirm a line of points at the file's timestamps.
5. Start the bridge against the real gateways. Watch the inbox: a new `.csv` should appear every minute, and tag values in SMT should update continuously.
6. Stop the bridge for 5 minutes, then restart. Confirm no events were lost (PIBufss caught up) and no `.tmp` files were left in the inbox.

## 9. Adding gateway 2 / lasers 3–10 later

- **Adding lasers 3–5 to GW1**: append `GW1_LASER3_TAG=...` etc. to `.env`, pre-create the tags in SMT (or let UFL auto-create), restart the bridge. **No INI change. No UFL restart.**
- **Adding GW2 (the second IP)**: append `GW2_HOST=...` and the 5 `GW2_LASER{i}_TAG` lines to `.env`, pre-create the tags, restart the bridge. **No INI change. No UFL restart.**
- The UFL interface is intentionally stateless about which lasers exist — every CSV row carries its own tag name.

## 10. Troubleshooting cheatsheet

| Symptom | Likely cause | Fix |
|---|---|---|
| Files pile up in inbox, never disappear | UFL service stopped, or wrong **Data Mask**, or no read permission | Check ICU status; confirm mask is `laser_*.csv`; check service account ACL on inbox |
| Files disappear but no events in PI | INI parse error, or tag doesn't exist and auto-create disabled | Tail `pipc.log` for FILTER/parse errors; confirm tag exists with the exact name from CSV |
| Events show as Bad / no value | CSV value column was empty (sensor over-range) | Expected; verify by checking the source CSV row |
| `.tmp` files appear in inbox | Bridge crashed mid-rotation, or wrong write path | Restart bridge; confirm bridge writes to `*.csv.tmp` and renames |
| Events delayed by minutes | File polling interval too long, or bridge rotation too slow | Lower UFL polling to 5s; confirm bridge `ROTATION_SECONDS=60` |

## 11. Install the bridge as a Windows service

The bridge is the *producer* side (UFL is the consumer); on a single-machine deployment both run on this interface node. It needs to be a Windows service so it survives reboots, restarts on crash, and is manageable via the same `net start` / `services.msc` tooling as the UFL interface.

**OS support note.** This recipe targets **Windows Server 2012 R2** and pins **Python 3.12.x** (Python 3.13 dropped support for the NT 6.3 kernel that 2012 R2 / Win 8.1 share). On Server 2016+ you can use any current Python.

### 11.1 Prereqs on the interface node

1. **Python 3.12.x** for all users — install to `C:\Python312\` and tick "Add Python to PATH".
2. **NSSM 2.24+** ([nssm.cc](https://nssm.cc)) — drop `nssm.exe` into a directory on PATH (e.g. `C:\Tools\NSSM\`) or place it next to the bridge install dir.
3. Service account with: read on the bridge install dir, **read+write+rename** on `C:\PIData\UFL_Inbox`, and network reachability to all `GW{n}_HOST` IPs in `.env`. The same account that already runs the UFL service is fine — it gives you one ACL to manage.

### 11.2 Install the bridge code

```cmd
mkdir C:\Apps\keyence-pi-bridge
xcopy /E /I <source-checkout>\* C:\Apps\keyence-pi-bridge\
cd C:\Apps\keyence-pi-bridge
C:\Python312\python.exe -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install .
```

The last line creates `.venv\Scripts\keyence-pi-bridge.exe` — that's the console-script shim NSSM will run as the service. (No PyInstaller build needed; pip generates this `.exe` automatically from `[project.scripts]` in `pyproject.toml`.)

### 11.3 Configure `.env`

Copy `.env.example` to `.env` and fill in `CSV_OUTPUT_DIR`, `PI_SERVER`, gateway hosts, and tag names. **`CSV_OUTPUT_DIR` must exactly match the UFL interface's `[Setting].DataFolder`** in [pi_ufl_laser.ini](../samples/pi_ufl_laser.ini) — they share an inbox.

### 11.4 Register the service

From an **elevated** cmd prompt, run [../samples/install_service.bat](../samples/install_service.bat). Edit the four `set` lines at the top first if your paths differ from the defaults (`C:\Apps\keyence-pi-bridge`, etc.).

The script registers the service with these key settings:
- **Stop method**: send `Ctrl+C` and wait 10 s, so the bridge's SIGINT handler can rename the in-progress `.csv.tmp` cleanly ([plan 01 §3](01-bridge-csv-refactor.md#3-file-naming-and-atomic-rotation)). Falls through to `TerminateProcess` if the bridge ignores it.
- **Restart on crash**: 5 s delay, unlimited retries.
- **Startup type**: Automatic.
- **Logs**: `%APP_DIR%\logs\bridge.{out,err}.log`, rotated at 10 MB by NSSM.

### 11.5 Set the run-as account

Open `services.msc` → **KeyencePIBridge** → **Log On** tab → set the same service account as `PI_UFL_Laser`. Then start the service:

```cmd
net start KeyencePIBridge
```

### 11.6 Verify end-to-end

1. `sc query KeyencePIBridge` → STATE: `RUNNING`.
2. `dir C:\PIData\UFL_Inbox` within ~60 s → at least one `laser_GW{n}_*.csv` per active gateway, no orphan `.tmp`.
3. `tail C:\Apps\keyence-pi-bridge\logs\bridge.out.log` → startup banner showing the configured tag list and PI Zero/Span ranges.
4. Confirm the chain works: those CSVs disappear within ~5 s as UFL ingests them, and SMT shows live values (matches §8 step 1-3 above).

### 11.7 Upgrade / uninstall

- **Upgrade bridge code**: `net stop KeyencePIBridge` → drop new source over `%APP_DIR%` → `.venv\Scripts\python.exe -m pip install .` → `net start KeyencePIBridge`.
- **Uninstall service**: `nssm remove KeyencePIBridge confirm`.
- **Rotate logs manually**: NSSM auto-rotates at 10 MB, but you can also `net stop`, delete `logs\bridge.{out,err}.log`, and `net start`.

### 11.8 Add to the troubleshooting cheatsheet

| Symptom | Likely cause | Fix |
|---|---|---|
| Service starts then stops within seconds | `.env` missing or malformed; venv missing dependency | Tail `bridge.err.log`; confirm `.env` exists at `%APP_DIR%`; reinstall with `pip install .` |
| `.tmp` files survive `net stop` | Stop timeout too short, or SIGINT handler hung | Raise `AppStopMethodConsole` to 30000 (30 s); check `bridge.out.log` for the shutdown line |
| Service runs but no CSVs appear | Wrong `CSV_OUTPUT_DIR`, or service account lacks write on the inbox | `icacls C:\PIData\UFL_Inbox`; confirm `.env` `CSV_OUTPUT_DIR` matches UFL `DataFolder` |
| Bridge can't reach a gateway | Firewall, wrong IP/port, or gateway offline | `Test-NetConnection <GW_HOST> -Port 64000`; check the per-thread reconnect log line |

### 11.9 Offline / air-gapped install

Most production interface nodes can't reach `pypi.org` or `python.org`. For those, build a self-contained bundle on a connected machine and carry it over.

**On a connected machine** (developer workstation, build VM):

```cmd
samples\build_offline_bundle.bat
```

This produces `offline_bundle\` containing:
- `python-3.12.8-amd64.exe` — Python installer
- `nssm.exe` — 64-bit Non-Sucking Service Manager
- `wheels\*.whl` — pre-built `keyence_pi_bridge` and `python-dotenv` wheels (`py3-none-any`, so portable across Python 3.10–3.12)
- `src\`, `pyproject.toml`, `.env.example` — bridge source for reference
- `bootstrap.bat`, `install_service.bat`, `README_OFFLINE.md` — operator scripts and runbook

The Python installer and NSSM are cached after the first run; subsequent rebuilds only refresh the wheels. Total bundle size is ~28 MB.

Zip `offline_bundle\` and move it to the target via USB / file share / whatever your IT process allows. Operator follows [samples/README_OFFLINE.md](../samples/README_OFFLINE.md) on the target — replaces §11.2 (no `pip install .` step), §11.3 (uses `bootstrap.bat`), and §11.4 (uses bundled `nssm.exe` + `install_service.bat`). §11.5 onward is unchanged.

**Why pre-built wheels and not `pip install .` on the target?** `pip install .` triggers a build-backend bootstrap that wants to download `setuptools` from PyPI — fatal on an air-gapped box. Pre-building `py3-none-any` wheels on the connected side and installing via `pip install --no-index --find-links wheels` skips the build step entirely.
