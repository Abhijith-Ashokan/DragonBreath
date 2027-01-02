# GL63 fan return temperatures in 16P6EMS1.104

**Current finding.** In a ten-minute standalone trial, the CPU fan settled at 1,859 RPM with a 31% idle request, a 7 °C first margin and Turbo disabled. The CPU stayed below the 50 °C rise. This demonstrates a sustained quiet interval. Repeated returns after heat bursts and recovery on physical interruption remain open questions. See the [app option and recovery limits](guide.md#earlier-return-at-43-c).

| Standalone observation | Observed time | Settled median | 31% → 40% | Outcome |
|---|---:|---:|---:|---|
| Steady | 83.0 s | 1,859 RPM | 1 | Stopped on 57 °C sample |
| Browsing | 94.9 s | 1,856 RPM | 0 | Stopped on 61 °C sample |
| Browsing with Turbo disabled | 599.6 s | 1,859 RPM | 0 | Completed |

These are operator-reported summaries. The CPU cutoff was 55 °C. Rejected samples are outside each valid interval. The last two trials used the same script (SHA-256 `37c8c38d699d4737d6af179aa9501fd8232e9b010eba0673fd314a61e27f264f`). Only the final run explicitly disabled and restored Turbo. The workloads were not controlled. The final run had 600 samples, CPU 42–49 °C, GPU 41–42 °C, a 40% control median of 2,378 RPM and 597.6 s continuously at 31%. After 90 seconds no sample reached 2,200 RPM. The operator reported little audible noise and no perceived slowdown. All three trials reported explicit restoration.

## Stock behavior

The first CPU fan step has a **10 °C** margin. Each higher step has
an **8 °C** margin. The normal selector advances at or above the rising
threshold. It retreats at or below the threshold minus its margin.
It changes one level per decision. The requested duty comes from the
selected speed entry. RPM can take time to follow.

| Stock step | Rise at or above | Margin | Return at or below |
| --- | ---: | ---: | ---: |
| Idle ↔ 40% | 50 °C | 10 °C | 40 °C |
| 40% ↔ 47% | 57 °C | 8 °C | 49 °C |
| 47% ↔ 54% | 64 °C | 8 °C | 56 °C |
| 54% ↔ 61% | 71 °C | 8 °C | 63 °C |
| 61% ↔ 68% | 78 °C | 8 °C | 70 °C |
| 68% ↔ 75% | 85 °C | 8 °C | 77 °C |

Idle is 0% in the stock CPU table. With Continuous Quiet settled at a
31% minimum it is 31%. A software minimum can also mask a lower level.
The CPU fan uses the GPU temperature if it exceeds **both** 55 °C and
the CPU temperature. Thus a GPU at 56 °C can prevent a return to idle
even if the CPU reaches 40 °C. The GPU peaked at 43 °C in the latest
4,285-row recording, so this condition did not explain that run.

**Scope.** These results are from a bounded offline trace of the stock
image, cross-checked against recordings and public EC snapshots. They
apply to the normal path under the tested inputs. They do not establish
a host-supported setting, permission to write, persistence, reset
behaviour, or safety under changes. The verifier performs no hardware
I/O, flashing or live configuration. The verifier is independent of the experimental control path.
See the [attended cooling trial](#attended-cooling-trial) for the
physical response at 43 °C.

## Source and reproducibility

The [MSI archive for MS-16P6](https://download.msi.com/archive/frm_exe/nb/16P6EMS1.104.zip)
contains release notes for the GL63 8RC, GL63 8RD and GP63 8RD. The notes
identify version 16P6EMS1.104, dated 2018-07-06. The 131,072-byte image
contains that version at file offset 0x9010 and has additive checksum
0xEA8C modulo 65536, matching the notes. Hashes identify the files used
here. They are not digital signatures.

| File | SHA-256 |
| --- | --- |
| MSI ZIP | `d54ff4fcaf44bb4f9a2454273c29126f75386cce12eb03d3ea1a154b058137a5` |
| Image inside ZIP | `1897b30244adcdb444acbc002c3f05ca72f960fac6ff8c639f28b94879b9e53d` |

Use Python 3.10+ in the research checkout with a separately obtained
copy of the original ZIP or image. No firmware, vendor tools or user
recordings are included. Do not run any program from the archive.

```sh
python3 verify_fan_hysteresis.py /path/to/16P6EMS1.104.zip
python3 verify_fan_hysteresis.py /path/to/16P6EMS1.104.zip --csv /path/to/recording.csv
DRAGONBREATH_TEST_ROM=/path/to/16P6EMS1.104.zip python3 -m unittest discover -s tests -p 'test_*hysteresis*.py'
```

The [verifier](../verify_fan_hysteresis.py) reads the exact pinned image
as data and interprets a limited set of 8051 instructions with private
Python memory. It rejects other images, unknown instructions and
unexpected paths. Ten tests require the external image and skip when
the environment variable is absent.

## How the table was identified

A repeated number in an EC dump is weak evidence. The table loader,
level comparison and resulting duty must agree. The following addresses
describe this exact image only.

1. The traced initialization path at file offset 0x151EF uses the stock
   CPU data at 0xF800. It copies six rise values, seven speeds and six
   margins into distinct data ranges. The margins originate at 0xF814.
   The Advanced-mode case bypasses this loader, so the simulation seeds
   the tables before testing Advanced mode. This local observation gives
   no guarantee about other routines or later reinitialization.
2. The CPU selector at file offset 0x14C6B reads the temperature inputs and
   a one-based thermal level. At the falling edge it reads the matching
   margin from the CPU data range 0xF47A–0xF47F. The comparison is
   equivalent to selected temperature + margin ≤ rising threshold.
   After selecting the level it looks up duty independently. The trace
   stops at 0x14D71 before separate protection logic.
3. The six bytes at EC offsets 0x7A–0x7F are **0A 08 08 08 08 08** in
   [a GL63 8RC dump](https://github.com/MControlSuite/msi-ec/issues/757)
   and [a GL63 8RD dump](https://github.com/MControlSuite/msi-ec/issues/557)
   with the same firmware. The CPU rise and speed arrays agree as well.
   These are third-party captures, not a read of the laptop under test.
4. The analogous GPU path uses a separate table. The tested GPU margins
   are 10, 7, 7, 7, 7, 7 °C. The independent GPU fan return temperatures
   are 45, 53, 58, 63, 68, 73 °C with the GPU path enabled. This is
   separate from GPU input to the CPU fan.

The trace checked 5,376 CPU decisions across seven levels, 128 input
values, three CPU/GPU combinations and two idle duties. It also checked
six mixed-input cases and 896 GPU decisions. In an additional 120
sensitivity checks the verifier increased a single margin by one degree
in disposable simulated memory. The associated falling boundary moved
by one degree. The other falling boundaries and corresponding rising
boundary stayed fixed. The image itself was unchanged.

## Cross-check with recordings

The direct trace consumes each observed temperature pair and logged
minimum, then predicts the next EC output. It keeps all consistent hidden
levels and conditions them on the next output only after scoring.
Initial states can be ambiguous. Gaps and unsupported readings interrupt
the comparison. This tests alignment and consistency, not the exact
firmware scheduler or the entirety of the EC.

Across 11 sessions, replacing the short and intermediate exports of the
last session with the final one, there were 12,920 unique output matches,
three ambiguous matches, two startup misses and five excluded pairs.
Repeated samples are correlated. No physical fan response above the
observed temperature range was established by these tests.

In the final run sample 3797 reached 50 °C and sample 3798 showed 40%
despite a 31% minimum. The CPU subsequently stayed at 43–49 °C for the
rest of the capture. There was no return to 40 °C. Across this file
alone the direct trace gave 4,282 unique matches, one ambiguous match,
no misses and one excluded gap.

**Counterfactual only.** After the rise, the recorded trace first
reached 45 °C after 217.2 seconds, 44 °C after 240.2 seconds and 43 °C
after 282.3 seconds. It never reached 42 °C. These are first crossings
in the unchanged trace. Different airflow would change later temperatures
and could increase cycling. These numbers are not proposed settings.

## Can the original margin be recovered?

**The laptop's read-only check returned 10, 8, 8, 8, 8, 8 at 0x7A–0x7F.**
This establishes the six values at one instant. The verifier below changes only
simulated memory. A [separate hardware check](#one-shot-hardware-check)
tested temporary readback and explicit restoration.

The [recovery verifier](../verify_margin_recovery.py) checks this exact
image. Run it with an independently obtained archive as above.

```sh
python3 verify_margin_recovery.py /path/to/16P6EMS1.104.zip
DRAGONBREATH_TEST_ROM=/path/to/16P6EMS1.104.zip python3 -m unittest discover -s tests -p 'test_margin_recovery.py'
```

The [Linux ACPI EC driver](https://github.com/torvalds/linux/blob/master/drivers/acpi/ec.c)
identifies 0x80 and 0x81 as the read and write commands. The offline
trace starts with a decoded command and staged data. It follows the
payload handling at file offset 0x13D4E, including the two phases of
the write path, common routine at 0xDCC7 and mapped store at 0x53EF.
It checks the trampoline target at 0x11429 and models its bank transfer.
It assumes the side call at 0x3DEE preserves transaction state. It
excludes transport, timing, interrupts and the rest of the scheduler.
For readback it follows the lookup at 0xE2F0 through the result in
simulated RAM, stopping before the response is sent to the host.

With an initially empty event queue, the store changed only the
requested entry on the simulated 0xF4 page. The event consumer at
0x4EEB drained the single event for either the margin or mode without
reloading the table. The following results apply to that bounded path.

| Simulated action | First CPU margin |
| --- | ---: |
| Primary initialization, then Advanced | 10 °C |
| Substitute a first margin of 6 or 7 °C | 6 or 7 °C |
| Switch to Automatic and process its event | **Still 6 or 7 °C** |
| Explicitly restore the original margin in either mode and read the six bytes | 10 °C |
| Invoke either traced table loader separately in Automatic | 10 °C |

Both table loaders bypassed the trial in Advanced. A second CPU loader
at 0x163C4 can select either 0xF800 or 0xF840. The verifier supplies
both outcomes of the external selector call. The latter table has
rises 50, 56, 62, 68, 74, 80 and margins 10, 7, 7, 7, 7, 7 °C.
The trigger for this table on the actual laptop is unconfirmed.
Invoking a loader can change other entries too. A mode switch alone
cannot be relied upon to restore the original table.

For each trial the verifier compared 5,376 pairs of stock and modified
decisions from identical initial levels, temperatures and idle duties.
Only returns from level two to level one changed, at 41–44 °C for a
6 °C margin or 41–43 °C for 7 °C. The first rise stayed at 50 °C.
Later decisions can differ because the starting level can change.

## Trade-off between earlier return and repeated rises

[Compare margins](../compare_fan_margins.py) using one final export
per applied session, with no timed tests. Duplicate session starts are
rejected. These commands need no firmware or administrative privileges.

```sh
python3 compare_fan_margins.py /path/to/recording.csv
python3 -m unittest discover -s tests -p 'test_margin_recovery.py'
```

The comparison holds the temperatures and software minimums fixed.
It uses adjacent pairs up to 1.5 seconds apart with a 31% minimum on
both rows, a source duty of 31 or 40%, a GPU reading and a selected
temperature below 57 °C. Each continuous segment starts at the observed
duty. Later predictions use their own prior state. The stock case
matched all 9,041 eligible outputs across six December and three January
applied sessions. The January zero-minimum session contributed no
eligible pairs. This comparison says nothing about fan-stop cycling.

| First margin | Return | December rises to 40% in 4,216 pairs | January rises in 4,825 pairs | First qualifying temperature after latest rise |
| ---: | ---: | ---: | ---: | ---: |
| 10 °C | 40 °C | 17 | 1 | None within 487.5 s |
| 8 °C | 42 °C | 18 | 1 | None within 487.5 s |
| 7 °C | 43 °C | 18 | 1 | 282.3 s |
| 6 °C | 44 °C | 21 | 1 | 240.2 s |
| 5 °C | 45 °C | 22 | 1 | 217.2 s |

These are changes in requested duty. The count does not measure audible
fan cycles. On the last trace the next predicted 31% sample with a 7 °C
margin came 283.3 seconds after the 40% request, leaving about 204
seconds to the end. With 6 °C it came after 241.2 seconds. The recorded
temperature reached 43 °C in just 24 samples during the final high-duty
interval. A slightly warmer run could miss that boundary completely.
For a low-cycling experiment, 7 °C is the leading candidate. The
6 °C case remains a useful comparison. Different cooling would affect
later temperatures. The short physical trial below addresses a single
return at 7 °C. The later ten-minute trial above evaluated 7 °C at light load.

## Recovery limits

[MSI's user guide](https://www.msi.com/faq/2155) describes adjusting
speeds by temperature range. It does not establish a supported margin
control. The general [hardware layer](../gl63_control/hardware.py) allowlist still excludes all margins. The opt-in path permits a separate, journaled first CPU margin change between 10 and 7 °C only.

A readback probe and a separate cooling trial both reported normal
restoration. Persistence, sleep, power loss and physical recovery
after interruption remain untested. Automatic mode alone is an inadequate recovery check.
The isolated research scripts have no live write path.

## Rehearsing an interruption

The [process rehearsal](../rehearse_margin_recovery.py) runs without
privileges on Linux. Its only mutable state is in a temporary directory.
It uses the same pinned image and bounded trace as the margin verifier.

```sh
python3 rehearse_margin_recovery.py /path/to/16P6EMS1.104.zip
DRAGONBREATH_TEST_ROM=/path/to/16P6EMS1.104.zip python3 -m unittest discover -s tests -p 'test_margin_interruptions.py'
```

A parent process supervises separate trial and recovery children. The
trial saves an intent record before changing the simulated mode and
first margin. The recovery child checks the record and both fan tables,
restores the original margin before the mode if necessary, verifies
both tables and the simulated gate, then clears the record. The normal
case and eight trial and nine recovery SIGKILL checkpoints all returned
to the original configuration. Recovery after a killed recovery child
requires the surviving parent to start a replacement.

The [fault tests](../tests/test_margin_interruptions.py) also cover
an unexpected table, missing or malformed record, pending recovery,
and a trial margin still present in Automatic. Unknown settings or
records stop the model without guessing a repair. The model assumes
exclusive ownership of a private gate. Real EC write support is shared.
The rehearsal does not cover a dead supervisor, power loss, hung kernel
I/O, concurrent access or an interrupted transaction inside the EC.

In 0.6.4 the [restore routine](../gl63_control/recovery.py) recognizes a versioned Quiet journal. Older versions lack this recovery path. The [controller tests](../tests/test_quiet_return.py) use private files to interrupt writes and restart recovery without a device.

## Read-only baseline before considering any physical experiment

Quit DragonBreath including its tray process and close other EC tools.
This optional check opens only existing files for reading. It takes the
existing DragonBreath lock and refuses a pending recovery or enabled
write support. A missing file stops the check. Do not enable writes or
delete a recovery record to get past a failed check.

```sh
sudo bash -eu -c '
d=/var/lib/gl63-fans
exec 9<"$d/lock"
flock -n 9 || { echo "DragonBreath busy"; exit 1; }
test ! -e "$d/restore.json" || { echo "Recovery pending"; exit 1; }
cat /sys/class/dmi/id/{product_name,board_name}
ec=/sys/kernel/debug/ec/ec0/io
for i in 1 2; do
  grep -qx N /sys/module/ec_sys/parameters/write_support || { echo "Check write gate"; exit 1; }
  od -An -tc -j160 -N12 "$ec"
  for range in 244:1 152:1 106:6 114:7 122:6 130:6 138:7 146:6; do
    od -An -tu1 -j"${range%:*}" -N"${range#*:}" "$ec"
  done
  sleep 1
done'
```

Read the two groups as firmware, mode, boost flags, CPU rises, speeds
and margins, then GPU rises, speeds and margins. Check that both groups
are complete and match one another. The expected machine is GL63 8RC
on MS-16P6 with 16P6EMS1.104, Automatic mode 12 and the high bit of
the boost flags clear. A match establishes only the observed baseline.

### Observed baseline and flags

Both read-only snapshots on the GL63 8RC, MS-16P6, 16P6EMS1.104
matched. The lock, pending-record and write-gate checks passed. Mode
was 12 (Automatic), flags were 6 (0x06), and both fan tables matched
the primary initialization path. The Cooler Boost mask 0x80 was clear.
The complete 40 numeric values from each check are represented by
`OBSERVED` in the process rehearsal. This is a fixture for this machine.

The initialization block at file offsets 0x1530F–0x1533B updates two
bits of the flags byte. It sets bit 1 for a nonzero value at 0xF470
and bit 2 for a nonzero value at 0xF479, clearing each bit otherwise.
The primary loader in this simulation produces 100 and 95 at those
locations. These two inputs were inferred from the trace, not sampled
by the baseline command. With other flag bits clear the result is 6.
The simulation checks all 256 initial flag values against four input
combinations, preserving every other bit.

The recovery rehearsal now compares the full flags byte alongside mode
and tables. A changed flags byte stops the rehearsal with the record
intact. It never writes back an assumed value for an unrelated flag.
A real controller might change flags independently. This is why the
fixture cannot establish safe physical rollback.

## One-shot hardware check

**PASS for temporary readback and explicit restoration on one GL63 8RC.**
The operator reported the following results from a separate, attended
probe on MS-16P6 with EC 16P6EMS1.104. Both baseline checks passed.
The probe kept Automatic mode active and targeted only the first
CPU margin. It requested no change to the fan speeds or thresholds.

| Observation | Result |
| --- | --- |
| Original, immediate trial and restored first margin | 10 → 7 → 10 °C |
| Final configuration checks | All three matched the original mode, flags and both fan tables |
| Final mode and flags | Automatic (12), flags 6, Cooler Boost off |
| Final kernel write support and probe journal | Disabled, journal cleared |

The probe required explicit restoration and observed no interruption.
There was no deliberate hold at 7 °C. The run did not measure whether
the selector consumed the trial value or the fan slowed down. There is
no active 7 °C profile from this test.

### Distinguishing a changed return temperature

An offline Advanced-mode trace with GPU at 41 °C and CPU inputs
50, 46, 44, 43, 42, 41, 40 °C gave the following first-step requests
from an initial idle level with a 31% minimum.

| First margin | 50 °C | 46 °C | 44 °C | 43 °C | 42 °C | 41 °C | 40 °C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 °C | 40% | 40% | 40% | 40% | 40% | 40% | 31% |
| 7 °C | 40% | 40% | 40% | 31% | 31% | 31% | 31% |

A direct jump from 44 to 40 °C cannot distinguish the two margins.
The Automatic-mode readback alone cannot validate Quiet.

## Attended cooling trial

**One physical return to 31% was observed at 43 °C.** On the same
GL63 8RC, the CPU fan was already running near 2,400 RPM. A separate
timed trial selected Advanced mode and set a 31% idle entry before
comparing the two margins. The GPU stayed at 41 °C. The 31% entry
was unchanged during the comparison. The trial did not exercise the
application's full Quiet policy.

| Elapsed seconds | First margin | EC CPU | CPU request | Measured CPU RPM |
| --- | ---: | ---: | ---: | ---: |
| 0.13–3.64 | 10 °C | 43–44 °C | 40% | 2,390 median over five readings |
| 3.70 | 7 °C | 43 °C | 40% | 2,426 |
| 4.58 | 7 °C | 43 °C | 31% | 2,378 |
| 13.37–16.01 | 7 °C | 42–43 °C | 31% | 2,029 median over the last four readings |

The first 31% request appeared one sample after the first 7 °C reading.
The samples were 0.88 s apart. This interval is not a measurement of
firmware latency. The request remained at 31% across 14 consecutive
samples spanning 11.43 s. The two RPM medians differed by
361 RPM (15.1%). The last four readings were 2,078, 2,042, 2,016 and
1,991 RPM. Speed was still falling when the trial ended. The final
steady RPM and sound level were not measured.

The controller was already at 43 °C when the margin changed. This
confirms a release at that temperature in this run. To distinguish
an exact falling boundary, observe a hold at 44 °C followed by release
at 43 °C with 7 °C in effect throughout. A separate longer observation
would be needed to measure steady speed and repeated cycling.

Afterward the tool reported Automatic mode, flags 6, three successful
stock configuration checks and kernel write support disabled. The
experimental margin was temporary. No installed profile was changed.
