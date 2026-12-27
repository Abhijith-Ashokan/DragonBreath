# Can the MSI GL63 8RC hold the battery at 70–80% on AC?

**Decision as of 27 December 2026 · Research only.** Keep battery writes out of DragonBreath. The likely charger supports inhibition, but the tested laptop exposes no verified way for Linux to request it, confirm the result and restore normal charging after a failure. The firmware tests below stop before bus delivery. They cannot establish that the laptop would stay on AC with its battery idle.

This investigation covers the GL63 8RC, board MS-16P6, EC firmware `16P6EMS1.104` and DragonBreath v0.6.3. It changes no fan profiles, privileged helper, recovery command, startup service or package dependencies. The fan recovery command cannot restore battery settings.

## What would count as success?

On AC, pause charging at 80% or higher. Resume below 70%. Retain the previous decision from 70% through 79%. The initial policy inside that band after loss of state remains open. The adapter should power the laptop without deliberately discharging the battery. Existing thermal, electrical and battery protections must remain in control.

Calibration deliberately cycles the battery. A battery dashboard would duplicate existing Linux telemetry. Neither achieves the goal. The proposed band is a design target, not a feature or a measured property of the firmware.

## Evidence from the laptop

| Observation | Interpretation |
| --- | --- |
| Ubuntu exposed BAT1 charge, design capacity, full capacity and current as read-only measurements. No threshold, control, limit, inhibit or behaviour attribute appeared. | No standard writable control was visible on this installation. |
| ACPI listed PNP0C09, PNP0C0A and ACPI0003. ACPI0001, ACPI0002 and ACPI0005 were absent. EC support was built in and Smart Battery support was available as a module. | The standard Linux ACPI SMBus host driver needs a matching device and its controller description. A module alone cannot supply them. |
| Intel I801 exposed an EE1004 DDR4 EEPROM at 0x52 and its two page selectors at 0x36 and 0x37. Other named adapters were display or GPU interfaces. | No registered charger client appeared. Linux does not enumerate every physical I²C device automatically. No active scan was performed. |
| Charging at 79% was observed. A later full reading showed 0 current, 3,735 mAh full versus 4,730 mAh design, approximately 79% of original capacity. | State of charge and capacity retention are different. The reported zero cycle count is inconclusive. Neither observation establishes a configurable cutoff. |

The supplied DSDT's battery status method `_BST` calls `UPBS` on its EC-backed path. With AC present and the charging flag clear, that routine can report zero without sampling the raw current. A zero reading alone cannot distinguish an idle battery from a reporting shortcut. No stock or restricted charging trace established an independent control command.

## From Windows calibration to the EC

We extracted both .NET variants of MSI Battery Calibration 1.0.1505.2901 from the installer, inspected their intermediate language and decoded the WMI class metadata in MSIAPCfg.dll. We did not run the installer. This is a legacy MSI utility. An interface match does not establish model-specific support.

The calibration state machine and recovery routine call `SetDCAdapter`. It selects the first enumerated `MSI_AP` instance and submits one of two values to its AP property. The WMI GUID matches the laptop's SCM0 data block AI. The DSDT provides eight instances through `WQAI` and `WSAI`. Enumeration order and physical effects remain unverified. A writable field by itself says nothing about whether an operation is safe.

| WMI class | GUID observed on Linux and in MSI metadata | DSDT block |
| --- | --- | --- |
| MSI_Software | 24418D6A-0A79-524C-9AB1-18B78CA68CE7 | AA |
| MSI_Device | 4AFBD56B-9F91-8F49-81F5-995BA73822AF | AB |
| MSI_Power | 2D3CBA6C-1C9C-7F41-B54C-F5D5D580D482 | AC |
| MSI_Master_Battery | 40BA026D-075D-CD4A-9710-F7C57347CAC9 | AD |
| MSI_Slave_Battery | 8DBCCF6E-9DB4-0E46-A3F2-99AFAAA77A7A | AE |
| MSI_CPU | BD2A216F-2FB9-A640-B807-DDDBAD656891 | AF |
| MSI_VGA | 1EC3EC7A-1E9B-E74A-9026-CF122B0BBD21 | AG |
| MSI_System | A1753D7B-B621-DE4A-B41A-55716A0ECE7A | AH |
| MSI_AP | A1753D7C-B621-DE4A-B41A-55716A0ECE7A | AI |

The firmware compares two percentage fields initialized to 10 and 5 against remaining charge and raises low and critical warnings. They are unsuitable as charging thresholds. The closed [msi-ec proposal for this firmware](https://github.com/MControlSuite/msi-ec/pull/758) also supplies no verified battery-control implementation.

## Firmware and charger evidence

The MSI release notes list MS-16P6, version 16P6EMS1.104, 6 July 2018 and an AC protection adjustment. The 131,072-byte image contains the expected version and ENE Haru string. The byte sum modulo 65,536 is `EA8C`, matching the release notes. The partial decoder uses 8051-compatible instructions and banked code.

A [third-party schematic listing](https://dr-bios.com/threads/msi-gl63-8rc-ms-16p61-ms-16p6-ms-17c6-ms-17c61-schematic.51753/) names BQ24780. The actual schematic, board revision, fitted chip suffix and bus wiring remain unverified. The command set agrees with [TI BQ24780S tables 4–5](https://www.ti.com/lit/ds/symlink/bq24780s.pdf), including charge options, current, voltage and input limits. We use that chip as a model. Its LEARN function and charge inhibition serve different purposes.

The following are **file offsets in the verified image**, not live device addresses. Names describe inferred roles. The charging bank maps CPU address 0x4000 to file offset 0x1C000.

| File offset | Evidence and limits |
| --- | --- |
| 0x13871 | Battery polling table maps status, temperature, requested current and voltage, percentage and other quantities separately. Compare the [Smart Battery Data Specification](https://www.sbs-forum.org/specs/sbdat110.pdf), especially BatteryStatus. |
| 0x1C12F, 0x14572 | Warning comparisons and initialization of the two low-battery levels. |
| 0x1CDE3, 0x1D4E3 | AC eligibility and protective checks. The full flag, charge termination, overcharge, overtemperature and zero requested current can each lead to a stop request. |
| 0x1D935, 0x1DB39 | Requests for current and voltage, or zero current and clearing the charging flag. Zero requested current is distinct from a persistent inhibit setting. |
| 0x1D9A8 | Candidate adapter-control path. No verified independent inhibition operation. |
| 0x1CF8D, 0x1D745, 0x1D5C7 | Adapter and battery-presence handlers reach charger initialization. Both directions request ChargeOption0 word 0xE118. With low-byte-first delivery and TI semantics this would clear inhibition. It does not guarantee current will flow. |
| 0x50D0, 0x11DDA, 0x16459 | Request handling, second availability check and response handling. A cleared request is insufficient proof of success. |

## Reproduce the offline tests

Use Python 3.10 or later with the standard library. Obtain [MSI's original ZIP](https://download.msi.com/archive/frm_exe/nb/16P6EMS1.104.zip) from the [GL63 8RC support page](https://www.msi.com/Laptop/GL63-8RC/support) under Firmware. Keep it outside the checkout. Do not execute the updater. From the repository root, adjust the archive path as needed.

```sh
archive="$HOME/Downloads/16P6EMS1.104.zip"
python3 -I docs/battery-research/DragonBreath_EC_timeout.py "$archive"
python3 -I docs/battery-research/DragonBreath_EC_completion.py "$archive"
```

Both programs check SHA-256, accept the verified archive or raw image, and require no hardware or elevated privileges. No manufacturer files, DSDT, EC snapshots or personal logs are distributed.

| Input | SHA-256 |
| --- | --- |
| MSI EC ZIP | `d54ff4fcaf44bb4f9a2454273c29126f75386cce12eb03d3ea1a154b058137a5` |
| Raw EC image | `1897b30244adcdb444acbc002c3f05ca72f960fac6ff8c639f28b94879b9e53d` |
| [Calibration ZIP](https://www.msi.com/faq/faq-1750), separate static analysis only | `aae910c6eb615cfecc653ea1d5fb5e83781468991e65c2b095ef4d64ee8797cf` |

### Charge decisions, state changes and recovery

[Timeout simulator](DragonBreath_EC_timeout.py) incorporates the earlier trace and lifecycle experiments. Cases overlap across revisions. Do not add earlier totals again.

| Experiment | Result |
| --- | --- |
| 11 scenarios × 101 percentages | With other inputs fixed, percentage alone never selected an 80% cutoff. Some combinations deliberately separate percentage from the battery's full flag. |
| 2 adapter directions × 16 mode values × 101 percentages | All 3,232 traces requested initialization. Together with the 1,111 decisions these form the 4,343 independent traces. |
| 256 polls and four paired S3/S0 hooks at each of 69, 70, 79, 80, 81 and 100% | No direct rewrite of ChargeOption0 in these 1,536 polls or 24 hook pairs. An injected pending AC event and both battery-presence branches did request initialization. |
| Platform watchdog, 8 mode patterns × 256 counter bytes | No direct charger dispatch in the selected PLT_WDT branch. External calls and downstream effects remain unmodeled. |
| Counters reaching 3,600 and 46,800, 60 boundary cases each | Expiry requested zero current. The AC handler used as a positive control requested default options in every case. Counter units are unknown. |

The simulation intercepts requests before transport. It stubs external calls and omits the scheduler, interrupts, GPIO behaviour, bus delivery, power rails and charger. Only selected state sequences retain RAM between calls. Poll counts are not durations. S3 hooks do not cover a full suspend/resume cycle or Linux suspend-to-idle. No OS hang was reproduced.

### Delivery and the earlier timing hypothesis

[Completion simulator](DragonBreath_EC_completion.py) extends the original handshake experiment. The first experiment forced the second availability check to become busy. Under that assumption the request area could look the same as after nominal submission. Replaying the actual check instructions with fixed simulated RAM produced **no spontaneous late rejection**.

- In 2,560 combinations of queue depth and flag bytes, 1,024 passed both checks and 1,536 deferred. Passing means reaching the submission boundary.
- Across 1,024 synthetic first replies, the selected handler exposed sender, command, byte count and masked status. It did not compare the injected identities in that branch. The next reply took another branch outside the model.
- We found no unique request token in those returned fields. Lower layers might serialize or filter replies. The experiment demonstrates neither a live race nor misdelivery.

Linux's [ACPI SMBus driver](https://codebrowser.dev/linux/linux/drivers/acpi/sbshc.c.html) checks availability and waits for completion. A similar-looking EC data layout does not establish driver binding, exclusive ownership, delivery or state readback on this machine.

## Recovery and next decision

| Failure | What remains to be demonstrated |
| --- | --- |
| GUI exit or crash | An independent helper could attempt restoration. No battery helper exists today. |
| Helper failure | A service manager could run cleanup while the OS remains functional. Delivery and readback still need verification. |
| OS hang or power-state transition | No verified autonomous release while AC stays attached. TI's charger timeout retains register values. A platform watchdog event has unverified indirect effects. |
| Adapter or battery event | Initialization is visible in the model. Successful delivery and normal physical operation remain untested. |

Before proposing hardware support, identify the installed chip and wiring from an authoritative board schematic, establish a documented ownership and acknowledgement mechanism, and demonstrate independent restoration. Any later validation must distinguish adapter input, battery current and charge state, including under load, after process failure, suspend, reboot and shutdown. A manual cable cycle cannot substitute for automatic recovery.

Keep production support disabled unless those questions are resolved. Do not repurpose alarms, warning thresholds, thermal protections or calibration discharge. No live charger writes or firmware flashing were performed for this investigation.

### Additional references

- [MSI Battery Master compatibility criteria](https://storage-asset.msi.com/global/picture/faq/10020059%402025-0424-0425-565433%40kb_02975_en.pdf) and [calibration procedure](https://www.msi.com/faq/faq-1746)
- [Linux power supply ABI](https://docs.kernel.org/admin-guide/abi-testing.html) for charge behaviour and thresholds
- [I²C device discovery](https://docs.kernel.org/i2c/instantiating-devices.html) and [EE1004 page selection](https://codebrowser.dev/linux/linux/drivers/misc/eeprom/ee1004.c.html)
- [Linux sleep states](https://docs.kernel.org/admin-guide/pm/sleep-states.html) and [systemd service cleanup](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html)
