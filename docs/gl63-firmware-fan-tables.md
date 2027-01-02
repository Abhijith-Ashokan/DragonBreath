# GL63 fan return temperatures in 16P6EMS1.104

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
I/O, flashing or live configuration. The application's write allowlist,
thermal checks, profiles and recovery behaviour are unchanged.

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
unexpected paths. Two tests require the external image and skip when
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

## What remains unknown

The firmware reads margins from memory, but that alone says nothing
about whether host changes would be accepted, retained, reset or safe.
[MSI's user guide](https://www.msi.com/faq/2155) describes fan speeds
by temperature range. It does not establish a separate GL63 return
control. [DragonBreath's hardware layer](../gl63_control/hardware.py)
excludes these margins from writes. Keep that boundary intact. The
next hardware check would be a read-only comparison of the six default
CPU margin bytes on the specific laptop, with no other EC application
active. A matching read would verify the values only.
