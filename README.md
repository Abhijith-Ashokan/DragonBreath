<p align="center"><img src="icons/dragonbreath-128.png" width="92" alt="DragonBreath dragon icon"></p>

# DragonBreath

**Linux fan monitoring and curve editing for the MSI GL63 8RC** · v0.5.5 · GTK4 and Libadwaita

Watch the CPU and GPU fans independently, see when they stop, and test a profile at idle. The app opens disconnected. The demo uses simulated sensors and runs without administrator access.

> [!WARNING]
> **Experimental hardware control.** Live access targets the GL63 8RC, board **MS-16P6**, EC firmware **16P6EMS1.104**. Other MSI models can use different controller registers. Keep the hardware checks intact. Read the [trial and recovery guide](docs/guide.md) before enabling writes.

[Install on Ubuntu](#install-on-ubuntu) · [Try the demo](#run-without-installing) · [Choose a profile](#choose-a-fan-profile) · [Recovery](#manual-control-and-recovery)

## New in v0.5.5

When an applied profile ends for sleep, DragonBreath now verifies Automatic and closes the helper before releasing its sleep delay. A clean exit keeps the dashboard hidden in the tray. With [resume enabled](docs/guide.md#power-and-sleep), eligible profiles still use the separate wake checks.

## Changes in v0.5.4

DragonBreath stays in the tray through brief tray restarts, normal wake and successful automatic profile switches. Warnings, failed resume checks and unexpected control loss still open the dashboard. [Tray and sleep behaviour](docs/guide.md#desktop-and-storage)

## Changes in v0.5.3

Unplugged while gaming? If heat is the only thing blocking a [power switch](docs/guide.md#power-and-sleep), DragonBreath keeps your current profile running. It retries once after the CPU stays below 70 °C and the GPU below 65 °C together for three seconds. A new power change or a manual profile choice cancels the pending switch.

## Changes in v0.5.2

In **Settings**, choose a startup preview, set per-profile Turbo limits and optionally follow Ubuntu’s **Power Saver**, **Balanced** and **Performance** modes. DragonBreath starts disconnected. Ubuntu keeps control of the desktop power mode.

- A manual choice lasts until the next stable power change. A mapped desktop mode wins when it changes together with AC or battery.
- Balanced, Steady and Performance can each disable Turbo for the trial or run. The defaults preserve the system setting. The helper checks that the trial matches the Turbo choice.
- Saved custom curves can switch on power events and resume after sleep. Test each exact curve and Turbo combination in the current authorized session first.

[Power and sleep](docs/guide.md#power-and-sleep) · [Turbo Boost](docs/guide.md#intel-turbo-boost)

## Changes in v0.5.1

**Settings → Power and sleep** adds two independent options. Both start off. Enable them before applying a built-in profile.

- **Resume after sleep** restores Automatic first, then checks the controller and readings after wake before starting a new run. The same authorized helper stays open during sleep.
- **Switch on power changes** lets you choose a profile for AC and battery. The initial choices are Balanced on AC and Quiet on battery. A manual selection stays active until a sustained change. Untested targets are skipped.

[Power and sleep details](docs/guide.md#power-and-sleep) · No changes to fan curves, trial requirements or Ubuntu power profiles.

## Changes in v0.5.0

**Balanced** keeps the CPU fan spinning at a low speed for coding and everyday work. It uses continuous Quiet’s startup and adaptive cooling, leaves the system Turbo Boost setting alone and keeps the original GPU curve. Choose **Fan control → Balanced → Test 90 s** at idle. After the test returns to Automatic, check the readings before applying. Balanced is also available from the tray.

**Custom profiles** can now save an opt-in Turbo limit with both curves. A change to either curve or the Turbo option needs a matching test. Quiet still remembers its own preferences. Steady and Performance keep their existing curves and respect the system Turbo setting. Cooler Boost remains a separate 60-second action.

The Dashboard shows how many samples have arrived. Hover over the live graphs or a History plot to inspect a timestamp, temperatures and raw fan speeds. Hover over a curve to see its temperature band and requested speed. The banner and sidebar follow the active profile while you preview another one.

[Testing Balanced and custom profiles](docs/guide.md#balanced-and-custom-profiles) · [Choosing a profile](#choose-a-fan-profile)

## Changes in v0.4.20

The Dashboard and Fan control graphs grow with the window. History places runs and comparisons side by side when two cards fit. Resizing keeps expanded details open. Settings stays centered on wide screens.

In Quiet, a dashed **31% running** marker shows the CPU fan’s low running speed when the current minimum differs. The solid curve still shows the requested minimum, including 0% when a stop is allowed. The marker is a visual reference only. Fan control, Turbo Boost and cooldown timing are unchanged.

## App tour · v0.4.19 screenshots

![DragonBreath dashboard showing Quiet, CPU and GPU speeds, and the last 60 samples](docs/dashboard-v0419.webp)

The **Dashboard** plots both fans on one chart. Switch between RPM and temperature, or open **Compact view** to keep an eye on cooling while you work. These Ubuntu screenshots show the native GTK app with simulated readings.

### Fan control

Preview a preset while the current profile keeps running. Here, Quiet is active and Steady is selected for preview. **Switch to Steady** asks for confirmation. The controller, trial requirements and Quiet timings are unchanged.

![Fan control with Quiet active and the validated Steady curve selected for preview](docs/fan-control-v0419.webp)

### History and settings

| History | Settings |
| --- | --- |
| [![History comparing a live Quiet session with a Steady trial](docs/history-v0419.webp)](docs/history-v0419.webp) | [![Settings showing fan stop, Turbo Boost, desktop options and recovery](docs/settings-v0419.webp)](docs/settings-v0419.webp) |
| Compare two runs, inspect fan events or export CSV. | Restore the original settings before changing Quiet preferences. |

### Compact view

![Compact view showing CPU and GPU temperatures, RPM, power and the Restore original button](docs/compact-v0419.webp)

**Expand** returns to the previous page. **Restore original** stays within reach in both layouts.

<details>
<summary>Capture the five demo views on Ubuntu</summary>

From the source directory with the [demo dependencies](#run-without-installing) installed, run `/usr/bin/python3 -I capture_ui.py` as your regular user. Leave the window visible until it closes. The script saves five PNGs in a new `DragonBreath-UI-*` directory and creates a ZIP alongside it. It uses temporary settings and simulated readings without connecting to the hardware helper.

</details>

## Control modules in v0.4.18

The editor and helper now share profile definitions. The helper still checks every incoming curve and trial independently. Quiet timing, fan speeds, Turbo ownership and the recovery record format are unchanged. Run history and CSV now identify specific failed Quiet transition checks when available.

The [control modules and packaging checks](docs/guide.md#control-modules-and-packaging) can be tested without EC access. Publishing a matching GitHub Release runs the tests and attaches the Debian package and its SHA-256 checksum.

## Coasting fans in v0.4.17

A CPU or GPU fan slowing to a stop can briefly report less than 400 RPM. DragonBreath now accepts matching readings in this range when the fan can stop. The existing rotation checks still apply whenever cooling is required. Quiet timing, fan curves and Turbo settings are unchanged.

## Sensor checks in v0.4.16

**Sensor reliability.** During a profile, trial or Cooler Boost, the helper checks each fan speed against a second reading. On disagreement it takes a third. Two readings must agree on speed and on the applicable RPM limits. An isolated bad sample can be corrected within a poll. Unresolved readings or repeated corrections on the same fan trigger a return to Automatic.

Implausible temperatures get two immediate rereads. Valid heat still takes effect immediately. Controller reads now retry `ETIME` within the existing limit. Fan curves, Quiet timing, Turbo behaviour and calibration limits are unchanged.

**Run history → Fan events** and CSV retain recheck details and the last poll when a sensor fault ends a run. [Reading a fan event](docs/guide.md#reading-a-fan-event)

## Profile switching in v0.4.15

**Switch profiles from Fan control or the tray.** Choose Automatic, Quiet, Steady, Performance or a 60-second Cooler Boost. The checkmark follows the active mode. When switching, DragonBreath restores the original settings, checks the controller and temperatures again, then starts the confirmed action.

| Destination | First use | Later use |
|---|---|---|
| Automatic | Restore original | Restore original |
| Quiet | Apply directly | Apply directly |
| Steady or Performance | Test each for 30 seconds, then apply | Apply the validated preset directly |
| Custom | Test the exact pair | Test again after edits or a new control session |
| Cooler Boost | Confirm the timed run | Returns to Automatic |

The previous Quiet fan curves, timers and Turbo behaviour are unchanged. The editor remembers your last named selection and both Quiet options. **Launch and login remain disconnected.** Run history and CSV now include the app version and why a run ended. [Switching and trial details](docs/guide.md#switching-profiles)

## Quiet CPU control in v0.4.14

**Quiet now disables Intel Turbo Boost by default** for both fan-stop and continuous runs, including optional trials. This limits CPU boost across all apps and can slow demanding work. Uncheck **Disable Turbo Boost** before starting Quiet to keep your usual CPU settings. The app remembers this choice from v0.4.15 onward.

The dashboard and tray show the observed Turbo setting. Closing to the tray keeps an applied Quiet run active. **Restore original** ends it and restores the previous Turbo setting after verifying Automatic fan control. If Turbo was already off, DragonBreath leaves it off. [Quiet settings and recovery](docs/guide.md#intel-turbo-boost)

CSV exports add `turbo_enabled` and `cpu_freq_mhz`. Fan curves, cooling timers and the Ubuntu power profile are unchanged. The integrated switch has been observed in a short GL63 browsing session.

## Power recording in v0.4.13

**Export CSV** adds `power_source` and `power_profile` to each sample. You can now distinguish an unplugged Quiet run on Power Saver from a plugged-in Quiet run on Balanced, even when you change settings mid-run. The existing `profile` column still identifies the DragonBreath fan profile.

**Run history** shows the most recent power readings. Expand **Sensor history** or **Fan events** for the values at a particular time. Missing values and data from earlier versions stay blank in CSV. [Power recording details](docs/guide.md#power-source-and-desktop-profile)

Desktop power monitoring remains read-only.

## Tray and launcher in v0.4.12

- **Quiet mode** in the tray lets you apply Quiet or return to Automatic. Confirm the change in DragonBreath. The checkmark follows the running profile, including when the fan is stopped. **Run history** opens directly from the same menu.
- **Start in tray at login** starts disconnected without an authentication prompt. The dashboard opens if the tray fails to register within ten seconds. Open the upgraded app once to migrate an existing, unmodified login entry.
- **☰ → Dragon Center button…** copies the launcher command and opens GNOME Keyboard settings when you choose the setup action. Assign the button there if GNOME detects it. [Shortcut setup and fallback](docs/guide.md#dragon-center-button).

The tray uses the same controller and confirmation checks as the dashboard.

## Quiet and diagnostics in v0.4.11

Quiet can release its **40% CPU minimum after five continuous seconds at or below 46 °C**, down from ten seconds. Both Quiet variants keep the independent 30-second fallback at or below 50 °C. Startup, high-temperature cooling, fan-stop conditions, GPU settings and Ubuntu power settings are unchanged. The fan can take longer to slow down than the request suggests.

Investigate a noisy start from **Run history**. **Fan events** lists start requests, observed starts and conflicting RPM readings. **CPU fan statistics** compares the first reading with a second or third reading from the same controller. An asterisk beside live RPM indicates that the first value lacks confirmation.

**Export CSV** saves every sample of a new run, including long tray sessions. A live export ends when you confirm the save. **Export partial CSV** identifies older runs with gaps. Compare the experimental EC percentages, Quiet minimum, raw and checked RPM, and optional CPU package watts. See [Reading a fan event](docs/guide.md#reading-a-fan-event) for the limits of these measurements.

The new cooldown has simulator coverage. Actual RPM and noise still need testing on the GL63 8RC.

## Quiet timing

Both Quiet modes still request **47% immediately at 58–64 °C**. If the CPU then stays at or below **46 °C for five continuous seconds** and the fan is spinning reliably, Quiet can return directly to **31%**. This shortens the louder part of a brief spike. The normal 30-second fallback is still available, and cooling steps from 65 °C upward keep their existing timing.

With **Quiet → Allow fan stop** applied, DragonBreath waits for **three continuous seconds at 46–50 °C** before requesting a CPU fan start at 31%. The status line shows the countdown. A cooler sample cancels it. A reading **above 50 °C** bypasses the wait immediately. Continuous Quiet and the optional supervised trial keep their existing startup behavior.

Quiet needs **five continuous seconds at 51–57 °C** to add a 40% minimum. The hold can end after **5 seconds at or below 46 °C** or **30 seconds at or below 50 °C**, whichever comes first. After a higher minimum, Quiet with fan stop requests 31% for at least 10 seconds before allowing a normal stop.

MSI firmware can still spin the fan up briefly above 50 °C. Higher cooling remains immediate from 58 °C. See [Quiet timing](docs/guide.md#brief-temperature-spikes).

Open **Run history → CPU fan statistics** to compare observed starts, startup peaks, time stopped and time above 2,200 RPM across the full run. **Sensor history** still shows the latest 180 samples, including the optional Intel package reading.

## Applying Quiet

**Allow fan stop** is checked by default in Quiet. After **Connect → Enable controls**, choose **Apply profile** and confirm. Both Quiet variants can run without a timed trial. Uncheck **Allow fan stop** for continuous airflow during Quiet. Launching DragonBreath alone leaves fan control unchanged.

From an applied fixed profile, preview **Quiet** in **Fan control**, choose **Switch to Quiet** and confirm. DragonBreath verifies restoration of Automatic before applying Quiet. The original start limits and live rotation checks still apply. DragonBreath remembers validated built-in presets across launches.

When a hold is active, Quiet with fan stop shows the threshold and the time remaining.

## Tray and run history

- The CPU and GPU cards show the lowest and highest temperatures and RPM sampled during the current run. **☰ → Run history** lists up to 50 completed runs on this computer. Each trial and each applied session gets a separate entry.
- **×** and **To tray** keep an applied profile running when a tray host is available. The tray menu shows the active mode and live readings. Stay nearby and use **Restore original** or **Quit DragonBreath** to end control.
- DragonBreath requests a short delay from logind to attempt restoration before sleep or shutdown. By default it drops control access. Optional resume supports eligible built-ins and tested saved custom profiles. Always verify Automatic before shutdown.
- Find the installed version under **☰ → About DragonBreath**. The app uses the newer Libadwaita dialogs when available.

## Calibrate the CPU fan at idle

If the 40% CPU setting sounds too loud, **Calibrate CPU** measures how the spinning fan responds to lower idle requests. The two-minute test records median RPM and the measured range at each completed step. Several percentages may produce the same speed. Try `dragonbreath --demo` first.

Live calibration makes experimental controller writes below the usual idle request. A fan can stall. Keep the laptop awake and attended, close heavy workloads and read the [calibration guide](docs/guide.md#cpu-fan-calibration) first. Results stay in this session. Calibration does not establish a reliable starting speed or unlock **Apply profile**.

## Choose a fan profile

| Profile | CPU behavior at idle | GPU curve | Trial |
|---|---|---|---|
| Automatic | Firmware control | Original | None |
| Quiet · Fan stop (default) | Allows zero RPM, requests 31% after 3 s at 46–50 °C and responds immediately above 50 °C | Original | Optional 2 min |
| Quiet · Continuous | Starts at 40%, then holds 31% continuously at low temperatures | Original | Optional 90 s |
| Balanced | Starts at 40%, then 31% with optional Turbo limit | Original | 90 s |
| Steady | Requests at least 40% continuously | Original | 30 s |
| Performance | Requests at least 42% | Starts at 53% | 30 s |
| Custom | User curve, optional Turbo limit | User curve | 30 s per configuration in this session |

On a laptop where fan stop has yet to be verified, try the optional **Test 2 min** at idle to check a direct 31% start from rest, steady airflow and a return to zero. This option is experimental. When applied, the fan can stop after at least a minute of rotation and 30 uninterrupted seconds at or below 41 °C. These timers overlap. Firmware can override requests or briefly spin faster. See [the supervised test](docs/guide.md#allow-fan-stop).

Continuous Quiet keeps the CPU fan spinning during light work. It briefly requests 40% to establish rotation and then requests 31% up to 50 °C. Higher steps can take effect immediately. Steps at 54% and above retain their 30-second cooldown after the temperature drops back to the corresponding breakpoint or lower. RPM depends on the laptop.

For continuous Quiet, clear **Allow fan stop**. The optional **Test 90 s** checks for stable idle rotation. The trial restores Automatic first, so a change of speed at the end is expected. Read [Quiet timing and limits](docs/guide.md#adaptive-quiet) before testing.

At 80 °C CPU or 75 °C GPU, an active profile or Cooler Boost now shows a warning and keeps its existing time limit. Reduce load if warned. Calibration retains its separate 50 °C limit.

## Edit a curve

Drag a point vertically to change the requested fan speed at a fixed temperature step. The percentage follows the point. The editor keeps speeds at or above the stored profile and adjusts adjacent points to keep the curve from dropping. **Fine tune** opens individual sliders.

**CPU · Steady** keeps a 40% request across the first two steps to reduce idle cycling.

![Steady CPU fan requests from 40 to 75 percent](docs/steady-cpu.png)

**GPU · Stored profile** allows the fan to stop at low temperatures.

![GPU fan requests from zero to 83 percent](docs/stored-gpu.png)

These previews use the v0.3 chart renderer. Points represent discrete steps. The connecting line helps you follow the curve.

| Action | Control |
|---|---|
| Select a point | Focus the chart and press ← or → |
| Adjust a speed | ↑ or ↓ for one percentage point, Shift for five |
| Cancel a drag | Esc before releasing the pointer |
| Save both curves | Custom profiles → enter a name → Save |
| Check cooling without opening the window | Connect, then open the tray icon menu |
| Exit completely | Ctrl+Q or Quit DragonBreath |

Fixed curves allow zero at idle or at least 40% for CPU and 53% for GPU. From Automatic, editing or loading a saved pair updates the preview. From an applied profile, loading a different pair prompts you to confirm a switch. Choose Quiet or Balanced for adaptive timing. For fixed profiles the app requires a successful trial of the same pair and timing policy before **Apply profile** becomes available.

## Install on Ubuntu

If upgrading from Glide or an earlier DragonBreath version, restore Automatic and choose **Quit** first. The package name remains `gl63-fans` so updates install in place.

### Build from this repository

```bash
sudo apt install git dpkg
git clone https://github.com/Abhijith-Ashokan/DragonBreath.git
cd DragonBreath
./build.sh
sudo apt install ./gl63-fans_0.5.5_all.deb
dragonbreath --demo
```

If you already have the Debian package, run the last two commands from its directory. The package installs the app, its source, a separate administrator helper and the [user guide](docs/guide.md). It adds no boot service. The optional **Start in tray at login** setting starts the app disconnected in the tray.

### Run without installing

For an offline demo from a source checkout, install the GUI dependencies and launch as your regular user.

```bash
sudo apt install python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-4.0 gir1.2-adw-1
/usr/bin/python3 -I dragonbreath.py --demo
```

## Monitor the laptop

Launch **DragonBreath Fan Control** or run `dragonbreath`. Choose **Connect** to authorize the read-only helper. The dashboard keeps the last 60 samples in memory. Toggle between RPM and temperature history. The tray menu shows CPU and GPU temperatures and RPM from the same readings. GNOME needs a StatusNotifier host such as Ubuntu’s AppIndicator extension.

With a tray available, **×** hides the window and keeps an applied profile and its recording active. Closing during a trial, calibration or temporary boost requests restoration first. **Show DragonBreath** brings the dashboard back. See [tray behavior and history](docs/guide.md#desktop-and-storage).

## Manual control and recovery

**Enable controls** authorizes a separate session. Keep the laptop awake and attended. For a new setup, run the selected trial while idle and verify that Automatic returns. Confirm the readings before applying the curve for a longer session. The firmware may ignore or round speed requests. Power loss, a crash or a failed controller write can interrupt restoration.

If **Restore original** fails, quit and run `sudo gl63-fans-restore`. The recovery command only reverses recorded changes made by this app. See [recovery instructions](docs/guide.md#recovery).

## Verification

On one GL63 8RC, an earlier build reported both fan speeds and held the CPU fan near 2,400 RPM during an attended 40% idle trial. The owner also confirmed close-to-tray on v0.2.1. The v0.4 Quiet timing, recovery and display logic have simulator coverage. A v0.4.0 trial on the same laptop showed about 2,370–2,390 RPM during the 40% hold. A short v0.4.1 calibration measured a median of 1,859 RPM at 31% after a running start. A v0.4.2 trial showed about 1,880 RPM during continuous Quiet. An attended v0.4.3 fan-stop trial on this laptop reported a sampled startup peak of 2,025 RPM, running readings near 1,860 RPM and a return to zero. The v0.4.12 tray, login and launcher paths still need verification on a live GNOME desktop. Sustained cooling under load still needs hardware verification. DragonBreath is an independent project with no MSI endorsement.

Run from the checkout with the GUI dependencies installed. These checks use simulated hardware.

```bash
/usr/bin/python3 -m unittest -v
/usr/bin/python3 check_flow.py
/usr/bin/python3 check_flow.py --quiet
/usr/bin/python3 check_flow.py --fan-stop
/usr/bin/python3 check_flow.py --spike
/usr/bin/python3 check_flow.py --calibrate
/usr/bin/python3 check_background.py
dbus-run-session -- /usr/bin/python3 check_tray.py
/usr/bin/python3 render_charts.py
```

The flow test uses stand-in widgets. The tray integration test needs a working session bus. The final command regenerates the two curve previews.

## Technical references

- [Linux coretemp documentation](https://docs.kernel.org/hwmon/coretemp.html)
- [ISW device profiles](https://github.com/YoyPa/isw/blob/master/etc/isw.conf) and [monitoring implementation](https://github.com/YoyPa/isw/blob/master/isw)
- [GL63 firmware discussion](https://github.com/MControlSuite/msi-ec/pull/758) and [community EC mode mapping](https://github.com/MControlSuite/msi-ec/blob/main/msi-ec.c)
- [Linux ec_sys driver and write warning](https://codebrowser.dev/linux/linux/drivers/acpi/ec_sys.c.html)

## Licence

Copyright © 2026 Abhijith Ashokan. DragonBreath is licensed under the [GNU General Public License, version 3 only](LICENSE) (GPL-3.0-only). See [COPYRIGHT](COPYRIGHT).
