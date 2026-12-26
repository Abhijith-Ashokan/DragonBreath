"""Desktop presentation. Navigation never starts, stops or replaces a session."""
from datetime import datetime, timedelta
from gi.repository import Gtk, Adw, GLib, Pango

from desktop.plots import draw_series, sample_index, sample_tip
from version import VERSION
from desktop.session_power import APP_KEYS, CUSTOM, LAST, Rules, TARGETS

CSS = b"""
.gl-body {padding: 14px 22px 18px;}
.gl-card {padding: 14px 16px; border-radius: 14px;}
.gl-kicker {font-size: 11px; font-weight: 800; letter-spacing: 1.1px;}
.gl-number {font-size: 36px; font-weight: 700; font-feature-settings: "tnum";}
.gl-rpm {font-size: 19px; font-weight: 650; font-feature-settings: "tnum";}
.gl-chip {border-radius: 10px; padding: 5px 10px; background: alpha(@window_fg_color,0.07); font-weight: 600;}
.gl-action {background: #b43445; color: white; font-weight: 700;}
.gl-action:hover {background: #cc4656;}
.gl-action:disabled {background: alpha(@window_fg_color,0.08); color: alpha(@window_fg_color,0.5);}
.gl-name {font-size: 23px; font-weight: bold;}
.gl-pct {font-weight: 650; font-feature-settings: "tnum";}
.gl-note {font-size: 12px;}
.gl-tab {padding: 5px 10px;}
.gl-wrap {padding: 7px 10px; border-radius: 9px; background: alpha(@window_fg_color,0.055);}
.gl-rail {padding: 22px 12px 18px; background: alpha(@window_fg_color,0.035);}
.gl-rail button {padding: 11px 14px; border-radius: 10px;}
.gl-banner {padding: 12px 16px; background: alpha(@window_fg_color,0.04); border: 1px solid alpha(@window_fg_color,0.12); border-radius: 13px;}
.gl-banner.error {background: alpha(#d34152,0.13); border-color: #db4358;}
.gl-rail button.gl-selected, button.gl-selected {background: alpha(#dc485b,0.15); color: #aa2335;}
button.gl-choice {padding: 10px 12px; border: 1px solid transparent;}
button.gl-choice.gl-selected {border-color: #df596a;}
.gl-cpu {color: #ac2739;}
.gl-gpu {color: #00736a;}
.gl-dark {background-color: #19191e;}
.gl-dark .gl-rail {background-color: #202026;}
.gl-dark .gl-card {background-color: #25252b;}
.gl-dark .gl-cpu, .gl-dark button.gl-selected {color: #ff858b;}
.gl-dark .gl-gpu {color: #55d9c3;}
.gl-small .gl-number {font-size: 24px;}
.gl-small .gl-rpm {font-size: 14px;}
.gl-small .gl-body {padding: 8px 12px 12px;}
.gl-small .gl-card {padding: 9px 12px;}
.gl-small .gl-banner {padding: 8px 12px;}
"""

# (accent, foreground on light, foreground on dark)
ACCENTS = {
    'Automatic': ('#518adb', '#215494', '#8dc0ff'),
    'Quiet': ('#20aa93', '#006457', '#5addc5'),
    'Balanced': ('#9370ed', '#633bb1', '#c4aaff'),
    'Steady': ('#269cb5', '#00617c', '#75d9f1'),
    'Performance': ('#e0515d', '#a72133', '#ff8993'),
    'Custom': ('#cd9024', '#7b5100', '#f4c674'),
    'Cooler Boost': ('#ef813c', '#913c00', '#ffa56b'),
}
for mode, (accent, light, dark) in ACCENTS.items():
    token = 'mode-' + mode.lower().replace(' ', '-')
    CSS += (f'.gl-banner.{token} {{background: alpha({accent},0.09); border-color: alpha({accent},0.38);}}'
            f'label.{token} {{color: {light};}} .gl-dark label.{token} {{color: {dark};}}\n').encode()


def profile_color(widget, active):
    previous = getattr(widget, '_profile_color', None)
    if previous == active:
        return
    if previous in ACCENTS:
        widget.remove_css_class('mode-' + previous.lower().replace(' ', '-'))
    if active in ACCENTS:
        widget.add_css_class('mode-' + active.lower().replace(' ', '-'))
    widget._profile_color = active


PAGES = ('Dashboard', 'Fan control', 'History', 'Settings')
ICONS = ('view-grid-symbolic', 'power-profile-balanced-symbolic', 'document-open-recent-symbolic',
         'emblem-system-symbolic')
POWER_FIELDS = ('CPU package', 'CPU frequency', 'Turbo Boost', 'Power source')


def box(vertical=False, space=8, styles=()):
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    return Gtk.Box(orientation=orientation, spacing=space, css_classes=list(styles))


def label(txt='', style='', expand=False):
    return Gtk.Label(label=txt, xalign=0, hexpand=expand, css_classes=style.split())


def note(txt):
    w = label(txt, 'dim-label gl-note', True)
    w.set_wrap(True)
    return w


def button(txt, cb, style=''):
    w = Gtk.Button(label=txt, css_classes=style.split(), valign=Gtk.Align.CENTER)
    w.connect('clicked', lambda *_: cb())
    return w


def add(container, *items):
    for w in items:
        container.append(w)
    return container


def highlight(widget, enabled, style='gl-selected'):
    if enabled:
        widget.add_css_class(style)
    else:
        widget.remove_css_class(style)


def power_values(sample, power):
    watts = sample.get('watts')
    freq = power.get('cpu_freq_mhz')
    turbo = sample.get('turbo_enabled')
    source = power.get('power_source')
    return (f'{watts:.1f} W' if watts is not None else '—',
            f'{freq / 1000:.2f} GHz' if freq else '—',
            '—' if turbo is None else 'Allowed' if turbo else 'Disabled',
            'AC power' if source == 'AC' else source or '—')


def run_values(run):
    fan = run.checked_fan or run.fan
    return (run.span('cpu')+' °C', run.span('cr')+' RPM',
            str(fan.starts) if fan else '—', fan.share(fan.stopped_ms) if fan else '—')


def wrapping_label(txt='', style=''):
    # A long RPM range or custom name must not hold the window above
    # the breakpoint where two comparison cards stack again.
    widget = label(txt, style)
    widget.set_wrap(True)
    widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return widget


def value_strip(names):
    strip = box(False, 10)
    strip.set_homogeneous(True)
    values = []
    for name in names:
        value = wrapping_label('—', 'heading')
        values.append(value)
        strip.append(add(box(True, 4), wrapping_label(name, 'dim-label gl-note'), value))
    return strip, values


def hover_readings(graph, lookup):
    def query(area, x, y, keyboard, tooltip):
        text = None if keyboard else lookup(area.get_width(), x)
        if not text:
            return False
        tooltip.set_text(text)
        return True
    graph.set_has_tooltip(True)
    graph.connect('query-tooltip', query)


def run_stamp(run, row):
    start = datetime.fromisoformat(run.started)
    try:
        return start + timedelta(seconds=row[0])
    except OverflowError:
        return start


def run_tip(run, width, x):
    rows = run.trace
    index = sample_index(width, x, len(rows), max(2, len(rows)))
    if index is not None:
        row = rows[index]
        return sample_tip(run_stamp(run, row), row[1], row[3], row[4], row[5]) + f'  ·  +{row[0]} s'


def run_graph(run):
    # The retained trace is bounded even when the CSV archive spans many hours.
    graph = Gtk.DrawingArea(content_height=125, hexpand=True)

    def paint(area, context, width, height):
        rows = run.trace
        data = [[row[col] for row in rows] for col in (3, 5)]
        draw_series(context, width, height, data, Adw.StyleManager.get_default().get_dark(),
                    False, capacity=max(2, len(rows)), stamps=[run_stamp(run, row) for row in rows])

    graph.set_draw_func(paint)
    hover_readings(graph, lambda width, x: run_tip(run, width, x))
    return graph


def chart_key():
    return add(box(False, 14), label('●  CPU', 'gl-cpu gl-pct'), label('●  GPU', 'gl-gpu gl-pct'))


class RunGrid:
    """Reflow the same cards so resizing preserves focus and open details."""
    GAP = 12
    MIN_CARD = 560

    def __init__(self, scroller):
        self.cards = []
        self.columns = 1
        self.pending = False
        self.width = 0
        scroller.get_hadjustment().connect('changed', self.resize)

    @classmethod
    def column_count(cls, width, count):
        return 2 if count > 1 and width >= 2 * cls.MIN_CARD + cls.GAP else 1

    def populate(self, cards, comparison):
        self.cards = cards
        self.comparison = comparison
        self.grid = Gtk.Grid(column_homogeneous=True, column_spacing=self.GAP,
                             row_spacing=self.GAP, valign=Gtk.Align.START)
        for i, card in enumerate(cards):
            card.set_valign(Gtk.Align.START)
            self.grid.attach(card, 0, i, 1, 1)
        self.columns = 1
        self.reflow()
        return self.grid

    def resize(self, adjustment):
        # A page-size change may arrive during GTK layout. Defer allocation
        # changes until the latest viewport width is available.
        self.width = adjustment.get_page_size()
        if not self.pending and self.column_count(self.width, len(self.cards)) != self.columns:
            self.pending = True
            GLib.idle_add(self.reflow)

    def reflow(self):
        self.pending = False
        columns = self.column_count(self.width, len(self.cards))
        if self.columns == columns:
            return GLib.SOURCE_REMOVE
        self.columns = columns
        self.comparison.set_orientation(Gtk.Orientation.HORIZONTAL if columns == 2
                                        else Gtk.Orientation.VERTICAL)
        self.comparison.set_homogeneous(columns == 2)
        manager = self.grid.get_layout_manager()
        for i, card in enumerate(self.cards):
            cell = manager.get_layout_child(card)
            cell.set_property('column', i % columns)
            cell.set_property('row', i // columns)
        return GLib.SOURCE_REMOVE


class Dashboard:
    def __init__(self, app, logo, head, actions):
        self.app = app
        self.compact = False
        self.syncing = False
        self.page = 'Dashboard'
        self.navigation = {}
        self.nav_text = {}
        self.style = Adw.StyleManager.get_default()
        self.style.connect('notify::dark', self.theme)
        self.theme()
        self.rail = box(True, 6, ('gl-rail',))
        # Expanding labels inside the navigation buttons must not give the
        # sidebar a share of the space left by a narrower page.
        self.rail.set_hexpand(False)
        self.rail.set_size_request(184, -1)
        brand = add(box(), logo, add(box(True, 2), label('DragonBreath', 'heading'),
                                     label('MSI GL63 8RC', 'gl-note dim-label')))
        brand.set_margin_bottom(20)
        self.rail.append(brand)
        for page, icon in zip(PAGES, ICONS):
            title = label(page, 'gl-pct', True)
            b = button('', lambda p=page: self.show(p), 'flat')
            b.set_child(add(box(False, 12), Gtk.Image.new_from_icon_name(icon), title))
            self.rail.append(b)
            self.navigation[page] = b
            self.nav_text[page] = title
        self.active = label('Offline', 'title-3')
        self.active.set_wrap(True)
        self.active.set_max_width_chars(17)
        self.detail = note('Connect to monitor')
        self.detail.set_max_width_chars(20)
        space = box()
        space.set_vexpand(True)
        add(self.rail, space, Gtk.Separator(), label('ACTIVE PROFILE', 'gl-kicker dim-label'),
            self.active, self.detail, label('v'+VERSION, 'gl-note dim-label'))

        self.title = label(self.page, 'gl-name', True)
        self.small = button('Compact view', self.toggle_size)
        self.live = label('', 'gl-note gl-pct')
        self.heading = add(box(False, 12), self.title, self.live, app.state, self.small)
        self.small.set_halign(Gtk.Align.END)
        self.status = label('Offline', 'heading')
        self.status.set_wrap(True)
        self.open_editor = button('View fan curve', self.view_active)
        self.banner = add(box(False, 10, ('gl-banner',)), add(box(True, 4), self.status, app.message),
                          self.open_editor, app.restore)
        self.stack = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.trend = Gtk.DrawingArea(content_height=138, hexpand=True, vexpand=True)
        self.trend.set_draw_func(self.draw)
        hover_readings(self.trend, app.live_tip)
        self.samples = label('Waiting for samples', 'dim-label gl-note')
        self.graph_title = label('Fan speed', 'heading', True)
        rpm = Gtk.ToggleButton(label='RPM')
        rpm.set_group(app.history)
        rpm.set_active(True)
        self.chart = add(box(True, 6, ('card', 'gl-card')),
                         add(box(False, 14), self.graph_title, chart_key(),
                             self.samples,
                             add(box(False, 0, ('linked',)), rpm, app.history)), self.trend)
        self.strip, self.power = value_strip(POWER_FIELDS)
        self.strip.add_css_class('card')
        self.strip.add_css_class('gl-card')
        self.power[1].set_tooltip_text('Highest current CPU policy frequency')
        self.power[0].set_tooltip_text('Intel package power when available')
        self.compact_power = label('', 'gl-note dim-label')
        self.compact_power.set_visible(False)
        self.home = add(box(True, 14), app.cards, self.chart, self.strip, self.compact_power)
        fan = add(box(True, 10), app.cal_card, app.editor, actions, app.hint)
        app.run_note = note('')
        app.log_list = Gtk.ScrolledWindow(vexpand=True, min_content_height=220)
        self.runs = RunGrid(app.log_list)
        self.comparison = box(True, 6, ('card','gl-card'))
        self.comparison.set_visible(False)
        history = add(box(True, 8), app.run_note, self.comparison, app.log_list)
        for name, child in zip(PAGES, (self.home, fan, history, self.settings())):
            if name != 'History':
                scroll = Gtk.ScrolledWindow(vexpand=True)
                scroll.set_child(child)
                child = scroll
            self.stack.add_named(child, name)
        body = add(box(True, 14, ('gl-body',)), self.heading, self.banner, self.stack)
        body.set_hexpand(True)
        self.divider = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        content = add(box(False, 0), self.rail, self.divider, body)
        app.win.set_content(add(box(True, 0), head, content))
        self.show('Dashboard')

    def theme(self, *args):
        highlight(self.app.win, self.style.get_dark(), 'gl-dark')

    def settings(self):
        app = self.app
        self.stop = Gtk.CheckButton(label='Allow fan stop', active=app.allow_stop)
        self.turbo = Gtk.CheckButton(label='Disable Turbo Boost', active=app.disable_turbo)
        self.stop.connect('toggled', self.change_option, app.stop_toggle)
        self.turbo.connect('toggled', self.change_option, app.turbo_toggle)
        self.quiet_hint = note('Restore original settings to change these options.')
        quiet = add(box(True, 8, ('card', 'gl-card')), self.quiet_hint, self.stop,
                    note('Allow the CPU fan to stop after the minimum run and cooldown.'),
                    Gtk.Separator(), self.turbo,
                    note('Affects all apps during Quiet. The previous Turbo setting is restored when Quiet ends.'))
        rules = app.events.rules
        self.resume = Gtk.CheckButton(label='Resume the applied profile after sleep', active=rules.resume)
        self.switch = Gtk.CheckButton(label='Switch profiles when the power source changes', active=rules.switch)
        self.follow = Gtk.CheckButton(label='Follow Ubuntu power mode changes', active=rules.desktop)
        self.flags = {'resume': self.resume, 'switch': self.switch, 'desktop': self.follow}
        self.menus = {key: Gtk.DropDown() for key in ('startup', 'ac', 'battery', 'saver', 'normal', 'fast')}
        self.ac, self.battery = self.menus['ac'], self.menus['battery']

        def row(title, key):
            return add(box(False, 10), label(title, expand=True), self.menus[key])

        self.startup = add(box(True, 8, ('card', 'gl-card')), row('Preview at startup', 'startup'),
                           note('The app starts disconnected. Opening a profile leaves cooling and Turbo unchanged.'))
        self.limits = add(box(True, 8, ('card', 'gl-card')),
            note('Disable Intel Turbo Boost for all apps while these profiles run. A new choice requires a matching trial.'))
        toggles = box(False, 18)
        for key, name in (('limit_balanced', 'Balanced'), ('limit_steady', 'Steady'),
                          ('limit_performance', 'Performance')):
            self.flags[key] = Gtk.CheckButton(label=name, active=getattr(rules, key))
            toggles.append(self.flags[key])
        add(self.limits, toggles, note('Quiet uses the option above. Set Turbo for each custom curve in Fan control.'))
        self.targets = add(box(True, 6), row('AC power', 'ac'), row('Battery', 'battery'))
        self.modes = add(box(True, 6), row('Power Saver', 'saver'), row('Balanced', 'normal'),
                         row('Performance', 'fast'))
        self.power_hint = note('')
        self.automation = add(box(True, 10, ('card', 'gl-card')), self.resume,
            note('Restore Automatic before sleep. Keep the authorized session open and verify cooling before resuming.'),
            Gtk.Separator(), self.switch, self.targets, Gtk.Separator(), self.follow, self.modes,
            note('Manual choices last until a stable change. If both change together, a mapped Ubuntu mode takes priority.'),
            note('Only applied profiles switch. Test saved custom curves in this control session before using them here.'),
            self.power_hint)
        self.flags['return_boost'] = Gtk.CheckButton(label='Return to the previous profile after Cooler Boost')
        self.automation.append(Gtk.Separator())
        self.automation.append(self.flags['return_boost'])
        self.automation.append(note('Only after the timer expires and verification succeeds. Stopping early leaves Automatic.'))
        self.flags['prompt_login'] = Gtk.CheckButton(label='Offer the selected built-in profile at tray startup')
        self.startup.append(self.flags['prompt_login'])
        self.startup.append(note('Requires a tray host, confirmation and administrator authorization. Custom previews stay disconnected.'))
        self.flags['applications'] = Gtk.CheckButton(label='Switch profiles when applications start or exit')
        self.applications = add(box(True, 8, ('card', 'gl-card')), self.flags['applications'],
            note('One exact executable name per profile, for your user only. First match wins. '
                 'Changes must last three seconds during an eligible run. Leave unused rows empty.'))
        self.app_names = {}
        for key in APP_KEYS:
            entry = Gtk.Entry(max_length=64, placeholder_text='Executable name', text=getattr(rules,key))
            self.app_names[key] = entry
            self.applications.append(add(box(False, 10), label(key[4:].title(),expand=True), entry))
        self.app_feedback = note('')
        add(self.applications, button('Save application names',self.save_names), self.app_feedback)
        self.refresh_targets()
        for widget in self.flags.values():
            widget.connect('toggled', self.change_rules)
        for widget in self.menus.values():
            widget.connect('notify::selected', self.change_rules)
        desktop = box(True, 10, ('card','gl-card'))
        if app.demo:
            desktop.append(note('Login and hardware shortcuts are unavailable in the demo.'))
        else:
            shortcut = button('Dragon Center button…', app.launcher_setup)
            shortcut.set_halign(Gtk.Align.START)
            add(desktop, app.login, note('Starts disconnected. The window opens if no tray is available.'),
                shortcut)
        desktop.append(note('With a tray, closing the window keeps an applied profile and recording active. Ctrl+Q quits.'))
        recovery = add(box(True, 9, ('card','gl-card')),
                       note('Check Automatic before shutdown. If recovery fails, quit and use the recovery command.'),
                       label('sudo gl63-fans-restore', 'monospace'))
        recovery.get_last_child().set_selectable(True)
        self.preferences = add(box(True, 12), label('Quiet preferences', 'heading'), quiet,
                               label('Disable Turbo Boost', 'heading'), self.limits,
                               label('Power and sleep', 'heading'), self.automation,
                               label('Application profiles', 'heading'), self.applications,
                               label('Startup profile', 'heading'), self.startup,
                               label('Desktop', 'heading'), desktop, label('Recovery', 'heading'), recovery)
        return Adw.Clamp(maximum_size=860, tightening_threshold=720, child=self.preferences)

    def refresh_targets(self):
        rules = self.app.events.rules
        saved = tuple(CUSTOM + name for name in sorted(self.app.events.saved(), key=str.casefold))
        self.choices = {}
        self.syncing = True
        try:
            for key, widget in self.flags.items():
                widget.set_active(getattr(rules, key))
            for key, widget in self.menus.items():
                choices = ((LAST,) + TARGETS[1:] if key == 'startup' else TARGETS) + saved
                self.choices[key] = choices
                widget.set_model(Gtk.StringList.new(choices))
                wanted = getattr(rules, key)
                widget.set_selected(choices.index(wanted) if wanted in choices else 0)
        finally:
            self.syncing = False
        self.targets.set_sensitive(rules.switch)
        self.modes.set_sensitive(rules.desktop)

    def save_names(self):
        if self.app.demo or not self.app.editable():
            return
        from dataclasses import replace
        try:
            values = {k: entry.get_text().strip() for k,entry in self.app_names.items()}
            self.app.events.save(replace(self.app.events.rules, **values))
            self.app_feedback.set_text('Application names saved.')
        except ValueError as exc:
            self.app_feedback.set_text(str(exc))
        except OSError:
            self.app_feedback.set_text('Could not save application names.')

    def change_rules(self, *_):
        if self.syncing or self.app.demo or not self.app.editable():
            return
        try:
            values = {key: w.get_active() for key, w in self.flags.items()}
            values.update({key: self.choices[key][w.get_selected()] for key, w in self.menus.items()})
            values.update({key: getattr(self.app.events.rules,key) for key in APP_KEYS})
            rules = Rules(**values)
            self.app.events.save(rules)
        except (OSError, ValueError, IndexError):
            self.refresh_targets()
            self.app.info('Power preferences unchanged', 'Could not save your choices. Check the settings folder.')
            return
        self.targets.set_sensitive(rules.switch)
        self.modes.set_sensitive(rules.desktop)
        self.app.refresh()

    def change_option(self, widget, original):
        if not self.syncing and self.app.editable():
            original.set_active(widget.get_active())

    def draw(self, area, context, width, height):
        temp = self.app.history.get_active()
        data = self.app.temps if temp else self.app.hist
        draw_series(context, width, height, data, self.style.get_dark(), temp, stamps=self.app.stamps)

    def show(self, page):
        if self.compact and page != 'Dashboard':
            self.toggle_size()
        self.page = page
        self.title.set_text(page)
        self.live.set_visible(page != 'Dashboard')
        self.open_editor.set_visible(page == 'Dashboard' and not self.compact)
        self.stack.set_visible_child_name(page)
        for name, b in self.navigation.items():
            highlight(b, name == page)
        if page == 'History':
            self.app.fill_runs()

    def view_active(self):
        app = self.app
        if (app.sample or {}).get('active') == 'apply':
            app.preview = None
            app.sync()
        self.show('Fan control')

    def toggle_size(self):
        app = self.app
        if not self.compact:
            self.previous = (app.win.get_width(), app.win.get_height(), app.win.is_maximized(), self.page)
            if self.previous[2]:
                app.win.unmaximize()
        self.compact = not self.compact
        small = self.compact
        highlight(app.win, small, 'gl-small')
        self.small.set_label('Expand' if small else 'Compact view')
        self.heading.set_spacing(12 if not small else 8)
        self.small.set_hexpand(small)
        self.compact_power.set_visible(small)
        for chip in app.compact_labels:
            chip.set_visible(small)
        for widget in (self.rail, self.divider, self.strip, self.chart, self.title, *app.card_headers,
                       *(m[2] for m in app.metrics)):
            widget.set_visible(not small)
        self.show('Dashboard' if small else self.previous[3])
        if small:
            app.win.set_default_size(565, 306)
        else:
            w, h, maximized, _ = self.previous
            app.win.set_default_size(w, h)
            if maximized:
                app.win.maximize()
        app.refresh()

    def telemetry(self, sample, power):
        values = power_values(sample, power)
        for widget, value in zip(self.power, values):
            widget.set_text(value)
        self.power[-1].set_tooltip_text(power.get('power_profile') or 'System power profile unavailable')
        self.compact_power.set_text('   ·   '.join((values[0], values[1], 'Turbo '+values[2], values[3])))
        self.trend.queue_draw()
        self.live.set_text('CPU  {} °C   ·   GPU  {} °C'.format(sample['cpu'], sample['gpu']) if sample else '')

    def refresh(self):
        app = self.app
        sample = app.sample or {}
        active = app.active_profile()
        mode = sample.get('active')
        self.quiet_hint.set_visible(bool(mode))
        for group in (self.automation, self.limits, self.startup, self.applications):
            group.set_sensitive(not app.demo and app.editable() and not app.drag)
        if app.demo:
            self.power_hint.set_text('Power and sleep actions are unavailable in the demo.')
        if sample.get('pending'):
            name = 'Recovery pending'
        elif mode == 'test':
            name = app.profile_name()+' trial'
        elif mode == 'calibrate':
            name = 'Calibration'
        elif mode == 'apply' and app.runs.current:
            name = 'Quiet' if active == 'Quiet' else app.runs.current.profile
        else:
            name = active or ('External mode' if sample else 'Connecting…' if app.proc else 'Offline')
        self.status.set_text(name+' is active' if active and not sample.get('pending') else name)
        warning = bool(sample.get('warning') or sample.get('pending'))
        highlight(self.banner, warning, 'error')
        for widget in (self.banner, self.status, self.active):
            profile_color(widget, None if warning else active)
        count = len(app.stamps)
        self.samples.set_text('Last 60 samples' if count == 60 else
                              f'Collecting samples · {count}/60' if count else 'Waiting for samples')
        self.active.set_text(name)
        self.open_editor.set_label('View fan curve' if mode=='apply' else 'Fan control')
        self.detail.set_text(('Fan stop allowed' if app.allow_stop else 'Continuous airflow')
                             if active == 'Quiet' else 'Continuous airflow' if active == 'Balanced' else 'Firmware control' if active == 'Automatic'
                             else 'Connect to monitor' if not app.proc else 'Demo' if app.demo else 'GL63 8RC')
        self.syncing = True
        try:
            for widget, flag in ((self.stop, app.allow_stop), (self.turbo, app.disable_turbo)):
                widget.set_sensitive(app.editable() and not app.drag)
                if widget.get_active() != flag:
                    widget.set_active(flag)
        finally:
            self.syncing = False
        for summary in app.run_labels:
            summary.set_visible(bool(app.runs.current) and not self.compact)
        self.nav_text['History'].set_text('History ⚠' if app.runs.error else 'History')
