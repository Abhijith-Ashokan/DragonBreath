#!/usr/bin/python3 -I
"""Capture demo pages with the native GTK renderer. No helper process or devices."""
import ctypes as C
from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dragonbreath as gui
from dragonbreath import Adw, GLib
import controller
import demo
from desktop import run_stats


def populate(app):
    """Use simulated EC time to finish a trial and show a live Quiet session."""
    now = 100.0
    trial_seconds, quiet_seconds = 30, 48
    # Backdate the simulated run so both start times match the fast-forwarded clock.
    origin = datetime.now().astimezone() - timedelta(seconds=now + trial_seconds + quiet_seconds)

    class DemoDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            stamp = origin + timedelta(seconds=now)
            return stamp.astimezone(tz) if tz else stamp.astimezone().replace(tzinfo=None)

    clock = SimpleNamespace(monotonic=lambda: now)
    board = demo.Sim()
    helper = controller.Controller(board, clock.monotonic, turbo=demo.SimTurbo())
    app.control = True
    app.proc = object()  # identity token for receive(), never a live connection
    app.power = SimpleNamespace(snapshot=lambda: dict(
        power_source='AC', cpu_freq_mhz=1840, power_profile='balanced'))
    with patch.object(demo, 'time', clock), patch.object(run_stats, 'time', clock), \
            patch.object(run_stats, 'datetime', DemoDateTime), patch.object(gui, 'datetime', DemoDateTime):
        def send(**command):
            reply = helper.request(command, True)
            reply['watts'] = 5.8
            app.receive(app.proc, reply)
        app.select_target('Steady')
        send(op='test', policy='fixed', preset='Steady', cpu=app.values[0], gpu=app.values[1])
        for _ in range(trial_seconds):
            now += 1
            send(op='read')
        assert 'Steady' in app.sample['validated']
        app.select_target('Quiet')
        send(op='apply', policy='quiet-stop', cpu=app.values[0], gpu=app.values[1], disable_turbo=True)
        for _ in range(quiet_seconds):
            now += 1
            send(op='read')
        assert app.sample['quiet_floor'] == 31
        assert app.runs.current and app.runs.completed


def select(app, page):
    view = app.view
    if page == 'dashboard':
        view.show('Dashboard')
    elif page == 'fan-control':
        view.show('Fan control')
        app.preview_preset('Steady')
        assert app.active_profile() == 'Quiet' and app.display_row(0)[0] == 40
    elif page == 'history':
        view.show('History')
        for run, checkbox in app.compare_widgets[:2]:
            checkbox.set_active(True)
    elif page == 'settings':
        view.show('Settings')
    elif page == 'compact':
        view.show('Dashboard')
        view.toggle_size()


PAGES = ('dashboard', 'fan-control', 'history', 'settings', 'compact')


def bundle(folder):
    """Archive only the five app windows from this session."""
    archive = folder.with_name(folder.name + '.zip')
    with ZipFile(archive, 'x') as out:
        for page in PAGES:
            path = folder / (page + '.png')
            out.write(path, path.name)
    return archive


def capture(window, path):
    # Use GTK's C snapshot API to handle render nodes without Python wrappers.
    gtk = C.CDLL('libgtk-4.so.1')
    ptr = C.c_void_p
    def function(name, result, *args):
        f = getattr(gtk, name)
        f.argtypes = args
        f.restype = result
        return f
    pointer = C.pythonapi.PyCapsule_GetPointer
    pointer.argtypes = [C.py_object, C.c_char_p]
    pointer.restype = ptr
    widget = pointer(window.__gpointer__, None)
    renderer = function('gtk_native_get_renderer', ptr, ptr)(widget)
    if not renderer or window.get_width() < 1:
        raise RuntimeError('GTK window has not been mapped')
    paintable = function('gtk_widget_paintable_new', ptr, ptr)(widget)
    unref = function('g_object_unref', None, ptr)
    try:
        snapshot = function('gtk_snapshot_new', ptr)()
        function('gdk_paintable_snapshot', None, ptr, ptr, C.c_double, C.c_double)(
            paintable, snapshot, window.get_width(), window.get_height())
        node = function('gtk_snapshot_free_to_node', ptr, ptr)(snapshot)
        if not node:
            raise RuntimeError('Empty GTK snapshot')
        try:
            texture = function('gsk_renderer_render_texture', ptr, ptr, ptr, ptr)(renderer, node, None)
            if not texture:
                raise RuntimeError('Could not render GTK texture')
            try:
                if not function('gdk_texture_save_to_png', C.c_int, ptr, C.c_char_p)(texture, os.fsencode(path)):
                    raise OSError('Could not save screenshot')
            finally:
                unref(texture)
        finally:
            function('gsk_render_node_unref', None, ptr)(node)
    finally:
        unref(paintable)


class Capture(gui.DragonBreath):
    def __init__(self):
        super().__init__(demo=True)
        self.set_application_id('io.github.gl63.DragonBreath.Capture')
        self.folder = Path(tempfile.mkdtemp(prefix='DragonBreath-UI-', dir=Path.cwd()))
        self.index = 0
        self.rail_width = None
        self.width_changed = False
        self.complete = False

    def launch(self, control):
        populate(self)
        GLib.timeout_add(850, self.next_page)

    def poll(self):
        return False

    def command(self, op):
        raise RuntimeError('Read-only screenshot session')

    def close_window(self, *args):
        self.proc = None
        return super().close_window(*args)

    def next_page(self):
        try:
            page = PAGES[self.index]
            if not self.view.compact:
                width = self.view.rail.get_width()
                if self.rail_width is None:
                    self.rail_width = width
                if width != self.rail_width:
                    self.width_changed = True
                    print(f'Sidebar width changed on {page} from {self.rail_width} to {width}', file=sys.stderr)
            capture(self.win, self.folder / (page+'.png'))
            print('Saved', page, self.win.get_width(), self.win.get_height(), flush=True)
            self.index += 1
            if self.index == len(PAGES):
                print('Screenshots saved in', self.folder)
                print('PNG archive', bundle(self.folder), flush=True)
                self.complete = True
                self.quit()
                return False
            select(self, PAGES[self.index])
            return True
        except Exception:
            self.quit()
            raise


if __name__ == '__main__':
    if os.geteuid() == 0:
        sys.exit('Run as your regular desktop user.')
    Adw.init()
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    app = Capture()
    result = app.run([sys.argv[0]])
    sys.exit(result or int(not app.complete or app.width_changed))
