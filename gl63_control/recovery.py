"""Recovery journal and rollback. Clear the record only after verification."""
import time

from .hardware import AUTO, ADV, BOOST, MODE, EARLY_MARGIN, FIRST_MARGIN, MARGIN_KIND
from .profiles import CAL_STEPS, CPU, GPU, FIXED_PRESETS, calibration_curve, check, curves, quiet_record


def save_profile(io, turbo_boot, **record):
    # Carry Turbo ownership through every replacement of the journal.
    if turbo_boot:
        record['restore_turbo_boot'] = turbo_boot
    if record.pop('early_return', False):
        # Older helpers must reject this record, never silently clear it.
        record['operation'] = record['kind']
        record['kind'] = MARGIN_KIND
    io.save(record)


def restore_turbo(turbo, data):
    if 'restore_turbo_boot' not in data:
        return
    boot = data['restore_turbo_boot']
    policy, preset = data.get('policy'), data.get('preset')
    eligible = ((policy in ('quiet', 'quiet-stop', 'custom-no-turbo') and preset is None)
                or (policy == 'balanced' and preset == 'Balanced')
                or (policy == 'fixed' and type(preset) is str and preset in FIXED_PRESETS
                    and (tuple(data['cpu']), tuple(data['gpu'])) == FIXED_PRESETS[preset]))
    check(data.get('kind') in ('test', 'apply') and eligible
          and type(boot) is str and boot and turbo is not None,
          'Invalid or unsupported Turbo recovery record.')
    if boot == turbo.boot_id():
        enabled = turbo.enabled()
        check(enabled is not None, 'Cannot verify Intel Turbo Boost. Retry recovery.')
        if not enabled:
            turbo.set_enabled(True)


def restore_settings(board, data, turbo, trials, *, interrupted):
    """The caller has already checked the write gate and loaded a record."""
    board.verify()
    owned_margin = data['kind'] == MARGIN_KIND
    if owned_margin:
        required = {'kind', 'operation', 'policy', 'previous_cpu', 'cpu', 'gpu'}
        check(required <= data.keys() <= required | {'restore_turbo_boot'}
              and data['operation'] in ('test', 'apply') and data['policy'] == 'quiet'
              and quiet_record(data['previous_cpu'])[0] and quiet_record(data['cpu'])[0]
              and ('restore_turbo_boot' not in data or
                   (type(data['restore_turbo_boot']) is str and data['restore_turbo_boot'])),
              'Invalid Quiet return journal.')
        data = dict(data, kind=data['operation'])
    if data['kind'] == 'boost':
        # Only clear the bit DragonBreath set. Preserve other controller flags.
        board.setbyte(BOOST, board.val(BOOST) & 127)
        check(not board.val(BOOST) & 128, 'Boost still active.')
    else:
        previous = (CPU, GPU)
        if data['kind'] == 'calibrate':
            intended = calibration_curve(data['speed'])
            if 'previous' in data:
                previous = calibration_curve(data['previous'])
                check(CAL_STEPS.index(data['speed']) == CAL_STEPS.index(data['previous'])+1,
                      'Invalid calibration recovery sequence.')
            else:
                check(data['speed'] == CAL_STEPS[0], 'Invalid calibration baseline.')
        elif 'previous_pair' in data:
            check(data['kind'] in ('test', 'apply', 'gpu-calibration')
                  and data.get('policy') in ('fixed', 'custom-no-turbo')
                  and 'preset' not in data, 'Unexpected adaptive recovery record.')
            previous = curves(*data['previous_pair'])
            intended = curves(data['cpu'], data['gpu'])
        elif 'previous_cpu' in data:
            check(data['kind'] in ('test', 'apply') and tuple(data['gpu']) == GPU,
                  'Unexpected Quiet recovery record.')
            intended = (quiet_record(data['cpu']), GPU)
            previous = (quiet_record(data['previous_cpu']), GPU)
        else:
            intended = curves(data['cpu'], data['gpu'])
        check(board.val(MODE) in (AUTO, ADV), 'Unexpected fan mode. External changes detected.')
        if owned_margin:
            # Automatic alone can leave the modified margin in place.
            try:
                early = board.val(FIRST_MARGIN) == EARLY_MARGIN
                board.verify_margins(early)
                if early:
                    board.change_margin(restoring=True)
            except (ValueError, OSError):
                # Fall back to Automatic when possible. Leave the journal
                # intact and never declare the margin or Turbo restored.
                board.io.verify_gate()
                if board.val(MODE) == ADV:
                    board.setbyte(MODE, AUTO)
                raise
        board.setbyte(MODE, AUTO)
        check(board.val(MODE) == AUTO, 'Automatic mode not confirmed.')
        for row, a, b, c in zip(board.tables(), (CPU, GPU), intended, previous):
            check(all(x in (y, z, w) for x, y, z, w in zip(row, a, b, c)),
                  'Automatic selected. External curve change detected. Check settings.')
        board.program((CPU, GPU))
        check(board.tables() == (CPU, GPU) and board.val(MODE) == AUTO, 'Restore verification failed.')
    if owned_margin:
        for delay in (0, 0.3, 1):
            if delay:
                time.sleep(delay)
            board.verify()
            board.verify_margins()
            check(board.val(MODE) == AUTO and board.tables() == (CPU, GPU),
                  'Quiet return restoration could not be confirmed.')
    board.io.verify_gate()
    restore_turbo(turbo, data)
    if interrupted and data.get('preset'):
        trials.invalidate(data['preset'])
    board.io.save(None)
