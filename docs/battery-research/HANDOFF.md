# GL63 8RC charging control · research handoff

**Shelved on 27 December 2026 · DragonBreath v0.6.3 · EC 16P6EMS1.104**

The proposed policy pauses charging at 80% and resumes below 70% while the adapter powers the laptop. The charger in the design supports this type of control. We could not establish a reliable Linux path to read its actual state, associate replies with requests, or restore normal charging after failure. No live charger transaction, firmware flash or change to the fan controller was performed.

Read the [original investigation](README.md) for the laptop inventory, DSDT and WMI analysis, MSI calibration utility, firmware source and hashes, offline commands and recovery cases. This document records the subsequent work.

## Where to resume

Reopen the investigation when at least one of these becomes available.

- A working driver or vendor description for this board and EC revision that explains bus ownership, completion and errors.
- A passive trace of a known vendor operation on matching hardware, with enough context to separate automatic battery polling from the operation being observed.
- ENE or MSI documentation covering the host interface, channel selection, locking and response routing.

Can Linux obtain a fresh charger settings word and prove which transaction produced it while the EC polls the battery? Record the board revision, fitted chip, EC version, source of evidence, channel, command, status, response length and ordering. Check how a timeout, delayed reply or competing poll is distinguished from a valid zero value. A known-good trace should include an idle baseline and an independent way to verify the value.

Stop again if reply ownership or freshness remains ambiguous. A charger read through the mailbox still requires changing shared EC request memory. Do not treat it as passive monitoring. Further synthetic sweeps cannot resolve bus ownership.

Even successful readback leaves two separate requirements for a future implementation.

1. Demonstrate that pausing leaves the adapter supplying the laptop without forcing battery discharge. Use independent current and power evidence under load. The DSDT can synthesize zero current.
2. Demonstrate restoration after application and helper failure, OS hang with AC attached, suspend, reboot and shutdown. Establish what happens when the battery or adapter changes state. A manual cable cycle is inadequate.

## Hardware evidence

The [archived schematic copy](https://www.scribd.com/document/1002606026/MS-16P6-MS-17C6) identifies MS-16P61, revision marked 10, dated 27 January 2018. It is a third-party copy. The laptop reports MS-16P6. Confirm the physical board and fitted parts before extrapolating.

| Sheet | Evidence | Interpretation |
| --- | --- | --- |
| 32 | ENE KB9028Q-C, pins 83 and 84, BATCLK_M and BATDATA_M | The EC has a clock and data path to the battery bus. |
| 43 | PU3, BQ24780SRUYR, SCL and SDA on the same named nets | The design connects the EC to the charger. Linux access through Intel I801 remains unverified. |
| 32 and 43 | GPIO2C appears alongside BATT_EN. BAT_IN# and AC_OK are separate signals. | Treat battery power switching and charge inhibition as different operations. The text extraction alone cannot establish polarity or physical switching behaviour. |

[TI BQ24780S datasheet](https://www.ti.com/lit/ds/symlink/bq24780s.pdf), pin 28, sections 7.3.8 and 7.6.2.1, explains why recovery is unresolved. The chip can receive power from the adapter or battery. Removing AC need not cause a power-on reset. ChargeOption0 distinguishes charge inhibit from LEARN discharge. The modeled initialization word selects a 175-second watchdog if delivered and retained. Timeout suspends conversion and preserves register values. No autonomous release of inhibition has been demonstrated.

## Why the candidate flag was rejected

Offsets below refer to the verified firmware file. Symbols such as MBFL are DSDT field names. The names alone do not define functional intent.

- The SysS0, SysS3 and SysS4 strings near `0xB1F6` and handlers around `0x4A0A–0x4A6A` anchor the power-state interpretation. The candidate handler at `0x1D9A8` tests an AP field and a masked state at or above the S4 encoding. It calls a GPIO helper with selector `0x2C` and the flag setter at `0x1CC1C`. Other calls near `0x1C12C` and `0x1CD01` prevent attributing the flag exclusively to calibration.
- The MBFL test at `0x1D935` skips the normal current and voltage requests. The separate stop path at `0x1DB39` explicitly requests zero current. Skipping updates does not prove that current stopped. An input-current-limit request can still occur.
- Across eight synthetic state patterns and 256 AP values, five patterns showed suppression for half the values. Only three named power states were examined in the follow-up. Some synthetic combinations may never occur on hardware.
- The follow-up covered 6 percentages (69, 70, 79, 80, 81, 100), 3 state paths and 2 AP conditions, with 256 polls per case. Only the selected S4 case with the candidate condition suppressed updates after simulated wake. The flag survived clearing the AP input, an AC-out/in sequence and the battery-present handler. The battery-absent branch cleared the status byte. A full-battery condition still requested zero current in a separate check.

These are selected paths with retained synthetic RAM. The simulator stubs GPIO effects. No real hibernation cycle, elapsed timeout or battery disconnection was tested. Do not use this flag for the charging policy.

## Which values can Linux see?

| Path | Evidence | Remaining limitation |
| --- | --- | --- |
| Battery polling | All 21 entries starting at `0x13871` target the battery with word reads. DSDT WQAD maps TD40 and TD4E to the requested charging current and voltage. TD46 holds battery current. | The [Smart Battery specification](https://www.sbs-forum.org/specs/sbdat110.pdf) describes the battery's requests. They cannot confirm what the charger accepted. |
| Dedicated charger queue | The selector at `0x1655F` and dispatcher at `0x1611C` handled four writes covering options, current, voltage and input limit. Testing all 256 command bytes for each of the word-read and word-write protocols found no queued reads in this branch. | Other paths exist. The initialization code at `0x1D5C7` reuses its options buffer at `0x1D65A` for another setting. A buffer snapshot is unreliable as a charger mirror. |
| Host mailbox | The supplied DSDT declares SMPR, SMST, SMAD and SMCM. No method using those named fields was found. The machine inventory lacked ACPI0001 and ACPI0005. | The [Linux ACPI SMBus driver](https://codebrowser.dev/linux/linux/drivers/acpi/sbshc.c.html) uses a matching host, locking and completion handling. No equivalent interface was established here. Other ACPI tables were not exhaustively audited. |

## Final transaction trace

1. At `0x50D0` the host path checks queue capacity, selects a channel and checks availability. At `0x11DDA` submission checks again. Channel selection maps several logical channels onto two slots. Battery polling and the default host path can select the same slot. A busy check can defer work without proving exclusive ownership.
2. The generic read path around `0x11F6E` marks a read and retains a destination pointer. The completion path near `0x12AEB` limits the copy by remaining space and reply length. It tests the low five status bits before copying through `0xD0BC`. This is evidence for a generic read mechanism. No physical charger reply was obtained.
3. At `0xCA62` the firmware calls `0x9AF8` for slots 0 and 1. Both can reach `0x12A77`. The callback at `0x12C7A` goes through `0x1145B` to `0x16459`. The selected branch checks a shared pending flag, publishes count, masked status, sender and command, then clears the flag. We found no per-request identifier comparison in that branch. Lower layers may serialize transfers. This does not demonstrate a live race.
4. An extended replay used two slots, 256 synthetic statuses and four reported lengths (0–3) with a two-byte destination. Short replies copied only available bytes. Longer replies copied at most two. A nonzero low-five-bit status prevented copying. The published status mask drops bit 0. With an initially zero buffer and matching metadata, injected statuses `0x80` with zero data and `0x81` with a suppressed copy looked identical in both slots. Whether hardware ever returns the latter status is unknown. The experiment does not establish a device fault.

## Reproducibility boundary

The two [checked-in scripts and commands](README.md#reproduce-the-offline-tests) cover the original decision, lifecycle, timeout, availability and response metadata tests. The S4 sequence below uses the existing timeout simulator. The extended queue and payload-copy harnesses were temporary. CI does not reproduce those extended experiments. Counts describe synthetic inputs and should not be combined into a hardware reliability score.

From the repository root, set `archive` as in the original instructions. This replay uses only the verified image and synthetic memory.

```sh
python3 -I - "$archive" <<'PY'
from collections import defaultdict
import runpy
import sys

sim = runpy.run_path("docs/battery-research/DragonBreath_EC_timeout.py")
fw = sim["load_image"](sys.argv[1])
for soc in (69, 70, 79, 80, 81, 100):
    for state, hook in ((0, None), (0x90, 0x5CA2), (0x30, 0x58AB)):
        for condition in (0, 16):
            ram = defaultdict(int)

            def step(entry=0x4C5A, **kw):
                return dict(sim["run"](fw, soc, entry, ram=ram, **kw))

            assert step()[0x14] > 0
            ram[0xF4CF] = condition
            if hook:
                assert not step(hook)
            ram[0xF430] = state | 1
            if hook:
                assert not step(0x50BF)
            assert not step(0x59A8)
            assert not step(0x52F5)
            ram[0xF430] = 1
            ram[0xF4CF] = 0
            assert not step(0x59A8)
            suppressed = state == 0x30 and condition == 16
            for _ in range(256):
                words = step()
                if suppressed:
                    assert set(words) == {0x3F}
                else:
                    assert words[0x14] > 0
            if suppressed:
                step(0x4F8D, adapter=False)
                step(0x4F8D, adapter=True)
                assert set(step()) == {0x3F}
                step(0x5745, battery=True)
                assert ram[0xF431] & 128
                step(0x5745, battery=False)
                assert ram[0xF431] == 0
print("36 cases passed")
PY
```
