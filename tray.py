"""Minimal StatusNotifierItem with a DBusMenu for Ubuntu's AppIndicator extension."""
from gl63_control.sensors import turbo_label
from gi.repository import Gio, GLib

WATCH = 'org.kde.StatusNotifierWatcher'
ITEM = 'org.kde.StatusNotifierItem'
BAR = 'com.canonical.dbusmenu'
PATH = '/StatusNotifierItem'
MENU = '/MenuBar'
ICON = 'io.github.gl63.DragonBreath'
V = GLib.Variant
XML = """<node>
<interface name="org.kde.StatusNotifierItem">
 <property name="Category" type="s" access="read"/>
 <property name="Id" type="s" access="read"/>
 <property name="Title" type="s" access="read"/>
 <property name="Status" type="s" access="read"/>
 <property name="IconName" type="s" access="read"/>
 <property name="ItemIsMenu" type="b" access="read"/>
 <property name="Menu" type="o" access="read"/>
 <method name="Activate"><arg type="i"/><arg type="i"/></method>
 <method name="SecondaryActivate"><arg type="i"/><arg type="i"/></method>
 <method name="ContextMenu"><arg type="i"/><arg type="i"/></method>
</interface>
<interface name="com.canonical.dbusmenu">
 <property name="Version" type="u" access="read"/>
 <property name="TextDirection" type="s" access="read"/>
 <property name="Status" type="s" access="read"/>
 <property name="IconThemePath" type="as" access="read"/>
 <signal name="ItemsPropertiesUpdated">
  <arg type="a(ia{sv})" name="updatedProps"/>
  <arg type="a(ias)" name="removedProps"/>
 </signal>
 <method name="GetLayout">
  <arg type="i"/><arg type="i"/><arg type="as"/>
  <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
 </method>
 <method name="GetGroupProperties">
  <arg type="ai"/><arg type="as"/><arg type="a(ia{sv})" direction="out"/>
 </method>
 <method name="GetProperty">
  <arg type="i"/><arg type="s"/><arg type="v" direction="out"/>
 </method>
 <method name="Event"><arg type="i"/><arg type="s"/><arg type="v"/><arg type="u"/></method>
 <method name="EventGroup"><arg type="a(isvu)"/><arg type="ai" direction="out"/></method>
 <method name="AboutToShow"><arg type="i"/><arg type="b" direction="out"/></method>
 <method name="AboutToShowGroup"><arg type="ai"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/></method>
</interface></node>"""


ACTIONS = {14: 'Balanced', 8: 'Automatic', 9: 'Steady', 12: 'Performance', 13: 'Cooler Boost'}


class Tray:
    labels = ('CPU   ·   Offline', 'GPU   ·   Offline', 'Mode   ·   Offline')

    quiet_checked = quiet_enabled = False
    quiet_action = history_action = profile_action = None
    current = None
    enabled = frozenset()

    def action_props(self, key):
        name = ACTIONS[key]
        return {'toggle-type': V('s','checkmark'),
                'toggle-state': V('i',int(self.current == name)),
                'enabled': V('b',name in self.enabled)}

    def set_profiles(self, current, enabled):
        previous = {key:self.action_props(key) for key in ACTIONS}
        self.current, self.enabled = current, frozenset(enabled)
        self.notify([(key,self.action_props(key)) for key in ACTIONS
                     if previous[key] != self.action_props(key)])

    def quiet_props(self):
        return {'toggle-type': V('s', 'checkmark'),
                'toggle-state': V('i', int(self.quiet_checked)),
                'enabled': V('b', self.quiet_enabled)}

    def set_quiet(self, checked, enabled):
        if (checked, enabled) != (self.quiet_checked, self.quiet_enabled):
            self.quiet_checked, self.quiet_enabled = checked, enabled
            self.notify([(6, self.quiet_props())])

    def update(self, sample=None, mode='Monitoring'):
        # The menu uses the last helper sample and never opens hardware itself.
        if sample is None:
            labels = type(self).labels
        else:
            labels = tuple(f"{name}   ·   {sample[temp]} °C   ·   {sample[rpm]:,} RPM"
                           for name, temp, rpm in (('CPU','cpu','cr'),('GPU','gpu','gr')))
            if 'turbo_enabled' in sample:
                labels = (labels[0]+'   ·   '+turbo_label(sample['turbo_enabled']), labels[1])
            labels += ('Mode   ·   '+mode,)
        changed = [(3+i, {'label':V('s', text)}) for i,text in enumerate(labels)
                   if self.labels[i] != text]
        self.labels = labels
        self.notify(changed)

    def notify(self, changed):
        if changed:
            try:
                self.bus.emit_signal(None,MENU,BAR,'ItemsPropertiesUpdated',
                                     V('(a(ia{sv})a(ias))',(changed,[])))
            except GLib.Error:
                # The desktop bus may have closed during shutdown.
                pass

    def __init__(self, present, availability, quit_app, quiet_action=None, history_action=None, profile_action=None):
        self.profile_action = profile_action
        self.quiet_action = quiet_action
        self.history_action = history_action
        self.quit_app = quit_app
        self.present = present
        self.availability = availability
        self.generation = 0
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.ids = [self.bus.register_object(p, interface, self.handle, self.get, None)
                    for p, interface in zip((PATH,MENU), self.node.interfaces)]
        self.watch = Gio.bus_watch_name_on_connection(
            self.bus, WATCH, Gio.BusNameWatcherFlags.NONE, self.appear, self.disappear)

    def check_screen_lock(self, done):
        """Check only when the tray stays absent. Never start a desktop service."""
        def reply(bus, result):
            try:
                locked = bus.call_finish(result).unpack()[0]
            except GLib.Error:
                # A desktop without this interface still needs a way back in.
                locked = False
            done(locked)

        self.bus.call('org.gnome.ScreenSaver', '/org/gnome/ScreenSaver',
                      'org.gnome.ScreenSaver', 'GetActive', None, GLib.VariantType.new('(b)'),
                      Gio.DBusCallFlags.NO_AUTO_START, 1000, None, reply)

    def appear(self, bus, name, owner):
        self.generation += 1
        bus.call(owner, '/StatusNotifierWatcher', WATCH, 'RegisterStatusNotifierItem',
                 V('(s)', (PATH,)), None, Gio.DBusCallFlags.NONE, 3000, None,
                 self.registered, self.generation)

    def registered(self, bus, result, generation):
        try:
            bus.call_finish(result)
            ok = True
        except GLib.Error:
            ok = False
        if generation == self.generation:
            self.availability(ok)

    def disappear(self, *_):
        self.generation += 1
        self.availability(False)

    def close(self):
        self.generation += 1
        Gio.bus_unwatch_name(self.watch)
        for obj in self.ids:
            self.bus.unregister_object(obj)

    @staticmethod
    def get(bus, sender, path, interface, name):
        props = {'Id': ('s','dragonbreath'), 'Title': ('s','DragonBreath'),
                 'Status': ('s','Active' if interface==ITEM else 'normal'),
                 'Category': ('s','Hardware'), 'IconName': ('s', ICON),
                 'ItemIsMenu': ('b',False), 'Menu': ('o',MENU),
                 'Version': ('u',3), 'TextDirection': ('s','ltr'), 'IconThemePath': ('as',[])}
        return V(*props[name])

    def handle(self, bus, sender, path, interface, method, params, invocation):
        # Only dispatch known UI actions. Never forward DBus payloads to the helper.
        args = params.unpack()
        answer = None
        root = {'children-display': V('s','submenu')}
        entries = {}
        for key, title in ((5, self.labels[2]), (3, self.labels[0]), (4, self.labels[1]),
                           (10, None), (8, 'Automatic'), (6, 'Quiet mode'),
                           (14, 'Balanced'), (9, 'Steady'), (12, 'Performance'), (13, 'Cooler Boost · 60 s'),
                           (11, None), (7, 'Run history'), (1, 'Show DragonBreath'),
                           (2, 'Quit DragonBreath')):
            if title is None:
                entries[key] = {'type': V('s', 'separator')}
            else:
                entries[key] = {'label': V('s', title), 'visible': V('b', True),
                                'enabled': V('b', key in (1, 2, 7))}
        entries[6].update(self.quiet_props())
        for key in ACTIONS:
            entries[key].update(self.action_props(key))
        props = {0:root, **entries}
        quit_requested = False
        if interface == ITEM:
            self.present()
        elif method == 'GetLayout':
            key = args[0]
            items = [V('(ia{sv}av)',(i,p,[])) for i,p in entries.items()] if key==0 and args[1] else []
            answer = V('(u(ia{sv}av))',(1,(key,props.get(key,{}),items)))
        elif method == 'GetGroupProperties':
            answer = V('(a(ia{sv}))', ([(i,p) for i,p in props.items() if not args[0] or i in args[0]],))
        elif method == 'GetProperty':
            answer = V('(v)', (props.get(args[0],{}).get(args[1],V('s','')),))
        elif method in ('Event','EventGroup'):
            events = args[0] if method=='EventGroup' else [args]
            clicked = {row[0] for row in events if row[1] == 'clicked'}
            if 2 in clicked:
                quit_requested = True
            elif 1 in clicked:
                self.present()
            elif 7 in clicked and self.history_action:
                self.history_action()
            elif len(clicked) == 1 and clicked.intersection(ACTIONS) and self.profile_action:
                name = ACTIONS[next(iter(clicked))]
                if name in self.enabled:
                    self.profile_action(name)
            elif clicked == {6} and self.quiet_enabled and self.quiet_action:
                # The frontend rechecks the live session and asks for confirmation.
                self.quiet_action(self.quiet_checked)
            if method=='EventGroup':
                answer = V('(ai)',([],))
        elif method=='AboutToShow':
            answer = V('(b)',(False,))
        elif method=='AboutToShowGroup':
            answer = V('(aiai)',([],[]))
        invocation.return_value(answer)
        if quit_requested:
            GLib.idle_add(self.quit_app)
