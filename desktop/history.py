"""History cards, comparisons and non-blocking CSV exports."""
from pathlib import Path
import threading

from gi.repository import GLib, Gtk

from desktop.dashboard import (add, box, button, chart_key, label, note as small_note,
                               run_graph, run_values, value_strip, wrapping_label)
from desktop.diagnostics import csv_snapshot, write_csv
from desktop.fan_insights import health, comparison
from desktop.preferences import atomic_output
from desktop.run_stats import END_LABELS


class HistoryView:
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
                row.get_last_child().set_text(comparison(run))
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
            row=add(box(True,4),title,strip,wrapping_label('', 'gl-note'))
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
            gpu_details=Gtk.Expander(label='GPU fan statistics')
            gpu_stats=wrapping_label('', 'gl-note')
            gpu_stats.set_selectable(True)
            gpu_details.set_child(gpu_stats)
            gpu_details.set_visible(run.gpu_fan is not None)
            trends=Gtk.Expander(label='Fan health trends')
            comparison_text=wrapping_label('', 'gl-note')
            comparison_text.set_selectable(True)
            trends.set_child(comparison_text)
            trends.set_visible(bool(run.checked_gpu_fan and run.kind!='boost'))
            fields=(title,date,cpu,gpu,trace,text,overview,stats,events,event_text,graph,gpu_stats,comparison_text)
            if run is self.runs.current:
                self.live_log=fields
            self.fill_run(run,fields)
            cards.append(add(box(True,6,('card','gl-card')),add(box(),title,compare,export),
                               date,cpu,gpu,overview,trend,details,gpu_details,trends,events,trace))
        self.refresh_comparison()
        if not cards:
            cards.append(label('Your first trial or applied profile will appear here.'))
        self.cal_history=Gtk.Expander(label='Calibration history')
        cal_text=wrapping_label(self.runs.calibrations.text(),'gl-note')
        cal_text.set_selectable(True)
        self.cal_history.set_child(cal_text)
        self.log_list.set_child(add(box(True,8),self.cal_history,self.view.runs.populate(cards,pane)))

    def fill_run(self,run,fields):
        title,date,cpu,gpu,trace,text,overview,stats,events,event_text,graph,gpu_stats,comparison_text=fields
        if run.gpu_fan:
            detail='Raw GPU readings\n'+run.gpu_fan.summary()+'\n'+run.gpu_fan.details('GPU')
            if run.checked_gpu_fan:
                fan=run.checked_gpu_fan
                detail='Checked GPU readings\n'+fan.summary()+'\n'+fan.details('GPU')+'\n\n'+detail
                older=self.runs.completed
                if run is not self.runs.current:
                    start=next((i+1 for i,r in enumerate(older) if r is run),len(older))
                    older=older[start:]
                comparison_text.set_text(health(run,older))
            gpu_stats.set_text(detail)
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
        calibrating=self.runs.calibrations.started
        self.runs.update(s,self.profile_name())
        run=self.runs.current
        for i,summary in enumerate(self.run_labels):
            summary.set_visible(bool(run))
            if run:
                summary.set_text('Run min–max    '+run.summary(i))
        if self.view and self.view.page=='History':
            if previous is not run or (calibrating and not self.runs.calibrations.started):
                self.fill_runs()
            elif run and self.live_log:
                self.fill_run(run,self.live_log)
                self.refresh_comparison()
