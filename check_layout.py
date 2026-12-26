"""Check actual GTK allocations on a desktop or Xvfb, with simulated hardware."""
from pathlib import Path
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture_ui import Adw, Capture, GLib, populate, select


class LayoutCheck(Capture):
    def launch(self, control):
        populate(self)
        self.steps = self.exercise()
        GLib.timeout_add(450, self.advance)

    def advance(self):
        try:
            next(self.steps)
            return True
        except StopIteration:
            self.complete = True
        except Exception:
            self.quit()
            raise
        self.quit()
        return False

    def exercise(self):
        view = self.view
        normal = (1040, 736)
        wide = (1858, 1048)
        run = self.runs.current
        yield
        assert view.banner.has_css_class('mode-quiet')
        assert view.samples.get_text() == 'Last 60 samples'
        assert self.live_tip(view.trend.get_width(),view.trend.get_width()-32)
        assert view.trend.get_has_tooltip() and self.plot.get_has_tooltip()
        self.preview_preset('Balanced')
        assert self.switch_button.get_label() == 'Test Balanced · 90 s'
        assert view.banner.has_css_class('mode-quiet')
        self.preview_preset('Quiet')
        for page, plot in [('Dashboard', view.trend), ('Fan control', self.plot)]:
            view.show(page)
            self.win.set_default_size(*normal)
            yield
            height = plot.get_height()
            self.win.set_default_size(*wide)
            yield
            print(page, 'chart height', height, 'to', plot.get_height(), flush=True)
            assert height > 0 and plot.get_height() > height + 160
            assert self.display_row(0)[0] == 31

        select(self, 'history')
        yield
        grid = view.runs
        first, second = grid.cards
        assert 'GPU temperature' in self.live_log[-2].get_text()
        assert 'GPU' in self.live_log[-1].get_text()
        assert 'GPU' in self.compare_rows[0][0].get_last_child().get_text()
        assert not self.calibrate_gpu.get_sensitive()
        assert not self.hold_row.get_visible()
        self.live_log[4].set_expanded(True)
        for size, columns in [(wide, 2), (normal, 1), (wide, 2)]:
            self.win.set_default_size(*size)
            yield
            print('History', grid.width, 'px, columns', grid.columns, flush=True)
            assert grid.columns == columns
            assert abs(self.win.get_width() - size[0]) < 40
            assert grid.grid.get_child_at(0, 0) == first
            position = (1, 0) if columns == 2 else (0, 1)
            assert grid.grid.get_child_at(*position) == second
            assert self.live_log[4].get_expanded() and len(self.compare) == 2
            assert self.log_list.get_hadjustment().get_upper() <= grid.width + 1

        view.show('Settings')
        yield
        print('Settings width', view.preferences.get_width(), flush=True)
        assert 700 <= view.preferences.get_width() <= 860
        assert not view.automation.get_sensitive()  # Demo never enables real power actions.
        assert not view.resume.get_active() and not view.switch.get_active()
        assert not any(view.flags[name].get_active() for name in ('applications','return_boost','prompt_login'))
        assert not view.applications.get_sensitive()
        assert view.ac.get_selected_item().get_string() == 'Balanced'
        assert view.battery.get_selected_item().get_string() == 'Quiet'
        assert view.targets.get_width() <= view.preferences.get_width()
        assert not view.follow.get_active() and not view.modes.get_sensitive()
        assert view.menus['startup'].get_selected_item().get_string() == 'Last selection'
        assert view.menus['saver'].get_selected_item().get_string() == 'Quiet'
        assert view.menus['fast'].get_selected_item().get_string() == 'Performance'
        assert not any(view.flags['limit_'+name].get_active() for name in ('balanced','steady','performance'))
        view.toggle_size()
        yield
        print('Compact dimensions', self.win.get_width(), self.win.get_height(), flush=True)
        assert view.compact and self.win.get_width() < 700
        assert not view.chart.get_visible() and all(w.get_visible() for w in self.compact_labels)
        view.toggle_size()
        yield
        assert view.page == 'Settings' and self.win.get_width() > 1600
        assert self.runs.current is run and self.active_profile() == 'Quiet'


if __name__ == '__main__':
    if os.geteuid() == 0:
        sys.exit('Run as your regular desktop user.')
    Adw.init()
    app = LayoutCheck()
    result = app.run([sys.argv[0]])
    app.folder.rmdir()
    sys.exit(result or int(not app.complete))
