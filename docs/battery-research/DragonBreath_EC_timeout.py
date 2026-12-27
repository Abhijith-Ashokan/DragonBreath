"""Offline DragonBreath charger trace for MSI 16P6EMS1.104.

Usage: python3 DragonBreath_EC_timeout.py 16P6EMS1.104.zip
Source: https://download.msi.com/archive/frm_exe/nb/16P6EMS1.104.zip
No device access. Only the exact firmware image is accepted. No installer is run.

This partial 8051 interpreter follows selected banked routines, intercepting
requests before the EC bus dispatcher. It does not simulate the bus, charger,
power rails, resets, interrupts, scheduler, retries, or the rest of the EC.
Synthetic inputs isolate branches. Unspecified memory starts at zero.
Only the selected bank is interpreted. Adapter and battery sense, GPIO,
notifications and external calls are stubbed. State sequences retain EC RAM
between calls but start with new CPU registers. State hooks are invoked
individually using their banked entry points. Other banks, the OS, s2idle,
sleep timing, wake events and full platform transitions are outside scope. Results describe
requested bytes only. The option latch below assumes successful delivery
in order, standard SMBus low-byte-first words and BQ24780S semantics.
Reference: https://www.ti.com/lit/ds/symlink/bq24780s.pdf tables 4 and 5.
"""

from collections import defaultdict
from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile
from io import BytesIO
import sys


def load_image(path):
    data = Path(path).read_bytes()
    if (
        sha256(data).hexdigest()
        == "d54ff4fcaf44bb4f9a2454273c29126f75386cce12eb03d3ea1a154b058137a5"
    ):
        with ZipFile(BytesIO(data)) as z:
            data = z.read("16P6EMS1.104/16P6EMS1.104")
    if (
        sha256(data).hexdigest()
        != "1897b30244adcdb444acbc002c3f05ca72f960fac6ff8c639f28b94879b9e53d"
    ):
        raise ValueError("Expected the verified MSI 16P6EMS1.104 archive or raw image")
    return data


def run(
    fw,
    soc,
    entry=0x4DA5,
    mode=0,
    adapter=True,
    status=0x80,
    current=2000,
    temp=2981,
    ac=1,
    power=0,
    flags=0,
    ram=None,
    battery=True,
    traffic=None,
):
    m = defaultdict(
        int, {0xF4E3: mode, 0xF430: ac, 0xF431: 1, 0xF442: soc, 0xF4E8: flags}
    )
    for ad, v in [
        (0xF43E, status),
        (0xF440, current),
        (0xF44C, temp),
        (0xF43A, 11400),
        (0xF44E, 12600),
        (0xF44A, 11500),
    ]:
        m[ad] = v & 255
        m[ad + 1] = v >> 8
    for ad, v in [(0xECAA, 3231), (0xED0E, power)]:
        m[ad] = v >> 8
        m[ad + 1] = v & 255
    if ram is not None:
        if not ram:
            ram.update(m)
            ram[0xF439] = 18
            ram[0xF445] = 14
        m = ram
    writes = []
    pc = entry
    a = c = dp = 0
    r = [0] * 8
    stack = []

    def get():
        nonlocal pc
        b = fw[0x18000 + pc]
        pc += 1
        return b

    def jump(test):
        nonlocal pc
        t = get()
        if test:
            pc += t if t < 128 else t - 256

    for _ in range(1500):
        if pc in (0x4E40, 0x4E43):
            return writes
        if not 0x4000 <= pc < 0x8000:
            raise ValueError(hex(pc), list(map(hex, stack)))
        op = get()
        if op == 0x33:
            a, c = ((a << 1) | c) & 255, a >> 7
            continue
        if op == 0xDF:
            r[7] = (r[7] - 1) & 255
            jump(r[7] != 0)
        elif op == 0x4F:
            a |= r[7]
        elif op == 0x90:
            dp = get() * 256 + get()
        elif op == 0xE0:
            a = m[dp]
        elif op == 0xF0:
            m[dp] = a
        elif op == 0xA3:
            dp += 1
        elif op == 0x54:
            a &= get()
        elif op == 0x44:
            a |= get()
        elif op == 0x4E:
            a |= r[6]
        elif 0xF8 <= op <= 0xFF:
            r[op - 248] = a
        elif 0xE8 <= op <= 0xEF:
            a = r[op - 232]
        elif 0x78 <= op <= 0x7F:
            r[op - 120] = get()
        elif 0xA8 <= op <= 0xAF:
            r[op - 168] = r[get()]
        elif 0x28 <= op <= 0x2F or 0x38 <= op <= 0x3F:
            a += r[op & 7] + (c if op >= 56 else 0)
            c = a >> 8
            a &= 255
        elif op == 4:
            a = (a + 1) & 255
        elif op == 0x14:
            a = (a - 1) & 255
        elif op == 0xBF:
            val = get()
            c = int(r[7] < val)
            jump(r[7] != val)
        elif op == 0x64:
            a ^= get()
        elif op == 0xB4:
            val = get()
            c = int(a < val)
            jump(a != val)
        elif op == 0x13:
            a, c = (a >> 1) | (c << 7), a & 1
        elif op == 0xCF:
            a, r[7] = r[7], a
        elif op == 0x74:
            a = get()
        elif op in (0x30, 0x20):
            bit = get() - 224
            assert 0 <= bit <= 7
            jump(bool(a & (1 << bit)) == (op == 0x20))
        elif op in (0x80, 0x60, 0x70, 0x40, 0x50):
            jump({128: 1, 96: a == 0, 112: a != 0, 64: c, 80: 1 - c}[op])
        elif op in (0xC3, 0xD3):
            c = int(op == 0xD3)
        elif op in (0x94, 0x9A, 0x9B, 0x9D, 0x9C, 0x9E, 0x9F):
            a -= (get() if op == 0x94 else r[op & 7]) + c
            c = int(a < 0)
            a &= 255
        elif op in (0x24, 0x3E, 0x34):
            a += (r[6] if op == 0x3E else get()) + (c if op != 0x24 else 0)
            c = a >> 8
            a &= 255
        elif op == 0xE4:
            a = 0
        elif op == 0x75:
            i = get()
            v = get()
            if i == 0xF0:
                b = v
        elif op == 0xA4:
            a, b = a * b % 256, a * b // 256
            c = 0
        elif op == 0xF5:
            i = get()
            assert i in (130, 131)
            dp = (dp & 65280) | a if i == 130 else a * 256 + (dp & 255)
        elif op == 0x93:
            a = fw[dp + a]
        elif op in (2, 18):
            dst = get() * 256 + get()
            if dst in (0x192, 0x1A4):
                val = (r[6] * 256 + r[7]) * (r[4] * 256 + r[5])
                val = (
                    val if dst == 0x192 else (r[6] * 256 + r[7]) // (r[4] * 256 + r[5])
                )
                r[6], r[7] = divmod(val % 65536, 256)
                continue
            # External routines outside this bank. Trace word requests at entry.
            if dst == 0x376 and op == 2:
                left = int.from_bytes(bytes(r[:4]), "big", signed=True)
                right = int.from_bytes(bytes(r[4:]), "big", signed=True)
                c = int(left < right + c)
                pc = stack.pop()
                continue
            if dst == 0x3E3:
                for i in range(4):
                    m[dp + i] = get()
                continue
            if dst == 0x14AB:
                if traffic is not None:
                    traffic.append((r[5], r[3], m[0xEEFA]))
                if r[5] == 0x6C and r[3] in (6, 7):
                    continue
                if (r[7], r[5], r[3], m[0xEEFB], m[0xEEFC]) != (2, 18, 8, 2, 1):
                    raise ValueError("Unknown request")
                ptr = m[0xEEFD] * 256 + m[0xEEFE]
                writes.append((m[0xEEFA], m[ptr] + 256 * m[ptr + 1]))
            elif dst == 0x148D:
                if r[7] == 0x79:
                    r[7] = int(adapter)
                elif r[7] == 0x2D:
                    r[7] = int(not battery)
                else:
                    raise ValueError("Unexpected sense input")
            elif dst == 0x1546:
                r[7] = 0
            elif dst not in (
                0x1479,
                0xE444,
                0xE44C,
                0xDE7E,
                0xDC54,
                0x147E,
                0x1519,
                0x14B5,
                0x1555,
                0x15BE,
                0x15C3,
                0x16E0,
                0x151E,
                0x9CBC,
                0xD76C,
            ):
                if op == 18:
                    stack.append(pc)
                pc = dst
                continue
            if op == 2:
                if not stack:
                    return writes
                pc = stack.pop()
            continue
        elif op == 0x22:
            if not stack:
                return writes
            pc = stack.pop()
        else:
            raise ValueError(hex(pc - 1), hex(op))
    raise ValueError("loop")


def inhibited_after(requests, initial):
    """Hypothetical external flag state assuming each dispatched word takes effect."""
    state = initial
    for command, word in requests:
        if command == 0x12:
            state = bool(word & 1)
    return state


def verify(fw):
    # The offsets below are CPU addresses in the bank starting at file offset
    # 0x1C000. The decision trace ends before the unrelated AC-absent handler.
    # Each test begins with independent synthetic RAM. No real-time persistence.
    cases = [
        ("Normal", {}, "positive"),
        ("Full", dict(status=0xA0), "zero"),
        ("No current requested", dict(current=0), "zero"),
        ("Low temperature", dict(temp=2700), "zero"),
        ("High temperature", dict(temp=3300), "zero"),
        ("No AC at decision", dict(ac=0), "absent"),
        ("Power management branch", dict(power=9400), "absent"),
        ("Terminate charge alarm", dict(status=0x4080), "zero"),
        ("Overcharge alarm", dict(status=0x8080), "zero"),
        ("Temperature alarm", dict(status=0x1080), "zero"),
        ("Cool battery", dict(temp=2760), "positive"),
    ]
    total = 0
    for name, kwargs, expected in cases:
        for soc in range(101):
            words = run(fw, soc, **kwargs)
            values = [v for k, v in words if k == 0x14]
            observed = (
                "absent"
                if not values
                else (
                    "zero"
                    if values == [0]
                    else (
                        "positive"
                        if len(values) == 1 and values[0] > 0
                        else "unexpected"
                    )
                )
            )
            if observed != expected or any(k == 0x12 for k, v in words):
                raise RuntimeError((name, soc, words))
            total += 1
        print(
            f"{name:28} 101 cases, current request {expected}, no ChargeOption0 request"
        )
    for adapter in (False, True):
        for mode in range(16):
            for soc in range(101):
                words = run(
                    fw,
                    soc,
                    entry=0x4F8D,
                    mode=mode,
                    adapter=adapter,
                    ac=int(not adapter),
                )
                if [v for k, v in words if k == 0x12] != [0xE118] or inhibited_after(
                    words, True
                ):
                    raise RuntimeError((adapter, mode, soc, words))
                total += 1
        print(
            "AC attach" if adapter else "AC detach",
            "1616 cases, ChargeOption0 request 0xE118 (inhibit clear)",
        )
    print(total, "independent traces passed")
    print("Assumed delivery only. No charger or bus was accessed.")


def lifecycle(fw):
    """Selected bank hooks only. Counters are invocations, never seconds.
    Calls at file 0x4a1b, 0x4a3d, 0x4a4d use the bank table at 0x115d7.
    Entry 0x5745 has Batt_In and Batt_Out labels. The event counter at
    0xeca1 is seeded synthetically as in file 0xcec8. We do not emulate
    interrupts. The model records EC dispatch attempts before bus delivery.
    """

    def check(value, context):
        if not value:
            raise RuntimeError(context)

    def options(words):
        return [v for k, v in words if k == 0x12]

    for soc in (69, 70, 79, 80, 81, 100):
        ram = defaultdict(int)

        def step(entry, **kw):
            return run(fw, soc, entry, ram=ram, **kw)

        def poll(count):
            for i in range(count):
                check(not step(0x5BC0), ("unexpected AC event", soc, i))
                words = step(0x4C5A)
                check(
                    not options(words) and dict(words).get(0x14, 0) > 0,
                    ("charge poll", soc, i, words),
                )

        poll(128)
        # Externally apply system state bits seen at 0x4a40 and 0x4a29.
        # Invoke selected hooks directly. No sleep duration is implied.
        for pass_no in range(4):
            traffic = []
            check(not step(0x5CA2, traffic=traffic), "S3 hook")
            ram[0xF430] = (ram[0xF430] & 0x8F) | 0x90
            check(not step(0x50BF, traffic=traffic), "S3 follow-up")
            check(not step(0x52F5, traffic=traffic), "S0 hook")
            ram[0xF430] &= 0x8F
            check([x[0] for x in traffic] == [0x6C] * 3, ("other bus traffic", traffic))
            poll(32)
        # A pending event causes reinitialization even if the AC sense
        # input stays high. The simulation makes no claim about event rates.
        ram[0xECA1] = 1
        series = [options(step(0x5BC0, adapter=True)) for _ in range(4)]
        check(series == [[], [], [0xE118], []], ("counter", series))
        for present in (False, True):
            words = step(0x5745, battery=present)
            check(options(words) == [0xE118], ("battery", present, words))
            check(bool(ram[0xF431] & 1) == present, "battery presence")
        print(
            f"SoC {soc}% | 256 polls, 4 S3/S0 hook pairs, AC event and both battery branches passed"
        )
    print(
        "Selected hooks only. Sleep persistence, event timing and crash recovery remain unknown."
    )


def platform_slice(fw, state, counter):
    """Trace the PLT_WDT branch, stopping before the next task.
    Stubs record external calls only. No inference about pin wiring, reboot,
    elapsed time, secondary hardware effects, or the Linux suspend mode.
    """
    pc = 0x10584
    calls = []
    a = dp = 0
    reg = [0] * 8

    def read():
        nonlocal pc
        value = fw[pc]
        pc += 1
        return value

    def rel(taken):
        nonlocal pc
        d = read()
        if taken:
            pc += d if d < 128 else d - 256

    for _ in range(80):
        if pc in (0x105BF, 0x108EB):
            return counter, calls
        op = read()
        if op == 0x12:
            target = (read() << 8) | read()
            if target == 0xBC48:
                if fw[0xBC48:0xBC4F] != bytes.fromhex("90 f4 30 e0 54 70 22"):
                    raise ValueError("state helper")
                a = state & 0x70
            else:
                calls.append((target, reg[7]))
        elif op == 2:
            pc = 0x10000 + ((read() << 8) | read())
        elif op == 0x90:
            dp = (read() << 8) | read()
        elif op == 0xE0 and dp == 0xF4D7:
            a = counter
        elif op == 0xF0 and dp == 0xF4D7:
            counter = a
        elif op == 0x54:
            a &= read()
        elif op == 0x60:
            rel(a == 0)
        elif op == 0x70:
            rel(a != 0)
        elif op == 0xFF:
            reg[7] = a
        elif op == 0xEF:
            a = reg[7]
        elif op == 0x1F:
            reg[7] = (reg[7] - 1) & 255
        elif op == 0x74:
            a = read()
        elif 0x78 <= op <= 0x7F:
            reg[op - 0x78] = read()
        else:
            raise ValueError(hex(pc - 1), hex(op))
    raise RuntimeError("PLT_WDT slice exceeded step bound")


def timeout_checks(fw):
    """Seed near the counter boundaries. These are counts, not seconds.
    The second counter is normally updated by an interrupt outside the
    simulated bank. No synthetic ticks are injected after seeding it.
    """

    def require(ok, label):
        if not ok:
            raise RuntimeError(label)

    require(fw[0xC935:0xC93D] == b"PLT_WDT\x00", "platform marker")
    for mode in range(0, 128, 16):
        for initial in range(256):
            final, calls = platform_slice(fw, mode, initial)
            low = initial & 127
            if mode or not low:
                require(final == initial and not calls, "idle")
            elif low == 1:
                require(
                    final == 128
                    and calls
                    == [
                        (0x1587, 50),
                        (0x14B5, 24),
                        (0xD76C, 24),
                        (0xE361, 100),
                        (0x1519, 24),
                    ],
                    "expiry call sequence",
                )
            else:
                require(final == low - 1 and not calls, "countdown")
    print(
        "PLT_WDT: 2048 input combinations. No direct charger dispatch in the selected branch."
    )
    for field, trip, step in [(0xECA4, 3600, 1), (0xECA6, 46800, 2)]:
        cases = 0
        for soc in (69, 70, 79, 80, 81, 100):
            for mode in (0, 4):
                for delta in (-2, -1, 0, 1, 2):
                    ram = defaultdict(int)

                    def poll(entry=0x4C5A):
                        return run(fw, soc, entry=entry, mode=mode, ram=ram)

                    poll()
                    if field == 0xECA4:
                        ram[0xF439] = 0
                    seed = trip + delta * step - (1 if field == 0xECA4 else 0)
                    ram[field], ram[field + 1] = divmod(seed, 256)
                    words = poll()
                    current = [word for cmd, word in words if cmd == 0x14]
                    require(
                        current and (current[-1] == 0) == (delta >= 0),
                        "current boundary",
                    )
                    require(
                        not any(cmd == 0x12 for cmd, _ in words),
                        "unexpected option request",
                    )
                    if delta >= 0:
                        for _ in range(8):
                            later = poll()
                            require(
                                all(
                                    cmd != 0x12 and (cmd != 0x14 or value == 0)
                                    for cmd, value in later
                                ),
                                "post-expiry",
                            )
                    # Replay the AC-in handler as an independent positive control.
                    # This is not a model of an actual cable insertion.
                    control = poll(0x4F8D)
                    require(
                        [v for k, v in control if k == 0x12] == [0xE118], "AC control"
                    )
                    cases += 1
        print(
            f"Counter {trip}: {cases} boundary cases passed. Expiry requested zero current. AC handler requested default options."
        )
    print(
        "No wall-clock timing, hardware writes, actual OS freeze or guaranteed restoration inferred."
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    image = load_image(sys.argv[1])
    verify(image)
    lifecycle(image)

    timeout_checks(image)
