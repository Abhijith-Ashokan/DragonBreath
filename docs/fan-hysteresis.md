# GL63 CPU fan hysteresis

**Firmware follow-up.** The [stock image trace](gl63-firmware-fan-tables.md)
resolves the first three return thresholds to 40, 49 and 56 °C. Earlier
recording-only results below use the original 226-row January B extract.
The image study uses the final 4,285-row export instead.

See [extended replay through 54%](#extended-replay-through-54) for higher steps, zero-minimum events and timed tests.

## Original model at a 31% minimum

On one MSI GL63 8RC (MS-16P6, EC `16P6EMS1.104`, DragonBreath 0.6.3),
the reported CPU fan percentage depended on which cooling step was active.
At 42 °C the fan could stay near either 1,860 or 2,400 RPM. The following
rule reproduced the observed low-step changes in the available recordings.

| EC CPU temperature at sample i | Predicted EC percentage at sample i + 1 |
| --- | --- |
| 50–57 °C | 40% |
| 41–49 °C | Keep the previous percentage |
| 40 °C or cooler | 31% |

This is a model of sampled behaviour with a 31% minimum. This initial fit alone
could not identify the internal algorithm or timing. It makes no prediction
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

## Extended replay through 54%

Run the extended model on one exported session per CSV. Applied runs and
timed tests are reported separately. The original two-state replay is still
the default, including its original handling of 57 °C.

```sh
python3 replay_hysteresis.py --steps --events /path/to/DragonBreath-*.csv
python3 replay_hysteresis.py --steps --returns 40 47 54 /path/to/DragonBreath-*.csv
```

**Main finding.** In applied sessions the EC rose from 40% to 47% twice
at 57 °C while the requested minimum stayed at 31%. The reverse change
occurred at 46 °C and 48 °C with a steady minimum of 31% and 40% respectively.
A universal 10 °C gap would miss the latter change. A single observed drop
at 48 °C does not identify the exact return threshold.

### Model and isolation of software timing

The model uses only the observed EC percentage, source temperature and
source minimum. It never runs DragonBreath's startup or cooldown timers.
First, advance or retreat one visible curve level per sample, treating
0% and 31% as the same idle level. Then apply the logged minimum to that
level. A floor increase may therefore skip levels. This approximation
cannot reconstruct a hidden EC state when several entries have the same
value. The algorithm predicts the next reported percentage, not RPM.

| Current level | Rise at or above | Return at or below, stock | Evidence for the return |
| --- | --- | --- | --- |
| Idle | 50 °C | — | 17 rises from 31% and two from 0% in steady applied data |
| 40% | 57 °C | 40 °C | 22 drops, 2,443 holds above the minimum in steady applied data |
| 47% | 64 °C | 49 °C | 2 drops, 29 holds above the minimum in steady applied data |
| 54% | Outside model | 56 °C | Only a timed test supplied 1 drop and 4 holds above the minimum |

The rise candidates come from the [stored CPU table](../gl63_control/profiles.py).
The default returns now follow the verified stock image. When available,
the extended replay uses the hotter GPU input if it exceeds 55 °C.
Without a GPU reading it falls back to the CPU sensor. All source
temperatures of 71 °C or higher and unsupported source outputs or floors
are excluded. Unexpected target outputs still count as errors. No data
here establish behaviour beyond 54%. The hottest captured reading was
67 °C. The extended run keeps the same session, sequence and time checks
as the original replay. Four pairs crossed gaps and were excluded.

For a source row i, classify a pair after making the prediction.

- **start** means the preceding row is missing or separated by a gap.
- **changed** means the minimum differed anywhere across i−1, i and i+1.
  This includes changes logged on the target row, even though those may
  have happened after the EC reading.
- **pending** means the three minima agree but the source EC output is
  still below that minimum. One applied startup change and one timed
  startup change fall here.
- **steady** means the remaining pairs. This reduces the influence of
  software updates. It cannot exclude delayed effects or hidden inputs.

To bound the return temperature, use only steady pairs where the source
output exceeds the minimum and the target is a supported value at or
above the minimum. An inclusive integer threshold must be at least the
hottest observed drop and below the coolest hold. The data support
**40 °C** for 40% → idle and **48–50 °C** for 47% → 40%. The latter
held as low as 51 °C. For 54% → 47% the one timed cycle dropped at
49 °C and held as low as 57 °C, leaving **49–56 °C** compatible.
These are conditional bounds under the model. Sampling and hidden state
can change them. The original 48 and 55 °C examples fit the recordings too.
Use --returns 40 48 55 to reproduce those earlier assumptions.

### Results and exceptions

Nine applied recordings and two timed Balanced tests from December and
January were replayed, including older app versions. This is an exploratory
fit on one laptop. The original and extended scores use different scopes.

| Sessions | Group | Pairs | EC changes | One-step errors | Recursive errors |
| --- | --- | ---: | ---: | ---: | ---: |
| Applied | Steady | 8,594 | 45 | 0 | 0 |
| Applied | Changed | 80 | 33 | 0 | 0 |
| Applied | Start | 13 | 1 | 1 | 1 |
| Applied | Pending | 1 | 1 | 0 | 0 |
| Timed | Steady | 168 | 9 | 0 | 1 |
| Timed | Changed | 8 | 5 | 1 | 1 |
| Timed | Start | 2 | 1 | 1 | 1 |
| Timed | Pending | 1 | 1 | 0 | 0 |

Two Balanced starts still reported 0% at the second sample despite a
40% minimum. Both reached 40% at sample three. In one timed test the
minimum fell from 40% to 31% at 46 °C and the EC followed at the next
sample. The model predicted 40%. This error propagated for one additional
sample in recursive replay. A change in the software minimum can therefore
coincide with a drop above the estimated 40 °C return boundary.

The earlier two-state model missed three transitions at 57 °C in the
five older applied exports (1,384 eligible pairs). All three were
40% → 47%. Two were steady and one coincided with a minimum change.
The extended model reproduced all three. It also reproduced one 40% → 0%
change at 40 °C with a steady zero minimum. This was a short EC pulse.
RPM rose after the EC percentage returned to zero, so the event cannot
establish that a continuously running fan will stop at 40 °C.

### Next observations

The most informative future samples would start at 47% with the minimum
unchanged below 47% and the CPU at 49–50 °C. For the 54% step, look for
50–56 °C with the minimum below 54%. Use ordinary sessions and check
individual events before adjusting any hypothesis. Repeatedly requesting
31% cannot be assumed to select the idle step. Keep live limits unchanged.

## Can Quiet release an active 40% step?

**Decision: keep the current curve and temperature protections.** I found
no verified command that moves this GL63 to the idle step while the EC is
holding the 40% thermal step. A different minimum can change the visible
output if the EC is already on the idle step. These two situations can
look identical during startup.

### What a minimum can change

[Quiet](../gl63_control/profiles.py) overlays a minimum on each stock
speed. The first three entries therefore have these values.

| Minimum | Idle | First running step | Next step |
| --- | ---: | ---: | ---: |
| 0% | 0% | 40% | 47% |
| 31% | 31% | 40% | 47% |
| 40% | 40% | 40% | 47% |

At 41–49 °C, the replay holds the current low thermal step. If the EC
is on the 40% step, none of these minima changes its output. If the EC
has cooled into idle while the minimum is 40%, lowering the minimum to
31% can expose that idle step immediately. Lowering the second curve
entry would change cooling throughout its range, including on the way up
under load. DragonBreath's profile validation rejects it.

[The helper](../gl63_control/transitions.py) skips unchanged curves and
[checks the original breakpoints](../gl63_control/hardware.py). The
active percentage is a reading. The reviewed interfaces above provide
no verified step selector. Calibration varies the idle entry. Its success
does not establish a reliable reset procedure. Do not infer that toggling
modes, rewriting a table or changing a temperature breakpoint is safe.

### Test the hidden-step hypothesis

```sh
python3 audit_fan_steps.py --events /path/to/DragonBreath-*.csv
python3 -m unittest discover -s tests -p 'test_fan_step_audit.py'
```

The audit advances candidate thermal steps with the extended model's rise
and stock return thresholds, then applies the logged minimum. It uses
no controller imports or hardware access. At a new segment it allows
each stock level from idle through the visible output. Before reading
the next output it records all possible predictions. After scoring, it
retains only levels compatible with that observation. A mismatch, gap or
unsupported source resets the candidates. This is a conditional one-step
check. The internal step is unobserved, and one unique predicted percentage
can still correspond to multiple internal steps.

| Sessions | Unique matching outputs | Ambiguous matches | Misses | Original visible model misses |
| --- | ---: | ---: | ---: | ---: |
| Nine applied runs | 8,684 | 3 | 1 | 1 |
| Two timed tests | 178 | 0 | 1 | 2 |

Both misses occurred at startup. The three ambiguous matches are kept out
of the unique count. Four nonadjacent pairs were excluded. These rows are
correlated and the same data helped develop both hypotheses. The hidden
model explains one extra event while admitting ambiguity elsewhere.

In that timed test, the EC CPU sensor reported 40 °C twice with a 40%
minimum. At the next sample the CPU read 46 °C and the minimum fell to
31%. The following output was 31%. A hidden idle step can account for
the observation without requiring a 46 °C release threshold.

### Observed releases and practical implications

Count a release when the logged minimum falls from 40% to 31% while
the EC still reports 40%. Look for a CPU reading at or below 40 °C
up to and including that row, since the most recent reading of 50 °C
or above or the start of the continuous segment. Score the next output.

| Recent cooling observed | Next output 31% | Next output 40% |
| --- | ---: | ---: |
| Yes | 8 | 0 |
| No | 0 | 2 |

Seven of the eight immediate drops already read 40 °C or less at release.
Only one tests the proposed hidden state above 40 °C. Both non-drops
were January Continuous runs at 41 °C. A new release above 40 °C after
prior cooling would be especially informative.

In the January captures, 40% output persisted for 1,739.262 seconds
with a zero minimum and 546.498 seconds with a 31% minimum while the
temperature stayed in 41–49 °C. Those intervals are measured between
adjacent samples with the same lower minimum and 40% at both ends.
They are lower bounds when recording ended during the hold.

A low-impact next check is to leave Continuous Quiet applied during a
natural idle interval, then resume the same light workload after a
recorded dip to 40 °C or below. Check for a return to 31% and whether
it lasts until the next 50 °C crossing. This avoids a new startup and
keeps automatic cooling available. No dip means the test is inconclusive.
A 31% output can take several seconds to produce a lower measured RPM.

The existing Turbo limit was already active in all three January runs.
Linux [intel_pstate documentation](https://docs.kernel.org/admin-guide/pm/intel_pstate.html)
describes separate CPU performance limits, which can cost responsiveness.
The captures do not show that further limiting performance will reach
40 °C. No CPU performance changes, fan writes or profile changes are
part of this audit.

See the [CPU power study](cpu-power-study.md) for the power and frequency
measurements, read-only policy snapshot and desktop profile comparison.
