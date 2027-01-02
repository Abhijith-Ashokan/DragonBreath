"""Offline only. Check GL63 margin handling in a private dictionary."""
import argparse
from hashlib import sha256
from pathlib import Path

from verify_fan_hysteresis import IMAGE, load_image, require, table, trace

MODE, MARGIN = 0xf4f4, 0xf47a
AUTO, ADV = 0x0c, 0x8c
STOCK = (10, 8, 8, 8, 8, 8)


def _readback(rom, state):
    """Trace six independent read payloads against the simulated memory."""
    values = []
    for offset in range(6):
        mem = {**state, 0xf095: 0x80, 0xef92: (MARGIN & 255) + offset}
        result, reads = trace(rom, mem, 0x3d4e, 0x3d74)
        require(MARGIN + offset in reads, 'unexpected read address')
        values.append(result[0xef8f])
    return tuple(values)


def _simulate(rom, state, field, value):
    """Two staged data bytes after decoded WR_EC, then a single queued event."""
    allowed = {(MARGIN, 6), (MARGIN, 7), (MARGIN, 10), (MODE, AUTO), (MODE, ADV)}
    require((field, value) in allowed,
            'unexpected simulated case')
    before = dict(state)
    mem = {**state, 0xf095: 0x81, 0xf096: 0, 0xec15: 0}
    for byte in (field & 255, value):
        mem[0xef92] = byte
        mem, _ = trace(rom, mem, 0x3d4e, 0x3dc2)
    require(mem[0xf096] == 0 and mem[0xec15] == 1 and mem[0xec16] == field & 255,
            'unexpected transaction or queue result')
    mem, _ = trace(rom, mem, 0x4eeb, 0x4f8f)
    require(mem[0xec15] == 0, 'event still pending')

    def page(data):
        return {k: v for k, v in data.items() if 0xf400 <= k < 0xf500}

    require(page(mem) == {**page(before), field: value}, 'unexpected page change')
    return mem


def verify_recovery(rom, width):
    require(width in (6, 7), "unsupported case")
    require(sha256(rom).hexdigest() == IMAGE, 'image identity mismatch')
    initial = {MODE: AUTO, 0xf4e3: 4, 0xed05: 100}
    stock, _ = trace(rom, initial, 0x51ef, 0x530f)
    require(table(stock, MARGIN) == STOCK, 'unexpected baseline')
    adv = _simulate(rom, stock, MODE, ADV)
    trial = _simulate(rom, adv, MARGIN, width)
    expected_table = (width, *STOCK[1:])
    require(_readback(rom, trial) == expected_table, "unexpected trial readback")
    auto = _simulate(rom, trial, MODE, AUTO)
    require(_readback(rom, auto) == expected_table, 'mode-only outcome changed')
    for state in (trial, auto):
        restored = _simulate(rom, state, MARGIN, 10)
        require(_readback(rom, restored) == STOCK, 'explicit restoration failed')
    for start, stop in [(0x51ef, 0x53b9), (0x63c4, 0x6458)]:
        bypass, _ = trace(rom, trial, start, stop)
        require(bypass == trial, 'unexpected Advanced reload')
    loaded, _ = trace(rom, auto, 0x51ef, 0x530f)
    require(table(loaded, MARGIN) == STOCK, 'primary reload failed')
    # Split around the external selector call. Supply both return classes.
    prefix, _ = trace(rom, auto, 0x63c4, 0x63d1)
    alternatives = []
    for flag in (0, 1):
        result, _ = trace(rom, prefix, 0x63d6, 0x6458, r7=flag)
        alternatives.append((table(result, 0xf46a), table(result, MARGIN)))
    require(alternatives == [((50, 57, 64, 71, 78, 85), STOCK),
                             ((50, 56, 62, 68, 74, 80), (10, 7, 7, 7, 7, 7))],
            'unexpected alternate table')
    cases = 0
    for level in range(1, 8):
        for temp in range(128):
            for cpu, gpu in ((temp, 0), (0, temp), (temp, temp)):
                selected = gpu if gpu > max(cpu, 55) else cpu
                for floor in (0, 31):
                    inputs = {0xec62: level, 0xf468: cpu, 0xf480: gpu, 0xf472: floor}
                    base, _ = trace(rom, {**adv, **inputs}, 0x4c6b, 0x4d71)
                    test, _ = trace(rom, {**trial, **inputs}, 0x4c6b, 0x4d71)
                    expected = (base[0xec62], base[0xf471])
                    if level == 2 and 41 <= selected <= 50-width:
                        require(expected == (2, 40), 'unexpected stock decision')
                        expected = (1, floor)
                    require((test[0xec62], test[0xf471]) == expected, 'unintended change')
                    cases += 1
    return cases, alternatives


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('firmware', type=Path)
    args = parser.parse_args()
    image = load_image(args.firmware)
    print('Offline simulation only. No hardware access.')
    for margin in (6, 7):
        count, tables = verify_recovery(image, margin)
        print(f'First margin: 10 -> {margin} -> Automatic still {margin} -> explicit restore 10.')
        print(f'{count} decision pairs checked. Only first return changed (40 -> {50-margin} C).')
        print('Both loaders bypassed in Advanced. Primary reload in Automatic -> 10.')
        print('Conditional CPU reload in Automatic (rise, margin):', tables)
