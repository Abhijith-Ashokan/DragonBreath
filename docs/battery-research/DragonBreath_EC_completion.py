"""Offline handshake checks for MSI GL63 8RC, EC 16P6EMS1.104.

Run with Python 3 and the official 16P6EMS1.104.zip as the sole argument.
https://download.msi.com/archive/frm_exe/nb/16P6EMS1.104.zip
No devices, drivers, installer or network are used. The simulated mailbox
contains synthetic identifiers, never a request to the physical charger.

Scope: execute the two local firmware branches and the beginning of the
submission routine. With no overrides, execute both availability checks using firmware
instructions and synthetic RAM. Forced replies are for counterfactual tests only. Stop at the submission
boundary on acceptance. Invoke the response handler separately with invented
completion states. No scheduler, physical timing, interrupts, hardware,
full transaction, chip state or crash recovery is simulated. A forced
busy transition is a conditional test, not evidence that such a race occurs.
"""

from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile
from io import BytesIO
from collections import defaultdict
import sys


def image(path):
    data = Path(path).read_bytes()
    if (
        sha256(data).hexdigest()
        == "d54ff4fcaf44bb4f9a2454273c29126f75386cce12eb03d3ea1a154b058137a5"
    ):
        with ZipFile(BytesIO(data)) as archive:
            data = archive.read("16P6EMS1.104/16P6EMS1.104")
    if (
        sha256(data).hexdigest()
        != "1897b30244adcdb444acbc002c3f05ca72f960fac6ff8c639f28b94879b9e53d"
    ):
        raise ValueError("Unexpected image")
    return data


def execute(fw, ram, busy=None, response=None, sender=0xAA, log=None):
    """Bounded 8051 subset. Addresses are image offsets. Fail on unknown instructions."""
    pc = 0x50D0 if response is None else 0x16459
    r = [0] * 8
    if response is not None:
        r[5] = response
        r[3] = sender
    polls = iter(busy) if busy is not None else None
    stack = []
    a = dp = carry = 0

    def byte():
        nonlocal pc
        value = fw[pc]
        pc += 1
        return value

    def branch(taken):
        nonlocal pc
        delta = byte()
        if taken:
            pc += delta if delta < 128 else delta - 256

    result = "deferred"
    for _ in range(512):
        if pc == 0xD078 and log is not None:
            log.append((dp, a))
        if pc == 0x16484:
            # The other handler is outside the simulated mailbox branch.
            return "other handler"
        if pc == 0x11DF0:
            # Successful second availability check. Abstract the remaining
            # transport and return a nominal success to the caller.
            result = "passed checks"
            pc = stack.pop()
            r[7] = 1
            continue
        op = byte()
        if op in (0xC2, 0xD2):
            # Interrupt enable changes are decoded, but no interrupt is injected.
            check(byte() == 0xAF)
        elif op == 0x75:
            check(byte() == 0xF0)
            b = byte()
        elif op == 0xA4:
            b, a = divmod(a * b, 256)
            carry = 0
        elif op in (0x24, 0x34):
            a += byte() + (carry if op == 0x34 else 0)
            carry, a = divmod(a, 256)
        elif op == 0xF5:
            x = byte()
            check(x in (130, 131))
            dp = ((dp & 0xFF00) | a) if x == 130 else ((dp & 255) | (a << 8))
        elif op == 0x90:
            dp = 256 * byte() + byte()
        elif op == 0xE0:
            a = ram[dp]
        elif op == 0xF0:
            ram[dp] = a
        elif op == 0xA3:
            dp += 1
        elif op == 0xC3:
            carry = 0
        elif op == 0x94:
            a -= byte() + carry
            carry = int(a < 0)
            a &= 255
        elif op == 0x40:
            branch(carry)
        elif op == 0x80:
            branch(True)
        elif op == 0x60:
            branch(a == 0)
        elif op == 0x70:
            branch(a != 0)
        elif op == 0x30:
            bit = byte() - 224
            if bit not in (0, 7):
                raise ValueError(bit)
            branch(not a & (1 << bit))
        elif op == 0x02:
            pc = 256 * byte() + byte()
        elif op == 0xB4:
            x = byte()
            carry = int(a < x)
            branch(a != x)
        elif op == 0xBF:
            x = byte()
            carry = int(r[7] < x)
            branch(r[7] != x)
        elif op == 0x54:
            a &= byte()
        elif op == 0x44:
            a |= byte()
        elif op == 0x64:
            a ^= byte()
        elif op == 0x74:
            a = byte()
        elif op == 0xE4:
            a = 0
        elif op == 0xC9:
            a, r[1] = r[1], a
        elif op == 0x7F:
            r[7] = byte()
        elif op == 0xAE:
            r[6] = r[byte()]
        elif 0xF8 <= op <= 0xFF:
            r[op - 248] = a
        elif 0xE8 <= op <= 0xEF:
            a = r[op - 232]
        elif op == 0xDF:
            r[7] = (r[7] - 1) & 255
            branch(r[7] != 0)
        elif op == 0x12:
            target = 256 * byte() + byte()
            if target in (0xD049, 0x8159) and polls is None:
                stack.append(pc)
                pc = target
            elif target == 0xD049:
                r[7] = next(polls)
            elif target == 0x1DDA:
                stack.append(pc)
                pc = 0x11DDA
            else:
                raise ValueError(hex(target))
        elif op == 0x22:
            if stack:
                pc = stack.pop()
                if pc == 0x5151:
                    result = "second check busy"
            else:
                return result
        else:
            raise ValueError((hex(pc - 1), hex(op)))
    raise RuntimeError("Step limit")


def check(condition):
    if not condition:
        raise RuntimeError("Unexpected trace")


def submit(fw, depth=0, flag=0, busy=None):
    ram = defaultdict(
        int, {0xF781: depth, 0xF400: 9, 0xF402: 0xAA, 0xF403: 0x55, 0xF1F4: flag}
    )
    reads = []
    outcome = execute(fw, ram, busy=busy, log=reads)
    return outcome, reads, ram


def complete(fw, m, sender, command, status=0x80, count=2):
    # Synthetic arguments at entry to the completion handler, independent
    # of whether the lower layers would ever schedule such an event.
    m[0xEF9E] = command
    m[0xEF9F] = count
    execute(fw, m, response=status, sender=sender)
    return tuple(m[x] for x in (0xF401, 0xF402, 0xF403, 0xF424))


def verify(fw):
    results = defaultdict(int)
    for depth in range(10):
        for flag in range(256):
            result, reads, m = submit(fw, depth, flag)
            passed = depth < 8 and flag < 128
            n = 0 if depth >= 8 else 1 if flag >= 128 else 2
            check(reads == [(0xF1F4, flag)] * n)
            check(result == ("passed checks" if passed else "deferred"))
            check(m[0xF400] == (0 if passed else 9))
            results[result] += 1
    print("Fixed RAM, ten queue levels and 256 flag bytes:", dict(results))
    forced, _, m = submit(fw, busy=(0, 1))
    check(forced == "second check busy" and m[0xF400] == 0)
    print("Prior late rejection reproduced only here by overriding the two checks.")
    for sender, command in [(0xAA, 0x55), (0xCC, 0x55), (0xAA, 0x77), (0xCC, 0x77)]:
        for status in range(256):
            _, _, m = submit(fw)
            observed = complete(fw, m, sender, command, status)
            check(observed == (status & 0xBE, sender, command, 2))
            check(not m[0xF7E6] & 1)
            check(execute(fw, m, response=0x80) == "other handler")
    print(
        "1024 synthetic first replies: returned metadata is exposed, not matched by this branch. Next reply reached a different branch (not simulated)."
    )
    print(
        "No evidence of a unique request token in these fields. No live race or bus success inferred."
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    verify(image(sys.argv[1]))
