"""Linux process interruption rehearsal on temporary files only. No EC interface."""
import argparse
from hashlib import sha256
import json
import multiprocessing as mp
import os
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from verify_fan_hysteresis import IMAGE, load_image, require, table, trace
from verify_margin_recovery import ADV, AUTO, MARGIN, MODE, STOCK, _readback, _simulate

FLAGS = 0xf498
TRIAL = (7, *STOCK[1:])
# Two matching GL63 snapshots. Flags are a precondition, never a target.
OBSERVED = (
    12, 6,
    50, 57, 64, 71, 78, 85, 0, 40, 47, 54, 61, 68, 75, 10, 8, 8, 8, 8, 8,
    55, 60, 65, 70, 75, 80, 0, 53, 59, 65, 71, 77, 83, 10, 7, 7, 7, 7, 7,
)
STEPS = ('journal', 'open_mode', 'advanced', 'closed_mode', 'open_margin',
         'changed', 'closed_margin', 'confirmed')
RESTORE = ('gate_closed', 'open_restore', 'original', 'closed_restore',
           'open_auto', 'automatic', 'closed_auto', 'verified', 'cleared')


def sync_directory(root):
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(root, name, data):
    # Commit a complete model snapshot per boundary. A line between two
    # snapshots does not emulate a torn transaction on a physical device.
    tmp = root / (name + '.tmp')
    with tmp.open('w', encoding='ascii') as stream:
        json.dump(data, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(root / name)
    sync_directory(root)


def load(root, name):
    return json.loads((root / name).read_text(encoding='ascii'))


def snapshot(root):
    return {int(k): v for k, v in load(root, 'model').items()}


def config(mem):
    return [mem[MODE], mem[FLAGS], *table(mem, 0xf46a), *table(mem, 0xf472, 7),
            *table(mem, MARGIN), *table(mem, 0xf482), *table(mem, 0xf48a, 7),
            *table(mem, 0xf492)]


def baseline(rom):
    require(sha256(rom).hexdigest() == IMAGE, 'wrong image')
    mem, _ = trace(rom, {MODE: AUTO, 0xf4e3: 4, 0xed05: 100}, 0x51ef, 0x530f)
    # Start with zero unrelated flags to reproduce the captured case.
    mem, _ = trace(rom, {**mem, FLAGS: 0, 0xf433: 0}, 0x530f, 0x533c)
    require(tuple(config(mem)) == OBSERVED, 'model differs from observed baseline')
    require(_readback(rom, mem) == STOCK, 'unexpected initial margins')
    return mem


def record(rom):
    return dict(image=IMAGE, original=config(baseline(rom)), trial=7, schema=2)


def inspect_state(rom, root):
    require(load(root, 'intent') == record(rom), 'unrecognized journal')
    mem = snapshot(root)
    require(_readback(rom, mem) in (STOCK, TRIAL) and mem[MODE] in (AUTO, ADV),
            'unrecognized mode or margin')
    require(config({**mem, MODE: AUTO, MARGIN: 10}) == config(baseline(rom)),
            'unrelated table change')
    return mem


def worker(rom, root, recovering, channel):
    def checkpoint(name):
        channel.send(name)
        require(channel.recv() == 'continue', 'supervisor stopped')

    def change(field, value, steps):
        before = inspect_state(rom, root)
        require(load(root, 'gate') is False, 'unexpected gate')
        save(root, 'gate', True)
        checkpoint(steps[0])
        require(before == inspect_state(rom, root), 'model changed')
        updated = _simulate(rom, before, field, value)
        save(root, 'model', updated)
        checkpoint(steps[1])
        save(root, 'gate', False)
        checkpoint(steps[2])
        require(config(inspect_state(rom, root)) == config(updated), 'readback mismatch')

    intent = root / 'intent'
    if not recovering:
        require(not intent.exists() and load(root, 'gate') is False, 'pending recovery')
        require(config(snapshot(root)) == config(baseline(rom)), 'unexpected start')
        save(root, 'intent', record(rom))
        checkpoint('journal')
        change(MODE, ADV, STEPS[1:4])
        change(MARGIN, 7, STEPS[4:7])
        current = inspect_state(rom, root)
        require(current[MODE] == ADV and _readback(rom, current) == TRIAL, 'trial failed')
        checkpoint('confirmed')
        return
    # Simulated gate belongs exclusively to this rehearsal.
    save(root, 'gate', False)
    if not intent.exists():
        require(config(snapshot(root)) == config(baseline(rom)), 'missing intent')
        return
    checkpoint('gate_closed')
    if inspect_state(rom, root)[MARGIN] == 7:
        change(MARGIN, 10, RESTORE[1:4])
    if inspect_state(rom, root)[MODE] == ADV:
        change(MODE, AUTO, RESTORE[4:7])
    require(config(inspect_state(rom, root)) == config(baseline(rom)), 'restore incomplete')
    require(load(root, 'gate') is False, 'gate still open')
    checkpoint('verified')
    intent.unlink()
    sync_directory(root)
    checkpoint('cleared')


def supervise(rom, root, recovering, stop=None):
    # Child blocks at each checkpoint. SIGKILL bypasses its cleanup handlers.
    ctx = mp.get_context('spawn')
    parent, child = ctx.Pipe()
    task = ctx.Process(target=worker, args=(rom, root, recovering, child))
    task.start()
    child.close()
    killed = False
    try:
        while True:
            require(parent.poll(10), 'child timed out')
            try:
                stage = parent.recv()
            except EOFError:
                break
            if stage == stop:
                task.kill()
                killed = True
                break
            parent.send('continue')
        task.join(5)
        require(killed == (stop is not None), 'checkpoint was not reached')
        require(task.exitcode == (-signal.SIGKILL if killed else 0), 'unexpected child exit')
    finally:
        parent.close()
        if task.is_alive():
            task.kill()
            task.join()
        task.close()


def rehearse(rom, trial_stop=None, recovery_stop=None):
    initial = baseline(rom)
    with TemporaryDirectory(prefix='gl63-model-') as tmp:
        root = Path(tmp)
        save(root, 'model', initial)
        save(root, 'gate', False)
        supervise(rom, root, False, trial_stop)
        require((root / 'intent').exists(), 'missing journal')
        if recovery_stop:
            supervise(rom, root, True, recovery_stop)
        supervise(rom, root, True)
        restored = snapshot(root)
        require(config(restored) == config(initial) and _readback(rom, restored) == STOCK,
                'final table mismatch')
        require(load(root, 'gate') is False and not (root / 'intent').exists(),
                'incomplete cleanup')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('firmware', type=Path)
    image = load_image(parser.parse_args().firmware)
    rehearse(image)
    for name in STEPS:
        rehearse(image, trial_stop=name)
    for name in RESTORE:
        rehearse(image, recovery_stop=name)
    print(f'Offline only. Normal run, {len(STEPS)} trial kills and '
          f'{len(RESTORE)} recovery kills passed. No EC access.')
