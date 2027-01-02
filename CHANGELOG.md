# DragonBreath release history

## v0.6.4

- Add an experimental 43 °C return option to continuous Quiet with Turbo Boost disabled. Other CPU stages and the GPU table retain their original values.
- Wait for confirmed rotation and a cool reading. Retain ownership of the first CPU margin across changes to the Quiet minimum. Restore it explicitly and check the original configuration three times before releasing Turbo.
- Label experimental runs in History. Keep the option off after relaunch and when fan stop is selected or the Turbo limit removed.

## v0.6.3

- Keep tested custom curves available when the idle helper refuses a command, including a temperature rise during calibration checks or unavailable Turbo control before a retest.
- Clear session approvals on a failed write even if the helper has already restored Automatic. An actual calibration still clears approvals.

## v0.6.2

- Count high temperatures measured during fan transitions when deciding whether a trial passed. Older Balanced approvals require a fresh 90-second test.
- Verify idle conditions, firmware, write access and original controller settings again after saving the recovery record for CPU or GPU calibration.
- Preserve the original application return profile through a verified Cooler Boost return.
- Wait for a pending charger or desktop change before acting on an application change. An explicit power mapping takes priority.
- Clear session-only approvals when a Turbo conflict ends a trial.
- Show resume eligibility using the same profile, curve and Turbo checks as the sleep handler.

## v0.6.1

- Preserve the original profile when an application restarts during a deferred return.
- Keep the return profile across verified resume unless a mapped power change takes precedence. Check for application exits again after wake.
- Explain that custom cooldowns pause automatic switching throughout the run.

## v0.6.0

- Added full-run GPU statistics, speed trends, CPU ramp evidence and calibration history.
- Added attended GPU calibration and independent custom CPU and GPU cooldowns.
- Added optional profile offers at tray startup, application rules and a verified return after Cooler Boost.
- Separated desktop code, helper transitions and tests. The built-in profiles retain their previous curves and timings.

## Changes in v0.5.5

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

[Testing Balanced and custom profiles](docs/guide.md#balanced-and-custom-profiles) · [Choosing a profile](README.md#choose-a-fan-profile)

## Changes in v0.4.20

The Dashboard and Fan control graphs grow with the window. History places runs and comparisons side by side when two cards fit. Resizing keeps expanded details open. Settings stays centered on wide screens.

In Quiet, a dashed **31% running** marker shows the CPU fan’s low running speed when the current minimum differs. The solid curve still shows the requested minimum, including 0% when a stop is allowed. The marker is a visual reference only. Fan control, Turbo Boost and cooldown timing are unchanged.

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
