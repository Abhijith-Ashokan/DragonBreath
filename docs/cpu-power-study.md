# CPU power and the GL63 fan

**Decision.** Keep Quiet's existing Turbo option and cooling protections.
Try a reversible desktop power-profile comparison before considering a CPU
frequency cap. The exports show two distinct questions: what precedes a
rise to 40%, and what lets a fan already at 40% slow down? The evidence
for reducing power is much stronger for preventing rises than for
resolving a persistent 40% output. Neither effect has been measured in a
controlled profile comparison.

## Measurements

The audit used eleven historical sessions, including two timed tests.
Only compare segments with known settings. The detailed comparisons below
use two December applied Balanced runs and three January Quiet runs, all
on AC with the desktop set to Balanced. Raw recordings are private.
DragonBreath's fan profile and the desktop power profile are separate.

### Rises during the two December Balanced runs

Turbo was permitted. Select adjacent readings with the minimum and EC
output both at 31% on the source row. Compare the source measurements
against the EC output on the next row.

| Next EC output | Pairs | Median package power | Median highest reported frequency | Source EC at least 50 °C |
| --- | ---: | ---: | ---: | ---: |
| 31% | 3,534 | 2.45 W | 1,258 MHz | 0 |
| 40% | 15 | 21.90 W | 3,902 MHz | 15 |

These were two continuous recordings. Neighboring readings are correlated.
Power values overlap. The minimum observed at a rise was 12.5 W, while
one hold was measured at 40.2 W. A reported frequency as low as 801 MHz
also occurred at a rise. Neither watts nor MHz is a reliable trigger on
its own. The EC temperature is the direct input in the
[step model](fan-hysteresis.md). A power burst could already be over at
the instant a clock speed is sampled.

### Why the January fan stayed high

Across 2,516 January readings the EC CPU sensor never reached 50 °C.
Turbo was disabled and the fan was already near 2,400 RPM at the start
of all three recordings. These runs supply no evidence of a fresh
50 °C crossing. They test release of the existing step.

| Quiet recording | First-minute mean | First-minute peak frequency | EC CPU range | First 40% → 31% |
| --- | ---: | ---: | ---: | --- |
| Fan stop | 3.49 W | 2,202 MHz | 41–46 °C | Zero minimum throughout |
| Continuous A | 1.69 W | 2,202 MHz | 41–44 °C | None in 550 s |
| Continuous B | 1.65 W | 2,202 MHz | 40–47 °C | 39.267 s |

The first minute includes time after B's release. Before that release,
the last 30 valid consecutive readings averaged 1.510 W. In A a 30-reading
window averaged only 1.487 W while the output stayed high. B's lowest
such mean was 1.423 W. A low reading or a brief period below 1.5 W
does not guarantee a release. The small differences are not a power
target. Prior cooling, other heat sources and actual room temperature
were uncontrolled. The logs do not measure UI latency or ambient
temperature. The December runs used different workloads and settings,
so their differences cannot be attributed to Turbo alone.

## Reproduce or collect a snapshot

From the research checkout, run as a regular user with Python 3.10+.

```sh
python3 -I audit_cpu_power.py --snapshot
python3 -I audit_cpu_power.py /path/to/DragonBreath-*.csv
python3 -m unittest discover -s tests -p 'test_cpu_power_audit.py'
```

The script uses the Python standard library. CSV analysis does not
inspect the host. The optional snapshot reads only CPU policy settings
on the machine running the command. No administrator access, EC device,
system setting changes, background service or network connection is used.
A question mark means a field is unavailable. Identical CPU policies
are grouped. The snapshot records the driver, governor, frequency bounds,
energy preferences and Intel P-state controls. The snapshot cannot recover
historic settings from a different machine.

The CSV report groups by run kind, fan profile, power source, desktop
profile and Turbo permission (1 allowed, 0 disabled). Gaps over 1.5 s,
nonconsecutive samples, time reversals, setting changes and session
boundaries interrupt comparisons. The first row of each segment is omitted
from the power statistics to avoid counting a prior interval. Missing
power readings break rolling windows. The reported means are sample
means of interval power, not integrated energy. Thirty samples span
roughly 30 seconds. First-minute statistics require at least 60 s of
continuous data. Use one copy of each export. Do not include both an
original and an annotated copy.

[PackagePower](../gl63_control/hardware.py) estimates watts from package
energy differences. The [frequency field](../desktop/power_status.py)
takes the maximum reported scaling frequency across CPU policies. It
does not measure all-core utilization or instantaneous package power.
See the kernel documentation on [power capping](https://docs.kernel.org/power/powercap/powercap.html)
and [CPUFreq](https://docs.kernel.org/admin-guide/pm/cpufreq.html).

## Compare the least intrusive controls first

1. Keep the same charger, room, desk surface, screen brightness, browser
   tabs and workload. Use Continuous Quiet with Turbo disabled. Check
   that no DragonBreath automatic rule will change the fan profile during
   the experiment. Leave all thermal protections in place.
2. Use the desktop's Balanced and Power Saver choices if available.
   Keep a single recording running to avoid restarting the fan. First
   compare five minutes of each, then reverse the order in another
   session if the first result looks promising. Repeat the same short
   idle interval and the same browsing task in each block. Save a
   snapshot in each mode and note any typing, scrolling or tab-switch
   delay. Restore the initial desktop setting afterwards.
3. Check that the exported rows actually show the profile change, the
   same AC source and unchanged Turbo permission. A changed driver,
   policy or power source can confound the comparison. If the app's
   fan profile changes, compare only matching portions. If no desktop
   profile is detected, use separate exports and keep the snapshots.
4. Compare releases only when both blocks start at 40% with a 31%
   minimum and similar CPU temperatures. A block that starts at 31%
   cannot demonstrate a release. Separately compare new 31% → 40%
   rises during similar work and time at or above 50 °C. Match the
   starting state and repeat before drawing conclusions. Do not add
   artificial stress to provoke an event.
5. If Power Saver consistently helps without a noticeable performance
   cost, use that existing profile for light work. If both modes stay
   above 40 °C, or neither produces a rise, the corresponding question
   remains open. There is no evidence here to justify a global cap.

On systems using the referenced [power-profiles-daemon Intel driver](https://upower.pages.freedesktop.org/power-profiles-daemon/coverage/daemon/index.ppd-driver-intel-pstate.c.418d5fe2195b5deb30b922ccad0d724f.html),
the energy preference can differ between Balanced on AC and Power Saver.
Check the active settings locally. A desktop profile can affect several
subsystems. [Intel P-state](https://docs.kernel.org/admin-guide/pm/intel_pstate.html)
also exposes Turbo permission and, on some configurations, performance
bounds. An energy preference, a Turbo restriction and a hard limit are
different interventions. A hard cap could delay interactive work and
does not guarantee lower energy per task. No such limit was applied.
