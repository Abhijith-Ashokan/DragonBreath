"""Tray availability, session handoffs and switch confirmation."""
import time

from gi.repository import GLib

import controller as core
from desktop.profiles import BALANCED_NOTICE, CUSTOM_NOTICE, PROFILES, limited_target


class SessionSwitching:
    def tray_status(self,available):
        self.tray_ready=available
        self.hidebtn.set_visible(available)
        if available:
            self.tray_loss=None
            self.awaiting_tray=False
            if self.login_prompt:
                self.login_prompt=False
                GLib.idle_add(self.offer_startup)
        else:
            if self.return_to_tray:
                self.handoff=None
            self.cancel_tray_request()
            # GNOME can temporarily drop the watcher during lock or suspend.
            # Invalidate actions immediately, but allow the tray to come back.
            if (not self.awaiting_tray and not self.closing and not self.win.get_visible()
                    and self.tray_loss is None):
                self.tray_loss=object()
                GLib.timeout_add(10000,self.check_tray_loss,self.tray_loss)
        self.update_tray_quiet()

    def offer_startup(self):
        if (self.tray_ready and not self.proc and self.editable() and self.chosen in PROFILES
                and self.events.rules.prompt_login and not self.win.get_visible()):
            self.request_switch(self.chosen, from_tray=True)
        return GLib.SOURCE_REMOVE

    def check_tray_loss(self,token):
        def pending():
            return (self.tray_loss is token and not self.tray_ready and not self.closing
                    and not self.win.get_visible())

        def checked(locked):
            if pending():
                if locked:
                    GLib.timeout_add(10000,self.check_tray_loss,token)
                else:
                    self.present_window()

        if pending():
            self.tray.check_screen_lock(checked)
        return GLib.SOURCE_REMOVE

    def cancel_tray_request(self):
        self.tray_prompt=None
        self.tray_auth=None
        self.return_to_tray=False

    def active_profile(self):
        sample=self.sample or {}
        if sample.get('active')=='apply':
            if 'quiet_floor' in sample:
                return 'Balanced' if self.policy()=='balanced' else 'Quiet'
            return self.fixed_preset() or 'Custom'
        if sample.get('active')=='boost':
            return 'Cooler Boost'
        if (not sample.get('active') and not sample.get('pending') and sample.get('original')
                and sample.get('mode')==core.AUTO and not sample.get('boost')):
            return 'Automatic'
        return None

    def tray_choices(self):
        s=self.sample or {}
        if (self.events.plan or self.demo or not self.tray_ready or self.closing or self.force_exit or self.leaving
                or self.waiting or self.drag or self.handoff or self.tray_prompt
                or self.tray_auth or s.get('pending')):
            return set()
        choices=set()
        if self.control and self.proc and s.get('active'):
            choices.add('Automatic')
        if s.get('warning') or s.get('boost'):
            return choices
        if not self.proc or self.can_switch() or self.ready_to_start():
            choices.update((*PROFILES,'Cooler Boost'))
            choices.discard(self.active_profile())
        return choices

    def quiet_options(self):
        checked=self.active_profile()=='Quiet'
        sample=self.sample or {}
        enabled=('Automatic' if checked else 'Quiet') in self.tray_choices()
        return checked,enabled and not (sample.get('warning') or sample.get('boost'))

    def update_tray_quiet(self):
        if self.tray:
            self.tray.set_quiet(*self.quiet_options())
            self.tray.set_profiles(self.active_profile(),self.tray_choices())

    def toggle_quiet(self,checked):
        if self.quiet_options()==(checked,True):
            self.tray_profile('Automatic' if checked else 'Quiet')

    def tray_profile(self,target):
        if target in self.tray_choices():
            self.request_switch(target,from_tray=True)

    def request_switch(self,target,from_tray=False):
        # Only the confirmation can authorize an exact action. Recheck the
        # helper, run and options again when the dialog returns.
        self.events.cancel_deferred()
        hidden=from_tray and not self.win.get_visible()
        if from_tray:
            self.present_window()
        process=self.proc
        run=self.runs.current
        settings=(self.allow_stop,self.disable_turbo,self.return_43,self.events.rules)
        switching=self.can_switch()
        op=self.target_operation(target)
        name=target[0] if isinstance(target,tuple) else target
        if target=='Quiet':
            name='Quiet with fan stop' if self.allow_stop else 'continuous Quiet'
        if target=='Automatic':
            title='Restore Automatic?'
            body='End the current run and restore the original settings.'
            action='Restore Automatic'
        else:
            body='First restore and verify Automatic. ' if switching else ''
            if not self.control:
                body+='Ubuntu will request administrator access. '
            if op=='test':
                seconds=90 if target=='Balanced' else 30
                title=f'Test {name} for {seconds} seconds?'
                body+='Stay at idle during the trial. After a successful test, choose Apply profile.'
                action=f'Test {seconds} s'
            elif op=='boost':
                title='Run Cooler Boost for 60 seconds?'
                if switching and self.events.rules.return_boost and self.events.current():
                    body+='After normal expiry, recheck Automatic and try to resume the previous profile.'
                else:
                    body+='This returns to Automatic when the timer ends.'
                action='Start boost'
            elif op=='check':
                title='Check '+name+' before switching?'
                body+='Check previous trials first. Confirm the test or application separately.'
                action='Check profile'
            else:
                title='Apply '+name+'?'
                body+='The profile can keep running in the tray.'
                action='Apply profile'
            body+=' Stay nearby and check fan rotation. Restore before sleep or shutdown.'
            if target=='Quiet':
                body+=self.turbo_detail()
            elif limited_target(target):
                body+=CUSTOM_NOTICE
            elif target=='Balanced':
                body+=BALANCED_NOTICE
            if isinstance(target,str) and target in PROFILES and target!='Quiet':
                body+=self.preset_turbo_detail(target)
            if switching and (self.active_profile()=='Quiet' or self.custom_limit
                              or self.events.rules.limited(self.active_profile())):
                body+=' Any previous Turbo change owned by DragonBreath is restored first.'
        token=self.tray_prompt=object()
        self.update_tray_quiet()

        def respond(accepted):
            if self.tray_prompt is not token:
                return
            self.tray_prompt=None
            self.update_tray_quiet()
            if not accepted:
                if hidden:
                    self.minimize()
                return
            if (self.proc is not process or self.runs.current is not run
                    or self.can_switch()!=switching or self.target_operation(target)!=op
                    or settings!=(self.allow_stop,self.disable_turbo,self.return_43,self.events.rules)
                    or (from_tray and target not in self.tray_choices())
                    or (not from_tray and not switching)):
                self.message.set_text('Session changed. Check the current mode before trying again.')
                return
            if target=='Automatic':
                if hidden:
                    self.end_control('hide')
                else:
                    self.command('restore')
                return
            self.return_to_tray=hidden and op=='apply'
            if switching:
                self.begin_switch(target,op)
            elif self.control:
                self.start_target(target,op)
            else:
                self.launch(True)
                if self.proc:
                    self.tray_auth=(self.proc,target,op,settings,core.clock(),time.monotonic())
                    self.refresh()

        self.confirm(title,body,action,lambda:respond(True),lambda:respond(False))

    def can_hide_applied(self):
        s=self.sample or {}
        return bool(self.control and self.proc and s.get('active')=='apply'
                    and not (self.waiting or self.leaving or s.get('warning') or s.get('pending')))

    def minimize(self):
        if self.tray_ready and not self.demo and not self.closing and (
                not self.control or self.can_hide_applied()):
            self.win.set_visible(False)

    def ready_to_start(self):
        s=self.sample or {}
        return bool(s.get('original') and s.get('mode')==core.AUTO and not s.get('active')
                    and not s.get('boost') and not s.get('pending') and not s.get('warning')
                    and 10<=s['cpu']<70 and 10<=s['gpu']<65)

    def switch_session_ready(self):
        s=self.sample or {}
        return bool(self.proc and self.control and s.get('active')=='apply'
                    and not (self.waiting or self.leaving or self.closing or self.force_exit
                             or self.handoff or s.get('pending') or s.get('end_reason'))
                    and s.get('mode')==core.ADV and not s.get('boost'))

    def can_switch(self):
        s=self.sample or {}
        return self.switch_session_ready() and not s.get('warning') and (
            10<=s['cpu']<70 and 10<=s['gpu']<65)

    def begin_switch(self,target,op):
        if self.can_switch():
            if op=='boost':
                self.events.arm_boost()
            self.handoff=(target,op)
            self.command('restore')

    def start_target(self,target,op):
        if (not self.control or not self.editable() or not self.ready_to_start()
                or op!=self.target_operation(target) or op not in ('test','apply','boost')):
            self.return_to_tray=False
            self.message.set_text('Switch stopped. Verify the readings and choose the profile again.')
            return
        if op!='boost':
            self.select_target(target)
        self.command(op)
