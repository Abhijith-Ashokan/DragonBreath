#!/usr/bin/python3 -I
"""Unprivileged GNOME frontend."""
import collections
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import tempfile
import time
import gi
gi.require_version('Gtk','4.0')
gi.require_version('Adw','1')
gi.require_version('Gdk','4.0')
gi.require_foreign('cairo')
from gi.repository import Adw, Gtk, Gdk, GLib, Gio
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import controller as core
from desktop.tray import Tray
from desktop.sleep_guard import SleepGuard
from desktop.session_power import SessionPower, eligible, LAST
from desktop.power_status import PowerStatus
from version import VERSION

from desktop.calibration import CalibrationView
from desktop.dashboard import CSS, Dashboard, add, box, button, highlight, label, hover_readings, profile_color
from desktop.diagnostics import checked, display
from desktop.history import HistoryView
from desktop.preferences import Preferences
from desktop.profiles import PROFILES, ProfileEditor
from desktop.run_stats import IntelPackage, RunHistory
from desktop.switching import SessionSwitching


class DragonBreath(Adw.Application, HistoryView, SessionSwitching, ProfileEditor, CalibrationView):
    def __init__(self,demo=False,start_in_tray=False):
        super().__init__(application_id='io.github.gl63.DragonBreath'+('Demo' if demo else ''),
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.demo=demo
        self.return_43=False  # Opt in again after restarting the app.
        self.win=self.proc=self.sample=None
        self.control=self.closing=self.waiting=False
        self.stamps=collections.deque(maxlen=60)
        self.hist=[collections.deque(maxlen=60) for _ in range(2)]
        self.temps=[collections.deque(maxlen=60) for _ in range(2)]
        self.demo_config=tempfile.TemporaryDirectory() if demo else None
        self.prefs=Preferences(self.demo_config.name if demo else None)
        self.runs=RunHistory(self.demo_config.name if demo else None)
        self.intel=None if demo else IntelPackage()
        self.power=None
        self.events=SessionPower(self)
        self.guard=SleepGuard(self.prepare_sleep,self.events.resume)
        self.requests=collections.deque()
        self.saved_profile=None
        self.custom_limit=False
        self.holds=(0, 0)
        self.preview = None
        self.compare = []
        self.view = None
        self.export_dialog=None
        self.tray=None
        self.tray_ready=False
        self.tray_loss=None
        self.awaiting_tray=start_in_tray and not demo
        self.login_prompt=self.awaiting_tray and self.events.rules.prompt_login
        self.tray_prompt=None
        self.tray_auth=None
        self.return_to_tray=False
        self.leaving=None
        self.force_exit=False
        self.drag=None
        self.hover=None
        self.focus_step=0
        self.selected=0
        self.handoff=None
        self.settings_ok=True
        try:
            name,self.allow_stop,self.disable_turbo=self.prefs.choices()
            startup=self.events.rules.startup
            if startup!=LAST:
                selected=self.events.resolve(startup)
                name=selected[0] if isinstance(selected,tuple) else selected or 'Quiet'
            if name not in PROFILES:
                entry=self.prefs.profiles().get(name)
                if entry:
                    self.saved_profile=(name,*entry)
                    self.custom_limit=entry[1]
                else:
                    name='Quiet'
        except (OSError,ValueError,RecursionError):
            self.settings_ok=False
            name,self.allow_stop,self.disable_turbo='Quiet',True,True
        self.chosen=name
        self.adaptive=name in ('Quiet','Balanced')
        pair=self.saved_profile[1] if self.saved_profile else PROFILES[name]
        self.values=[row[:] for row in pair]
        self.last=0
        self.monitor_time=None

    def do_activate(self):
        if self.win:
            self.present_window()
            return
        css=Gtk.CssProvider()
        if hasattr(css,'load_from_string'):
            css.load_from_string(CSS.decode())
        else:
            css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),css,800)
        self.win=Adw.ApplicationWindow(application=self,title='DragonBreath • GL63 Fan Control',
                                        default_width=1040, default_height=736)
        self.win.connect('close-request',self.close_window)
        quit_action=Gio.SimpleAction.new('quit',None)
        quit_action.connect('activate',lambda *_: self.quit_app())
        self.add_action(quit_action)
        self.set_accels_for_action('app.quit',['<Control>q'])
        self.win.set_icon_name('io.github.gl63.DragonBreath')
        head=Adw.HeaderBar()
        icon=HERE/'dragonbreath.png'
        if not icon.exists():
            icon=HERE/'icons'/'dragonbreath-48.png'
        logo=Gtk.Image.new_from_file(str(icon))
        logo.set_pixel_size(30)
        titlebar=Adw.WindowTitle(title='DragonBreath',subtitle='MSI GL63 8RC')
        head.set_title_widget(titlebar)
        self.connectbtn=button('Connect',self.connect_device)
        head.pack_start(self.connectbtn)
        self.unlock=button('Enable controls',self.authorize,'suggested-action')
        head.pack_end(self.unlock)
        menu=Gio.Menu()
        actions=[('runs','Run history',self.show_runs)]
        if not self.demo:
            actions.append(('launcher','Dragon Center button…',self.launcher_setup))
        actions.append(('about','About DragonBreath',self.about))
        for name,title,callback in actions:
            action=Gio.SimpleAction.new(name,None)
            action.connect('activate',lambda *_,cb=callback:cb())
            self.add_action(action)
            menu.append(title,'app.'+name)
        menu.append('Quit DragonBreath','app.quit')
        head.pack_end(Gtk.MenuButton(icon_name='open-menu-symbolic',menu_model=menu,
                                     tooltip_text='Application menu'))
        self.state=label('Demo' if self.demo else 'Offline','gl-chip')
        self.history=Gtk.ToggleButton(label='Temp °C', valign=Gtk.Align.CENTER)
        self.history.connect('toggled',self.history_mode)
        self.hidebtn=button('To tray',self.minimize)
        self.hidebtn.set_visible(False)
        head.pack_start(self.hidebtn)
        self.calibrate=button('Calibrate CPU',self.ask_calibration)
        self.calibrate_gpu=button('Calibrate GPU',self.ask_gpu_calibration)
        self.cards=box(False,10)
        self.cards.set_homogeneous(True)
        self.metrics=[]
        self.ec_labels=[]
        self.card_headers=[]
        self.compact_labels=[]
        self.run_labels=[]
        for i, name in enumerate(('Intel Core i7-8750H', 'GeForce GTX 1050')):
            card=box(True,6,('card','gl-card'))
            t=label('— °C','gl-number',True)
            r=label('— RPM','gl-rpm')
            plot=Gtk.DrawingArea(content_height=36,hexpand=True)
            plot.set_draw_func(self.render,i)
            hover_readings(plot, lambda w,x: self.live_tip(w,x,mini=True))
            self.metrics.append((t,r,plot))
            summary=label('','gl-note gl-pct')
            summary.set_visible(False)
            summary.set_tooltip_text('Minimum and maximum temperature and RPM since this run began')
            self.run_labels.append(summary)
            chip = label(('CPU','GPU')[i], 'gl-kicker '+('gl-cpu','gl-gpu')[i])
            heading=add(box(), chip, label(name,'dim-label gl-note',True))
            self.card_headers.append(heading)
            if i==0:
                self.intel_label=label('','dim-label gl-note')
                self.intel_label.set_tooltip_text('Intel package temperature from Linux coretemp. The main CPU reading comes from the embedded controller.')
                heading.append(self.intel_label)
            ec=label('','dim-label gl-note')
            ec.set_tooltip_text('Reported EC percentage, sampled before any change in the Quiet minimum. Experimental.')
            heading.append(ec)
            self.ec_labels.append(ec)
            compact_chip=label(('CPU','GPU')[i], 'gl-kicker '+('gl-cpu','gl-gpu')[i])
            compact_chip.set_visible(False)
            self.compact_labels.append(compact_chip)
            add(card, heading, add(box(),compact_chip,t,r), plot, summary)
            self.cards.append(card)
        self.message=label('','gl-note',True)
        self.message.set_wrap(True)
        self.message.set_selectable(True)
        self.choose=box(False,8)
        self.choose.set_homogeneous(True)
        self.presets={}
        for name in (*PROFILES, 'Automatic'):
            b=button('', lambda n=name:self.preview_preset(n),'gl-choice')
            sub=label('', 'gl-note')
            b.set_child(add(box(True,4),label(name,'heading'),sub))
            self.presets[name]=(b,sub)
            self.choose.append(b)
        self.tab=Gtk.ToggleButton(label='CPU')
        self.tab2=Gtk.ToggleButton(label='GPU')
        self.tab2.set_group(self.tab)
        self.tab.set_active(True)
        self.tab.connect('toggled',self.switch,0)
        self.tab2.connect('toggled',self.switch,1)
        tabs=add(box(False,0,('linked',)),self.tab,self.tab2)
        self.library=button('Custom profiles…',self.profiles)
        row=add(box(),label('Fan curves','title-3',True),self.library,tabs)
        self.description=label('','gl-note dim-label')
        self.description.set_wrap(True)
        self.description.set_hexpand(True)
        self.precise=Gtk.ToggleButton(label='Fine tune',valign=Gtk.Align.CENTER)
        self.precise.connect('toggled',self.show_scales)
        self.plot=Gtk.DrawingArea(content_height=176,hexpand=True,vexpand=True,focusable=True)
        hover_readings(self.plot,self.curve_tooltip)
        drag=Gtk.GestureDrag.new()
        drag.set_button(1)
        drag.connect('drag-begin',self.begin_drag)
        drag.connect('drag-update',self.move_drag)
        drag.connect('drag-end',self.end_drag)
        drag.connect('cancel',self.cancel_drag)
        self.plot.add_controller(drag)
        motion=Gtk.EventControllerMotion.new()
        motion.connect('motion',self.rollover)
        motion.connect('leave',self.leave_plot)
        self.plot.add_controller(motion)
        keys=Gtk.EventControllerKey.new()
        keys.connect('key-pressed',self.key_step)
        self.plot.add_controller(keys)
        self.plot.connect('notify::has-focus',lambda *_: self.plot.queue_draw())
        self.plot.set_draw_func(self.render,2)
        self.knobs=box(False,4)
        self.knobs.set_homogeneous(True)
        self.scales=[]
        for j in range(7):
            col=box(True,2)
            cap=label('','gl-note dim-label')
            pct=label('','gl-pct')
            cap.set_xalign(.5)
            pct.set_xalign(.5)
            scale=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0,100,1)
            scale.set_draw_value(False)
            scale.set_round_digits(0)
            scale.set_hexpand(True)
            scale.connect('value-changed',self.slide,j)
            self.scales.append((scale,cap,pct))
            self.knobs.append(add(col,cap,scale,pct))
        self.knobs.set_visible(False)
        self.stop_toggle=Gtk.CheckButton(label='Allow fan stop',active=self.allow_stop)
        self.stop_toggle.connect('toggled',self.stop_changed)
        self.stop_toggle.set_tooltip_text('Quiet only · Start after 3 seconds at 46–50 °C or immediately above 50 °C.')
        self.turbo_toggle=Gtk.CheckButton(label='Disable Turbo Boost',active=self.disable_turbo)
        self.turbo_toggle.connect('toggled',self.turbo_changed)
        self.turbo_toggle.set_tooltip_text('Quiet only · Limit CPU boost for all apps during this run. Restore the prior setting on exit.')
        self.custom_toggle=Gtk.CheckButton(label='Disable Turbo Boost for this custom curve')
        self.custom_toggle.connect('toggled', self.custom_changed)
        self.custom_toggle.set_tooltip_text('Applies to all apps. Save under a new name to remember this choice.')
        self.hold_row=add(box(False,8),label('Experimental cooldown','gl-note',True))
        self.hold_menus=[]
        for chip in ('CPU','GPU'):
            menu=Gtk.DropDown.new_from_strings(['Off','15 s','30 s'])
            menu.set_tooltip_text('Hold higher '+chip+' steps after cooling. Session only. Requires a matching trial.')
            menu.connect('notify::selected',self.hold_changed)
            self.hold_menus.append(menu)
            add(self.hold_row,label(chip),menu)
        self.return_toggle=Gtk.CheckButton(label='Earlier return at 43 °C (experimental)')
        self.return_toggle.set_tooltip_text(
            'Continuous Quiet with Turbo disabled only. Changes the first CPU return margin '
            'from 10 to 7 °C during use. This choice lasts until you quit the app.')
        self.return_toggle.connect('toggled',self.return_changed)
        self.quiet_settings=add(box(True,2),add(box(),self.stop_toggle,self.turbo_toggle),
                                self.return_toggle)
        details=add(box(),self.description,self.precise)
        chart=add(box(True,8,('card','gl-card')),row,self.plot,self.knobs)
        self.editor=add(box(True,10), label('SELECTED FOR PREVIEW','gl-kicker dim-label'),
                        self.choose,chart,details,self.quiet_settings,self.custom_toggle,self.hold_row)
        self.boost=button('Cooler Boost · 60 s',lambda:self.request_switch('Cooler Boost')
                          if self.can_switch() else self.ask('boost'))
        self.restore=button('Restore original',lambda:self.command('restore'),'gl-action')
        self.trial=button('Test 30 s',lambda:self.ask('test'),'gl-action')
        self.apply=button('Apply profile',lambda:self.ask('apply'),'suggested-action')
        self.switch_button=button('',self.apply_preview,'gl-action')
        actions=add(box(),self.boost,self.calibrate,self.calibrate_gpu,label('',expand=True),
                    self.trial,self.apply,self.switch_button)
        self.hint=label('','gl-note dim-label')
        self.hint.set_wrap(True)
        self.login=Gtk.CheckButton(label='Start in tray at login')
        self.login.set_visible(not self.demo)
        self.login.set_tooltip_text('Start disconnected. If the tray is unavailable, show the dashboard.')
        if not self.demo:
            try:
                self.prefs.migrate_login()
            except (OSError,ValueError) as err:
                print('Login entry unchanged:',err,file=sys.stderr)
        self.login.set_active(self.prefs.login.exists())
        self.login.connect('toggled',self.login_changed)
        self.hint.set_hexpand(True)
        self.cal_title=label('CPU calibration','title-3',True)
        self.cal_detail=label('','gl-note')
        self.cal_detail.set_wrap(True)
        self.cal_detail.set_selectable(True)
        self.cal_labels=[]
        self.cal_columns=[]
        readings=box()
        readings.set_homogeneous(True)
        for speed in core.CAL_STEPS:
            median=label('—','gl-pct')
            span=label('','dim-label gl-note')
            self.cal_labels.append((median,span))
            column=add(box(True,3),label(f'{speed}%','dim-label gl-note'),median,span)
            self.cal_columns.append(column)
            readings.append(column)
        self.cal_dismiss=button('Dismiss',self.dismiss_calibration)
        self.cal_card=add(box(True,6,('card','gl-card')),add(box(),self.cal_title,self.cal_dismiss),
                          self.cal_detail,label('Median RPM and measured range','dim-label gl-note'),readings)
        self.cal_card.set_visible(False)
        self.cal_hidden=False
        self.view = Dashboard(self,logo,head,actions)
        self.sync()
        self.refresh()
        if not self.awaiting_tray:
            self.present_window()
        GLib.timeout_add(1000,self.poll)
        if self.demo:
            self.launch(True)
        else:
            self.message.set_text('Connect to read fan speeds. Ubuntu will ask for administrator authentication.')
            try:
                self.tray=Tray(self.present_window,self.tray_status,self.quit_app,
                               self.toggle_quiet,self.tray_history,self.tray_profile)
                if self.awaiting_tray:
                    GLib.timeout_add(10000,self.tray_timeout)
            except (GLib.Error,ValueError,TypeError) as err:
                print('Tray unavailable:',err,file=sys.stderr)
                self.tray_timeout()

    def present_window(self):
        self.tray_loss=None
        self.awaiting_tray=False
        self.return_to_tray=False
        self.win.present()

    def tray_timeout(self):
        if self.awaiting_tray and not self.closing:
            self.present_window()
        return GLib.SOURCE_REMOVE

    def tray_history(self):
        if not self.closing:
            self.present_window()
            self.show_runs()

    def launcher_setup(self):
        command='/usr/bin/dragonbreath --show'
        dialog=self.alert('Dragon Center button',
            'Assign the button as a GNOME custom shortcut to open the dashboard or bring it back from the tray.\n\n'
            '1. In Keyboard settings, open Custom Shortcuts and add DragonBreath.\n'
            '2. Paste the command below and choose Set Shortcut.\n'
            '3. Press the Dragon Center button, then save. Cooler Boost stays separate.\n\n'
            'If GNOME detects no key or reports a conflict, choose an unused shortcut such as Super+Shift+D.')
        dialog.set_extra_child(Gtk.Entry(text=command,editable=False))
        dialog.add_response('close','Close')
        dialog.add_response('setup','Copy command and open Settings')
        dialog.set_close_response('close')
        def respond(_dialog,response):
            if response!='setup':
                return
            self.win.get_clipboard().set(command)
            try:
                subprocess.Popen(['/usr/bin/gnome-control-center','keyboard'])
            except OSError:
                self.info('Command copied','Open your desktop keyboard settings and paste '+command+
                          ' as the command for a new custom shortcut.')
        dialog.connect('response',respond)
        self.show_alert(dialog)

    def about(self):
        props=dict(
            application_name='DragonBreath',application_icon='io.github.gl63.DragonBreath',
            developer_name='DragonBreath contributors',version=VERSION,
            website='https://github.com/Abhijith-Ashokan/DragonBreath',
            comments='Experimental fan control for MSI GL63 8RC · MS-16P6 · 16P6EMS1.104')
        if hasattr(Adw,'AboutDialog'):
            Adw.AboutDialog(**props).present(self.win)
        else:
            Adw.AboutWindow(transient_for=self.win,modal=True,**props).present()

    def prepare_sleep(self,shutdown=False):
        self.cancel_tray_request()
        if self.events.plan:
            self.disconnect('Power transition interrupted. Check cooling before reapplying.')
            return
        if self.leaving:
            return
        if not self.control or not self.proc:
            self.guard.release()
            return
        if not shutdown and self.events.prepare():
            return
        self.end_control('sleep')

    def end_control(self,finish):
        self.events.boost_return=None
        self.events.switch_source=None
        self.cancel_tray_request()
        self.handoff=None
        self.leaving=finish
        self.win.set_sensitive(False)
        self.message.set_text('Ending manual control and checking the controller…')
        self.command('monitor')

    def quit_app(self):
        if not self.closing:
            self.force_exit=True
            self.win.close()
        return GLib.SOURCE_REMOVE

    def login_changed(self,widget):
        try:
            self.prefs.startup(widget.get_active())
        except (OSError,ValueError) as err:
            widget.set_sensitive(False)
            self.info('Login setting unchanged',str(err))

    def alert(self,title,body):
        if hasattr(Adw,'AlertDialog'):
            return Adw.AlertDialog.new(title,body)
        return Adw.MessageDialog.new(self.win,title,body)

    def show_alert(self,dialog):
        if hasattr(Adw,'AlertDialog'):
            dialog.present(self.win)
        else:
            dialog.present()

    def info(self,title,body):
        dialog=self.alert(title,body)
        dialog.add_response('close','Close')
        self.show_alert(dialog)

    def refresh(self):
        s=self.sample or {}
        active=s.get('active')
        self.update_tray_quiet()
        preset=self.chosen if self.is_adaptive() else self.fixed_preset() or 'Custom'
        if not any(self.holds) and not self.saved_profile and not self.custom_limit and self.values==[list(core.CPU),list(core.GPU)]:
            preset='Stored'
        switch_ready=self.can_switch()
        if self.view:
            self.view.refresh()
        selected=self.preview or preset
        for name,(b,sub) in self.presets.items():
            highlight(b, name==selected)
            current=name==self.active_profile()
            profile_color(sub,name if current else None)
            sub.set_text('Active' if current else 'Firmware' if name=='Automatic' else
                         'Validated' if name!='Quiet' and eligible(name,s,self.events.rules) else
                         'Adaptive' if name in ('Quiet','Balanced') else 'Fixed curve')
        switching=bool(self.preview and active=='apply' and self.preview!=self.active_profile())
        self.switch_button.set_visible(switching)
        self.switch_button.set_sensitive(switch_ready and switching)
        if switching:
            op=self.target_operation(self.preview)
            self.switch_button.set_label('Restore Automatic' if op=='restore' else
                                         'Test '+self.preview+(' · 90 s' if self.preview=='Balanced' else ' · 30 s') if op=='test' else 'Switch to '+self.preview)
        self.trial.set_visible(not self.preview and not active)
        self.apply.set_visible(not self.preview and not active)
        self.precise.set_visible(not self.preview)
        self.knobs.set_visible(not self.preview and self.precise.get_active())
        self.custom_toggle.set_visible(selected in ('Custom','Stored'))
        self.custom_toggle.set_sensitive(self.editable() and not self.drag)
        self.hold_row.set_visible(selected in ('Custom','Stored') and not self.preview)
        self.hold_row.set_sensitive(self.editable() and not self.drag)
        self.quiet_settings.set_visible(selected=='Quiet')
        self.stop_toggle.set_visible(selected=='Quiet')
        fan_stop=self.allow_stop if selected=='Quiet' else self.policy()=='quiet-stop'
        self.turbo_toggle.set_sensitive(self.editable() and not self.drag)
        self.stop_toggle.set_sensitive(self.editable() and not self.drag)
        self.return_toggle.set_sensitive(self.editable() and not self.drag
                                         and not self.allow_stop and self.disable_turbo)
        if self.preview:
            preset='Stored' if self.preview=='Automatic' else self.preview
        caption=self.profile_name() if preset in ('Custom','Stored') else preset
        if self.preview=='Automatic':
            caption='Automatic'
        turbo_hint=(' · Turbo disabled during use.' if self.events.rules.limited(preset)
                    else ' · System Turbo setting retained.')
        self.description.set_text(caption+'   ·   '+{
            'Quiet':('46–50 °C for 3 s · 31% running · Stop after cooling to 41 °C' if fan_stop else
                     '31% at idle after a 40% start · Higher speeds above 50 °C · GPU curve unchanged.'),
            'Stored':'Fixed factory curves. Select Quiet for adaptive timing.',
            'Balanced':'40% start, then 31% at idle · Continuous CPU airflow'+turbo_hint,
            'Steady':'CPU 40% through the first step · Original GPU curve'+turbo_hint,
            'Performance':'CPU 42% and GPU 53% at idle · Both rise to 100%'+turbo_hint,
            'Custom':'Edited speeds. The next steps rise automatically when needed.'}[preset])
        ok=bool(s and self.control and not self.waiting)
        ready=bool(ok and not active and not s['pending'] and s['original'] and
                   s['mode']==core.AUTO and not s['boost'] and 10<=s['cpu']<70 and 10<=s['gpu']<65)
        self.connectbtn.set_visible(not self.demo)
        self.connectbtn.set_sensitive(not self.proc)
        self.unlock.set_visible(not self.demo and not self.control)
        self.unlock.set_sensitive(bool(self.sample and not self.waiting))
        self.trial.set_label(self.trial_label())
        self.calibrate.set_sensitive(bool(ready and s['cpu']<45 and s['gpu']<45))
        self.calibrate_gpu.set_sensitive(bool(ready and s['cpu']<45 and s['gpu']<45))
        self.calibrate_gpu.set_tooltip_text('Experimental · Measure GPU fan speed at 53%, 59% and 65% at idle.')
        self.calibrate.set_tooltip_text('Enable controls in Automatic with both chips below 45 °C. Tests CPU idle RPM only.')
        trial_ready=ready and (not fan_stop or (s['cpu']<core.START_TEMP and s['gpu']<45))
        self.trial.set_sensitive(trial_ready)
        self.boost.set_sensitive(ready or switch_ready)
        actual=self.chosen if self.is_adaptive() else self.fixed_preset()
        approved=eligible(actual or ('',self.values,self.custom_limit),s,self.events.rules)
        if any(self.holds):
            approved=core.profiles.custom_key(self.values,self.policy(),self.holds) in s.get('custom_trials',())
        direct=self.policy() in ('quiet','quiet-stop')
        self.apply.set_sensitive(bool(ready and (direct or approved)))
        self.restore.set_sensitive(bool(ok and (active or s['pending'])))
        self.restore.set_visible(bool(active or s.get('pending')))
        self.restore.set_label({'test':'Cancel trial','boost':'Stop boost','calibrate':'Stop and restore'}.get(active,'Restore original'))
        self.choose.set_sensitive(self.editable() or switch_ready)
        self.library.set_sensitive(self.editable() or switch_ready)
        self.hidebtn.set_sensitive((not self.control and (not self.proc or self.sample is not None)) or self.can_hide_applied())
        self.hidebtn.set_tooltip_text('Keep the applied profile and recording active in the tray'
                                     if self.control else 'Minimize monitoring to the system tray')
        self.knobs.set_sensitive(self.editable() and not self.preview)
        self.plot.set_focusable(self.editable() and not self.preview)
        # Keep the read-only curve available for pointer inspection.
        self.plot.set_sensitive(True)
        if not self.editable() or self.preview:
            self.drag=None
            self.hover=None
        if active=='calibrate':
            self.hint.set_text('Stay at idle. Stop and restore if the fan sounds abnormal.')
            return
        if switching:
            hint='Preview only. The current profile stays active until you confirm the change.'
        elif self.preview=='Automatic':
            hint='Automatic uses the original firmware settings.'
        elif active=='test':
            hint=('Optional Quiet trial. Cancel to restore Automatic.' if direct else
                  'Let the trial finish and return to Automatic to unlock Apply.')
        elif active=='apply' and self.tray_ready:
            hint='Choose another profile to switch. × keeps this run in the tray. Restore before sleep.'
        elif active:
            hint='Restore original settings before sleep or shutdown.'
        elif ready and direct:
            hint=('Apply Quiet directly. The trial is optional.' if trial_ready else
                  'Apply Quiet directly. Optional trial needs CPU below 46 °C and GPU below 45 °C.')
        elif ready and not approved:
            trial=self.trial_label()
            hint=f'To unlock Apply, finish {trial} with these exact settings.'
        elif ready:
            hint='Trial passed. Check the readings before applying.'
        elif self.is_adaptive():
            hint='Editing or loading switches to fixed curves. Only Quiet and Balanced support 31%.'
        else:
            hint='Drag points up or down. Test both curves before applying.'
        if not self.settings_ok:
            hint='Preferences unavailable. Changes last only for this session.'
        self.hint.set_text(('Simulation only. No hardware access.  ' if self.demo else '')+hint)

    def confirm(self,title,body,ok,callback,cancel=None):
        d=self.alert(title,body)
        d.add_response('no','Cancel')
        d.add_response('yes',ok)
        d.set_default_response('no')
        d.set_close_response('no')
        d.set_response_appearance('yes',Adw.ResponseAppearance.SUGGESTED)
        def respond(_dialog,response):
            if response=='yes':
                callback()
            elif cancel:
                cancel()
        d.connect('response',respond)
        self.show_alert(d)

    def connect_device(self):
        self.launch(False)

    def authorize(self):
        self.confirm('Enable manual controls?',
            'DragonBreath will restart its helper with administrator approval. Manual control uses experimental EC writes. '
            'Close other fan tools. Keep the laptop awake and attended. A crash or power loss can interrupt recovery. '
            'Authorizing alone leaves the fan settings unchanged.',
            'Enable controls',lambda:self.launch(True))

    def launch(self,control):
        self.events.reset()
        if not self.demo and self.power is None:
            self.power=PowerStatus()
        self.tray_auth=None
        self.handoff=None
        self.preview=None
        old=self.proc
        self.proc=None
        self.sample=None
        if self.view:
            self.view.telemetry({}, {})
        self.waiting=False
        self.control=control
        if self.tray:
            self.tray.update()
        self.state.set_text('Connecting…')
        self.message.set_text('Opening simulation…' if self.demo else 'Waiting for the Ubuntu authentication prompt…')
        if old:
            old.stdin.close()
        args=(['/usr/bin/python3','-I',str(HERE/'demo.py')] if self.demo else
              ['/usr/bin/pkexec','--disable-internal-agent','/usr/lib/gl63-fans/controller.py',
               'control' if control else 'monitor'])
        try:
            p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        except OSError as err:
            self.disconnect(str(err))
            return
        self.requests.clear()
        self.proc=p
        self.last=time.monotonic()
        threading.Thread(target=self.read_loop,args=(p,),daemon=True).start()
        self.command('read')
        self.refresh()

    def read_loop(self,p):
        try:
            for line in p.stdout:
                GLib.idle_add(self.receive,p,json.loads(line))
            msg=p.stderr.read().decode(errors='replace').strip()
        except Exception as e:
            msg=str(e)
        p.wait()
        GLib.idle_add(self.ended,p,msg)

    def ended(self,p,msg):
        if p is self.proc:
            # For an applied session, use the verified monitor reply and the
            # exit of this exact helper. A queued sample can arrive after wake.
            if self.leaving=='sleep_exit' and p.returncode==0 and not msg:
                quitting=self.force_exit
                self.disconnect('Automatic verified before sleep. Connect to refresh readings.',
                                reason='sleep')
                if quitting:
                    self.quit_app()
                return
            # Standalone read-only monitoring has no pre-sleep handshake.
            if (not self.control and not self.demo and not self.waiting and not self.leaving
                    and not self.events.plan and not self.handoff and not self.tray_auth
                    and p.returncode==0 and not msg and self.monitor_time is not None
                    and self.ready_to_start() and not self.sample.get('end_reason')):
                elapsed=core.clock()-self.monitor_time
                if elapsed>5 and elapsed-(time.monotonic()-self.last)>=0.2:
                    self.disconnect('Monitoring ended during sleep. Connect to refresh readings.',
                                    reason='sleep')
                    return
            if self.events.plan:
                msg=msg or 'Resume interrupted. Reconnect to check cooling before applying a profile.'
            elif self.leaving in ('sleep','sleep_exit'):
                msg=msg or 'Sleep handoff interrupted. Reconnect to check cooling.'
            self.disconnect(msg or 'Session ended. Reconnect to check the controller.',
                            'controller_fault' if p.returncode==1 else 'interrupted')

    def disconnect(self,msg,reason='interrupted'):
        self.events.reset()
        self.cancel_tray_request()
        self.handoff=None
        if self.proc:
            self.proc.stdin.close()
        self.guard.release()
        self.runs.finish(interrupted=True,reason=reason)
        self.update_runs({})
        if self.view and self.view.page=='History':
            self.fill_runs()
        if self.view:
            self.view.telemetry({}, {})
        self.preview=None
        self.stamps.clear()
        self.proc=self.sample=None
        self.waiting=self.control=False
        self.leaving=None
        self.force_exit=False
        self.win.set_sensitive(True)
        if self.tray:
            self.tray.update()
        self.state.set_text('Offline')
        self.intel_label.set_text('')
        for ec in self.ec_labels:
            ec.set_text('')
        self.update_calibration({})
        if reason!='sleep':
            if not self.closing and not self.win.get_visible():
                self.win.present()
            msg+=' If a change was interrupted, run sudo gl63-fans-restore.'
        self.message.set_text(msg)
        for i,(t,r,plot) in enumerate(self.metrics):
            t.set_text('— °C')
            r.set_text('— RPM')
            self.hist[i].clear()
            self.temps[i].clear()
            plot.queue_draw()
        self.sync()

    def command(self,op,gpu=False):
        if self.events.plan and op not in ('park','wake'):
            return
        if not self.proc or (self.waiting and op!='monitor') or (self.leaving and op!='monitor'):
            return
        if op!='read':
            self.events.cancel_deferred()
        if op in ('test','apply','calibrate','boost') and not self.demo and self.control:
            self.guard.acquire()
        req={'op':op}
        if op=='calibrate' and gpu:
            req['fan']='gpu'
        if op in ('test','apply'):
            if any(self.holds):
                req['holds']=self.holds
            req.update(cpu=self.values[0],gpu=self.values[1],policy=self.policy())
            if self.fixed_preset():
                req['preset']=self.fixed_preset()
            if self.policy()=='balanced':
                req['preset']='Balanced'
            if self.policy() in ('quiet','quiet-stop'):
                req['disable_turbo']=self.disable_turbo
                if self.policy()=='quiet' and self.return_43:
                    req['return_43']=True
            elif 'preset' in req and self.events.rules.limited(req['preset']):
                req['disable_turbo']=True
        try:
            self.proc.stdin.write(json.dumps(req).encode()+b'\n')
            self.requests.append(op)
            if op!='read':
                self.waiting=True
                self.refresh()
        except (OSError,ValueError):
            self.disconnect('Controller connection lost.')

    def receive(self,p,s):
        if self.proc is not p or self.closing:
            return
        reply=self.requests.popleft() if self.requests else None
        finish=None
        if reply=='park':
            if not self.events.parked(s):
                return
            finish='sleep'
        elif reply=='wake':
            self.stamps.clear()
            for series in self.hist+self.temps:
                series.clear()
        if self.leaving:
            # Queued telemetry or a previous command must never count as a restore.
            if not s.get('monitor_ready'):
                return
            finish=self.leaving
            self.control=False
            if finish=='sleep':
                warning=s.get('warning') or core.temperature_fault(s) or core.heat_warning(s)
                if (reply!='monitor' or s.get('active') or s.get('pending') or s.get('boost')
                        or not s.get('original') or s.get('mode')!=core.AUTO or s.get('end_reason')
                        or warning):
                    self.disconnect(warning or 'Could not verify Automatic before sleep.', 'controller_fault')
                    return
                # Resume is not armed. End the now read-only session before
                # releasing the sleep inhibitor. No reads or writes on wake.
                self.leaving='sleep_exit'
                p.stdin.close()
            else:
                self.leaving=None
                self.win.set_sensitive(True)
        self.last=time.monotonic()
        self.monitor_time=core.clock() if not self.control else None
        old_active=(self.sample or {}).get('active')
        old_floor=(self.sample or {}).get('quiet_floor')
        if old_active and s.get('active') != old_active:
            self.preview=None
            self.plot.queue_draw()
        self.sample=s
        # A queued read can arrive after Apply has been sent but before its reply.
        self.waiting=any(op!='read' for op in self.requests)
        if (s['active']=='boost' and s.get('warning')) or (reply=='boost' and s['active']!='boost'):
            self.events.boost_return=None
        returning=old_active=='boost' and not s['active'] and self.events.boost_return and not finish
        if not returning and not s['active'] and not self.waiting and not self.handoff and not self.events.plan and not self.leaving:
            self.guard.release()
        package=self.intel.read() if self.intel else None
        self.intel_label.set_text('' if package is None else f'Package {package} °C')
        power=self.power.snapshot() if self.power else {}
        source=power.get('power_source')
        desktop_mode=power.get('power_profile')
        if self.view:
            self.view.telemetry(s, power)
        reason=s.get('end_reason')
        if not reason and old_active and not s['active']:
            if finish:
                reason={'sleep':'sleep','exit':'quit','hide':'window_closed'}.get(finish)
                if finish=='hide' and old_active=='apply':
                    reason='manual_restore'
            elif reply=='restore':
                reason='profile_switch' if self.handoff else 'manual_restore'
            else:
                reason='controller_fault' if old_active=='apply' else 'completed'
        self.update_runs(dict(s,intel=package,end_reason=reason,**power))
        if old_floor!=s.get('quiet_floor') or any(self.holds):
            self.sync()
        self.stamps.append(datetime.now())
        for i,(t,r,plot) in enumerate(self.metrics):
            t.set_text(str(s[('cpu','gpu')[i]])+' °C')
            rpm=s[('cr','gr')[i]]
            chip=('cpu','gpu')[i]
            pct=s.get(chip+'_pct')
            self.ec_labels[i].set_text('' if pct is None else f'EC {pct}%')
            periods=s.get(chip+'_periods')
            tip='First RPM reading'
            mark=''
            if periods:
                verified,status=checked(periods)
                if status!='matched':
                    mark=' *'
                tip+=f' · Checked {display(verified)} RPM · {status}'
            r.set_text(f'{rpm:,} RPM{mark}')
            r.set_tooltip_text(tip)
            self.hist[i].append(rpm)
            self.temps[i].append(s[('cpu','gpu')[i]])
            plot.queue_draw()
        if self.view and self.view.trend.get_mapped():
            self.view.trend.trigger_tooltip_query()
        self.update_calibration(s)
        state={'test':'Trial','apply':'Manual','boost':'Cooler Boost','calibrate':'Calibrating'}.get(s['active'])
        if not state:
            state='Cooler Boost' if s['boost'] else ('Automatic' if s['mode']==core.AUTO else 'External mode')
        if s['remaining']:
            state+=f" · {s['remaining']} s"
        if self.tray:
            run=self.runs.current
            mode='Applied · '+run.profile if run and run.kind=='apply' else state
            if run and run.kind=='test':
                mode=run.profile+' · '+state
            self.tray.update(s,mode)
            # A confirmed return to Automatic is expected halfway through
            # a power switch. Failed handoffs and warnings still need attention.
            switching=(reply=='restore' and self.handoff and s.get('restored_application')
                       and not s.get('end_reason') and self.ready_to_start())
            unexpected=old_active=='apply' and s['active']!='apply' and not finish and not switching
            if (s.get('warning') or unexpected or s.get('pending')) and not self.win.get_visible():
                self.win.present()
        self.state.set_text(('Demo   /   ' if self.demo else '')+state)
        info=s['notice']
        if reply in ('test','boost','calibrate','apply') or (reply=='restore' and not self.handoff):
            self.events.note=''
        resume_enabled=self.events.resume_target() is not None
        advice=('Stay nearby. Resume checks enabled.' if resume_enabled else
                'Stay nearby and restore before sleep.')
        if s['active']=='calibrate':
            info=s['calibration'].get('chip','CPU')+' idle test · Keep the laptop awake and idle.'
        if s.get('held_minimum'):
            cpu,gpu=s['held_minimum']
            info=f'Custom minimum · CPU {cpu}% · GPU {gpu}%. '+advice
            if s['active']=='apply':
                info+='\nAutomatic switching paused for this custom cooldown profile.'
        if 'quiet_floor' in s:
            info=f"CPU minimum {s['quiet_floor']}% · {s['quiet_reason']}.\n{advice}"
        if 'return_43' in s:
            info+='\n'+('43 °C return active' if s['return_43'] else '43 °C return waiting for cool, steady rotation')
        if not info:
            if s['active']:
                info=advice
            elif not s['original'] or s['mode']!=core.AUTO or s['boost']:
                info='Manual control requires the original tables, Automatic mode and Cooler Boost off.'
            elif not (10<=s['cpu']<70 and 10<=s['gpu']<65):
                info='Let the laptop cool. Start below 70 °C CPU and 65 °C GPU with valid readings.'
            elif not self.control:
                info='Read-only monitoring. Enable controls to run a trial.'
            else:
                info='Choose a profile. Test Balanced and new fixed curves before applying.'
        if s['active'] and not self.demo and self.guard.fd is None:
            info+=' Sleep safeguard unavailable. Restore manually before sleep.'
        if self.events.plan:
            info='Restoring before sleep…' if self.events.plan.stage=='parking' else 'Automatic verified. Waiting for wake checks…'
        elif self.events.note and not s.get('pending') and not s.get('end_reason'):
            info+=('\n'+self.events.note)
        self.message.set_text(s.get('warning') or info)
        self.refresh()
        if reply=='wake':
            self.events.awake(s,source,desktop_mode)
        elif finish=='exit' or self.force_exit:
            self.quit_app()
        elif finish=='hide':
            self.minimize()
        elif self.tray_auth:
            authorized,target,op,settings,started,awake=self.tray_auth
            self.tray_auth=None
            elapsed=core.clock()-started
            slept=elapsed-(time.monotonic()-awake)
            if (elapsed<90 and slept<0.5 and reply=='read' and p is authorized and self.control
                    and settings==(self.allow_stop,self.disable_turbo,self.return_43,self.events.rules)
                    and target in self.tray_choices() and not s['active']):
                if op=='check':
                    self.refresh()
                    self.request_switch(target,from_tray=True)
                else:
                    self.start_target(target,op)
            else:
                self.return_to_tray=False
                self.refresh()
                if not (s.get('pending') or s.get('warning') or s.get('notice')):
                    self.message.set_text('Profile not applied. Check the readings and try again.')
        elif reply=='apply':
            if self.return_to_tray and self.can_hide_applied():
                self.minimize()
            self.return_to_tray=False
            if s['active']!='apply' and not self.win.get_visible():
                self.win.present()
            self.events.observe(source,reply,desktop_mode)
        elif self.handoff:
            if reply=='restore':
                target,op=self.handoff
                self.handoff=None
                if self.events.confirm_switch(source,target,desktop_mode) and s.get('restored_application'):
                    self.start_target(target,op)
                else:
                    self.return_to_tray=False
                self.refresh()
            elif s['active']!='apply' or s.get('warning'):
                self.events.switch_source=self.events.app_transfer=self.events.boost_return=None
                self.handoff=None
                self.return_to_tray=False
            if not self.handoff and not self.waiting and not s['active']:
                self.events.app_transfer=self.events.boost_return=None
                self.guard.release()

        elif old_active=='boost' and not s['active'] and not finish:
            self.events.after_boost(reply,source,desktop_mode)
            if returning and not self.waiting:
                self.guard.release()
        elif not finish:
            self.events.observe(source,reply,desktop_mode)

    def poll(self):
        if self.events.plan and self.events.plan.stage in ('parked','settling'):
            return not self.closing
        if self.proc and self.sample and not self.waiting:
            self.command('read')
        if self.proc and self.sample and time.monotonic()-self.last>5:
            self.disconnect('Fan data stopped updating.')
        return not self.closing

    def close_window(self,*args):
        self.cancel_tray_request()
        if self.closing:
            return False
        if self.leaving:
            if self.force_exit and self.leaving!='sleep_exit':
                self.leaving='exit'
            return True
        if self.events.plan:
            # Closing the pipe cancels the parked session and any delayed wake.
            self.events.reset()
            self.control=False
            self.force_exit=True
        hide=self.tray_ready and not self.force_exit and not self.demo
        if hide and self.can_hide_applied():
            self.minimize()
            return True
        if hide and (self.sample or {}).get('active')=='apply':
            self.win.present()
            return True
        if self.control and self.proc and self.sample and not self.demo:
            if self.sample['pending'] and not self.sample['active']:
                if not self.force_exit:
                    self.win.present()
                    self.message.set_text('Recovery pending. Restore original before hiding or choose Quit.')
                    return True
            else:
                self.end_control('hide' if hide else 'exit')
                return True
        if hide and not self.control:
            self.minimize()
            return True
        self.closing=True
        self.guard.release()
        self.runs.finish(reason='quit')
        if self.tray:
            self.tray.close()
        if self.proc:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        return False

if __name__=='__main__':
    if os.geteuid()==0:
        sys.exit('Launch DragonBreath from your regular desktop account.')
    hidden='--tray' in sys.argv and '--show' not in sys.argv
    sys.exit(DragonBreath('--demo' in sys.argv,hidden).run([sys.argv[0]]))
