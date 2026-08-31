# Offline install — Keyence PI bridge on Windows Server 2012 R2

Self-contained installer for an air-gapped interface node. No network access required on the target machine — every dependency is bundled.

## Bundle contents

| File / dir | Purpose |
|---|---|
| `python-3.12.8-amd64.exe` | Python 3.12 installer (3.12 is the last version supporting Server 2012 R2 / Win 8.1) |
| `nssm.exe` | Non-Sucking Service Manager 2.24, 64-bit — wraps the bridge as a Windows service |
| `wheels/` | Pre-built Python wheels (`keyence_pi_bridge`, `python_dotenv`) — pure-python, universal |
| `src/`, `pyproject.toml` | Bridge source (kept for reference / upgrade rebuild on the target) |
| `.env.example` | Configuration template |
| `bootstrap.bat` | Creates the venv and installs the bridge from `wheels/` |
| `install_service.bat` | Registers `KeyencePIBridge` as a Windows service via NSSM |

## Prereqs on the target

- Windows Server 2012 R2 (or any newer Windows Server / Win 10+).
- Local administrator rights for the installing operator.
- A service account that can: read the install dir, **write+rename** on the CSV inbox (e.g. `D:\PIData\PI_UFL_Inbox`), and reach all gateway IPs on TCP/64000.

## Operator checklist

### 1. Extract the bundle
Unzip to `C:\Apps\keyence-pi-bridge\`. The install scripts default to that path; if you must use a different location, edit the `set APP_DIR=` line at the top of `install_service.bat` first.

### 2. Install Python 3.12
Run `python-3.12.8-amd64.exe`. Tick **"Install for all users"** and **"Add Python to PATH"**. Reboot or open a fresh elevated cmd window so PATH refreshes.

Verify: `python --version` should print `Python 3.12.8`.

### 3. Place NSSM on PATH
From elevated cmd:
```
copy C:\Apps\keyence-pi-bridge\nssm.exe C:\Windows\System32\
```

Verify: `nssm version` should print the NSSM banner.

### 4. Bootstrap the bridge
From elevated cmd in `C:\Apps\keyence-pi-bridge\`:
```
bootstrap.bat
```
This creates `.venv\`, installs the bridge from `wheels\` (no internet), and copies `.env.example` → `.env`.

### 5. Configure `.env`
Edit `C:\Apps\keyence-pi-bridge\.env`:
- `CSV_OUTPUT_DIR` — **must exactly match** the UFL interface's `[Setting].DataFolder` in `pi_ufl_laser.ini` (they share an inbox).
- `PI_SERVER` — PI Data Archive hostname (templating only; the bridge does not talk to PI directly).
- `GW1_HOST`, `GW2_HOST` — gateway IPs.
- `GW{n}_LASER{i}_TAG` and `_MODEL` — one block per laser.

### 6. Register the service
From elevated cmd:
```
install_service.bat
```

### 7. Set the run-as account
`services.msc` → **KeyencePIBridge** → **Log On** tab → set the same service account as `PI_UFL_Laser` (so one ACL covers PI write + inbox write).

### 8. Start the service
```
net start KeyencePIBridge
sc query KeyencePIBridge
```
Expect `STATE: 4 RUNNING`.

### 9. Verify end-to-end
- `dir C:\PIData\UFL_Inbox` (or wherever `CSV_OUTPUT_DIR` points) within ~60 s → at least one `laser_GW{n}_*.csv` per active gateway, no orphan `*.tmp`.
- `type C:\Apps\keyence-pi-bridge\logs\bridge.out.log` → startup banner with the configured tag list and PI Zero/Span ranges.
- In SMT, current values for the laser tags should update continuously.

## Upgrades (bridge code change only)

If the bridge source changes but the dependency list does not:

1. On the connected build machine: re-run `samples\build_offline_bundle.bat`. It rebuilds the wheels.
2. Carry over only the new wheel files in `offline_bundle\wheels\`.
3. On the target: `net stop KeyencePIBridge` → drop new wheels into `C:\Apps\keyence-pi-bridge\wheels\` → `.venv\Scripts\python.exe -m pip install --no-index --find-links wheels --upgrade --force-reinstall keyence-pi-bridge` → `net start KeyencePIBridge`.

## Common failures

| Symptom | Fix |
|---|---|
| `bootstrap.bat`: "python not on PATH" | Reopen cmd after Python install; verify "Add to PATH" was checked. |
| `bootstrap.bat`: pip install fails with "no matching distribution" | Bundle's `wheels\` is incomplete or Python version mismatch. Confirm Python 3.12.x and that both `keyence_pi_bridge-*.whl` and `python_dotenv-*.whl` are present. |
| `install_service.bat`: NSSM not found | `nssm.exe` not on PATH. Re-run step 3. |
| Service starts then stops within seconds | Tail `logs\bridge.err.log`. Most common: `.env` malformed, or the `CSV_OUTPUT_DIR` path doesn't exist / isn't writable by the service account. |
| Bridge runs, no CSVs appear | Check `CSV_OUTPUT_DIR` and the service account's write ACL on it. Run `Test-NetConnection <GW_HOST> -Port 64000` to confirm gateway reachability. |
| `.tmp` files survive `net stop` | Stop timeout too short or SIGINT handler hung. Raise `AppStopMethodConsole` to 30000 in the service config: `nssm set KeyencePIBridge AppStopMethodConsole 30000`. |
