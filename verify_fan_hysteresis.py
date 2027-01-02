"""Verify the GL63 fan data and bounded 8051 branches offline, with no EC access."""
import argparse
import csv
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

ARCHIVE = 'd54ff4fcaf44bb4f9a2454273c29126f75386cce12eb03d3ea1a154b058137a5'
IMAGE = '1897b30244adcdb444acbc002c3f05ca72f960fac6ff8c639f28b94879b9e53d'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load_image(path):
    require(path.is_file() and path.stat().st_size <= 2**20, 'expected a local MSI ZIP or raw image')
    data = path.read_bytes()
    if sha256(data).hexdigest() == ARCHIVE:
        with ZipFile(BytesIO(data)) as package:
            data = package.read('16P6EMS1.104/16P6EMS1.104')
    require(len(data) == 131072 and sha256(data).hexdigest() == IMAGE,
            'expected the pinned 16P6EMS1.104 archive or raw image')
    return data


def trace(rom, ram, start, stop, *, r7=1):
    """Interpret the fan path only. MOVX affects a private dictionary, never a device."""
    # In this bank 0x4000 maps to file offset 0x14000. MOVC reads the
    # common high code region at 0xF800, distinct from MOVX data memory.
    mem = dict(ram)
    pc, a, carry = start, 0, 0
    direct = {7: r7}
    host = start in (0x3d4e, 0x4eeb)
    stack = []
    reads = set()

    def byte():
        nonlocal pc
        if host:
            # Only the two payload phases, common handler and queued
            # event dispatch. The bank trampoline is checked separately.
            windows = ((0x3d4e, 0x3dc2), (0xdcc7, 0xdce2), (0xe2f0, 0xe2fd),
                       (0x53ef, 0x53f9),
                       (0x5445, 0x5458), (0x595c, 0x5967), (0x597e, 0x5989),
                       (0x4eeb, 0x4f1b))
            valid = any(lo <= pc < hi for lo, hi in windows)
            bank = 0x10000 if pc < 0x4000 else 0
        else:
            valid = 0x49c0 <= pc < 0x5700 or 0x63c4 <= pc < 0x6459
            bank = 0x10000
        require(valid, f'unexpected code address {pc:04x}')
        pc += 1
        return rom[bank + pc - 1]

    def branch(take):
        nonlocal pc
        delta = byte()
        if take:
            pc += delta if delta < 128 else delta - 256

    def dptr():
        return (direct[0x83] << 8) | direct[0x82]

    def operand(op):
        return byte() if op & 15 == 4 else direct[op & 7]

    for _ in range(3000):
        if pc == stop and not stack:
            return mem, reads
        op = byte()
        if op in (0x02, 0x12):  # LJMP / LCALL
            addr = byte()*256 + byte()
            if op == 0x12:
                if host and pc in (0x3d67, 0x3d97) and addr == 0x3dee:
                    # Exclude the side call before reloading the payload or
                    # phase counter. Assume it leaves the transaction intact.
                    continue
                if host and (pc, addr) == (0xdcd7, 0x1429):
                    require(rom[0x11429:0x1142e] == bytes.fromhex('90 53 ef 61 00'),
                            'unexpected common handler trampoline')
                    addr = 0x53ef
                stack.append(pc)
            pc = addr
        elif op == 0x22:
            require(stack, 'unexpected return')
            pc = stack.pop()
        elif op == 0x90:  # MOV DPTR,#imm16
            direct[0x83], direct[0x82] = byte(), byte()
        elif op == 0xa3:
            target = (dptr()+1) & 65535
            direct[0x83], direct[0x82] = divmod(target, 256)
        elif op == 0xe0:
            reads.add(dptr())
            a = mem[dptr()]
        elif op == 0xf0:
            mem[dptr()] = a
        elif op == 0x93:
            require(0xf800 <= dptr()+a < 0xf8c0, 'unexpected ROM table')
            a = rom[dptr()+a]
        elif op == 0xf5:
            direct[byte()] = a
        elif op in range(0x88, 0x90):
            direct[byte()] = direct[op & 7]
        elif op in range(0xa8, 0xb0):
            direct[op & 7] = direct[byte()]
        elif op >= 0xf8:
            direct[op & 7] = a
        elif 0xe8 <= op <= 0xef:
            a = direct[op & 7]
        elif op == 0x74:
            a = byte()
        elif 0x78 <= op <= 0x7f:
            direct[op & 7] = byte()
        elif op == 0xe4:
            a = 0
        elif op in (0x04, 0x14):
            a = (a + (1 if op == 4 else -1)) & 255
        elif op == 0x0f:
            direct[7] = (direct[7]+1) & 255
        elif op == 0x44:  # ORL A,#data
            a |= byte()
        elif op == 0x54:
            a &= byte()
        elif op == 0x64:
            a ^= byte()
        elif op == 0x6c:
            a ^= direct[4]
        elif op in (0xd3, 0xc3):
            carry = int(op == 0xd3)
        elif op == 0x33:
            carry, a = divmod(2*a+carry, 256)
        elif op in (0x24, 0x34) or 0x28 <= op <= 0x2f or 0x38 <= op <= 0x3f:
            carry, a = divmod(a + operand(op) + (carry if op >= 0x30 else 0), 256)
        elif op == 0x94 or 0x98 <= op <= 0x9f:
            diff = a - operand(op) - carry
            carry, a = int(diff < 0), diff & 255
        elif op in (0x60, 0x70):
            branch((a == 0) == (op == 0x60))
        elif op in (0x40, 0x50, 0x80):
            branch(op == 0x80 or carry == int(op == 0x40))
        elif op in (0x20, 0x30):
            bit = byte()
            require(0xe0 <= bit <= 0xe7, 'expected accumulator bit')
            branch(bool(a & (1 << (bit-0xe0))) == (op == 0x20))
        elif op in (0xb4, 0xbf):
            lhs, rhs = (a if op == 0xb4 else direct[7]), byte()
            carry = int(lhs < rhs)
            branch(lhs != rhs)
        else:
            raise ValueError(f'unsupported fan instruction {op:02x} at {pc-1:04x}')
    raise ValueError('fan trace exceeded instruction budget')


def table(mem, base, count=6):
    return tuple(mem[base+i] for i in range(count))


def verify(rom):
    require(sha256(rom).hexdigest() == IMAGE, 'image identity mismatch')
    initial = {0xf4f4: 0x0c, 0xf4e3: 4, 0xed05: 100}
    mem, _ = trace(rom, initial, 0x51ef, 0x530f)
    # Advanced mode takes the early return in this loader.
    advanced = {0xf4f4: 0x8c}
    bypass, _ = trace(rom, advanced, 0x51ef, 0x53b9)
    require(bypass == advanced, 'unexpected Advanced mode table initialization')
    up = table(mem, 0xf46a)
    speeds = table(mem, 0xf472, 7)
    width = table(mem, 0xf47a)
    require(up == (50, 57, 64, 71, 78, 85) and speeds == (0, 40, 47, 54, 61, 68, 75),
            'unexpected CPU profile')
    require(width == (10, 8, 8, 8, 8, 8), 'unexpected CPU margins')
    down = tuple(t-h for t, h in zip(up, width))
    # Include the mode-specific postprocessing, then stop before the
    # separate overtemperature logic. These are simulated data only.
    mem.update(advanced)
    cases = 0
    for level in range(1, 8):
        for temp in range(128):
            for cpu, gpu in [(temp, 0), (0, temp), (temp, temp)]:
                selected = gpu if gpu > cpu and gpu > 55 else cpu
                expected = level
                if level < 7 and selected >= up[level-1]:
                    expected += 1
                elif level > 1 and selected <= down[level-2]:
                    expected -= 1
                for idle in (0, 31):
                    inputs = {**mem, 0xf468: cpu, 0xf480: gpu, 0xec62: level, 0xf472: idle}
                    result, reads = trace(rom, inputs, 0x4c6b, 0x4d71)
                    duty = idle if expected == 1 else speeds[expected-1]
                    require(result[0xec62] == expected and result[0xf471] == duty,
                            f'level {level}, CPU {cpu}, GPU {gpu}: unexpected output')
                    if expected < level:
                        require(0xf478+level in reads, 'margin read missing')
                    cases += 1
    # Check the analogous GPU table separately. Both selectors use
    # one-based indices. The core GPU path has no CPU selector override.
    gpu_up = table(mem, 0xf482)
    gpu_width = table(mem, 0xf492)
    gpu_speeds = table(mem, 0xf48a, 7)
    require(gpu_width == (10, 7, 7, 7, 7, 7), 'unexpected GPU margins')
    gpu_down = tuple(t-h for t, h in zip(gpu_up, gpu_width))
    for level in range(1, 8):
        for temp in range(128):
            target = level
            if level < 7 and temp >= gpu_up[level-1]:
                target += 1
            elif level > 1 and temp <= gpu_down[level-2]:
                target -= 1
            inputs = {**mem, 0xf480: temp, 0xec63: level, 0xf433: 4}
            result, reads = trace(rom, inputs, 0x5550, 0x561b)
            require(result[0xec63] == target and result[0xf489] == gpu_speeds[target-1],
                    f'GPU level {level}, temperature {temp}: unexpected output')
            if target < level:
                require(0xf490+level in reads, 'GPU margin read missing')
    # Check mixed inputs on each side of the GPU override, with the fan
    # initially at the first running step and the Quiet idle entry active.
    for cpu, gpu, duty in [(40, 55, 31), (40, 56, 40), (40, 57, 47),
                           (57, 56, 47), (41, 40, 40), (40, 40, 31)]:
        sample = {**mem, 0xf468: cpu, 0xf480: gpu, 0xec62: 2, 0xf472: 31}
        result, _ = trace(rom, sample, 0x4c6b, 0x4d71)
        require(result[0xf471] == duty, 'unexpected GPU override')
    # A negative control in disposable simulated RAM. Increase one margin
    # by one degree and check only the associated falling edge moves.
    for i in range(len(down)):
        shadow = {**mem, 0xf47a+i: width[i]+1, 0xf480: 0}
        for j, limit in enumerate(down):
            for temp in (limit-1, limit, limit+1):
                state = {**shadow, 0xec62: j+2, 0xf468: temp}
                result, _ = trace(rom, state, 0x4c6b, 0x4d71)
                require(result[0xec62] == j+2-int(temp <= limit-int(i == j)),
                        f'unexpected response to simulated margin {i}')
        for temp in (up[i]-1, up[i]):
            state = {**shadow, 0xec62: i+1, 0xf468: temp}
            result, _ = trace(rom, state, 0x4c6b, 0x4d71)
            require(result[0xec62] == i+1+int(temp >= up[i]), 'rise moved with return')
    return up, down, speeds, width, cases, gpu_up, gpu_down


def replay_capture(rom, path):
    """Compare each next output to an isolated decision on a logged Advanced curve."""
    from replay_hysteresis import PROFILES, adjacent, read_csv
    with path.open(encoding='utf-8-sig', newline='') as stream:
        points = list(read_csv(stream))
    require(len(points) >= 2 and len({p.session for p in points}) == 1,
            'supply one recording with at least two samples')
    kind = points[0].session[1]
    require(kind in ('apply', 'test') and points[0].session[2] in PROFILES,
            'expected an applied Quiet or Balanced profile or timed test')
    mem, _ = trace(rom, {0xf4f4: 0x0c, 0xf4e3: 4, 0xed05: 100}, 0x51ef, 0x530f)
    speeds = table(mem, 0xf472, 7)
    scores = dict(unique=0, ambiguous=0, missed=0, skipped=0)
    possible = set()
    for a, b in zip(points, points[1:]):
        if (not adjacent(a, b, kind) or a.gpu is None or a.temp > 127
                or a.floor not in (*speeds, 31) or a.output not in (*speeds, 31)):
            scores['skipped'] += 1
            possible.clear()
            continue
        # At entry or after a discontinuity, the previous software floor
        # could have hidden an idle level. Keep all consistent candidates.
        if not possible:
            possible = {i for i, duty in enumerate(speeds, 1) if duty <= a.output}
        curve = {0xf472+i: max(a.floor, duty) for i, duty in enumerate(speeds)}
        outputs = {}
        for level in possible:
            inputs = {**mem, **curve, 0xf4f4: 0x8c, 0xf468: a.temp,
                      0xf480: a.gpu, 0xec62: level}
            result, _ = trace(rom, inputs, 0x4c6b, 0x4d71)
            outputs[result[0xec62]] = result[0xf471]
        possible = {i for i, duty in outputs.items() if duty == b.output}
        if not possible:
            scores['missed'] += 1
        elif len(set(outputs.values())) > 1:
            scores['ambiguous'] += 1
        else:
            scores['unique'] += 1
    return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('firmware', type=Path)
    parser.add_argument('--csv', nargs='+', type=Path, help='replay exported captures locally')
    args = parser.parse_args()
    try:
        rom = load_image(args.firmware)
        up, down, speeds, width, cases, gpu_up, gpu_down = verify(rom)
        for path in args.csv or ():
            print(path.name, replay_capture(rom, path))
    except (BadZipFile, KeyError, OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(f'16P6EMS1.104: {cases} synthetic CPU-fan decisions matched')
    print(f'896 synthetic GPU decisions matched: up {gpu_up}, down {gpu_down}')
    for i, (rise, fall, gap) in enumerate(zip(up, down, width)):
        print(f'{speeds[i]}% <-> {speeds[i+1]}% stock: up >= {rise} C, '
              f'down <= {fall} C, margin {gap} C')


if __name__ == '__main__':
    main()
