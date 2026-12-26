"""Attended fan calibration prompts and live results."""
import controller as core


class CalibrationView:
    def dismiss_calibration(self):
        self.cal_hidden=True
        self.cal_card.set_visible(False)

    def ask_gpu_calibration(self):
        warning='Simulation only. ' if self.demo else 'Experimental hardware writes. '
        self.confirm('Measure GPU fan response at idle?',
            warning+'The GPU minimum rises from 53% to 59% and 65% for 20 seconds each. '
            'Keep both chips below 50 °C and stop if airflow sounds abnormal. '
            'The CPU curve stays original. The helper attempts to restore Automatic. '
            'Completed steps are recorded without approving any profile.',
            'Start GPU calibration',lambda:self.command('calibrate',gpu=True))

    def ask_calibration(self):
        warning=('Simulation only. No hardware access.' if self.demo else
                 'Experimental EC writes below the usual idle request can stall the fan. '
                 'Keep the laptop idle, awake and attended. Stop if anything sounds wrong. '
                 'Recovery after a crash or power loss is not guaranteed.')
        self.confirm('Calibrate CPU fan at idle?',
            warning+'\n\nAbout 2 minutes. Start at 40% and step down to 25% while readings remain stable. '
            'Only the CPU idle point changes in Advanced mode. The helper attempts to restore Automatic on exit.'
            '\n\nThis measures an already spinning fan. No profile will be saved or applied.',
            'Start calibration',lambda:self.command('calibrate'))

    def update_calibration(self,s):
        cal=s.get('calibration')
        active=s.get('active')=='calibrate'
        self.editor.set_visible(not active)
        if active or not cal:
            self.cal_hidden=False
        if active and self.view and not self.cal_card.get_visible():
            self.view.show('Fan control')
        self.cal_card.set_visible(bool(cal) and not self.cal_hidden)
        if not cal:
            return
        chip=cal.get('chip','CPU')
        steps=core.profiles.GPU_STEPS if chip=='GPU' else core.CAL_STEPS
        rows=cal['rows']
        speed=cal['speed']
        self.cal_title.set_text(('Demo · ' if self.demo else '')+
                                (chip+' calibration' if active else chip+' calibration results'))
        if active:
            self.cal_detail.set_text(f"Step {len(rows)+1} of {len(steps)}  ·  {speed}%  ·  "
                                     f"{cal['phase']}  ·  {cal['remaining']} s left in step")
        elif chip=='GPU' and rows:
            self.cal_detail.set_text('Measured GPU running speeds only. Lower startup speeds remain untested.')
        elif rows:
            best=min(rows,key=lambda row:row['rpm'])
            delta=rows[0]['rpm']-best['rpm']
            if len(rows)==1:
                result='Only the baseline settled.'
            elif delta<100:
                result='No clear reduction from 40% (under 100 RPM).'
            else:
                result=f"Lowest median at {best['speed']}% · {delta:,} RPM below the 40% baseline."
            self.cal_detail.set_text(result+' Running speeds only. No profile changed.')
        else:
            self.cal_detail.set_text('No completed readings. No profile changed.')
        for i,(median,span) in enumerate(self.cal_labels):
            self.cal_columns[i].set_visible(i<len(steps))
            if i>=len(steps):
                continue
            self.cal_columns[i].get_first_child().set_text(f'{steps[i]}%')
            if i<len(rows):
                row=rows[i]
                median.set_text(f"{row['rpm']:,}")
                span.set_text(f"{row['low']}–{row['high']}")
            else:
                median.set_text('…' if steps[i]==speed else '—')
                span.set_text('')
        self.cal_dismiss.set_visible(not active)
