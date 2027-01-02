"""Profile selection and editing. Controller approval stays in the helper."""
from gi.repository import Adw, Gtk, Gdk

import controller as core
from desktop.dashboard import add, box, button, label
from desktop.plots import adjust, drag_values, draw_curve, draw_history, hit_test, sample_index, sample_tip, curve_tip
from desktop.session_power import eligible

PROFILES = core.profiles.editor_profiles()

BALANCED_NOTICE = ('\n\nBalanced starts at 40%, checks rotation and keeps at least 31% CPU airflow. '
                   'The GPU curve stays unchanged.')
CUSTOM_NOTICE = ('\n\nThis custom profile disables Intel Turbo Boost for all apps during the trial or run. '
                 'DragonBreath restores the previous setting when it ends.')


def limited_target(target):
    return isinstance(target,tuple) and len(target)==3 and target[2] is True


class ProfileEditor:
    def profile_name(self):
        if any(self.holds):
            return f'Custom · CPU {self.holds[0]} s · GPU {self.holds[1]} s'
        if self.policy()=='quiet-stop':
            return 'Quiet · Fan stop'
        if self.policy()=='quiet':
            return 'Quiet · Continuous · 43 °C' if self.return_43 else 'Quiet · Continuous'
        if self.policy()=='balanced':
            return 'Balanced'
        if (self.saved_profile and self.saved_profile[1]==self.values
                and self.custom_limit==limited_target(self.saved_profile)):
            return self.saved_profile[0]
        if not self.saved_profile and not self.custom_limit and self.values==[list(core.CPU),list(core.GPU)]:
            return 'Stored'
        return self.fixed_preset() or 'Custom'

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
            if any(self.holds):
                status.set_text('Cooldown holds are session only. Switch both off to save the base curves.')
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
        self.holds=(0,0)
        self.custom_limit=False
        self.adaptive=False
        self.values=pair
        self.sync()

    def hold_changed(self,widget,*_):
        if not self.updating and self.editable() and not self.preview and not self.is_adaptive() and not self.fixed_preset():
            self.holds=tuple((0,15,30)[w.get_selected()] for w in self.hold_menus)
            self.refresh()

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

    def return_changed(self,widget):
        self.return_43=widget.get_active() and not self.allow_stop and self.disable_turbo
        self.refresh()

    def stop_changed(self,widget):
        if self.editable():
            self.allow_stop=widget.get_active()
            if self.return_43 and self.allow_stop:
                self.return_toggle.set_active(False)
            self.remember_choice()
            self.refresh()

    def turbo_changed(self,widget):
        if self.editable():
            self.disable_turbo=widget.get_active()
            if self.return_43 and not self.disable_turbo:
                self.return_toggle.set_active(False)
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
            margin=('\n\nExperimental 43 °C return changes the first CPU margin from 10 to 7 °C. '
                    'Restore original before quitting or updating. This option resets on app exit.'
                    if self.return_43 else '')
            return (margin+'\n\nQuiet disables Intel Turbo Boost for all apps during this run. '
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
        held=(self.sample or {}).get('held_minimum')
        if held:
            return tuple(max(held[i],v) for v in self.values[i])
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
        for menu,seconds in zip(self.hold_menus,self.holds):
            menu.set_selected((0,15,30).index(seconds))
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

    def fixed_preset(self):
        if (not any(self.holds) and not self.saved_profile and not self.custom_limit and self.chosen in core.FIXED_PRESETS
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
        self.holds=(0,0)
        self.saved_profile=target if isinstance(target,tuple) else None
        self.chosen,pair=target[:2] if self.saved_profile else (target,PROFILES[target])
        self.custom_limit=limited_target(target)
        self.adaptive=target in ('Quiet','Balanced')
        self.values=[row[:] for row in pair]
        self.remember_choice()
        self.sync()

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
        if op!='boost' and any(self.holds):
            detail+=f'\n\nExperimental holds after cooling · CPU {self.holds[0]} s · GPU {self.holds[1]} s. Session only. Automatic switching is paused while applied.'
        if op!='boost':
            detail+='\n\nCPU %   '+'  '.join(map(str,self.values[0]))+'\nGPU %   '+'  '.join(map(str,self.values[1]))
        if op=='apply' and not self.demo:
            detail+='\n\nWith a tray, × keeps this profile running. Restore original or quit to end it. Restore before sleep.'
        self.confirm(msg,detail,'Start',lambda:self.command(op))
