# DragonBreath

A native GTK4 fan monitor and experimental fan controller for the MSI GL63 8RC on Linux. Watch both fans, compare automatic cooling with a steady idle profile, and try a custom curve for 30 seconds.

> **Hardware support** — GL63 8RC · MS-16P6 · 16P6EMS1.104 only. The offline demo works without this hardware. Do not copy the register map to a different laptop.

## Desktop features in 0.2.1

- **Profiles** saves both fan curves under one name. Use **Load** to put a saved pair in the editor and **Remove** to delete it. Loading a profile never changes the fans. The app stores up to 40 entries in `$XDG_CONFIG_HOME/dragonbreath/profiles.json` (normally `~/.config/dragonbreath/profiles.json`). Demo profiles are temporary.
- **Temperature history** switches both charts between RPM and temperature. Each view retains 60 samples per chip in memory. Temperature charts span 0–100 °C.
- **×** hides the dashboard when a tray is available. Read-only monitoring continues. During manual control, the app requests restoration of any changes it made and waits for the helper to confirm a switch back to read-only monitoring before hiding. Unresolved recovery keeps the window visible. With no tray, or in demo mode, closing exits.
- **To tray** remains a shortcut for connected read-only monitoring. Reopen from the panel icon, **Show DragonBreath** or the app launcher. On GNOME the tray usually comes from an AppIndicator extension. If the tray disappears, the window reopens.
- **Quit DragonBreath** in the header or tray menu exits completely. You can also press **Ctrl+Q** in the main window.
- **Open at login** is optional. It creates a user autostart entry at `~/.config/autostart/io.github.gl63.DragonBreath.desktop` or the equivalent XDG path. It opens the disconnected dashboard and leaves firmware in charge. Authorization and manual fan control always require a separate action.
- The compact layout highlights the current preset and lines up curve points with their sliders.

## Validation status

**Experimental 0.2.1**

DragonBreath is an independent GNOME utility. MSI has not validated it. The GL63’s observed readouts match the community profile. On the earlier build, one GL63 completed a live RPM check and held about 2,400 RPM during an attended idle trial with the 40% CPU setting. Long-term cooling, load behavior and real-world recovery remain unverified. Keep original cooling in use if those risks are unacceptable.

The 0.2.1 checks cover the controller simulator, saved profiles, login entries, tray message formats and the application flow with stand-in widgets. The 0.2.0 tray icon and hide action were confirmed on Ubuntu. The updated close and quit behavior has been tested with simulated hardware and stand-in widgets. Live desktop verification is still pending.

## Install on Ubuntu

Upgrading? Restore Automatic and fully quit the previous version before installing this package. The Debian package remains `gl63-fans` to preserve the existing launcher command and recovery path. Both `dragonbreath` and `gl63-fans` launch the renamed app.

To build locally, install Git and dpkg if needed, then run

```bash
git clone https://github.com/Abhijith-Ashokan/DragonBreath.git
cd DragonBreath
./build.sh
sudo apt install ./gl63-fans_0.2.1_all.deb
dragonbreath --demo
```

The installer puts the Python sources in `/usr/lib/gl63-fans`. No startup service, automatic profile loading, kernel rebuild, bootloader change or persistent write permission is installed. Close the simulation when you are ready for a live session. It uses synthetic data and requires no authentication. To run the demo from source without installing DragonBreath, use `/usr/bin/python3 -I dragonbreath.py --demo` from the extracted folder with the GTK dependencies installed.

## First live session

1. Open **DragonBreath Fan Control** in the app grid or run `gl63-fans` as your normal desktop user. Click **Connect**. GNOME requests authentication for a separate, read-only helper that loads ec_sys if necessary. Only the helper uses administrator privileges.
2. Compare temperatures with your independent sensors. Watch a full ramp-down and restart. In Automatic, try the physical Cooler Boost button briefly and switch it back off. Both RPM readings should rise. If either is implausible, stay in read-only mode. The charts show the last 60 samples, scaled separately from zero to at least 6,000 RPM.
3. For an optional live trial, close other fan utilities and leave the laptop awake, idle, on a hard surface, with clear vents. Do not start a GPU job, suspend or shut down during a trial. **Enable controls** restarts the helper with a separate request for administrator authorization. This action alone does not write the EC. Ubuntu may reuse a recent authorization.
4. Choose **Steady**. Check both tabs. **Test 30 s** asks before applying the shown curve. It selects Advanced mode for both fans. The CPU idle request is 40%, matching the first running step. The stored GPU table remains unchanged, although its behavior in Advanced can differ from Automatic. Percentages are controller requests, not measured RPM. Check that CPU RPM stabilizes, then wait for the verified return to Automatic. A successful readback cannot establish that the cooling behavior is safe under heavy load.
5. If the result was satisfactory, **Apply until close** can reapply that exact tested pair in this session. Keep it attended. **Restore original** stops a test or a session early and checks the restored bytes. Verify the Automatic label before closing. If another program or the physical switch changes modes, check the hardware state.

## Curves and limits

Presets replace the editor values for both fans. CPU and GPU tabs select which table you edit. Changes stay in memory and require a new trial. Idle snaps to off or at least the first nonzero stored step. Every point must be at least its stored value. The editor keeps speeds nondecreasing. Thresholds stay fixed. A point above a threshold applies until the next threshold according to the community profile. Actual firmware behavior can differ.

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
- It attempts restoration on close, pipe loss, a missed heartbeat of about four seconds, an unexpected fan mode, invalid sensors, CPU at 80 °C, GPU at 75 °C or about eight seconds without a plausible RPM when rotation is expected. These conservative app cutoffs are design choices, not MSI limits. Automatic takes over before the upper steps under high load. They are not a substitute for firmware protections.
- Deliberate trial, boost and apply actions are distinct. There is no guarantee of restoration after a hard crash, power loss, sleep, kernel fault, forced process termination or EC refusal. The controller may ignore requested speeds. Do not leave an experimental curve running unattended.

## Recovery

If **Restore original** fails, quit DragonBreath and run

```bash
sudo gl63-fans-restore
```

This checks the root-owned recovery record in `/var/lib/gl63-fans/restore.json`. It only attempts to reverse a recorded DragonBreath change. It cannot reset arbitrary third-party changes. If no record exists, no EC changes are made. An unexpected table stops recovery to avoid overwriting unknown values. If the helper reports a lock, quit the other session first. If restoration fails, stop heavy workloads. If cooling is inadequate, use the physical Cooler Boost button if it works, then shut down and seek hardware support. Avoid guessing EC values. Keep the recovery record and package until resolved.

If connection fails, check `modinfo ec_sys` and `sudo cat /sys/module/ec_sys/parameters/write_support` after Connect. The parameter normally reads N when idle. A missing debugfs endpoint or policy restriction can prevent operation. Do not disable system security features for this program.

To uninstall, switch off **Open at login**, restore and verify Automatic, quit DragonBreath and use `sudo apt remove gl63-fans`. A lock file may remain to protect recovery information.

## Audit and rebuild

From the source folder run `/usr/bin/python3 -m unittest -v` and `./build.sh`. Building uses dpkg-deb. The application needs system Python, GTK4, Libadwaita 1.2+, PyGObject, Cairo, pkexec and kmod. Only the installed root-owned helper is used for live access. No hardware writes run in the test suite. The application has no network operations or telemetry.

### Reference material

- [ISW device tables and register definitions](https://github.com/YoyPa/isw/blob/master/etc/isw.conf) and [monitoring implementation](https://github.com/YoyPa/isw/blob/master/isw)
- [GL63 community report and closed proposal](https://github.com/MControlSuite/msi-ec/pull/758) and [community EC mode mapping](https://github.com/MControlSuite/msi-ec/blob/main/msi-ec.c)
- [Linux ec_sys driver and write warning](https://codebrowser.dev/linux/linux/drivers/acpi/ec_sys.c.html)

On a Linux host with D-Bus installed, run `dbus-run-session -- /usr/bin/python3 check_tray.py` to test registration against a temporary watcher. This does not require the MSI hardware.

For the optional 30-second workflow test, run `/usr/bin/python3 check_flow.py`. It exercises the real GLib event loop, pipes and simulator with stand-in widgets. It does not render the native window.
