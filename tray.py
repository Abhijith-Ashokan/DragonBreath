"""Minimal StatusNotifierItem with a DBusMenu for Ubuntu's AppIndicator extension."""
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


class Tray:
    def __init__(self, present, availability):
        self.present = present
        self.availability = availability
        self.generation = 0
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.ids = [self.bus.register_object(p, interface, self.handle, self.get, None)
                    for p, interface in zip((PATH,MENU), self.node.interfaces)]
        self.watch = Gio.bus_watch_name_on_connection(
            self.bus, WATCH, Gio.BusNameWatcherFlags.NONE, self.appear, self.disappear)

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
        # This IPC endpoint can only present the window. It has no controller access.
        args = params.unpack()
        answer = None
        root = {'children-display': V('s','submenu')}
        entry = {'label': V('s','Show DragonBreath'), 'enabled': V('b',True), 'visible': V('b',True)}
        if interface == ITEM:
            self.present()
        elif method == 'GetLayout':
            child = (1,entry,[])
            items = [V('(ia{sv}av)',child)] if args[1] else []
            answer = V('(u(ia{sv}av))',(1,child if args[0]==1 else (0,root,items)))
        elif method == 'GetGroupProperties':
            answer = V('(a(ia{sv}))', ([(i,p) for i,p in [(0,root),(1,entry)] if not args[0] or i in args[0]],))
        elif method == 'GetProperty':
            answer = V('(v)', ((root if args[0]==0 else entry).get(args[1],V('s','')),))
        elif method in ('Event','EventGroup'):
            events = args[0] if method=='EventGroup' else [args]
            if any(row[0]==1 and row[1]=='clicked' for row in events):
                self.present()
            if method=='EventGroup':
                answer = V('(ai)',([],))
        elif method=='AboutToShow':
            answer = V('(b)',(False,))
        elif method=='AboutToShowGroup':
            answer = V('(aiai)',([],[]))
        invocation.return_value(answer)
