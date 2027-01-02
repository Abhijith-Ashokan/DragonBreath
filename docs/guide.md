# DragonBreath user guide

## First live session

1. Open **DragonBreath Fan Control** in the app grid or run `gl63-fans` as your normal desktop user. Choose **Connect**. GNOME requests authentication for a separate, read-only helper that loads ec_sys if necessary. Only the helper uses administrator privileges.
2. Compare temperatures with your independent sensors. Watch a full ramp-down and restart. In Automatic, try the physical Cooler Boost button briefly and switch it back off. Both RPM readings should rise. If either is implausible, stay in read-only mode. The charts show the last 60 samples, scaled separately from zero to at least 6,000 RPM.
3. For an optional live trial, close other fan utilities and leave the laptop awake, idle, on a hard surface, with clear vents. Do not start a GPU job, suspend or shut down during a trial. **Enable controls** restarts the helper with a separate request for administrator authorization. This action alone does not write the EC. Ubuntu may reuse a recent authorization.
4. Choose **Steady**. Check both tabs. **Test 30 s** asks before applying the shown curve. It selects Advanced mode for both fans. The CPU idle request is 40%, matching the first running step. The stored GPU table remains unchanged, although its behavior in Advanced can differ from Automatic. Percentages are controller requests, not measured RPM. Check that CPU RPM stabilizes, then wait for the verified return to Automatic. A successful readback cannot establish that the cooling behavior is safe under heavy load.
5. If the result was satisfactory, **Apply profile** can reapply that exact tested pair and policy in this session. Keep it attended. **Cancel trial** ends a test early. **Restore original** ends an applied run and checks the restored bytes. Verify Automatic before sleep or shutdown. If another program or the physical switch changes modes, check the hardware state.

## Switching profiles

In **Fan control**, selecting a preset previews its curve. The sidebar still identifies the active profile. Choose the switch or test button to start the handoff. You can also switch from the tray. To switch to a saved custom pair, choose **Custom profiles → Load**. Confirm the named action. DragonBreath ends the old run, verifies the original EC mode and both tables, restores any owned Turbo change, then checks the new start conditions. The usual CPU below 70 °C and GPU below 65 °C limits still apply. If the switch cannot proceed, check the message and current mode. An unsuccessful handoff never starts the next profile.

- **Quiet** can start without a trial. Both variants retain their existing startup and hold timers.
- **Balanced** requires a 90-second rotation test. After a successful test, the helper remembers this preset on this laptop.
- **Steady** and **Performance** each need one successful **Test 30 s** under this version or later. A first switch offers the test only. After the trial, verify Automatic and the readings and choose **Apply profile**. An idle test checks the fan response at idle. It cannot verify cooling under sustained load.
- The administrator helper saves a separate local result for each validated preset under /var/lib/gl63-fans/ in trial-balanced.json, trial-steady.json or trial-performance.json. These results apply to the laptop across launches. The helper checks its own firmware ID, temperature breakpoints, trial format and exact preset curves. Tests from earlier releases, demo runs, desktop preferences and run history cannot grant this approval. Starting a new test for a preset clears its previous result. A reported fan or sensor fault during its use or recovery of an interrupted preset requires another test. If a new result cannot be saved, approval lasts for this control session only.
- **Custom** curves always require a matching successful trial in the current helper session. Editing a curve cannot borrow a preset's saved result. Save custom curves under a name to keep them across launches.
- **Cooler Boost** ends the old run and returns to Automatic after up to 60 seconds. By default it leaves Automatic active. See [return after Boost](#application-profiles) for the opt-in behaviour.
- **Automatic** ends the current operation and restores the original settings. The dashboard button is **Restore original** during an applied profile.

## CPU fan calibration

**Calibrate CPU** is a separate, optional diagnostic for a noisy idle fan. It uses the Advanced fan mode and only adjusts the first CPU speed entry. The GPU table, higher CPU steps and temperature breakpoints stay original. The firmware determines actual RPM. Lower requests can stall the fan or produce identical speeds.

1. Try `dragonbreath --demo` and choose **Calibrate CPU**. The demonstration uses synthetic readings. Its results cannot predict your laptop’s RPM.
2. Before a live run, follow the precautions in **First live session**. Use **Restore original** if necessary, verify Automatic and turn off Cooler Boost. Keep both chips below 45 °C for the start. Choose **Connect → Enable controls → Calibrate CPU** and review the prompt.
3. Remain at idle, awake and present. Select **Stop and restore** immediately if you hear repeated starts, clicking, or any unexpected fan behaviour. A crash or controller fault can prevent restoration. See [Recovery](#recovery) if Automatic is not confirmed.
4. Look for the verified restoration message and **Automatic**. Compare the median RPM and range for each completed request. A dash means the step was not measured successfully. If the test stops early, check the reason before considering another run. Dismissing the panel keeps the recorded measurements in **History → Calibration history**.

### Reading the results

The helper requests **40 → 37 → 34 → 31 → 28 → 25%** in order. Each step lasts about 20 seconds, including 12 seconds to settle. At least six readings spanning six seconds are required. The display flags reductions under 100 RPM as inconclusive. The lowest observed RPM is a short measurement on an already spinning fan. It cannot establish the true minimum, the cold-start speed, the sound level or reliability over time.

Both chip temperatures must remain valid and below 50 °C. The helper allows up to six seconds for initial rotation. Once spinning, a CPU reading outside 1,200–6,000 RPM or a drop greater than 30% from the previous median ends calibration. A baseline below 1,800 RPM, a measured range wider than 10% of the median, or a median increase greater than 10% also stops progression. The time limit is 135 seconds and a gap over three seconds between samples aborts the test when polling resumes. The helper also attempts to restore Automatic on lost communication or changed settings. These are conservative application checks, not manufacturer specifications.

For both fans, the helper saves a recovery record before the first change. It then verifies the hardware, write access, original curves, Automatic mode, Cooler Boost off and both temperatures below 45 °C again. If the save and checks take more than three seconds or any check fails, calibration stops before the first fan write.

Starting calibration clears session-only approvals. If the laptop warms up and the helper refuses calibration before it starts, existing approvals remain available. Validated built-in results remain available. Calibration cannot change the built-in Quiet settings or the original curves.

## GPU fan calibration

From Automatic with controls enabled, choose **Fan control → Calibrate GPU**. This optional, experimental test has only run on simulated hardware. Both chips must start below 45 °C. Keep the laptop awake and idle, watch the readings and choose **Stop and restore** if airflow sounds abnormal. Verify Automatic afterwards. Follow the [recovery instructions](#recovery) if verification fails.

The helper raises the GPU minimum through 53%, 59% and 65%, spending about 20 seconds at each. These are existing running steps. It keeps the original CPU table and never reduces higher GPU steps. The test stops at 50 °C on either chip, on inconsistent readings, missing rotation or unexpected controller changes. The same timing and RPM bounds as CPU calibration apply, with a check for a median drop greater than 10% as the request rises. No lower GPU request is tested or unlocked.

**History → Calibration history** holds the last 30 measurements with completed steps and verified restoration, including partial runs. It shows the date, version, median RPM and range per step. Results live in `$XDG_STATE_HOME/dragonbreath/calibrations.json` (normally under `~/.local/state`). The demo uses temporary storage. These measurements never authorize a profile.

## Custom cooldowns

From Automatic, choose **Custom profiles → Edit a copy** or load a saved custom pair. Under **Experimental cooldown**, set CPU and GPU independently to **Off**, **15 s** or **30 s**. Each crossed temperature step can temporarily raise lower points on that fan. Its timer starts on cooling back to the threshold or below. Renewed heat resets the timer. The selected base curve and every higher firmware step remain available. No extra hold runs by default.

Choose **Test 30 s** and remain at idle. A successful test applies only to the same curves, Turbo choice and durations in this session. It does not exercise all temperature steps. The chart and banner show active minima. To save the base curves, turn both holds off. Experimental holds cannot be selected by a rule or resumed after sleep or Boost.

**Automatic switching pauses for the whole run** when either custom cooldown is enabled, even between holds. Charger, desktop power and application changes are ignored. They are never queued for later. To use switching again, apply an eligible profile with both holds off. Selecting another profile clears the durations.

## Balanced and custom profiles

Balanced is an initial baseline for the GL63 8RC. It uses continuous Quiet’s 40% startup check, 31% low-speed request, higher firmware steps and cooldown timers. It never requests a fan stop and leaves Turbo Boost unchanged by default. If Turbo was already off it stays off. Switching away from Quiet or a custom limit first restores any Turbo change owned by DragonBreath.

Upgrading from v0.6.1 or earlier requires a fresh Balanced trial before manual or automatic use. Older results could miss a high temperature during a fan adjustment. Steady and Performance approvals remain valid for the tested settings.

1. Choose **Balanced → Test 90 s** at idle. Keep the laptop awake and watch for steady rotation. Stop if the fan stalls or pulses. Verify the return to Automatic. A failed, cancelled or interrupted test requires another trial.
2. Apply Balanced separately. Check the Turbo indicator against your starting setting. Compare ten minutes of ordinary browsing, coding or CAD against the same workload in Quiet with the same power source and desktop power profile. Export each run from History. Compare fan starts, time above 2,200 RPM, temperatures and responsiveness. The idle test cannot establish sustained cooling performance.
3. For a fixed curve, choose **Custom profiles → Edit a copy as Custom**. A copied 31% idle point becomes 40%, the minimum running request for a fixed CPU curve. Optionally select **Disable Turbo Boost for this custom curve**. This affects every app during testing and application. Save a new name in **Custom profiles**. Existing plain pairs leave Turbo alone. Older names that conflict with new presets appear with a custom suffix.
4. Test the exact custom pair and Turbo choice for 30 seconds before applying. The helper keeps that approval for this control session. Turbo restoration follows the same ownership checks as Quiet. After control ends, verify Automatic and the previous Turbo setting.

The banner follows the active profile. Automatic is blue, Quiet teal, Balanced violet, Steady cyan, Performance red and Custom gold. Warnings take priority. Hover over the Dashboard or History graphs for readings. The live chart fills from the right and shows receipt times on the local clock. History reconstructs timestamps from the run start and whole elapsed seconds. Both charts space samples evenly, so intervals between labels can differ. The existing CSV minimum field also carries the Balanced floor.

## Adaptive Quiet

On first use, **Quiet** starts with [Allow fan stop](#allow-fan-stop) checked. This selection alone does not change the fan settings. Your choice persists across launches. Both variants keep the original GPU curve. The timed Quiet trials are optional. Run the appropriate trial at idle if you have yet to check this laptop’s fan response. If the fan fails to start or stalls, restore Automatic and investigate before trying again.

- From Automatic, choose **Connect → Enable controls → Quiet → Apply profile** and confirm. For continuous airflow, uncheck **Allow fan stop** before applying.
- From an applied fixed profile such as Steady or Performance, click **Quiet** and confirm the switch. DragonBreath first restores Automatic and verifies the original tables, then starts a new Quiet run. It checks the usual start conditions again, including CPU below 70 °C and GPU below 65 °C. If those checks fail it does not apply Quiet.
- During a trial, calibration or boost, end that operation before applying Quiet. Use **Restore original** before changing the fan-stop checkbox on an applied Quiet profile.

### Intel Turbo Boost

**Disable Turbo Boost** is checked by default on first use. It applies to Quiet with and without fan stop, including a Quiet trial or a confirmed switch from the tray. Simply selecting a preset, connecting, monitoring or starting at login leaves CPU settings alone. The demo simulates the switch in memory.

The setting affects every application. It can reduce short power spikes during browsing and slow CPU-intensive work. To keep normal boost behaviour, uncheck the box before applying Quiet. The app remembers this option. Choose **Settings → Disable Turbo Boost** to set a separate limit for Balanced, Steady and Performance. Each defaults to preserving the system setting. The corresponding trial must match the selected limit. Older preset results apply only to the original setting. Retesting replaces the previous result. Automatic, calibration, Cooler Boost and custom curves without a Turbo limit leave the CPU setting alone. The Ubuntu power profile stays under desktop control.

The helper reads [Linux intel_pstate](https://docs.kernel.org/admin-guide/pm/intel_pstate.html) at `/sys/devices/system/cpu/intel_pstate/no_turbo`. If it reads 0, the helper records the boot ID before writing 1, then verifies the result. A starting value of 1 needs no write. If the switch cannot be read or changed, check the message and verify restoration. You can uncheck **Disable Turbo Boost** and apply Quiet again once Automatic is restored.

**×** with a working tray keeps an applied Quiet run and its CPU setting active. **Restore original**, a completed trial, normal quit and the pre-sleep safeguard request restoration. The helper verifies Automatic cooling first. It permits Turbo again only for a change it recorded in the same boot. If another tool allows Turbo during Quiet, DragonBreath reports the change, keeps fan control active and relinquishes the switch. Avoid overlapping power scripts. A forced termination can interrupt restoration. See [Recovery](#recovery).

To check a first run, wait for any temporary Turbo experiment to finish. Read `cat /sys/devices/system/cpu/intel_pstate/no_turbo` before applying Quiet, during the run and after **Restore original**. Expect 0 → 1 → 0 if Turbo was allowed, or 1 throughout if it was already off. Repeat on AC and battery with the same desktop profile and comparable workloads.

### Earlier return at 43 °C

**Experimental, off by default.** For the GL63 8RC with EC 16P6EMS1.104 only.
In **Fan control → Quiet**, clear **Allow fan stop**, check **Disable Turbo Boost**, then check **Earlier return at 43 °C**. This option lasts for the app session, including later Quiet switches and eligible resumes. Quitting resets it. Closing to the tray keeps the app running.

Try **Test 90 s** at idle on AC with clear vents. Stay present. The helper starts at 40% and confirms rotation. It waits until the minimum is 31%, CPU is at most 46 °C, GPU is below 50 °C and the CPU fan is turning at 1,400–3,200 RPM. Watch for **43 °C return active**. A trial without activation cannot verify the feature. Check for Automatic and the prior Turbo state when it ends. Use **Apply profile** for a separate, supervised browsing run. Record audible changes and save the History CSV. Stop if cooling is abnormal.

The setting changes one return margin from 10 to 7 °C. With a 31% minimum, the controller can leave its first 40% step after cooling to 43 °C instead of 40 °C. The rise stays at 50 °C. A higher software hold may delay the return. CPU stages from 40% upward and GPU settings stay unchanged. The standalone study's 55 °C CPU and 50 °C GPU abort limits applied to the research script. The app uses the normal Quiet thermal policy after activation, including its higher cooling requests and warnings. A Turbo conflict ends this experimental run.

**Recovery.** Select **Restore original** before changing versions. After an interruption, close the app and use `sudo gl63-fans-restore` from this version. The helper records the change before writing, restores the first margin explicitly, selects Automatic and checks flags, thresholds, speed and margin tables three times before restoring any Turbo setting it owns. Automatic alone cannot verify success. If recovery fails, keep the journal and current package, stop testing and inspect the error. Never clear the journal manually. A killed process can leave the shared kernel write gate open. The helper refuses recovery while that gate is open. A standalone trial journal requires its own tool.

### Brief temperature spikes

Both Quiet variants keep the original temperature breakpoints and GPU curve. The embedded controller (EC) can speed up the fan when the EC CPU reading reaches 50 °C. DragonBreath changes the extra minimum it requests. Even with a 31% minimum, a short spike can still produce about 2,400 RPM.

| EC CPU reading | How Quiet responds |
|---|---|
| 51–57 °C | Start a timer at zero on the first reading, including a reading that wakes the fan. Five uninterrupted seconds in this band add a 40% minimum. A reading at 50 °C or lower breaks the sequence. |
| 58–64 °C | Request at least 47% immediately. After five continuous seconds at or below 46 °C with startup confirmed, release the 47% hold and its underlying 40% hold together. This allows a direct return to 31%. |
| Cooling from 47% | If the fast release does not qualify, release the 47% hold after 30 continuous seconds at or below 57 °C. Any remaining 40% hold still applies. |
| 65 °C or higher | Request higher cooling immediately. Steps from 54% upward keep their own 30-second delay after cooling to the corresponding breakpoint or lower. |
| Cooling after a 40% hold | Release after 5 consecutive seconds at or below 46 °C or 30 consecutive seconds at or below 50 °C, whichever comes first. Higher holds still take priority. |
| Warming again while held | A reading above 46 °C resets the fast timers. The 30-second timers reset independently above 50 °C for the 40% hold and above 57 °C for the 47% hold. |

The first qualifying reading starts each timer at zero. For example, after a 58 °C spike, six readings of 46, 42, 40, 42, 40 and 40 °C one second apart meet the five-second requirement on the sixth reading. The helper rechecks temperature and rotation before writing the 31% request. Actual RPM can take longer to settle.

The helper uses elapsed time between EC samples. The Intel sensor is for comparison only. The status line shows the active timer. A higher cooling request always takes priority over a timer.

For example, after a short rise from 36 °C to 52 °C and back, the fan can briefly speed up, then return to the 31% running request. Try **Apply profile** in the default Quiet demo. A two-second rise to 48 °C leaves the fan stopped. A brief spike to 52 °C follows at five seconds, then a longer one at 78 seconds.

### Optional continuous airflow trial

1. Try `dragonbreath --demo` first. Choose **Quiet**, uncheck **Allow fan stop** and select **Test 90 s**. The simulation includes a brief rise above 57 °C followed by a cool interval.
2. Follow the first live session precautions. With **Allow fan stop** unchecked, run **Test 90 s** at idle. Watch actual RPM separately from the graph of requested percentages. Stop with **Cancel trial** if cooling seems inadequate, the fan clicks, or it repeatedly starts and stops.
3. At 90 seconds, check for **Automatic** and verified restoration. If the trial passed and the fan sounded steady, choose **Apply profile** with the same settings. The fan can change speed briefly at this transition. Stay nearby. Closing to the tray keeps an applied profile running.

| Observed condition | CPU request during continuous Quiet |
|---|---|
| Starting a test or applied session | At least 40% until rotation is confirmed for three seconds |
| CPU at or below 50 °C after startup and any holds | 31% continuously |
| CPU rises above 50 °C | Firmware can use 40% immediately. Quiet adds its own minimum as described above |
| CPU returns to or below a breakpoint | Both 40% and 47% allow faster cooldown as described above. Higher steps keep the 30-second delay |

The 31% setting is a request. The helper confirms 1,600–6,500 RPM for three seconds during startup and gives up if rotation remains unconfirmed at eight seconds. After startup, confirmed RPM outside 1,400–6,500 or a polling gap over three seconds triggers a restoration attempt. The app does not repeatedly restart a stalling fan.

To approve a trial, the app needs a measured low-speed interval. After ten seconds settling at the 31% request, the helper checks a rolling window of up to 20 readings. It needs at least 12 readings covering at least 12 seconds with median at most 2,200 RPM and a range no wider than 15% of the median. If the trial reports unstable rotation, keep Automatic active and check the fan. These application checks cannot establish long-term reliability.

A steady request causes no repeated writes. The helper records the previous and requested curves before each transition. The GPU table and temperature breakpoints stay unchanged. Firmware may override a request. Editing a curve or loading a saved pair switches to fixed curves and a 30-second trial. Editing another point in Quiet returns the idle point to 40%. Only the built-in Quiet and Balanced profiles can hold 31% during applied control.

### Allow fan stop

When applied with **Allow fan stop** checked, Quiet waits three elapsed seconds in the 46–50 °C band before requesting 31% from a zero minimum. The first reading starts the timer at zero. For example, 46, 49, 48 and 50 °C sampled one second apart qualify on the fourth reading. A dip to 45 °C resets the timer. A jump to 51 °C or above bypasses it and the higher firmware steps remain available. This delay only affects starting the fan. The optional two-minute trial still deliberately tests startup on a cool laptop.

The default Quiet setting requests 31% directly from rest without the usual 40% startup request. A fan that can keep spinning at 31% may have trouble starting there. The firmware may still use a faster startup pulse or start the fan on its own.

1. Try `dragonbreath --demo` first. Choose **Quiet**, leave **Allow fan stop** checked and click **Test 2 min**.
2. Before a live trial, follow the first live session precautions. Restore Automatic, enable controls and wait for CPU below 46 °C and GPU below 45 °C. Remain awake, present and at idle. Select **Cancel trial** if the fan struggles, clicks or repeatedly restarts.
3. The test allows up to 35 seconds to establish three seconds at zero RPM. It requests one direct start at 31%, even on a cool laptop. It checks startup, stable running speed and a return to zero for at least three seconds at the end. The trial uses the same stability test as continuous Quiet. If these checks fail, investigate the result before using direct apply.
4. After two minutes verify **Automatic**. Check the displayed sampled startup peak and listen for a short surge. Polling can miss brief changes. If satisfied, choose **Apply profile** without changing the checkbox. If startup fails or is too noisy, uncheck **Allow fan stop** and run the continuous Quiet trial instead.

| Applied CPU condition | Requested behavior |
|---|---|
| Stopped below 46 °C | Allow the fan to remain off |
| 46–50 °C continuously for 3 seconds | Request 31% if still in this band |
| Above 50 °C | Allow higher steps immediately. See [brief temperature spikes](#brief-temperature-spikes) for hold timing |
| Running between 42 and 45 °C | Keep running |
| At or below 41 °C for 30 consecutive seconds and running for at least 60 seconds | Allow a normal stop once the 31% interval below has also been satisfied |

After dropping from any higher minimum to 31%, Quiet waits at least ten seconds from verified readback of that request before allowing a normal stop. These timers overlap. A reading above 41 °C resets the cool interval. Reheating can immediately raise the cooling request during that wait. If the tachometer does not reach 1,600 RPM within five seconds or cannot confirm rotation within eight seconds, DragonBreath attempts to restore Automatic. The controller does not repeatedly pulse the fan to force a start. A request of 0% leaves the decision to stop with the firmware. Stay nearby while the profile runs.

## Curves and limits

Presets replace the editor values for both fans. CPU and GPU tabs select which table you edit. Save a pair with **Profiles** to keep it. Changed curves require a new trial. Idle snaps to off or at least the first nonzero stored step. Every point must be at least its stored value. The editor keeps speeds nondecreasing. Thresholds stay fixed. A point above a threshold applies until the next threshold according to the community profile. Actual firmware behavior can differ.

| Preset | CPU requests in % | GPU requests in % |
|---|---|---|
| Quiet (running) | 31, 40, 47, 54, 61, 68, 75 | 0, 53, 59, 65, 71, 77, 83 |
| Steady | 40, 40, 47, 54, 61, 68, 75 | 0, 53, 59, 65, 71, 77, 83 |
| Performance | 42, 49, 56, 65, 75, 86, 100 | 53, 57, 65, 72, 80, 90, 100 |

**Quiet** applies the CPU timing rules above in Advanced mode. **Restore original** returns to the original Automatic policy. The two can behave differently. CPU breakpoints are 50, 57, 64, 71, 78 and 85 °C. GPU breakpoints are 55, 60, 65, 70, 75 and 80 °C.

**Cooler Boost** is a separate, confirmed 60-second test. Stop it early with **Stop boost**. The app preserves other bits at that address. The physical button remains the preferred option when available.

### What the helper checks

- The product, board, exact firmware and temperature tables must match. Writes start only from the two original curves in Automatic, with boost off, plausible temperatures, CPU below 70 °C and GPU below 65 °C. A sleeping GPU may report an invalid temperature and block control.
- The kernel write gate must start disabled. The helper opens it briefly around individual changes, checks readback and attempts to turn it off immediately. It never writes temperature breakpoints or battery settings. Do not enable kernel write support yourself. If kernel policy blocks the operation, keep monitoring only.
- At 80 °C CPU or 75 °C GPU, valid readings trigger a high-temperature warning. Reduce load and check actual RPM. Heat alone no longer ends an active curve or clears Boost. Time limits, explicit stops, faults and recovery still take priority. A hot trial cannot authorize Apply, even if only a secondary reading during a fan adjustment reached the warning threshold. Calibration remains restricted to idle temperatures.
- The helper attempts restoration on quit, pipe loss, a missed heartbeat, unexpected settings, invalid temperatures or missing expected rotation. The 10–110 °C sensor plausibility range is solely for rejecting bad readings. It does not define safe operating temperatures. Keep firmware protections enabled.
- Primary controller reads can be retried twice with 20 ms between attempts for `EIO`, `EAGAIN`, `EINTR`, `ETIME` and `ETIMEDOUT`. The retry loop never replays a write. The helper checks that the kernel write gate is closed before reporting recovery and clearing its record. If the gate is open, it refuses to overwrite an unknown session. Stop other controller tools and resolve the gate state before retrying recovery.
- Deliberate trial, boost and apply actions are distinct. There is no guarantee of restoration after a hard crash, power loss, sleep, kernel fault, forced process termination or EC refusal. The controller may ignore requested speeds. Do not leave an experimental curve running unattended.

## Using Quiet from the tray

The first rows show the active mode, live temperatures, RPM and Turbo permission. Checkmarks track the actual mode. Open **Show DragonBreath** to review Quiet options or edit curves. **Run history** opens the recordings.

Choose **Automatic**, **Quiet mode**, **Steady**, **Performance** or **Cooler Boost** and confirm in DragonBreath. From a disconnected tray, the app needs administrator authorization. For Steady or Performance it checks previous trials first, then asks you to confirm the specific action. A tray click alone never grants control. See [Switching profiles](#switching-profiles).

Choosing a checked **Quiet mode** restores Automatic. Confirmed applied profiles can return to the tray. Keep the dashboard visible during tests and Cooler Boost. A trial, calibration, boost, pending recovery or warning can disable switches. Open the dashboard to see the reason.

## Dragon Center button

1. Choose **☰ → Dragon Center button… → Copy command and open Settings**. This copies `/usr/bin/dragonbreath --show` to your clipboard and opens GNOME Keyboard settings.
2. Open **View and Customize Shortcuts → Custom Shortcuts**. Add a shortcut named **DragonBreath** and paste the command.
3. Choose **Set Shortcut**, press the dedicated Dragon Center key next to Cooler Boost, and save if GNOME detects a free key. If the key is unavailable or conflicts, try an unused combination such as **Super+Shift+D**. [GNOME shortcut instructions](https://help.gnome.org/gnome-help/keyboard-shortcuts-set.html).
4. With the window hidden, press the shortcut to reopen the same instance. After a full quit it starts the app disconnected. To remove the shortcut, delete its entry in GNOME settings.

This uses the desktop shortcut mechanism. DragonBreath does not grab keyboard input, remap Cooler Boost or install a driver. The physical key depends on a usable Linux input event and has not been verified on this firmware.

## Desktop and storage

- With a tray host, **×** or **To tray** hides an applied profile and continues monitoring and recording. The tray menu lists the actual mode, including the Quiet variant, and the latest CPU and GPU readings. Merely selecting a preset leaves the mode unchanged. Reopen with **Show DragonBreath** or the launcher. A successful automatic switch or wake leaves the window where you put it. Heat warnings, recovery problems, failed wake checks and unexpected loss of control still open the dashboard.
- If the tray disappears, DragonBreath waits ten seconds for it to return. While GNOME reports the screen is locked, it checks again every ten seconds. If the tray stays unavailable with the screen unlocked, the dashboard opens. The launcher can always open it immediately.
- With resume off, DragonBreath ends the applied run for sleep. It checks the helper’s reply for Automatic mode, original fan tables, no pending recovery and Cooler Boost off, then closes the helper connection. A clean exit leaves a hidden window in the tray with **Offline** status. Open the dashboard and select **Connect** for fresh readings. This does not reapply a profile.
- If the helper exits before confirming restoration, reports an error or fails during a requested resume, the dashboard opens. Check the message and reconnect to verify cooling. A clean sleep exit needs no recovery command.
- **×** during a trial, calibration or temporary boost requests restoration and waits for read-only monitoring before hiding. Without a tray, closing exits after requesting restoration. **Quit DragonBreath** or **Ctrl+Q** requests restoration and exits even when a tray is present. Use **Restore original** to end an applied run without quitting.
- **Sleep and shutdown** interrupt desktop polling. The app requests a [logind delay inhibitor](https://systemd.io/INHIBITOR_LOCKS/) for active operations. The delay is limited and can be unavailable. By default the helper restores Automatic and drops control access. Reconnect if necessary and enable controls to apply a profile again. Shutdown always ends control.

## Power and sleep

Use **Restore original** before editing these options in **Settings**. Power switching, desktop following and wake resume are off by default. Launching the app, logging in, opening the lid without an active run or plugging in while monitoring never starts a profile. No system service is installed.

**Resume the applied profile after sleep** keeps the existing authorized helper open. Eligible profiles include Quiet, validated presets and saved custom curves tested in this session. The resume banner checks that a saved profile still matches the active curves and Turbo choice. The app checks again before sleep. A trial, calibration, unsaved curve or Cooler Boost ends without automatic restart. Before sleep, the helper restores and verifies Automatic cooling and restores any Turbo change it owns. The run ends with the reason **Sleep**. The app releases its delay once restoration is confirmed.

While parked, the helper accepts only a wake request and times out after 30 seconds of awake time. The ordinary four-second input timeout and five-second gap check still apply while controlling fans. Wake requires an actual suspend gap, a fresh delay inhibitor and a settling period of at least three seconds. The helper rechecks hardware identity, firmware, the write gate, recovery state, original tables, Automatic mode, Cooler Boost, temperatures and both fan readings. A successful application starts a new run with fresh timers. If checks fail, inspect the status and verify Automatic before retrying. Use **Restore original** before sleeping to prevent resume for that session.

**Switch profiles when the power source changes** follows UPower while an eligible profile is applied. A change must persist for three seconds. The initial reading and the first reading after missing data establish a baseline. Each source can use **Keep current**, a built-in or a saved custom profile. A switch first verifies restoration, then rechecks the source and applies the target. An unvalidated target never starts a trial. Quiet uses the saved fan-stop and Turbo choices, including the system-wide effect of disabling Turbo. Ubuntu power profiles are read only.

**Follow Ubuntu power mode changes** maps Power Saver, Balanced and Performance to Quiet, Balanced and Performance by default. These mappings are independent of the charger choices. DragonBreath watches the desktop setting in one direction. It never writes to the power profile service.

A manual application sets a new baseline. A preview or an open switch prompt prevents an automatic handoff. The next stable change can switch profiles. If charger and desktop signals change together, a mapped desktop mode wins. Selecting **Keep current** for that desktop mode lets a simultaneous charger rule decide. The app checks both enabled inputs again after restoring Automatic. A switch never starts a trial. If the target lacks approval, the app leaves the current run active.

**When a switch has to wait**, the current profile keeps running. If the CPU is at least 70 °C or the GPU is at least 65 °C when a charger or desktop change settles, DragonBreath remembers the eligible target for this run. Both readings must stay below their limits for three continuous seconds before one switch attempt. Reaching either limit again restarts the cooldown. A change that settles while both chips are already cool needs no extra delay.

A change or loss of a monitored power signal cancels the pending switch immediately. So do a manual profile preview or switch request, loss of eligibility, a fault, restoration or sleep. A later stable power change can start a new switch. Resume uses its own checks.

For **saved custom profiles**, test each combination of curves and Turbo setting before enabling it in a run. The same helper remembers up to 40 exact combinations in memory. Starting a new test revokes the matching result until it succeeds. A request refused while idle, before the test starts, keeps the previous result. Starting calibration, a control fault (including a failed write or a Turbo conflict during a trial) or ending control clears these approvals. A saved name alone cannot authorize a curve. Check each saved target again after restarting DragonBreath.

On wake the same priority applies to changes during sleep. Missing or unstable readings for an enabled power rule, deleted curves or an ineligible target can prevent reapplication. These features have simulator coverage. Physical sleep and charger transitions still need verification on the GL63 8RC.

## Application profiles

In **Settings → Application profiles**, enter one exact Linux executable name per built-in profile. Choose **Save application names**, then enable switching. For example, `java` matches all visible Java processes for your user, including those unrelated to Minecraft. Use distinctive names. The desktop app compares executable names from `/proc` locally. It never runs those names, reads command lines or logs process lists. The first matching row wins.

Start an eligible profile yourself. Already running applications establish the initial state. A new match or the last matching process exiting must remain stable for three seconds. The usual trial and temperature requirements apply. When the last match exits, DragonBreath tries to return to the profile active before the first switch. A manual selection resets the baseline. If the charger or desktop mode is still settling, the application change waits. An explicit power mapping takes precedence. With **Keep current**, the app rule can still act if the match remains stable. If an application reopens while its return is waiting for cooler readings, the pending switch is cancelled. Closing it again still returns to the original profile once temperatures allow.

After a verified wake, an application that switched the profile keeps its return profile unless a mapped power change takes precedence. If the application closed during sleep, DragonBreath checks for three seconds after resuming before attempting the return. Other runs start with a fresh application baseline.

**Return to the previous profile after Cooler Boost** is off by default. When enabled, starting Boost from an eligible profile remembers it for that operation only. Normal timer expiry must restore Automatic, verify original curves, obtain corroborated fan readings, and pass temperature, power, application and profile checks. An early stop, fault, sleep, missing safeguard or conflicting change cancels the return. If Boost returns to an application profile, closing the application can still restore the profile that preceded it. Boost started from Automatic stays in Automatic afterwards.

## Saved preferences and startup

**Settings → Startup profile** selects a named preview or **Last selection**. A missing startup profile falls back to Quiet. Profiles never apply automatically at login. Optionally enable **Offer the selected built-in profile at tray startup** to see a confirmation after the tray registers. Accepting opens the normal authorization and eligibility checks. Cancel to stay disconnected. This installs no privileged startup service.

- **Power and sleep** choices live in `$XDG_CONFIG_HOME/dragonbreath/power.json`. Missing or invalid settings leave both options off. The file contains no authorization or trial results.
- **☰ → About DragonBreath** shows the version of the running app.
- **Profiles** stores up to 40 named pairs in `$XDG_CONFIG_HOME/dragonbreath/profiles.json` (normally `~/.config/dragonbreath/profiles.json`). Demo profiles last only for that session. The helper checks the pair again before use.
- **Preferences** in `$XDG_CONFIG_HOME/dragonbreath/settings.json` remember your last named profile selection, fan-stop choice and Turbo checkbox. Unsaved curve edits stay in memory. A missing saved profile falls back to a Quiet preview. The app preserves unreadable settings and shows a warning. A new launch always starts disconnected.
- **Start in tray at login** creates a desktop entry in `~/.config/autostart` or the equivalent XDG directory. The login command is `/usr/bin/dragonbreath --tray`. By default it stays disconnected, with no administrator prompt or fan changes. If registration fails, the dashboard appears after at most ten seconds. Opening the upgraded app once migrates the old unmodified entry. No entry is created unless you opt in.

## Run history

From v0.6.0, expand **GPU fan statistics** for raw and corroborated GPU readings across the run. The same RPM bands make comparison easier across both fans. They are descriptive and carry no GPU fault threshold. Older records without these counters show only available data. **Compare** includes average and 95th percentile temperatures, starts, stopped time, time above 2,200 RPM and the most recent power context. Compare similar durations and workloads.

**Fan health trends** compares checked RPM at the same reported EC percentage for each fan. It discards the first 12 seconds after a duty change or gap, ignores stops and Boost, and requires at least ten settled readings per run. It compares each mean against the median of up to five earlier qualifying runs, with at least three required. A change of 15% prompts review. This heuristic cannot establish wear, a blockage or a failed fan. It never alters control.

**Possible firmware ramp** in Fan events and CSV means an already running CPU fan gained at least 200 checked RPM after at least five seconds at a stable low minimum. The reported EC percentage had to exceed that unchanged minimum on multiple polls. The EC percentage is sampled before the controller update. These observations suggest a possible cause without proving which component requested the change.

From v0.4.15, **Run history** shows the recording version and end reason. CSV appends `app_version` and `end_reason` after the existing columns. The end reason is blank for an export captured during a run. Older recordings leave both fields blank. Completed records distinguish `manual_restore`, `profile_switch`, `sleep`, `quit`, `window_closed`, `completed`, `temperature_limit`, `controller_fault` and `interrupted`. Sleep includes system shutdown notifications. A switch entry indicates why the old run ended. Look for a new run to confirm the new profile actually started.

During a trial or applied session the cards show **Run min–max** for each chip and fan. Open **History** in the sidebar or **☰ → Run history**. Tick **Compare** on two entries for a comparison of their CPU ranges, starts and time stopped. A live run can be included. Expand individual entries to inspect profile names, start times, elapsed time, sample counts, temperatures and speeds. Each application starts a new record, even when reusing the same profile. Cooler Boost gets its own entry. Automatic monitoring, calibration and edited previews stay separate.

- The ranges span all accepted samples in that run, independently of the 60-sample graph. Polling is roughly once per second and can miss brief peaks. A stopped fan counts as 0 RPM. A dash indicates missing valid observations. Values outside 10–110 °C or outside 400–12,000 RPM except zero are excluded from the respective range.
- **CPU fan statistics** covers the full run, even after the 180-sample history rolls over. It shows time stopped, time at 1,600–2,100 RPM, time above 2,200 RPM and other speeds. The longest stretch above 2,200 RPM and any time above that speed with a 0% or 31% minimum help identify prolonged noise. RPM is a proxy for sound. The CPU average and 95th percentile use valid EC samples.
- Time estimates use the previous CPU RPM up to the next valid sample. Invalid RPM readings and gaps over three seconds break continuity. Observed starts count transitions from zero to a positive RPM. The hourly rate appears after one minute of observed time. Startup peaks cover the first five seconds from observed rotation, ending earlier if the fan stops, sampling breaks or the run ends.
- Quiet start requests count verified changes from a zero minimum to a running minimum, grouped by the triggering EC reading (46–50 °C or above 50 °C) or a supervised trial. Canceled countdowns do not count as requests. The fan may already be turning. A request and an observed start can occur independently. Older runs retain their original summaries. To compare v0.4.7 and v0.4.8, use similar workloads and power settings. Check observed starts per hour alongside startup peaks and time above 2,200 RPM. A delayed request can still coincide with a faster firmware start.
- Expand **Sensor history** for a time-aligned view of the last 180 samples of each new run, newest first. The first column is elapsed seconds. The CPU temperature comes from the embedded controller (EC) and drives Quiet timing. **Intel** is the CPU package temperature from the Linux [coretemp](https://docs.kernel.org/hwmon/coretemp.html) driver, if available. The **Min %** column shows DragonBreath’s CPU minimum for Quiet. The other columns show reported fan speeds and GPU temperature, with additional checks in v0.4.10.
- The CPU card also shows the Intel package temperature during live monitoring. The package and EC sensors can update at different times. A single disagreement does not establish a sensor fault. Compare several peaks and nearby samples. The Intel reading never changes a fan request. It is absent in demo mode.
- The last 50 summaries and their sample histories are saved locally when runs end, under `$XDG_STATE_HOME/dragonbreath/runs.json` (normally `~/.local/state/dragonbreath/runs.json`). In v0.4.11, new recordings over 180 samples also use private compressed files in the adjacent `recordings/` directory. They expire with their summaries. Keep these files together when backing up history. Demo results are temporary. To clear all history, quit and remove both `runs.json` and the `recordings/` directory. Older summaries remain readable without sample history.
- The label **Trial** records a measurement session, including early cancellation. Only the helper can approve a trial. A disconnected run is marked interrupted. An abrupt app crash can lose the current record. History never authorizes or reapplies a profile.

### Power source and desktop profile

Each sample records the desktop power state from v0.4.13 onward. In v0.4.14 the CSV also records CPU boost permission and reported frequency. Existing columns retain their order.

| CSV field | What it records |
| --- | --- |
| `profile` | DragonBreath fan profile, such as Quiet · Fan stop |
| `package_w` | CPU package power in watts when available |
| `power_source` | `Battery` or `AC` from [UPower OnBattery](https://upower.freedesktop.org/docs/UPower.html) |
| `power_profile` | `power-saver`, `balanced` or `performance` from [ActiveProfile](https://upower.pages.freedesktop.org/power-profiles-daemon/gdbus-org.freedesktop.UPower.PowerProfiles.html) |
| `turbo_enabled` | 1 when Turbo is allowed, 0 when disabled, blank if unknown. This is the inverse of `no_turbo`. Permission alone does not establish that the CPU boosted. |
| `cpu_freq_mhz` | Highest current [CPUFreq](https://docs.kernel.org/admin-guide/pm/cpufreq.html) policy reading from `scaling_cur_freq`, rounded to MHz. A sample can miss brief peaks. |

**Run history** shows the latest available sample for each session. **Sensor history** and **Fan events** show the power context at the corresponding sample. To check changes, record a run, note the time of a charger or desktop profile change and compare the rows before and after that time. Use `elapsed_ms` to measure durations. A profile can stay the same when you plug in or unplug.

The GUI reads cached system D-Bus properties and supports the older `net.hadess.PowerProfiles` interface. Changes can appear a sample or more after a physical event. These readings describe what the desktop reported. They do not measure charging current, battery drain or CPU frequency limits. Missing or unsupported readings are blank in CSV, including during service startup, for older recordings and for desktop power and frequency in the simulator. The demo reports simulated Turbo permission. The app never fills previous samples from current settings. The optional charger and desktop mappings can use these readings to select a fan profile. DragonBreath leaves the desktop power profile unchanged.

### Reading a fan event

1. Open **Run history → Fan events** after a spin-up. A Quiet request records a change in the minimum. A start means checked RPM moved from zero to a positive value within three seconds. **Possible firmware start** marks a CPU start with the Quiet minimum at zero on both polls and no new request. An intervening temperature spike, sensor lag or inconsistent telemetry can produce the same pattern.
2. Open **CPU fan statistics** to compare raw and checked totals. The dashboard, graphs and RPM ranges show the first reading. A live asterisk means it lacked confirmation. Starting in v0.4.16, active fan control uses the checked speed. The checked series omits unconfirmed readings and breaks continuity across them. Compare covered time before comparing percentages.
3. Choose **Export CSV** to save every sample from the start of a new run. Exporting a live run includes all samples through save confirmation and leaves the profile running. For a complete session, restore Automatic and export the completed run. The on-screen view stays at 180 samples. **Export partial CSV** marks older records that only have a rolling trace or selected event windows. If a full recording is missing or damaged, export reports an error and leaves any existing destination unchanged. The file includes the local start time and profile name. Review it before sharing.

Each tachometer period is a two-byte sample. RPM uses integer division of 478,000 by the period, with zero treated as stopped. The helper checks each fan twice and takes a third reading if the first two disagree. A failed extra read during control consumes one of those attempts. Stops agree only with stops. Two positive readings must be at most 12,000 RPM, agree within 5% of the larger value and agree on every speed check (400, 1,400, 1,600 and 6,500 RPM). For example, 1,393 and 1,418 RPM need a third reading. From v0.4.17, two matching readings below 400 RPM can indicate a fan coasting to a stop. The checked CSV column preserves that speed. These readings still fail the minimum speed check when rotation is required. The existing startup and stall timers are unchanged.

During trials, applied profiles and Cooler Boost, failure to obtain an agreeing pair triggers an attempt to restore Automatic. The same applies if the first reading of the same fan needs replacement in consecutive polls. A fresh CPU check after saving a Quiet transition also guards starts, stops and returns to 31%. A second replacement there after a correction in the same poll ends the run. Calibration and initial permission checks keep their separate limits.

A temperature outside 10–110 °C during active control gets two immediate rereads of that sensor. Both must be plausible. The hotter reread is used. If either is missing or invalid the helper attempts restoration. A plausible first reading takes effect immediately. Calibration retains its stricter checks.

**Fan events** and the CSV `events` field include temperature rechecks in read order, unusual transition periods and the reason for a sensor-triggered restore. The final fault sample belongs to the ending run. If the helper loses communication before it can report a result, only the previous samples are available.

| CSV check | How to read it |
| --- | --- |
| matched | Another reading supports the first value. |
| replaced | Only the two later readings agree. The checked column uses the second reading and the raw column keeps the first. |
| disputed | No plausible pair agrees. The checked value is blank. |
| unavailable | Only the original reading was available. |

For example, periods of 78, 257 and 257 give a raw 6,128 RPM and a checked 1,859 RPM. Agreement can still reflect a stale EC register. It cannot independently verify shaft speed or establish that Cooler Boost ran. A high-startup tag flags a raw reading of at least 4,000 RPM in the first five seconds of a checked start for inspection.

**EC%** is an experimental reading of CPU register `0x71` or GPU register `0x89` before the current poll's Quiet adjustment. Both addresses are read-only in DragonBreath. Values above 100 are omitted. **Min%** is the Quiet minimum after that adjustment. A difference on the same row can reflect sample order. Compare adjacent rows. Verify how EC% tracks the curve and measured RPM on this firmware before drawing conclusions.

**W** is optional average CPU package power over the preceding 0.8–3 seconds, rounded to 0.1 W. The helper reads Linux Intel RAPL package 0 if available. Missing or invalid counters, the first reading and long gaps leave it blank. The RAPL counters are read-only. These diagnostics and the Intel temperature do not change the fan policy.

## Recovery

If **Restore original** fails, quit DragonBreath and run

```bash
sudo gl63-fans-restore
```

If interrupted during Quiet, keep the same package installed until you have verified both fan and Turbo restoration. A new boot invalidates the saved Turbo change.

This checks the root-owned recovery record in `/var/lib/gl63-fans/restore.json`. It only attempts to reverse a recorded DragonBreath change. It cannot reset arbitrary third-party changes. If no record exists, no EC changes are made. An unexpected table stops recovery to avoid overwriting unknown values. If the helper reports a lock, quit the other session first. If restoration fails, stop heavy workloads. If cooling is inadequate, use the physical Cooler Boost button if it works, then shut down and seek hardware support. Avoid guessing EC values. Keep the recovery record and package until resolved.

If connection fails, check `modinfo ec_sys` and `sudo cat /sys/module/ec_sys/parameters/write_support` after Connect. The parameter normally reads N when idle. A missing debugfs endpoint or policy restriction can prevent operation. Do not disable system security features for this program.

To uninstall, remove any DragonBreath custom keyboard shortcut, switch off **Start in tray at login**, restore and verify Automatic, quit DragonBreath and use `sudo apt remove gl63-fans`. A lock file may remain to protect recovery information.

## Control modules and packaging

The unprivileged entry point is `dragonbreath.py`. The `desktop/` package separates the dashboard, profile editor, calibration view, tray switching, power rules, diagnostics and local history. The `tests/` package contains hardware-free regression tests. The root-level check scripts exercise packaging, GTK layout, the tray and simulated sessions.

The GUI sends JSON requests to `controller.py`. The helper owns session state, trial approvals, heartbeat checks and fault handling. Its modules are installed alongside the entry point.

| Module in gl63_control | Responsibility |
|---|---|
| profiles.py | Built-in definitions, curve validation and trial durations. The editor receives independent copies. |
| policies.py | Quiet timing, fan stop, rotation checks and calibration decisions. |
| transitions.py | Rechecks and readback for Quiet, experimental cooldowns and calibration steps. |
| sensors.py | EC readings, temperature rechecks and agreement between tachometer readings. |
| hardware.py | Model checks, restricted writes, readback, Intel Turbo and package power. |
| recovery.py | Journal updates, verification of original fan settings and conditional Turbo restoration. |

A failed Quiet transition records a specific known reason in Fan events. Unrecognised errors use a generic event. The final helper error goes to stderr, separately from the JSON replies.

Run `/usr/bin/python3 -m unittest -q` and `./check_package.sh` from the repository root. The latter builds and extracts the package in a temporary directory, checks installed files and exercises the packaged simulator. It never requests live control.

A published GitHub Release must use the exact tag `v<version>` from `version.py`. The workflow tests the tagged source and uploads the package and checksum without overwriting existing assets. To verify a download, place both files in the same directory and run `sha256sum -c gl63-fans_0.6.4_all.deb.sha256`, adjusting the version for other releases.
