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

