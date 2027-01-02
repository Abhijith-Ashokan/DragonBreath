"""Journal, verify and commit controller changes within a running session."""
from . import profiles, recovery
from .hardware import ADV, BOOST, MODE
from .policies import FAST_TEMP, START_TEMP, STOP_TEMP
from .profiles import CPU_T, GPU, QUIET_IDLE, calibration_curve, check, quiet_curve
from .sensors import heat_warning, temperature_fault


class FanTransitions:
    def track_trial_heat(self, sample):
        # A cool main poll must never erase heat seen between polls.
        if self.active == 'test' and heat_warning(sample):
            self.trial_hot = True

    def quiet_readings(self, sample):
        fresh = self.sensors.transition_readings(sample)
        self.track_trial_heat(fresh)
        return fresh

    def adjust_quiet(self, sample, now):
        # Keep the original fallback deadline if a fast release loses
        # eligibility between sampling and committing the new table.
        fallback = self.quiet.deadlines.copy()
        target = quiet_curve(self.quiet.update(sample['cpu'], now))
        old = self.effective[0]
        if target == old:
            return
        self.board.verify()
        check(self.val(MODE) == ADV and not self.val(BOOST) & 128 and self.tables() == self.effective,
              'Controller settings changed during Quiet.')
        # Persist both sides before changing the first byte. A loss of power
        # can leave either value at any modified step, including during restore.
        recovery.save_profile(self.io, self.turbo_boot, kind=self.active,
                              previous_cpu=old, cpu=target, gpu=GPU, policy=self.policy,
                              early_return=self.early_active,
                              **({'preset': self.preset} if self.preset else {}))
        if self.policy == 'quiet-stop' and old[0] == 0:
            readings = self.quiet_readings(sample)
            check(not temperature_fault(readings) and self.now()-now <= 3,
                  'Telemetry changed before fan start.')
            if self.active == 'test':
                check(readings['cr'] == 0 and readings['cpu'] < START_TEMP and target[0] == QUIET_IDLE,
                      'CPU fan no longer at rest. Retry at idle.')
            elif sample['cpu'] <= CPU_T[0] and readings['cpu'] < START_TEMP:
                # The last sample fell out of band during the recovery save.
                # No curve byte has changed. Require a fresh full interval.
                self.quiet.floor = 0
                self.quiet.requested_at = None
                self.quiet.reason = 'Cooled before startup · waiting for 46 °C'
                return
        elif target[0] == 0:
            readings = self.quiet_readings(sample)
            check(self.policy == 'quiet-stop' and not temperature_fault(readings)
                  and self.now()-now <= 3 and 1400 <= readings['cr'] <= 6500,
                  'Telemetry changed before fan stop.')
            if readings['cpu'] > STOP_TEMP:
                self.quiet.floor = old[0]
                self.quiet.confirmed = True
                self.quiet.released = False
                self.quiet.cool_since = None
                self.quiet.reason = 'Waiting for cooling'
                return
        elif target[0] == QUIET_IDLE:
            readings = self.quiet_readings(sample)
            check(self.quiet.confirmed and 1400 <= readings['cr'] <= 6500
                  and not temperature_fault(readings) and self.now()-now <= 3,
                  'Quiet rotation or telemetry changed before the idle step.')
            limit = FAST_TEMP if self.quiet.fast_release else CPU_T[0]
            if readings['cpu'] > limit:
                # The EC warmed while the recovery record was being saved.
                # Preserve a still-valid normal cooldown, or restart an active
                # thermal hold if the new reading exceeds 50 °C.
                if self.quiet.fast_release or fallback:
                    self.quiet.deadlines = fallback
                    self.quiet.fast_until = None
                    self.quiet.fast_47_until = None
                self.quiet.floor = old[0]
                self.quiet.thermal_floor(readings['cpu'], self.now(), QUIET_IDLE)
                self.quiet.reason = 'Temperature rose during cooldown'
                if self.policy == 'quiet-stop':
                    self.quiet.cool_since = self.quiet.low_since = None
                return
        self.board.update_quiet(old, target)
        self.effective = (target, GPU)
        if self.policy == 'quiet-stop':
            if old[0] > QUIET_IDLE and target[0] == QUIET_IDLE:
                # The dwell starts only after successful hardware readback.
                self.quiet.low_since = self.now()
            if old[0] == 0:
                sample['quiet_start'] = ('trial' if self.active == 'test' else
                                    'hot' if sample['cpu'] > CPU_T[0] else 'early')

    def try_early_return(self, sample, now):
        # Warm starts keep normal cooling. Wait for verified low-speed operation.
        if (not self.quiet.confirmed or self.effective != profiles.QUIET.pair
                or sample['cpu'] > FAST_TEMP or sample['gpu'] >= 50):
            return
        self.board.verify_margins()
        check(self.tables() == self.effective and self.val(MODE) == ADV,
              'Quiet settings changed before the return adjustment.')
        cpu, gpu = self.effective
        recovery.save_profile(self.io, self.turbo_boot, kind=self.active, policy=self.policy,
                              previous_cpu=cpu, cpu=cpu, gpu=gpu, early_return=True)
        fresh = self.quiet_readings(sample)
        check(not temperature_fault(fresh) and fresh['mode'] == ADV and not fresh['boost']
              and 1400 <= fresh['cr'] <= 3200 and self.turbo.enabled() is False
              and self.tables() == self.effective and 0 <= self.now()-now <= 3,
              'Conditions changed before the Quiet return adjustment.')
        if fresh['cpu'] > FAST_TEMP or fresh['gpu'] >= 50:
            # No margin write. Relinquish the unused intent before waiting.
            recovery.save_profile(self.io, self.turbo_boot, kind=self.active, policy=self.policy,
                                  previous_cpu=cpu, cpu=cpu, gpu=gpu)
            return
        self.board.change_margin(restoring=False)
        self.early_active = True

    def adjust_holds(self, sample, now):
        target = self.hold_policy.update(sample, now)
        if target == self.effective:
            return
        self.board.verify()
        check(self.tables() == self.effective, 'Fan curve changed externally.')
        recovery.save_profile(self.io, self.turbo_boot, kind=self.active, policy=self.policy,
                              previous_pair=self.effective, cpu=target[0], gpu=target[1])
        fresh = self.sensors.readings()
        self.track_trial_heat(fresh)
        check(not temperature_fault(fresh) and fresh['mode'] == ADV and not fresh['boost']
              and self.tables() == self.effective and self.now()-now <= 3,
              'Conditions changed during custom cooldown.')
        # Renew a hold if heat returned during the journal write. The next
        # poll can commit it with a new journal. Firmware steps stay available.
        if self.hold_policy.update(fresh, self.now()) != target:
            return
        self.board.update_pair(self.effective, target)
        self.effective = target

    def advance_calibration(self):
        cal = self.calibration
        speed = cal.steps[len(cal.rows)]
        target = profiles.gpu_calibration_curve(speed) if cal.gpu else calibration_curve(speed)
        self.board.verify()
        check(self.tables() == self.effective, 'Fan curve changed externally.')
        if cal.gpu:
            self.io.save(dict(kind='gpu-calibration', policy='fixed', previous_pair=self.effective,
                              cpu=target[0], gpu=target[1]))
        else:
            self.io.save(dict(kind='calibrate', previous=cal.speed, speed=speed))
        # Recheck after the synchronous recovery record write.
        sample = self.sensors.readings()
        check(sample['mode'] == ADV and not sample['boost'] and self.tables() == self.effective,
              'Controller settings changed during calibration.')
        check(10 <= sample['cpu'] < 50 and 10 <= sample['gpu'] < 50 and 1200 <= sample[cal.key] <= 6000
              and abs(sample[cal.key]-cal.rows[-1]['rpm']) <= 0.1*cal.rows[-1]['rpm']
              and self.now()-cal.last <= 3, 'Idle readings changed before the next step.')
        if cal.gpu:
            self.board.update_pair(self.effective, target)
        else:
            self.board.write_calibration_step(speed)
        check(self.tables() == target, 'Calibration readback failed.')
        self.effective = target
        cal.advance(self.now())

    def calibration_tick(self, sample, now):
        cal = self.calibration
        try:
            if sample['mode'] != ADV or sample['boost'] or self.tables() != self.effective:
                reason = 'Controller settings changed externally.'
            else:
                reason = cal.observe(sample, now)
            if not reason and cal.rows and cal.rows[-1]['speed'] == cal.speed:
                self.advance_calibration()
        except Exception:
            self.restore()
            raise
        if reason:
            self.restore()
            if len(cal.rows) < len(cal.steps):
                reason = f'Stopped at {cal.speed}%. '+reason
            self.notice = reason+' '+self.notice
            return self.sensors.readings()
        return sample
