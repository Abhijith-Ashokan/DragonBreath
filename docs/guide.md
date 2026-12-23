# DragonBreath user guide

## First live session

1. Open **DragonBreath Fan Control** in the app grid or run `gl63-fans` as your normal desktop user. Choose **Connect**. GNOME requests authentication for a separate, read-only helper that loads ec_sys if necessary. Only the helper uses administrator privileges.
2. Compare temperatures with your independent sensors. Watch a full ramp-down and restart. In Automatic, try the physical Cooler Boost button briefly and switch it back off. Both RPM readings should rise. If either is implausible, stay in read-only mode. The charts show the last 60 samples, scaled separately from zero to at least 6,000 RPM.
3. For an optional live trial, close other fan utilities and leave the laptop awake, idle, on a hard surface, with clear vents. Do not start a GPU job, suspend or shut down during a trial. **Enable controls** restarts the helper with a separate request for administrator authorization. This action alone does not write the EC. Ubuntu may reuse a recent authorization.
4. Choose **Steady**. Check both tabs. **Test 30 s** asks before applying the shown curve. It selects Advanced mode for both fans. The CPU idle request is 40%, matching the first running step. The stored GPU table remains unchanged, although its behavior in Advanced can differ from Automatic. Percentages are controller requests, not measured RPM. Check that CPU RPM stabilizes, then wait for the verified return to Automatic. A successful readback cannot establish that the cooling behavior is safe under heavy load.
5. If the result was satisfactory, **Apply until close** can reapply that exact tested pair and policy in this session. Keep it attended. **Restore original** stops a test or a session early and checks the restored bytes. Verify the Automatic label before closing. If another program or the physical switch changes modes, check the hardware state.

## CPU fan calibration

**Calibrate CPU** is a separate, optional diagnostic for a noisy idle fan. It uses the Advanced fan mode and only adjusts the first CPU speed entry. The GPU table, higher CPU steps and temperature breakpoints stay original. The firmware determines actual RPM. Lower requests can stall the fan or produce identical speeds.

1. Try `dragonbreath --demo` and choose **Calibrate CPU**. The demonstration uses synthetic readings. Its results cannot predict your laptop’s RPM.
2. Before a live run, follow the precautions in **First live session**. Use **Restore original** if necessary, verify Automatic and turn off Cooler Boost. Keep both chips below 45 °C for the start. Choose **Connect → Enable controls → Calibrate CPU** and review the prompt.
3. Remain at idle, awake and present. Select **Stop and restore** immediately if you hear repeated starts, clicking, or any unexpected fan behaviour. A crash or controller fault can prevent restoration. See [Recovery](#recovery) if Automatic is not confirmed.
4. Look for the verified restoration message and **Automatic**. Compare the median RPM and range for each completed request. A dash means the step was not measured successfully. If the test stops early, check the reason before considering another run. Results disappear when dismissed, disconnected or replaced by another test.

### Reading the results

The helper requests **40 → 37 → 34 → 31 → 28 → 25%** in order. Each step lasts about 20 seconds, including 12 seconds to settle. At least six readings spanning six seconds are required. The display flags reductions under 100 RPM as inconclusive. The lowest observed RPM is a short measurement on an already spinning fan. It cannot establish the true minimum, the cold-start speed, the sound level or reliability over time.

Both chip temperatures must remain valid and below 50 °C. The helper allows up to six seconds for initial rotation. Once spinning, a CPU reading outside 1,200–6,000 RPM or a drop greater than 30% from the previous median ends calibration. A baseline below 1,800 RPM, a measured range wider than 10% of the median, or a median increase greater than 10% also stops progression. The time limit is 135 seconds and a gap over three seconds between samples aborts the test when polling resumes. The helper also attempts to restore Automatic on lost communication or changed settings. These are conservative application checks, not manufacturer specifications.

**Apply until close** stays disabled after calibration. Its results never modify Quiet, saved curves or the 40% minimum running request in the editor. Calibration clears previous trial approval. Select your profile and let **Test 3 min** (Quiet) or **Test 30 s** (fixed curves) finish and restore Automatic. Keep the same curve values and timing policy in the same control session. Stopping early, changing the curve or closing to the tray can leave Apply disabled.

## Adaptive Quiet

Use **Quiet** for longer runs separated by periods of silence. Use **Steady** if a continuous 40% idle request sounds better to you. Actual fan speed and the decision to stop still depend on the laptop.

1. Try `dragonbreath --demo` first. Choose **Quiet → Test 3 min**. The simulation includes a brief rise above 57 °C followed by a cool interval. Watch the requested CPU minimum and the RPM trace separately.
2. For a live trial, follow the precautions above and select **Quiet → Test 3 min**. Stay at idle. The trial deliberately requests at least 40% to exercise the hold. After rotation is detected, expect a minimum of two minutes at that request or higher. At a sustained 40 °C you should then see **Fan stop allowed**. A 0% minimum lets the controller decide whether to stop. If rotation looks wrong or cooling is inadequate, choose **Restore original** immediately.
3. At three minutes the trial ends even if a hold is still running. Check for **Automatic** and the restored settings before considering **Apply until close**. An applied session can begin with the fan stopped. Closing to the tray ends manual control.

| Observed condition | CPU request during Quiet |
|---|---|
| Idle and stopped at 50 °C or lower | Keep the original curve |
| CPU above 50 °C or a fresh fan start at any temperature | Request at least 40% |
| Already running at 43–50 °C | Maintain at least 40% |
| Temperature rises into a higher step | Allow the higher speed immediately |
| Temperature returns to or below a higher step’s breakpoint | Hold that step for 30 continuous seconds before lowering it |
| Two minutes since rotation began and the last 60 seconds were below 43 °C | Allow fan stop |

The two stop timers run together. A sample at 43 °C or above restarts the cool interval. After release, slowing RPM readings are treated as coast-down. A rise of at least 300 RPM from the coast-down minimum, rotation after zero, or a temperature above 50 °C starts another hold. This heuristic may miss subtle changes in rotation. Readings are sampled about once per second.

Quiet raises only the lower CPU speed entries while a hold is active. It never lowers a point below the stored curve. The helper checks the active tables and records the previous and requested curves before each transition for recovery. A steady request causes no repeated writes. The GPU table and temperature breakpoints stay unchanged. Higher speeds may still be requested by the firmware. A safety cutoff, restore, trial end or disconnect takes priority over all timers.

Editing either curve or loading a saved pair selects fixed timing and a 30-second trial. Saved profiles store the two base curves only. Choose the built-in **Quiet** preset to re-enable adaptive timing. A fixed trial cannot authorize adaptive control or vice versa.

## Curves and limits

Presets replace the editor values for both fans. CPU and GPU tabs select which table you edit. Save a pair with **Profiles** to keep it. Changed curves require a new trial. Idle snaps to off or at least the first nonzero stored step. Every point must be at least its stored value. The editor keeps speeds nondecreasing. Thresholds stay fixed. A point above a threshold applies until the next threshold according to the community profile. Actual firmware behavior can differ.

| Preset | CPU requests in % | GPU requests in % |
|---|---|---|
| Quiet (base) | 0, 40, 47, 54, 61, 68, 75 | 0, 53, 59, 65, 71, 77, 83 |
| Steady | 40, 40, 47, 54, 61, 68, 75 | 0, 53, 59, 65, 71, 77, 83 |
| Performance | 42, 49, 56, 65, 75, 86, 100 | 53, 57, 65, 72, 80, 90, 100 |

**Quiet** starts with the stored curves and applies the CPU timing rules above in Advanced mode. **Restore original** returns to the original Automatic policy. The two can behave differently. CPU breakpoints are 50, 57, 64, 71, 78 and 85 °C. GPU breakpoints are 55, 60, 65, 70, 75 and 80 °C.

**Cooler Boost** is a separate, confirmed 60-second test. Stop it early with **Stop boost**. The app preserves other bits at that address. The physical button remains the preferred option when available.

### What the helper checks

- The product, board, exact firmware and temperature tables must match. Writes start only from the two original curves in Automatic, with boost off, plausible temperatures, CPU below 70 °C and GPU below 65 °C. A sleeping GPU may report an invalid temperature and block control.
- The kernel write gate must start disabled. The helper opens it briefly around individual changes, checks readback and attempts to turn it off immediately. It never writes temperature breakpoints or battery settings. Do not enable kernel write support yourself. If kernel policy blocks the operation, keep monitoring only.
- It attempts restoration on close, pipe loss, a missed heartbeat of about four seconds, an unexpected fan mode, invalid sensors, CPU at 80 °C, GPU at 75 °C or about eight seconds without a plausible RPM when rotation is expected. These are application cutoffs. The helper requests Automatic before reaching the upper steps under high load. Keep firmware protections enabled.
- Deliberate trial, boost and apply actions are distinct. There is no guarantee of restoration after a hard crash, power loss, sleep, kernel fault, forced process termination or EC refusal. The controller may ignore requested speeds. Do not leave an experimental curve running unattended.

## Desktop and storage

- **×** hides the dashboard when a tray is available. If a curve or boost is active, the app requests restoration of its changes and waits for the helper to confirm a switch to read-only monitoring before hiding. Unresolved recovery keeps the window visible. Closing exits when there is no tray or when using the demo.
- **To tray** hides the connected read-only dashboard. Reopen from the icon, **Show DragonBreath** or the launcher. If the tray host disappears, the window reopens. **Quit DragonBreath** or **Ctrl+Q** exits.
- **Profiles** stores up to 40 named pairs in `$XDG_CONFIG_HOME/dragonbreath/profiles.json` (normally `~/.config/dragonbreath/profiles.json`). Demo profiles last only for that session. Loading a profile changes the editor. The helper checks the pair again before use.
- **Open at login** creates a desktop entry in `~/.config/autostart` or the equivalent XDG directory. It opens disconnected. The app always requires a separate action to authorize manual control.

## Recovery

If **Restore original** fails, quit DragonBreath and run

```bash
sudo gl63-fans-restore
```

This checks the root-owned recovery record in `/var/lib/gl63-fans/restore.json`. It only attempts to reverse a recorded DragonBreath change. It cannot reset arbitrary third-party changes. If no record exists, no EC changes are made. An unexpected table stops recovery to avoid overwriting unknown values. If the helper reports a lock, quit the other session first. If restoration fails, stop heavy workloads. If cooling is inadequate, use the physical Cooler Boost button if it works, then shut down and seek hardware support. Avoid guessing EC values. Keep the recovery record and package until resolved.

If connection fails, check `modinfo ec_sys` and `sudo cat /sys/module/ec_sys/parameters/write_support` after Connect. The parameter normally reads N when idle. A missing debugfs endpoint or policy restriction can prevent operation. Do not disable system security features for this program.

To uninstall, switch off **Open at login**, restore and verify Automatic, quit DragonBreath and use `sudo apt remove gl63-fans`. A lock file may remain to protect recovery information.
