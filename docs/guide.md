# DragonBreath user guide

## First live session

1. Open **DragonBreath Fan Control** in the app grid or run `gl63-fans` as your normal desktop user. Choose **Connect**. GNOME requests authentication for a separate, read-only helper that loads ec_sys if necessary. Only the helper uses administrator privileges.
2. Compare temperatures with your independent sensors. Watch a full ramp-down and restart. In Automatic, try the physical Cooler Boost button briefly and switch it back off. Both RPM readings should rise. If either is implausible, stay in read-only mode. The charts show the last 60 samples, scaled separately from zero to at least 6,000 RPM.
3. For an optional live trial, close other fan utilities and leave the laptop awake, idle, on a hard surface, with clear vents. Do not start a GPU job, suspend or shut down during a trial. **Enable controls** restarts the helper with a separate request for administrator authorization. This action alone does not write the EC. Ubuntu may reuse a recent authorization.
4. Choose **Steady**. Check both tabs. **Test 30 s** asks before applying the shown curve. It selects Advanced mode for both fans. The CPU idle request is 40%, matching the first running step. The stored GPU table remains unchanged, although its behavior in Advanced can differ from Automatic. Percentages are controller requests, not measured RPM. Check that CPU RPM stabilizes, then wait for the verified return to Automatic. A successful readback cannot establish that the cooling behavior is safe under heavy load.
5. If the result was satisfactory, **Apply until close** can reapply that exact tested pair in this session. Keep it attended. **Restore original** stops a test or a session early and checks the restored bytes. Verify the Automatic label before closing. If another program or the physical switch changes modes, check the hardware state.

## Curves and limits

Presets replace the editor values for both fans. CPU and GPU tabs select which table you edit. Save a pair with **Profiles** to keep it. Changed curves require a new trial. Idle snaps to off or at least the first nonzero stored step. Every point must be at least its stored value. The editor keeps speeds nondecreasing. Thresholds stay fixed. A point above a threshold applies until the next threshold according to the community profile. Actual firmware behavior can differ.

| Preset | CPU requests in % | GPU requests in % |
|---|---|---|
| Quiet | 0, 40, 47, 54, 61, 68, 75 | 0, 53, 59, 65, 71, 77, 83 |
| Steady | 40, 40, 47, 54, 61, 68, 75 | 0, 53, 59, 65, 71, 77, 83 |
| Performance | 42, 49, 56, 65, 75, 86, 100 | 53, 57, 65, 72, 80, 90, 100 |

**Quiet** uses the stored table in Advanced mode. **Restore original** returns to the original Automatic policy. The two can behave differently. CPU breakpoints are 50, 57, 64, 71, 78 and 85 °C. GPU breakpoints are 55, 60, 65, 70, 75 and 80 °C.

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
