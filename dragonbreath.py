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
from plots import adjust, drag_values, draw_curve, draw_history, hit_test, sample_index, sample_tip, curve_tip
from preferences import Preferences, atomic_output
from diagnostics import csv_snapshot, write_csv, checked, display
from tray import Tray
from run_stats import END_LABELS, IntelPackage, RunHistory
from sleep_guard import SleepGuard
from session_power import SessionPower, eligible, LAST
from power_status import PowerStatus
from version import VERSION

from dashboard import (CSS, Dashboard, add, box, button, chart_key, highlight, label, hover_readings, profile_color,
                       note as small_note, run_graph, run_values, value_strip, wrapping_label)

PROFILES = core.profiles.editor_profiles()

BALANCED_NOTICE = ('\n\nBalanced starts at 40%, checks rotation and keeps at least 31% CPU airflow. '
                   'The GPU curve stays unchanged.')
CUSTOM_NOTICE = ('\n\nThis custom profile disables Intel Turbo Boost for all apps during the trial or run. '
                 'DragonBreath restores the previous setting when it ends.')


def limited_target(target):
    return isinstance(target,tuple) and len(target)==3 and target[2] is True


class DragonBreath(Adw.Application):
    def __init__(self,demo=False,start_in_tray=False):
        super().__init__(application_id='io.github.gl63.DragonBreath'+('Demo' if demo else ''),
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.demo=demo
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
        self.preview = None
        self.compare = []
        self.view = None
        self.export_dialog=None
        self.tray=None
        self.tray_ready=False
        self.tray_loss=None
        self.awaiting_tray=start_in_tray and not demo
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
        self.quiet_settings=add(box(),self.stop_toggle,self.turbo_toggle)
        details=add(box(),self.description,self.precise)
        chart=add(box(True,8,('card','gl-card')),row,self.plot,self.knobs)
        self.editor=add(box(True,10), label('SELECTED FOR PREVIEW','gl-kicker dim-label'),
                        self.choose,chart,details,self.quiet_settings,self.custom_toggle)
        self.boost=button('Cooler Boost · 60 s',lambda:self.request_switch('Cooler Boost')
                          if self.can_switch() else self.ask('boost'))
        self.restore=button('Restore original',lambda:self.command('restore'),'gl-action')
        self.trial=button('Test 30 s',lambda:self.ask('test'),'gl-action')
        self.apply=button('Apply profile',lambda:self.ask('apply'),'suggested-action')
        self.switch_button=button('',self.apply_preview,'gl-action')
        actions=add(box(),self.boost,self.calibrate,label('',expand=True),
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
        readings=box()
        readings.set_homogeneous(True)
        for speed in core.CAL_STEPS:
            median=label('—','gl-pct')
            span=label('','dim-label gl-note')
            self.cal_labels.append((median,span))
            readings.append(add(box(True,3),label(f'{speed}%','dim-label gl-note'),median,span))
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

    def profile_name(self):
        if self.policy()=='quiet-stop':
            return 'Quiet · Fan stop'
        if self.policy()=='quiet':
            return 'Quiet · Continuous'
        if self.policy()=='balanced':
            return 'Balanced'
        if (self.saved_profile and self.saved_profile[1]==self.values
                and self.custom_limit==limited_target(self.saved_profile)):
            return self.saved_profile[0]
        if not self.saved_profile and not self.custom_limit and self.values==[list(core.CPU),list(core.GPU)]:
            return 'Stored'
        return self.fixed_preset() or 'Custom'

    def export_run(self,run):
        if self.export_dialog is not None:
            return
        stamp=run.started[:19].replace(':','-')
        filename=f'DragonBreath-{stamp}.csv'
        if hasattr(Gtk, 'FileDialog'):
            dialog=Gtk.FileDialog(title='Export run history', initial_name=filename)
            self.export_dialog=dialog
            dialog.save(self.win,None,self.export_finished,run)
        else:
            dialog=Gtk.FileChooserNative.new('Export run history',self.win,
                                             Gtk.FileChooserAction.SAVE,'Save','Cancel')
            self.export_dialog=dialog
            dialog.set_current_name(filename)
            dialog.connect('response',self.export_response,run)
            dialog.show()

    def export_finished(self,dialog,result,run):
        self.export_dialog=None
        try:
            target=dialog.save_finish(result)
        except GLib.Error as error:
            if error.code != Gtk.DialogError.DISMISSED:
                self.run_note.set_text('Could not open the save dialog.')
            return
        self.save_export(target,run)

    def export_response(self,dialog,response,run):
        try:
            if response==Gtk.ResponseType.ACCEPT:
                self.save_export(dialog.get_file(),run)
        finally:
            dialog.destroy()
            self.export_dialog=None

    def save_export(self,target,run):
        path=target.get_path() if target else None
        if not path or Path(path).suffix.lower()!='.csv':
            self.run_note.set_text('Choose a local file ending in .csv.')
            return
        # Snapshot on the UI thread, keep disk I/O off the polling path.
        snapshot=csv_snapshot(run)
        self.run_note.set_text('Exporting CSV…')
        def save():
            try:
                with atomic_output(Path(path)) as output:
                    write_csv(output,snapshot)
                message='Saved '+Path(path).name
            except (OSError,ValueError):
                message='Export failed. Check the recording and destination folder.'
            GLib.idle_add(self.run_note.set_text,message)
        threading.Thread(target=save,daemon=True).start()

    def show_runs(self):
        self.view.show('History')

    def compare_run(self,widget,run):
        self.compare=[r for r in self.compare if r is not run]
        if widget.get_active():
            self.compare.append(run)
        self.refresh_comparison()

    def refresh_comparison(self):
        for run,widget in self.compare_widgets:
            selected=any(run is r for r in self.compare)
            widget.set_sensitive(selected or len(self.compare)<2)
        self.view.comparison.set_visible(bool(self.compare))
        for index,(row,title,values) in enumerate(self.compare_rows):
            row.set_visible(index < len(self.compare))
            if index < len(self.compare):
                run=self.compare[index]
                title.set_text(run.heading()+'  ·  '+run.started[:19].replace('T',' '))
                for widget,value in zip(values,run_values(run)):
                    widget.set_text(value)

    def fill_runs(self):
        note=('Simulated data · This session only' if self.demo else 'Last 50 runs · Saved on this computer')
        self.run_note.set_text(self.runs.error or note+' · Sampled minimum and maximum, including stops')
        cards=[]
        self.live_log=None
        runs=([self.runs.current] if self.runs.current else [])+self.runs.completed
        self.compare=[r for r in self.compare if any(r is run for run in runs)]
        self.compare_widgets=[]
        self.compare_rows=[]
        old=self.view.comparison.get_first_child()
        if old is not None:
            self.view.comparison.remove(old)
        pane=box(True,10)
        self.view.comparison.append(pane)
        for index in range(2):
            strip,values=value_strip(('CPU range','CPU fan range','Fan starts','Time stopped'))
            title=wrapping_label('', 'gl-pct')
            row=add(box(True,4),title,strip)
            pane.append(row)
            self.compare_rows.append((row,title,values))
        for run in runs:
            compare=Gtk.CheckButton(label='Compare',active=any(r is run for r in self.compare))
            compare.connect('toggled', self.compare_run,run)
            self.compare_widgets.append((run,compare))
            title=label('','gl-pct',True)
            partial=run.partial_export()
            export=button('Export partial CSV' if partial else 'Export CSV',lambda r=run:self.export_run(r),'gl-tab')
            export.set_sensitive(bool(run.trace))
            export.set_tooltip_text('Only retained samples are available for this older run' if partial
                                    else 'Save every sample through the time you confirm the export')
            title.set_wrap(True)
            date=label('','dim-label gl-note')
            date.set_wrap(True)
            cpu,gpu=label(),label()
            overview=label('','gl-note')
            overview.set_wrap(True)
            details=Gtk.Expander(label='CPU fan statistics')
            stats=label('','gl-note')
            stats.set_wrap(True)
            stats.set_selectable(True)
            details.set_child(stats)
            overview.set_visible(run.fan is not None)
            details.set_visible(run.fan is not None)
            events=Gtk.Expander(label='Fan events')
            event_text=label('','gl-note')
            event_text.set_selectable(True)
            event_scroll=Gtk.ScrolledWindow(min_content_height=180)
            event_scroll.set_child(event_text)
            events.set_child(event_scroll)
            events.set_visible(run.diagnostics is not None)
            events.connect('notify::expanded',lambda exp,_,r=run,out=event_text:
                           out.set_text(r.diagnostics.event_text()) if exp.get_expanded() and r.diagnostics else None)
            trace=Gtk.Expander(label='Sensor history')
            trace.set_visible(bool(run.trace))
            text=label('','monospace gl-note')
            text.set_selectable(True)
            note=label('Newest first · Temperatures in °C · Min % is the adaptive CPU minimum.','dim-label gl-note')
            note.set_wrap(True)
            scroll=Gtk.ScrolledWindow(min_content_height=170,hscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
            scroll.set_child(text)
            header=label('     s    EC  Intel CPU RPM    GPU GPU RPM  Min %','monospace gl-note')
            if run.diagnostics:
                header.set_visible(False)
                note.set_text('Newest first · Temperatures in °C · Raw and checked RPM · EC% is reported before the update · Min% is the new adaptive minimum · W is CPU package power')
            trace.set_child(add(box(True,4),note,header,scroll))
            trace.connect('notify::expanded',lambda exp,_,r=run,out=text:
                          out.set_text(r.trace_text()) if exp.get_expanded() else None)
            trend=Gtk.Expander(label='Fan speed graph')
            graph=run_graph(run)
            trend.set_child(add(box(True,4),chart_key(),
                                small_note('Raw RPM · Up to 180 samples · Run time at each sample'),graph))
            trend.set_visible(bool(run.trace))
            fields=(title,date,cpu,gpu,trace,text,overview,stats,events,event_text,graph)
            if run is self.runs.current:
                self.live_log=fields
            self.fill_run(run,fields)
            cards.append(add(box(True,6,('card','gl-card')),add(box(),title,compare,export),
                               date,cpu,gpu,overview,trend,details,events,trace))
        self.refresh_comparison()
        if not cards:
            cards.append(label('Your first trial or applied profile will appear here.'))
        self.log_list.set_child(self.view.runs.populate(cards, pane))

    def fill_run(self,run,fields):
        title,date,cpu,gpu,trace,text,overview,stats,events,event_text,graph=fields
        graph.queue_draw()
        if graph.get_mapped():
            graph.trigger_tooltip_query()
        if run.fan is not None:
            info=run.fan.details()
            if run.diagnostics:
                overview.set_text('Raw · '+run.fan.summary()+'\nChecked · '+run.checked_fan.summary())
                info=(run.diagnostics.summary()+'\n\nChecked CPU readings\n'+run.checked_fan.details()
                      +'\n\nRaw CPU readings\n'+info)
                if events.get_expanded():
                    event_text.set_text(run.diagnostics.event_text())
            else:
                overview.set_text(run.fan.summary())
            stats.set_text(info)
        if trace.get_expanded():
            text.set_text(run.trace_text())
        title.set_text(('Live · ' if run is self.runs.current else '')+run.heading())
        stamp=f"{run.started[:19].replace('T',' ')}   ·   {run.samples:,} samples"
        if run.app_version:
            stamp+='   ·   v'+run.app_version
        if run.end_reason:
            stamp+='   ·   '+END_LABELS[run.end_reason]
        if run.diagnostics and run.diagnostics.recent:
            context=run.diagnostics.recent[-1].power_text()
            if context:
                when='Now' if run is self.runs.current else 'Last sample'
                stamp+=f'   ·   {when}   {context}'
        date.set_text(stamp)
        cpu.set_text('CPU    '+run.summary(0))
        gpu.set_text('GPU    '+run.summary(1))

    def update_runs(self,s):
        previous=self.runs.current
        self.runs.update(s,self.profile_name())
        run=self.runs.current
        for i,summary in enumerate(self.run_labels):
            summary.set_visible(bool(run))
            if run:
                summary.set_text('Run min–max    '+run.summary(i))
        if self.view and self.view.page=='History':
            if previous is not run:
                self.fill_runs()
            elif run and self.live_log:
                self.fill_run(run,self.live_log)
                self.refresh_comparison()

    def live_tip(self,width,x,mini=False):
        index=sample_index(width,x,len(self.stamps),mini=mini)
        if index is not None:
            return sample_tip(self.stamps[index],self.temps[0][index],self.hist[0][index],
                              self.temps[1][index],self.hist[1][index])

    def curve_tooltip(self,width,x):
        if not width or not 0 <= x < width or self.drag:
            return None
        chip=self.selected
        text=curve_tip(self.display_row(chip),(core.CPU_T,core.GPU_T)[chip],
                       ('CPU','GPU')[chip],int(x*7/width))
        if self.editable() and not self.preview:
            text+='\nDrag vertically or use the arrow keys to edit.'
        return text

    def render(self,area,ctx,w,h,i):
        k=self.selected if i==2 else i
        dark=Adw.StyleManager.get_default().get_dark()
        if i==2:
            focus=self.drag[1] if self.drag else self.hover
            if focus is None and self.plot.has_focus():
                focus=self.focus_step
            quiet = self.preview in ('Quiet','Balanced') if self.preview else self.is_adaptive()
            draw_curve(ctx,w,h,self.display_row(k),(core.CPU_T,core.GPU_T)[k],k,dark,focus,
                       running=core.QUIET_IDLE if quiet and k==0 else None)
        else:
            draw_history(ctx,w,h,self.temps[k],k,dark,True)

    def show_scales(self,button):
        self.knobs.set_visible(button.get_active())

    def editable(self):
        return not (self.events.plan or self.waiting or self.leaving or self.tray_auth or self.handoff
                    or self.closing or self.force_exit or (self.sample or {}).get('active'))

    def hit(self,x,y):
        return hit_test(self.plot.get_width(),self.plot.get_height(),self.values[self.selected],x,y)

    def rollover(self,motion,x,y):
        if not self.drag:
            self.hover=self.hit(x,y) if self.editable() and not self.preview else None
            self.plot.set_cursor_from_name('ns-resize' if self.hover is not None else 'default')
            self.plot.queue_draw()

    def leave_plot(self,*args):
        self.hover=None
        self.plot.queue_draw()

    def begin_drag(self,gesture,x,y):
        j=self.hit(x,y)
        if j is None or not self.editable() or self.preview:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.plot.grab_focus()
        self.focus_step=j
        self.drag=(self.selected,j,self.values[self.selected][:],self.plot.get_height())

    def move_drag(self,gesture,dx,dy):
        if self.drag and self.editable():
            i,j,start,h=self.drag
            if not dy:
                self.values[i]=start[:]
                self.sync()
                return
            if self.selected==i:
                if i==0 and j==0 and start[0]==core.QUIET_IDLE:
                    self.values[i]=[40 if dy<0 else 0]+start[1:]
                else:
                    self.values[i]=drag_values(start,(core.CPU,core.GPU)[i],j,dy,h)
                self.sync()

    def end_drag(self,gesture,dx,dy):
        self.move_drag(gesture,dx,dy)
        self.adaptive=self.is_adaptive()
        self.drag=None
        self.sync()
        self.leave_plot()

    def cancel_drag(self,*args):
        if self.drag:
            i,j,start,h=self.drag
            self.drag=None
            if self.editable() and self.selected==i:
                self.values[i]=start
                self.sync()
            self.leave_plot()

    def key_step(self,keys,key,code,mods):
        if not self.editable() or self.preview:
            return False
        if key==Gdk.KEY_Escape:
            self.cancel_drag()
            return True
        if self.drag:
            return False
        self.hover=None
        if key in (Gdk.KEY_Left,Gdk.KEY_Right):
            self.focus_step=max(0,min(6,self.focus_step+(1 if key==Gdk.KEY_Right else -1)))
            self.plot.queue_draw()
            return True
        if key not in (Gdk.KEY_Up,Gdk.KEY_Down):
            return False
        i,j=self.selected,self.focus_step
        floors=(core.CPU,core.GPU)[i]
        value=self.values[i][j]
        value+= (1 if key==Gdk.KEY_Up else -1)*(5 if mods & Gdk.ModifierType.SHIFT_MASK else 1)
        if j==0 and value<floors[1]:
            value=floors[1] if key==Gdk.KEY_Up else 0
        self.values[i]=adjust(self.values[i],floors,j,value)
        self.sync()
        return True

    def history_mode(self,*args):
        if self.view:
            self.view.graph_title.set_text('Temperature' if self.history.get_active() else 'Fan speed')
            self.view.trend.queue_draw()

    def tray_status(self,available):
        self.tray_ready=available
        self.hidebtn.set_visible(available)
        if available:
            self.tray_loss=None
            self.awaiting_tray=False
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
        settings=(self.allow_stop,self.disable_turbo,self.events.rules)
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
                    or settings!=(self.allow_stop,self.disable_turbo,self.events.rules)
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

    def profiles(self):
        try:
            saved=self.prefs.profiles()
        except (OSError,ValueError) as err:
            self.info('Profiles unavailable',str(err))
            return
        d=self.alert('Custom profiles','Demo saves fixed curves for this session only.' if self.demo else
                     'Save both fan curves and the custom Turbo choice. Each combination needs a 30-second test.')
        d.add_response('close','Close')
        d.set_close_response('close')
        pane=box(True,10)
        name=Gtk.Entry(placeholder_text='New profile name',max_length=32,hexpand=True)
        status=label('','gl-note')
        status.set_wrap(True)
        def save():
            if not self.editable():
                status.set_text('End the active run before saving edits.')
                return
            if self.is_adaptive() or self.preview:
                status.set_text('Choose Edit a copy first to create fixed curves.')
                return
            try:
                key=name.get_text().strip()
                self.prefs.save(key,self.values,self.custom_limit)
                self.view.refresh_targets()
                self.select_target((key,[row[:] for row in self.values],self.custom_limit))
            except (OSError,ValueError) as err:
                status.set_text(str(err))
                return
            d.close()
        def load(key):
            d.close()
            target=(key,*saved[key])
            if self.editable():
                self.select_target(target)
            elif self.can_switch():
                self.request_switch(target)
        def remove(key):
            try:
                self.prefs.remove(key)
                self.view.refresh_targets()
                if self.chosen==key:
                    self.chosen='Quiet'
                    self.remember_choice()
            except (OSError,ValueError) as err:
                self.info('Profile unchanged',str(err))
        def delete(key):
            d.close()
            self.confirm('Remove this profile?',key,'Remove',lambda:remove(key))
        def copy():
            d.close()
            self.custom_copy()
        if self.editable():
            pane.append(button('Edit a copy as Custom',copy))
            add(pane,add(box(),name,button('Save',save,'suggested-action')),status)
        if saved:
            listing=box(True,6)
            for key in sorted(saved,key=str.casefold):
                title=label(key+(' · Turbo off' if saved[key][1] else ''),expand=True)
                title.set_wrap(True)
                listing.append(add(box(),title,button('Load',lambda k=key:load(k)),
                                   button('Remove',lambda k=key:delete(k))))
            scroll=Gtk.ScrolledWindow(min_content_height=min(220,48*len(saved)),
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
            scroll.set_child(listing)
            pane.append(scroll)
        d.set_extra_child(pane)
        self.show_alert(d)

    def custom_copy(self):
        if not self.editable():
            return
        pair=[list(self.display_row(i)) for i in range(2)]
        if pair[0][0]==core.QUIET_IDLE:
            pair[0][0]=core.CPU[1]
        self.preview=self.saved_profile=self.drag=None
        self.chosen='Custom'
        self.custom_limit=False
        self.adaptive=False
        self.values=pair
        self.sync()

    def custom_changed(self,widget):
        if self.editable() and not self.updating and not self.is_adaptive() and not self.fixed_preset():
            self.custom_limit=widget.get_active()
            self.refresh()

    def remember_choice(self):
        if self.settings_ok:
            try:
                self.prefs.remember(self.chosen,self.allow_stop,self.disable_turbo)
            except (OSError,ValueError):
                self.settings_ok=False

    def stop_changed(self,widget):
        if self.editable():
            self.allow_stop=widget.get_active()
            self.remember_choice()
            self.refresh()

    def turbo_changed(self,widget):
        if self.editable():
            self.disable_turbo=widget.get_active()
            self.remember_choice()
            self.refresh()

    def preset_turbo_detail(self,name):
        if self.events.rules.limited(name):
            return (f'\n\n{name} disables Intel Turbo Boost for all apps during the trial or run. '
                    'Ending the profile restores the previous setting.')
        return f'\n\n{name} leaves Intel Turbo Boost unchanged.'

    def turbo_detail(self):
        if self.demo:
            return '\n\nTurbo Boost is simulated.'
        if self.disable_turbo:
            return ('\n\nQuiet disables Intel Turbo Boost for all apps during this run. '
                    'CPU-intensive tasks may slow down. Ending Quiet restores the previous setting.')
        return '\n\nQuiet will leave Intel Turbo Boost unchanged.'

    def policy(self):
        if self.adaptive and self.values==PROFILES['Quiet']:
            if self.chosen=='Balanced':
                return 'balanced'
            return 'quiet-stop' if self.allow_stop else 'quiet'
        return 'custom-no-turbo' if self.custom_limit else 'fixed'

    def is_adaptive(self):
        return self.policy() in ('quiet','quiet-stop','balanced')

    def trial_label(self):
        if self.policy()=='balanced':
            return core.profiles.BALANCED.trial_label
        return core.profiles.definition(self.policy()).trial_label

    def display_row(self,i):
        if self.preview == 'Automatic':
            return (core.CPU,core.GPU)[i]
        if self.preview:
            return PROFILES[self.preview][i]
        floor=(self.sample or {}).get('quiet_floor')
        if i==0 and floor is not None:
            return core.quiet_curve(floor)
        return self.values[i]

    def sync(self):
        if not self.drag and self.values!=PROFILES['Quiet']:
            self.adaptive=False
            if self.values[0][0]==core.QUIET_IDLE:
                self.values[0][0]=core.CPU[1]
        self.updating=True
        i=self.selected
        temps=(core.CPU_T,core.GPU_T)[i]
        floors=(core.CPU,core.GPU)[i]
        for j,(scale,cap,pct) in enumerate(self.scales):
            cap.set_text(('≤ '+str(temps[0]) if not j else '> '+str(temps[j-1]))+' °C')
            scale.set_range(floors[j],100)
            scale.set_value(self.display_row(i)[j])
            pct.set_text(str(self.display_row(i)[j])+'%')
            if i==0 and j==0 and self.is_adaptive():
                scale.set_tooltip_text('31% requires Quiet or Balanced. Editing switches to fixed curves.')
            else:
                scale.set_tooltip_text('Idle fan off or ≥ '+str(floors[1])+'%' if j==0 else 'Minimum '+str(floors[j])+'%')
        self.custom_toggle.set_active(self.custom_limit)
        self.updating=False
        self.plot.queue_draw()
        self.refresh()

    def slide(self,scale,j):
        if self.updating or not self.editable() or self.preview:
            return
        i=self.selected
        self.values[i]=adjust(self.values[i],(core.CPU,core.GPU)[i],j,scale.get_value())
        self.sync()

    def switch(self,tab,i):
        if tab.get_active():
            self.cancel_drag()
            self.hover=None
            self.selected=i
            self.sync()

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

    def fixed_preset(self):
        if (not self.saved_profile and not self.custom_limit and self.chosen in core.FIXED_PRESETS
                and self.values==PROFILES[self.chosen]):
            return self.chosen
        return None

    def target_operation(self,target):
        if target=='Automatic':
            return 'restore'
        if target=='Cooler Boost':
            return 'boost'
        if target=='Quiet':
            return 'apply'
        if not self.sample:
            return 'check'
        return 'apply' if eligible(target,self.sample,self.events.rules) else 'test'

    def select_target(self,target):
        self.preview=None
        self.drag=None
        self.saved_profile=target if isinstance(target,tuple) else None
        self.chosen,pair=target[:2] if self.saved_profile else (target,PROFILES[target])
        self.custom_limit=limited_target(target)
        self.adaptive=target in ('Quiet','Balanced')
        self.values=[row[:] for row in pair]
        self.remember_choice()
        self.sync()

    def begin_switch(self,target,op):
        if self.can_switch():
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

    def preset(self,name):
        if self.editable():
            self.select_target(name)
        elif self.can_switch() and name!=self.active_profile():
            self.request_switch(name)

    def preview_preset(self,name):
        """Keep an applied session's identity and options intact during preview."""
        self.events.cancel_deferred()
        if self.editable() and name!='Automatic':
            self.select_target(name)
        elif self.can_switch() or (self.editable() and name=='Automatic'):
            self.preview=None if name==self.active_profile() and name!='Automatic' else name
            self.sync()

    def apply_preview(self):
        if self.preview and self.can_switch() and self.preview!=self.active_profile():
            self.request_switch(self.preview)

    def refresh(self):
        s=self.sample or {}
        active=s.get('active')
        self.update_tray_quiet()
        preset=self.chosen if self.is_adaptive() else self.fixed_preset() or 'Custom'
        if not self.saved_profile and not self.custom_limit and self.values==[list(core.CPU),list(core.GPU)]:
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
        self.quiet_settings.set_visible(selected=='Quiet')
        self.stop_toggle.set_visible(selected=='Quiet')
        fan_stop=self.allow_stop if selected=='Quiet' else self.policy()=='quiet-stop'
        self.turbo_toggle.set_sensitive(self.editable() and not self.drag)
        self.stop_toggle.set_sensitive(self.editable() and not self.drag)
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
        self.calibrate.set_tooltip_text('Enable controls in Automatic with both chips below 45 °C. Tests CPU idle RPM only.')
        trial_ready=ready and (not fan_stop or (s['cpu']<core.START_TEMP and s['gpu']<45))
        self.trial.set_sensitive(trial_ready)
        self.boost.set_sensitive(ready or switch_ready)
        actual=self.chosen if self.is_adaptive() else self.fixed_preset()
        approved=eligible(actual or ('',self.values,self.custom_limit),s,self.events.rules)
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

    def dismiss_calibration(self):
        self.cal_hidden=True
        self.cal_card.set_visible(False)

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
        rows=cal['rows']
        speed=cal['speed']
        self.cal_title.set_text(('Demo · ' if self.demo else '')+
                                ('CPU calibration' if active else 'CPU calibration results'))
        if active:
            self.cal_detail.set_text(f"Step {len(rows)+1} of {len(core.CAL_STEPS)}  ·  {speed}%  ·  "
                                     f"{cal['phase']}  ·  {cal['remaining']} s left in step")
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
            if i<len(rows):
                row=rows[i]
                median.set_text(f"{row['rpm']:,}")
                span.set_text(f"{row['low']}–{row['high']}")
            else:
                median.set_text('…' if core.CAL_STEPS[i]==speed else '—')
                span.set_text('')
        self.cal_dismiss.set_visible(not active)

    def ask(self,op):
        msg={'test':'Run this curve for 30 seconds, then restore Automatic?',
             'apply':'Apply this tested curve?',
             'boost':'Run Cooler Boost for up to 60 seconds?'}[op]
        detail=('Simulation only.' if self.demo else
             'This changes the embedded controller. Stay nearby and stop if cooling behaves unexpectedly. '
             'Restoration after an interruption cannot be guaranteed.')
        if op!='boost' and self.policy()=='balanced':
            msg='Test Balanced for 90 seconds?' if op=='test' else 'Apply Balanced?'
            detail+=BALANCED_NOTICE
            if op=='test':
                detail+=' Stay idle for the rotation test. Automatic returns when it ends.'
        if op!='boost' and (self.fixed_preset() or self.policy()=='balanced'):
            detail+=self.preset_turbo_detail(self.chosen)
        if op!='boost' and self.policy()=='custom-no-turbo':
            detail+=CUSTOM_NOTICE
        if op=='test' and (self.fixed_preset() or ('Balanced' if self.policy()=='balanced' else None)) in (self.sample or {}).get('validated',[]):
            detail+='\n\nRetesting clears the saved result for this preset until the trial succeeds.'
        if op!='boost' and self.policy()=='quiet-stop':
            msg='Test Quiet with fan stop?' if op=='test' else 'Apply Quiet with fan stop?'
            detail+='\n\n'+('Stay idle for two minutes. The test waits for zero RPM, requests a direct 31% start, '
                              'checks rotation and waits for a full stop before restoring Automatic. '
                              if op=='test' else 'From rest, Quiet requests 31% after 3 continuous seconds at 46–50 °C. Above 50 °C it responds immediately. ')
            detail+=('After at least a minute of rotation and 30 seconds at or below 41 °C, the CPU fan may stop. '
                     'Firmware can speed up above 50 °C. A sustained rise to 51–57 °C adds a 40% hold after 5 seconds. '
                     'Stop if the fan struggles to start. The percentages below show the running curve.')
        elif op!='boost' and self.policy()=='quiet':
            msg='Test Quiet for 90 seconds?' if op=='test' else 'Apply continuous Quiet?'
            detail+='\n\nQuiet starts at 40% to confirm rotation, then requests 31% up to 50 °C. ' \
                    'The CPU fan stays on at idle. ' \
                    'The GPU curve stays unchanged. Stop if the fan stalls or pulses.'
            if op=='test':
                detail+=' Stay at idle for 90 seconds. The trial checks sustained rotation and restores Automatic.'
        if op!='boost' and self.policy() in ('quiet','quiet-stop'):
            detail+=' The 40% and 47% holds can end after 5 seconds at or below 46 °C.'
            detail+=self.turbo_detail()
        if op!='boost':
            detail+='\n\nCPU %   '+'  '.join(map(str,self.values[0]))+'\nGPU %   '+'  '.join(map(str,self.values[1]))
        if op=='apply' and not self.demo:
            detail+='\n\nWith a tray, × keeps this profile running. Restore original or quit to end it. Restore before sleep.'
        self.confirm(msg,detail,'Start',lambda:self.command(op))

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

    def command(self,op):
        if self.events.plan and op not in ('park','wake'):
            return
        if not self.proc or (self.waiting and op!='monitor') or (self.leaving and op!='monitor'):
            return
        if op!='read':
            self.events.cancel_deferred()
        if op in ('test','apply','calibrate','boost') and not self.demo and self.control:
            self.guard.acquire()
        req={'op':op}
        if op in ('test','apply'):
            req.update(cpu=self.values[0],gpu=self.values[1],policy=self.policy())
            if self.fixed_preset():
                req['preset']=self.fixed_preset()
            if self.policy()=='balanced':
                req['preset']='Balanced'
            if self.policy() in ('quiet','quiet-stop'):
                req['disable_turbo']=self.disable_turbo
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
        if not s['active'] and not self.waiting and not self.handoff and not self.events.plan and not self.leaving:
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
        if old_floor!=s.get('quiet_floor'):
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
        resume_enabled=(s['active']=='apply' and self.events.rules.resume and
                        (self.active_profile() in PROFILES or self.saved_profile is not None)
                        and self.guard.fd is not None)
        advice=('Stay nearby. Resume checks enabled.' if resume_enabled else
                'Stay nearby and restore before sleep.')
        if s['active']=='calibrate':
            info='CPU idle test · Keep the laptop awake and idle. The GPU curve stays unchanged.'
        if 'quiet_floor' in s:
            info=f"CPU minimum {s['quiet_floor']}% · {s['quiet_reason']}.\n{advice}"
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
                    and settings==(self.allow_stop,self.disable_turbo,self.events.rules)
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
                self.events.switch_source=None
                self.handoff=None
                self.return_to_tray=False
            if not self.handoff and not self.waiting and not s['active']:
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
