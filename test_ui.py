"""Behavior tests with synthetic readings and disposable databases."""
import copy
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QToolTip
from core import Sample, Store
# The application uses .pyw to avoid opening a console on Windows.
import importlib.util
from importlib.machinery import SourceFileLoader
import sys
loader = SourceFileLoader('krzysiufreespace', str(Path(__file__).with_name('KrzysiuFreeSpace.pyw')))
spec = importlib.util.spec_from_loader(loader.name, loader)
module = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = module
loader.exec_module(module)
from krzysiufreespace import Settings, Window, colors_for

APP = QApplication.instance() or QApplication([])
APP.setQuitOnLastWindowClosed(False)


class UITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patches = [patch('krzysiufreespace.drives', return_value=['C', 'D', 'E']),
                        patch('krzysiufreespace.measure', side_effect=lambda letter, *args: Sample(time.time(), 10 * 1024**3, 298, 2048)),
                        patch('krzysiufreespace.QSystemTrayIcon.isSystemTrayAvailable', return_value=False)]
        for item in self.patches:
            item.start()
        self.window = Window(Store(Path(self.temp.name) / 'test.db'))
        self.window.timer.stop()
        self.window.show()
        self.wait_readings()

    def wait_readings(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            APP.processEvents()
            if not self.window.readers and all(p.chart.samples for p in self.window.panels.values()):
                return
            QTest.qWait(10)
        self.fail('Workers failed to finish')

    def tearDown(self):
        self.window.quitting = True
        self.window.close()
        deadline = time.monotonic() + 5
        while self.window.readers and time.monotonic() < deadline:
            APP.processEvents()
            QTest.qWait(10)
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def test_flat_line_stays_at_right_edge_between_readings(self):
        chart = self.window.panels['C'].chart
        last = chart.samples[-1]
        stamp = last.timestamp + 5
        self.window.record('C', self.window.sessions['C'],
                           Sample(stamp, last.free, last.recycled, last.ignored))
        QTest.qWait(1200)
        self.assertAlmostEqual(chart.x_for(stamp), chart.area().right())

    def test_fresh_start_marker_tracks_changes_without_manual_marker(self):
        dialog = Settings(self.window.config, ['C'], self.window)
        dialog.startup.setCurrentIndex(dialog.startup.findData('fresh'))
        config = dialog.result_config()
        self.assertEqual(config['language'], 'en_US')
        self.assertEqual(config['startup'], 'fresh')
        dialog.deleteLater()
        import json
        self.window.store.set('config_v2', json.dumps(config))
        with patch.object(Window, 'sample', lambda self: None), patch.object(
                QMessageBox, 'question', lambda *args: self.fail('Unexpected prompt')):
            other = Window(Store(Path(self.temp.name) / 'test.db'))
        sid = other.sessions['C']
        self.assertNotEqual(sid, self.window.sessions['C'])
        stamp = time.time()
        other.record('C', sid, Sample(stamp, 1024**3, 4096))
        other.record('C', sid, Sample(stamp + 5, 1024**3, 4096 + 1024**2))
        self.assertEqual(other.store.markers(sid), [(stamp, 1024**3 + 4096)])
        self.assertIn('+1 MiB', other.panels['C'].delta.text())
        other.quitting = True
        other.close()
        other.deleteLater()

    def test_reset_and_rolling_time(self):
        chart = self.window.panels['C'].chart
        sid = self.window.sessions['C']
        stamp = chart.samples[-1].timestamp
        chart.samples.append(Sample(stamp + 100, 1024**4))
        chart.advance(stamp + 100)
        self.assertAlmostEqual(chart.x_for(stamp), chart.area().left())
        self.assertAlmostEqual(chart.x_for(stamp + 100), chart.area().right())
        chart.advance(stamp + 3601)
        self.assertAlmostEqual(chart.start, stamp + 1)
        self.assertEqual(len(chart.samples), 1)
        chart.advance(stamp + 3701)
        self.assertFalse(chart.samples)
        self.window.reset_charts()
        self.wait_readings()
        self.assertNotEqual(sid, self.window.sessions['C'])
        self.assertTrue(self.window.store.history(sid))
        self.assertEqual(len(chart.samples), 1)
        self.assertEqual(chart.markers[0][0], chart.samples[0].timestamp)

    def test_restore_prompt_and_alert_rendering(self):
        path = Path(self.temp.name) / 'test.db'
        with patch.object(QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.Yes), patch.object(Window, 'sample', lambda self: None):
            other = Window(Store(path))
        self.assertEqual(other.sessions['C'], self.window.sessions['C'])
        other.quitting = True
        other.close()
        other.deleteLater()
        chart = self.window.panels['C'].chart
        chart.samples = [Sample(chart.end - 3, 10**9, 10**9), Sample(chart.end, 2 * 10**9)]
        for row in chart.samples:
            chart.detector.feed(row)
        self.assertEqual(chart.detector.events[-1][1], 'Bin emptied')
        self.assertFalse(chart.grab().isNull())
        dialog = Settings(self.window.config, ['C'], self.window)
        for key, fields in dialog.rules.items():
            self.assertFalse(fields[-1].itemIcon(fields[-1].currentIndex()).pixmap(24, 24).isNull())
        dialog.deleteLater()

    def test_multiple_drives_marker_and_tooltip(self):
        self.window.buttons['D'].click()
        self.window.buttons['E'].click()
        self.wait_readings()
        self.assertEqual(set(self.window.panels), {'C', 'D', 'E'})
        self.assertEqual(self.window.splitter.orientation(), Qt.Orientation.Vertical)
        self.window.add_marker()
        self.wait_readings()
        for panel in self.window.panels.values():
            self.assertEqual(len(panel.chart.markers), 2)
            self.assertIn('0 B', panel.delta.text())
        chart = self.window.panels['C'].chart
        QTest.mouseMove(chart, chart.area().center().toPoint())
        self.assertIn('Without Recycle Bin', QToolTip.text())
        self.assertIn('Actual free space', QToolTip.text())
        self.assertIn('Since marker', QToolTip.text())
        self.assertFalse(chart.grab().isNull())
        self.window.buttons['D'].click()
        self.assertNotIn('D', self.window.panels)

    def test_settings_new_session_only_for_accounting_changes(self):
        original = self.window.sessions['C']
        changed = copy.deepcopy(self.window.config)
        changed['theme'] = 'light'
        with patch.object(Settings, 'exec', lambda self: QDialog.DialogCode.Accepted), patch.object(Settings, 'result_config', lambda self: changed):
            self.window.settings()
        self.wait_readings()
        self.assertEqual(self.window.sessions['C'], original)
        changed = copy.deepcopy(changed)
        changed['include_bin'] = False
        with patch.object(Settings, 'exec', lambda self: QDialog.DialogCode.Accepted), patch.object(Settings, 'result_config', lambda self: changed):
            self.window.settings()
        self.wait_readings()
        self.assertNotEqual(self.window.sessions['C'], original)
        self.assertEqual(len(self.window.panels['C'].chart.markers), 1)

    def test_color_overrides_and_settings_dialog(self):
        dialog = Settings(self.window.config, ['C', 'D'], self.window)
        dialog.config['colors'] = {'dark': {'C': {'background': '#123456', 'line': '#abcdef'}}}
        dialog.refresh_colors()
        self.assertEqual(dialog.color_buttons['background'].text(), '#123456')
        dialog.theme.setCurrentText('light')
        self.assertNotEqual(dialog.color_buttons['background'].text(), '#123456')
        dialog.theme.setCurrentText('dark')
        dialog.reset_colors()
        self.assertNotEqual(dialog.color_buttons['background'].text(), '#123456')
        dialog.deleteLater()

    def test_close_prompt_can_remember_tray_and_keeps_timer(self):
        self.window.timer.start(5000)
        def choose_hide(prompt):
            prompt.checkBox().setChecked(True)
            for button in prompt.buttons():
                if button.text() == 'Hide to tray':
                    button.click()
                    return 0
            raise AssertionError('Hide button missing')
        with patch('krzysiufreespace.QSystemTrayIcon.isSystemTrayAvailable', return_value=True), patch.object(QMessageBox, 'exec', choose_hide):
            event = QCloseEvent()
            self.window.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.assertFalse(self.window.isVisible())
            self.assertTrue(self.window.timer.isActive())
            self.assertEqual(self.window.config['close_action'], 'hide')
            self.window.show_window()
            self.assertTrue(self.window.isVisible())


if __name__ == '__main__':
    unittest.main()
