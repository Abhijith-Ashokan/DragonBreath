"""Run only with dbus-run-session -- /usr/bin/python3 check_tray.py."""
import time
from gi.repository import Gio,GLib
from desktop.tray import Tray, WATCH, ITEM, PATH, MENU, BAR, V

context=GLib.MainContext.default()
def wait(f):
    end=time.monotonic()+4
    while not f():
        context.iteration(False)
        time.sleep(.005)
        assert time.monotonic()<end, 'D-Bus did not respond'

def run():
    events=[]
    ready=[]
    watcher_xml='<node><interface name="'+WATCH+'"><method name="RegisterStatusNotifierItem"><arg type="s"/></method></interface></node>'
    info=Gio.DBusNodeInfo.new_for_xml(watcher_xml)
    bus=Gio.bus_get_sync(Gio.BusType.SESSION,None)
    def register(bus,sender,path,iface,method,args,inv):
        events.append(args.unpack()[0])
        inv.return_value(None)
    reg=bus.register_object('/StatusNotifierWatcher',info.interfaces[0],register,None,None)
    owner=Gio.bus_own_name_on_connection(bus,WATCH,Gio.BusNameOwnerFlags.DO_NOT_QUEUE,None,None)
    t=Tray(lambda:events.append('shown'),ready.append,lambda:events.append('quit'),
           lambda checked:events.append(('quiet',checked)),lambda:events.append('history'))
    def call(path,iface,name,args):
        replies=[]
        def done(bus,response):
            replies.append(bus.call_finish(response).unpack())
        bus.call(bus.get_unique_name(),path,iface,name,args,None,Gio.DBusCallFlags.NONE,2000,None,done)
        wait(lambda:replies)
        return replies[0]
    wait(lambda: True in ready)
    assert events==[PATH]
    props=call(PATH,'org.freedesktop.DBus.Properties','GetAll',V('(s)',(ITEM,)))[0]
    assert props['Menu']==MENU and props['Title']=='DragonBreath'
    tree=call(MENU,BAR,'GetLayout',V('(iias)',(0,-1,[])))
    assert {key:props.get('label') for key,props,_ in tree[1][2]}[1]=='Show DragonBreath'
    t.profile_action=events.append
    t.set_profiles('Automatic', {'Balanced','Steady','Performance','Cooler Boost'})
    assert call(MENU,BAR,'GetProperty',V('(is)',(8,'toggle-state')))==(1,)
    call(MENU,BAR,'Event',V('(isvu)',(9,'clicked',V('i',0),0)))
    assert events.pop()=='Steady'
    call(MENU,BAR,'Event',V('(isvu)',(14,'clicked',V('i',0),0)))
    assert events.pop()=='Balanced'
    t.update({'cpu':42,'gpu':35,'cr':2402,'gr':0})
    labels=call(MENU,BAR,'GetGroupProperties',V('(aias)',([3,4],[])))[0]
    assert '2,402 RPM' in labels[0][1]['label']
    assert '35 °C' in labels[1][1]['label']
    call(MENU,BAR,'Event',V('(isvu)',(1,'clicked',V('i',0),0)))
    call(PATH,ITEM,'Activate',V('(ii)',(0,0)))
    assert events[1:]==['shown','shown']
    t.set_quiet(False,True)
    call(MENU,BAR,'Event',V('(isvu)',(6,'clicked',V('i',0),0)))
    t.set_quiet(True,True)
    assert call(MENU,BAR,'GetProperty',V('(is)',(6,'toggle-state')))==(1,)
    call(MENU,BAR,'Event',V('(isvu)',(7,'clicked',V('i',0),0)))
    assert events[-2:]==[('quiet',False),'history']
    call(MENU,BAR,'Event',V('(isvu)',(2,'clicked',V('i',0),0)))
    wait(lambda:events[-1]=='quit')
    Gio.bus_unown_name(owner)
    wait(lambda:ready[-1] is False)
    locks=[]
    t.check_screen_lock(locks.append)
    wait(lambda:locks)
    assert locks==[False]  # No screen saver service on this private bus.
    xml='<node><interface name="org.gnome.ScreenSaver"><method name="GetActive"><arg type="b" direction="out"/></method></interface></node>'
    screen=Gio.DBusNodeInfo.new_for_xml(xml)
    lock=bus.register_object('/org/gnome/ScreenSaver',screen.interfaces[0],
                             lambda *args:args[-1].return_value(V('(b)',(True,))),None,None)
    acquired=[]
    saver=Gio.bus_own_name_on_connection(bus,'org.gnome.ScreenSaver',Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                         lambda *args:acquired.append(True),None)
    wait(lambda:acquired)
    t.check_screen_lock(locks.append)
    wait(lambda:len(locks)==2)
    assert locks[-1] is True
    Gio.bus_unown_name(saver)
    bus.unregister_object(lock)
    owner=Gio.bus_own_name_on_connection(bus,WATCH,Gio.BusNameOwnerFlags.DO_NOT_QUEUE,None,None)
    wait(lambda:ready[-1] is True)
    assert events[-1]==PATH
    Gio.bus_unown_name(owner)
    t.close()
    bus.unregister_object(reg)
    print('Tray menu, activation, screen lock and watcher reconnection passed')

if __name__=='__main__':
    run()
