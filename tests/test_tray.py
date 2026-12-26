"""Check the real GVariant serialization without starting a session bus."""
from unittest.mock import Mock,patch
import unittest
try:
    import gi
except ImportError:
    gi=None
if gi:
    from desktop.tray import Gio,Tray,XML,ITEM,BAR,MENU,PATH,V


@unittest.skipUnless(gi, 'Requires system Python with PyGObject')
class TrayTests(unittest.TestCase):
    def setUp(self):
        self.tray=object.__new__(Tray)
        self.tray.present=Mock()
        self.tray.quit_app=Mock()

    def send(self,name,args,iface=BAR):
        invocation=Mock()
        self.tray.handle(None,None,PATH if iface==ITEM else MENU,
                         iface,name,args,invocation)
        invocation.return_value.assert_called_once()
        data=invocation.return_value.call_args.args[0]
        return data.unpack() if data is not None else ()

    def test_properties(self):
        node=Gio.DBusNodeInfo.new_for_xml(XML)
        for iface in node.interfaces:
            for prop in iface.properties:
                value=self.tray.get(None,None,None,iface.name,prop.name)
                self.assertEqual(value.get_type_string(),prop.signature)

    def test_menu(self):
        rev,root=self.send('GetLayout',V('(iias)',(0,-1,[])))
        self.assertEqual(rev,1)
        self.assertEqual({key:props.get('label') for key,props,_ in root[2]}[1],'Show DragonBreath')
        props=self.send('GetGroupProperties',V('(aias)',([1],[])))[0]
        self.assertEqual(props[0][1]['visible'],True)
        self.assertEqual(self.send('GetProperty',V('(is)',(1,'label'))),('Show DragonBreath',))
        self.assertEqual(self.send('AboutToShow',V('(i)',(0,))),(False,))
        self.assertEqual(self.send('AboutToShowGroup',V('(ai)',([0],))),([],[]))

    def test_activation(self):
        self.send('Event',V('(isvu)',(1,'hovered',V('i',0),0)))
        self.tray.present.assert_not_called()
        self.send('Event',V('(isvu)',(1,'clicked',V('i',0),0)))
        self.send('Activate',V('(ii)',(0,0)),ITEM)
        self.send('EventGroup',V('(a(isvu))',([(1,'clicked',V('i',0),0)],)))
        self.assertEqual(self.tray.present.call_count,3)

    def test_unavailable(self):
        self.tray.generation=1
        self.tray.availability=Mock()
        self.tray.disappear()
        self.tray.registered(Mock(),None,1)
        self.tray.availability.assert_called_once_with(False)

    def test_quit(self):
        props=self.send('GetLayout',V('(iias)',(2,0,[])))[1][1]
        self.assertEqual(props['label'],'Quit DragonBreath')
        with patch('desktop.tray.GLib.idle_add') as idle:
            self.send('Event',V('(isvu)',(2,'clicked',V('i',0),0)))
            idle.assert_called_once_with(self.tray.quit_app)
            self.tray.present.assert_not_called()

    def test_reports_observed_boost_permission(self):
        self.tray.bus=Mock()
        for value,text in ((False,'Turbo off'),(True,'Turbo allowed'),(None,'Turbo unknown')):
            self.tray.update(dict(cpu=41,gpu=35,cr=1859,gr=0,turbo_enabled=value))
            cpu=self.send('GetLayout',V('(iias)',(3,0,[])))[1][1]
            self.assertIn(text,cpu['label'])

    def test_live_labels_and_reset(self):
        self.tray.bus=Mock()
        status={'cpu':41,'gpu':35,'cr':2402,'gr':0}
        self.tray.update(status)
        signal=self.tray.bus.emit_signal.call_args.args
        self.assertEqual(signal[3],'ItemsPropertiesUpdated')
        self.assertEqual(signal[4].get_type_string(),'(a(ia{sv})a(ias))')
        self.assertEqual(signal[4].unpack()[0][0][1]['label'],'CPU   ·   41 °C   ·   2,402 RPM')
        self.tray.update(status)
        self.tray.bus.emit_signal.assert_called_once()
        self.tray.update(dict(status, gpu=39))
        changes=self.tray.bus.emit_signal.call_args.args[4].unpack()[0]
        self.assertEqual(changes,[(4,{'label':'GPU   ·   39 °C   ·   0 RPM'})])
        rows=self.send('GetLayout',V('(iias)',(0,-1,[])))[1][2]
        self.assertEqual([r[0] for r in rows],[5,3,4,10,8,6,14,9,12,13,11,7,1,2])
        self.assertFalse(rows[0][1]['enabled'])
        self.tray.update()
        self.assertIn('Offline',self.send('GetProperty',V('(is)',(4,'label')))[0])

    def test_readouts_do_not_trigger_actions(self):
        with patch('desktop.tray.GLib.idle_add') as idle:
            for index in (3,4,5):
                self.send('Event',V('(isvu)',(index,'clicked',V('i',0),0)))
            idle.assert_not_called()
            self.tray.present.assert_not_called()

    def test_profile_changes_even_with_same_rpm(self):
        self.tray.bus=Mock()
        status={'cpu':41,'gpu':35,'cr':0,'gr':0}
        for mode in ('Automatic','Quiet · Fan stop','Quiet · Continuous','Steady','Automatic'):
            self.tray.update(status,mode)
            row=self.send('GetLayout',V('(iias)',(0,-1,[])))[1][2][0]
            self.assertEqual(row[1]['label'],'Mode   ·   '+mode)
            self.assertFalse(row[1]['enabled'])
        self.assertEqual(self.tray.bus.emit_signal.call_count,5)

    def test_quiet_checkmark_and_accepted_clicks(self):
        item=self.tray
        item.bus=Mock()
        item.quiet_action=Mock()
        item.history_action=Mock()
        click=(6,'clicked',V('i',0),0)
        self.send('Event',V('(isvu)',click))
        item.quiet_action.assert_not_called()
        item.set_quiet(False,True)
        item.set_quiet(False,True)
        item.bus.emit_signal.assert_called_once()
        self.send('Event',V('(isvu)',(6,'hovered',V('i',0),0)))
        self.send('EventGroup',V('(a(isvu))',([click,click],)))
        item.quiet_action.assert_called_once_with(False)
        item.set_quiet(True,True)
        self.assertEqual(self.send('GetProperty',V('(is)',(6,'toggle-state'))),(1,))
        self.send('Event',V('(isvu)',click))
        item.quiet_action.assert_called_with(True)
        self.send('Event',V('(isvu)',(7,'clicked',V('i',0),0)))
        item.history_action.assert_called_once_with()
        tree=self.send('GetLayout',V('(iias)',(0,-1,[])))[1][2]
        self.assertEqual(tree[3][1]['type'],'separator')
        self.assertEqual(tree[5][1]['toggle-type'],'checkmark')
        self.assertEqual(tree[5][1]['label'],'Quiet mode')

    def test_profile_dispatch_and_checks(self):
        item=self.tray
        item.bus=Mock()
        item.profile_action=Mock()
        item.set_profiles('Steady', {'Balanced','Performance','Automatic','Cooler Boost'})
        for key,name in [(8,'Automatic'),(14,'Balanced'),(9,'Steady'),(12,'Performance'),(13,'Cooler Boost')]:
            state=self.send('GetLayout',V('(iias)',(key,0,[])))[1][1]
            self.assertEqual(state['toggle-state'],int(name=='Steady'))
            self.assertEqual(state['enabled'],name!='Steady')
            item.profile_action.reset_mock()
            click=(key,'clicked',V('i',0),0)
            self.send('EventGroup',V('(a(isvu))',([click,click],)))
            if name=='Steady':
                item.profile_action.assert_not_called()
            else:
                item.profile_action.assert_called_once_with(name)
