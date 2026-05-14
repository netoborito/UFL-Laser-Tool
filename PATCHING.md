# Patching the deployed bridge

How to ship a code change to the interface node running `KeyencePIBridge`
as a Windows service. The bridge is installed as a Python wheel inside a
`.venv`, so source edits on the target alone do nothing — you have to
rebuild the wheel on a connected machine and reinstall it on the target.

Generic procedure first, then a per-patch section at the bottom.

---

## Generic upgrade procedure

### On the build machine (has internet, can run `python -m pip wheel`)

1. Check out the fix branch and run the tests:
   ```
   pytest
   ```
2. Bump the version in `pyproject.toml` **and** `src/keyence_pi_bridge/__init__.py`
   (they must match). Use a clearly different number — pip with
   `--force-reinstall` will still reinstall the same version, but a distinct
   filename makes audits and rollback trivial.
3. Build the new wheel:
   ```
   samples\build_offline_bundle.bat
   ```
   This drops `keyence_pi_bridge-<VERSION>-py3-none-any.whl` into
   `offline_bundle\wheels\`. (The Python installer and NSSM are cached,
   so this is fast on re-runs.)
4. Copy **only** the new `.whl` to the air-gapped target. Carrying the
   whole bundle is fine but unnecessary for a code-only change.

### On the interface node (elevated cmd prompt)

5. Stop the service. NSSM sends Ctrl+C and waits 10 s for the bridge's
   SIGINT handler to rename any in-progress `.csv.tmp` to `.csv`:
   ```
   net stop KeyencePIBridge
   ```
   If you see orphan `.tmp` files in `CSV_OUTPUT_DIR` after the stop,
   raise the stop timeout and retry:
   ```
   nssm set KeyencePIBridge AppStopMethodConsole 30000
   ```
6. Drop the new wheel into the wheel cache and force pip to use it:
   ```
   copy <new>.whl C:\Apps\keyence-pi-bridge\wheels\
   C:\Apps\keyence-pi-bridge\.venv\Scripts\python.exe -m pip install ^
       --no-index --find-links C:\Apps\keyence-pi-bridge\wheels ^
       --upgrade --force-reinstall keyence-pi-bridge
   ```
   Verify the installed version:
   ```
   C:\Apps\keyence-pi-bridge\.venv\Scripts\python.exe -c ^
       "import keyence_pi_bridge; print(keyence_pi_bridge.__version__)"
   ```
7. Apply any `.env` changes the patch requires (see per-patch section).
8. Start the service and confirm it's running:
   ```
   net start KeyencePIBridge
   sc query KeyencePIBridge
   ```
   Expect `STATE: 4 RUNNING`.

### Verify

- Tail the log for the startup banner — it lists every laser and its
  derived configuration. Eyeball this; it's the cheapest sanity check:
  ```
  type C:\Apps\keyence-pi-bridge\logs\bridge.out.log
  ```
- Watch one rotation (~60 s) of fresh CSVs in `CSV_OUTPUT_DIR` and spot
  check the values against the IL-1050's front-panel display.
- In SMT, confirm the affected PI tags are updating with sane values.

### Rollback

If the new wheel misbehaves and you need the previous version back, the
old wheel is still in `wheels\` unless you deleted it:

```
net stop KeyencePIBridge
C:\Apps\keyence-pi-bridge\.venv\Scripts\python.exe -m pip install ^
    --no-index --find-links C:\Apps\keyence-pi-bridge\wheels ^
    --force-reinstall keyence-pi-bridge==<PREVIOUS_VERSION>
net start KeyencePIBridge
```

Re-apply any `.env` lines the patch had removed.

---

## Caveats

- **`PYTHONPATH=src` invocations bypass the wheel.** Anything that runs
  the bridge via `python -m keyence_pi_bridge.main` with `PYTHONPATH=src`
  (e.g. the benchmark script's docstring) imports from `src\` on disk,
  not the installed wheel. If you've patched the wheel but not the
  source tree on the target, those two paths can disagree silently. The
  service itself uses the wheel via `keyence-pi-bridge.exe`, so this
  only bites ad-hoc invocations.
- **IL-1050 amplifier menus can re-scale the wire value.** "Scaling",
  "Span", and user-set zero on the IL-1050 change what the `MS` command
  returns. If site engineering changes one of those menus, the per-model
  scale baked into the bridge code is no longer correct for that head —
  you'll need a code patch (or, if it becomes a regular need, an env
  override for `IL_S{xxx}_VALUE_SCALE`). The bridge currently has no
  such override; the assumption is that all heads run at factory output
  settings.
- **Historical PI values are not retroactively corrected** by any code
  patch. If a previous version of the bridge wrote wrong values into
  PI, you have to decide separately whether to leave them, multiply
  in‑place via SMT, or drop and re‑ingest from the source CSVs.

---

## v0.1.1 — Per-laser value scale (S600 fix)

**Symptom:** IL-S600 lasers reported readings 10× smaller in the CSV than
on the front-panel display (e.g. 80 mm in the CSV when the device showed
800 mm). IL-S100 and IL-S065 channels were correct.

**Cause:** `VALUE_SCALE=0.001` was applied process-wide. That's right for
S100/S065 (1 µm per count) but wrong for S600 (10 µm per count). Since
gateways mix all three head models on one chain, no single global scale
works. Confirmed against the live device — display units on the S600
amplifier are at factory defaults, ruling out a menu mis-setting.

**Code change:** `LaserConfig` gains a `value_scale: float` populated from
a per-model registry (`config.MODEL_VALUE_SCALE`). The wire-level parser
now returns raw integer counts; `main._build_samples` applies the
per-laser scale when converting to mm. The process-wide
`SensorConfig.value_scale` and the `VALUE_SCALE` env var are retired.

**Required `.env` change on the target after install:**

- **Delete** the `VALUE_SCALE=0.001` line. The new code does not read
  this variable; leaving it in is harmless but stale.
- No other `.env` changes required. Each laser already declares its
  `GW{n}_LASER{i}_MODEL`, which is what the new code keys off.

**Verify the fix:**

1. Confirm the startup banner shows `scale=0.01 mm/count` for every
   S600 laser and `scale=0.001 mm/count` for S100/S065:
   ```
   findstr "model=IL-S600 scale" C:\Apps\keyence-pi-bridge\logs\bridge.out.log
   ```
2. Pick one S600 laser; note its front-panel reading. Open the latest
   CSV for that gateway and confirm the column for that PI tag now
   matches the front panel (to within head noise).
3. Pick one S100 or S065 laser and confirm its value did **not** change
   by an order of magnitude across the upgrade — it should look the
   same as it did before.

**Historical S600 values in PI:** every S600 sample ingested before this
patch is 1/10 of the real value. Options, ranked by effort:

1. Leave it; tag the date/time of the patch in the tag description so
   downstream consumers can multiply pre‑patch S600 history by 10.
2. Use SMT or PI Web API to scale historical values for the affected
   S600 PointIDs by 10 in place. Blast radius is bounded to S600 tags
   only; S100/S065 are untouched.
3. If you still have the source CSVs and PI's compression hasn't
   collapsed them, drop and re-ingest the S600 tags.

Decide which option you want **before** you bring the service back up,
so the boundary timestamp is unambiguous.
