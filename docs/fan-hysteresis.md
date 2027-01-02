# GL63 CPU fan hysteresis at a 31% minimum

On one MSI GL63 8RC (MS-16P6, EC `16P6EMS1.104`, DragonBreath 0.6.3),
the reported CPU fan percentage depended on which cooling step was active.
At 42 °C the fan could stay near either 1,860 or 2,400 RPM. The following
rule reproduced the observed low-step changes in the available recordings.

| EC CPU temperature at sample i | Predicted EC percentage at sample i + 1 |
| --- | --- |
| 50–57 °C | 40% |
| 41–49 °C | Keep the previous percentage |
| 40 °C or cooler | 31% |

This is a model of sampled behaviour with a 31% minimum. The exact internal
algorithm, timing and thresholds remain unverified. It makes no prediction
about stopping the fan, higher steps, or other machines. No controller
settings, code paths, permissions or application defaults change here.

## Replay an export

Use Python 3 from the repository root. The simulator uses the standard
library and reads local CSVs without loading the controller or accessing
the EC. It requires neither administrator privileges nor GTK.

```sh
python3 replay_hysteresis.py --events --grid /path/to/DragonBreath-*.csv
python3 -m unittest discover -s tests -p 'test_hysteresis_replay.py' -v
```

Use one v0.6.3 applied-profile export per file. The tests use synthetic
sequences and aggregate boundary counts. Raw recordings stay private.
Each file is evaluated independently. A report with zero eligible pairs
provides no test of this model.

- **One-step** starts each prediction from the reported EC percentage.
- **Recursive** starts from the first eligible EC state and carries each
  prediction forward until a break. An error may persist across many samples.
- **Events** lists observed changes and one-step misses. The time and
  temperature belong to the source row. Compare the percentage on the next
  row before looking at RPM, which can take several seconds to settle.
- **Grid** varies both thresholds in whole degrees and checks temperature
  alignment on pairs with an adjacent prior sample. The later temperature
  is a retrospective timing check only.

### Which pairs count?

The source row must have `quiet_min_pct=31`, `ec_cpu_pct` of 31 or 40, and
`ec_cpu_c` at most 57. Use the EC sensor, not the Intel package sensor.
The target output is never used for selection, so an unexpected value still
counts as a miss. Both rows must be from the same applied Balanced, Quiet
Continuous or Quiet Fan stop session, one sample apart, with an elapsed
interval in (0, 1500] ms. The cutoff allows jitter around the observed
one-second cadence. Missing sequence numbers, time gaps and out-of-scope
source rows reset the simulation. Invalid required numeric fields fail
the file. Pairs with zero minimum on both rows are described separately.

The [helper](../controller.py) samples the EC before updating the Quiet
minimum. The [export](../desktop/diagnostics.py) records both values.
Their order explains why the first row showing a new minimum can still
show the previous EC percentage. One sample of separation is not a
measurement of the EC's internal processing time.

## Evidence

| Run | Samples | Eligible pairs | 31 → 40 | 40 → 31 | One-step / recursive errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| December, Balanced | 2,854 | 2,848 | 9 | 10 | 0 / 0 |
| January, Continuous A | 551 | 546 | 0 | 0 | 0 / 0 |
| January, Continuous B | 226 | 221 | 0 | 1 | 0 / 0 |
| Total | 3,631 | 3,615 | 9 | 11 | 0 / 0 |

Only **20** pairs changed state. The other 3,595 were holds. December
included one startup drop followed by nine complete cycles. All rises
came from that run with Turbo enabled. Both January runs used AC power,
the Balanced desktop power profile and Turbo disabled. The recordings
helped select the model and do not constitute an independent validation set.

In Continuous A, the minimum fell to 31% after 3.776 s. The EC stayed at
40% for the rest of the 550 s capture. The lowest CPU reading was 41 °C.
In Continuous B, the minimum fell to 31% at 3.275 s. The first 40 °C reading
was sample 40 at 38.272 s. Sample 41 at 39.267 s reported 31% and still
measured 2,402 RPM. By 53.284 s the fan reached 1,881 RPM. From sample 56
through 226 the median was 1,859 RPM, even as the CPU later reached 44 °C.
The separate calibration measured 1,852 RPM at 31%. A successful
calibration doesn't establish that calibration caused this release.

The January fan-stop recording had 1,739 samples, a minimum of 41 °C,
a zero requested floor and 40% EC output throughout. It cannot identify
the temperature at which the fan would stop. The software's 41 °C
cooldown only applies when releasing a running minimum. In that recording
the minimum was already zero.

### Sensitivity to one degree

One-step misses across all three 31% runs, with inclusive thresholds.

| Rise / return | 39 °C | 40 °C | 41 °C |
| --- | ---: | ---: | ---: |
| 49 °C | 6 | 2 | 153 |
| 50 °C | 4 | 0 | 151 |
| 51 °C | 7 | 3 | 154 |

Among samples starting at 31%, two readings of 49 °C held and three
readings of 50 °C rose. Starting at 40%, four readings of 40 °C fell and
151 readings of 41 °C held. These counts include repeated observations
during the same plateau. Moving the temperature input one sample earlier
or later gave 19 or 26 misses respectively, compared with zero at the
source row. Sampling phase, unobserved sensor readings and other thermal
inputs remain possible explanations.

## What the interfaces expose

- [MSI's fan settings guide](https://www.msi.com/faq/2155) describes model-dependent
  speed adjustment by temperature range. It gives no GL63-specific control
  for the separate return temperature.
- [msi-ec proposal 758](https://github.com/MControlSuite/msi-ec/pull/758)
  associates this firmware with CONF_G1_10. The reviewed
  [driver snapshot](https://github.com/MControlSuite/msi-ec/blob/92102fc149707bc918cd9935eb80aca65c8310d6/msi-ec.c)
  lists modes, boost and sensor mappings for that configuration. It does
  not establish an adjustable hysteresis interface or guarantee support
  for this firmware in an installed kernel.
- DragonBreath [checks the original temperature tables](../gl63_control/hardware.py).
  The [profile definitions](../gl63_control/profiles.py) keep the second
  CPU entry at 40% when the idle minimum becomes 31%. The
  [sensor reader](../gl63_control/sensors.py) reports the current EC
  percentage separately from curve readback. A verified curve update
  can coexist with an unchanged active step.

No documented, independently verified way to change just the return
threshold or force the lower step emerged from this review. This does
not establish that the firmware hardcodes it. Rewriting the same minimum,
lowering the second step or changing the temperature table would not be
justified by these data. Leave the existing cooling and recovery checks intact.

## Next validation

Freeze the 50/40 model before the next recording. Replay a fresh Continuous
Quiet session with ordinary changes in workload. A new rise and return
with the minimum remaining at 31% would test both directions outside the
original data. Inspect every miss, the surrounding samples, and any floor
or profile change before revising the model. Record separately if there
are no crossings. A future fan-stop test needs an already running fan,
a zero minimum and observations at or below 40 °C. Keep that outcome
separate from 40 → 31. No stress test or firmware change is required.
