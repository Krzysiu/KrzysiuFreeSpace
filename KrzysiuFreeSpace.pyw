"""KrzysiuFreeSpace 0.2 — a small Windows disk cleanup logger."""
import copy
import json
import os
from pathlib import Path
import sys
import time
from bisect import bisect_left
from datetime import datetime

from PySide6.QtCore import Qt, QThread, QTimer, Signal, QRectF, QPointF
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QListWidget,
    QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter, QSystemTrayIcon, QTabWidget,
    QToolTip, QVBoxLayout, QWidget,
)
from core import Store, drives, format_size, measure, normalize_folders, relative_time

APP_NAME = 'KrzysiuFreeSpace'
VERSION = '0.2'
TITLE = f'{APP_NAME} {VERSION}'
GITHUB_URL = 'https://github.com/Krzysiu'
COFFEE_URL = 'https://buymeacoffee.com/krzysiunet'
ASSETS = Path(__file__).resolve().parent / 'assets'
DRIVE_COLORS = ['#ef6461', '#459deb', '#b58aef', '#e6ae48', '#30bfa3', '#ea80b0', '#71ad47', '#df8a50']


def drive_color(letter):
    return DRIVE_COLORS[(ord(letter) - ord('C')) % len(DRIVE_COLORS)]


def colors_for(config, letter):
    dark = config['theme'] == 'dark'
    tint = QColor(drive_color(letter))
    base = QColor('#111a28' if dark else '#ffffff')
    mix = 0.12 if dark else 0.06
    background = QColor(*[round(base.getRgb()[i] * (1 - mix) + tint.getRgb()[i] * mix) for i in range(3)]).name()
    defaults = {'background': background, 'line': drive_color(letter),
                'excluded': '#72c7ff' if dark else '#0875b9'}
    defaults.update(config.get('colors', {}).get(config['theme'], {}).get(letter, {}))
    return defaults


def apply_theme(app, theme):
    dark = theme == 'dark'
    palette = QPalette()
    values = {'Window': '#151c28' if dark else '#f2f5f9',
              'WindowText': '#e6edf7' if dark else '#172334',
              'Base': '#0f1622' if dark else '#ffffff',
              'AlternateBase': '#202b3a' if dark else '#e7edf5',
              'Text': '#e6edf7' if dark else '#172334',
              'Button': '#253145' if dark else '#e0e7ef',
              'ButtonText': '#e6edf7' if dark else '#172334',
              'Highlight': '#348cd6', 'HighlightedText': '#ffffff',
              'ToolTipBase': '#202b3a' if dark else '#ffffff',
              'ToolTipText': '#e6edf7' if dark else '#172334'}
    for role, value in values.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    app.setPalette(palette)
    app.setStyleSheet('QPushButton { padding: 6px 10px; } QToolTip { padding: 8px; } '
                     'QGroupBox { margin-top: 12px; }')


class Chart(QWidget):
    def __init__(self, letter, config):
        super().__init__()
        self.letter, self.config = letter, config
        self.samples, self.markers = [], []
        self.hover = None
        self.setMouseTracking(True)
        self.setMinimumSize(270, 140)

    def area(self):
        return QRectF(80, 18, max(40, self.width() - 100), max(60, self.height() - 65))

    def bounds(self):
        values = [s.total for s in self.samples]
        low, high = min(values), max(values)
        margin = max((high - low) * 0.12, 1024 * 1024)
        return max(0, low - margin), high + margin

    def x_for(self, stamp):
        area = self.area()
        start, end = self.samples[0].timestamp, self.samples[-1].timestamp
        return area.left() + (stamp - start) / max(end - start, 1) * area.width()

    def mouseMoveEvent(self, event):
        if not self.samples or not self.area().contains(event.position()):
            self.leaveEvent(event)
            return
        fraction = (event.position().x() - self.area().left()) / self.area().width()
        target = self.samples[0].timestamp + fraction * (self.samples[-1].timestamp - self.samples[0].timestamp)
        timestamps = [s.timestamp for s in self.samples]
        idx = bisect_left(timestamps, target)
        choices = [i for i in (idx - 1, idx) if 0 <= i < len(timestamps)]
        self.hover = min(choices, key=lambda i: abs(timestamps[i] - target))
        sample = self.samples[self.hover]
        palette = colors_for(self.config, self.letter)
        marker = next((m for m in reversed(self.markers) if m[0] <= sample.timestamp), None)
        change = f'<br>Since marker: <b>{format_size(sample.total - marker[1], True)}</b>' if marker else ''
        excluded = sample.recycled + sample.ignored
        text = (f'<b>{self.letter}: · {relative_time(sample.timestamp)}</b><br>'
                f'{datetime.fromtimestamp(sample.timestamp):%Y-%m-%d %H:%M:%S}<br><br>'
                f'Logged free space: <b>{format_size(sample.total)}</b><br>'
                f'Without Recycle Bin: {format_size(sample.total - sample.recycled)}<br>'
                f'Actual free space: {format_size(sample.free)}<br>'
                f'<span style="color:{palette["excluded"]}">'
                f'Recycle Bin: {format_size(sample.recycled)}<br>'
                f'Ignored folders: {format_size(sample.ignored)}<br>'
                f'Added to actual free: +{format_size(excluded)}</span>{change}')
        QToolTip.showText(event.globalPosition().toPoint(), text, self)
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        QToolTip.hideText()
        self.update()

    def paintEvent(self, event):
        palette = colors_for(self.config, self.letter)
        background = QColor(palette['background'])
        light = background.lightnessF() > 0.5
        foreground = QColor('#243247' if light else '#dbe6f5')
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), background)
        p.setPen(foreground)
        if not self.samples:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Waiting for a measurement…')
            return
        area, (low, high) = self.area(), self.bounds()
        for i in range(5):
            y = area.bottom() - area.height() * i / 4
            p.setPen(QColor('#d5dce6' if light else '#344258'))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(foreground)
            p.drawText(QRectF(2, y - 12, 72, 24), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       format_size(low + (high - low) * i / 4))
        for fraction in (0, 1):
            stamp = self.samples[0].timestamp + fraction * (self.samples[-1].timestamp - self.samples[0].timestamp)
            x = area.left() + area.width() * fraction
            p.drawText(QRectF(x - 50 if fraction == 0 else x - 85, area.bottom() + 9, 100, 30),
                       Qt.AlignmentFlag.AlignCenter, datetime.fromtimestamp(stamp).strftime('%H:%M:%S'))
        p.setClipRect(area.adjusted(-4, -4, 4, 4))
        p.setPen(QPen(foreground, 1, Qt.PenStyle.DashLine))
        for stamp, _ in self.markers:
            if self.samples[0].timestamp <= stamp <= self.samples[-1].timestamp:
                x = self.x_for(stamp)
                p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        path = QPainterPath()
        # Preserve extrema when reducing long histories to screen resolution.
        points = []
        buckets = {}
        for index, sample in enumerate(self.samples):
            bucket = int(self.x_for(sample.timestamp))
            buckets.setdefault(bucket, []).append(index)
        for indices in buckets.values():
            points.extend(sorted(set((indices[0], indices[-1],
                                      min(indices, key=lambda i: self.samples[i].total),
                                      max(indices, key=lambda i: self.samples[i].total)))))
        for count, index in enumerate(points):
            sample = self.samples[index]
            point = QPointF(self.x_for(sample.timestamp), area.bottom() - (sample.total - low) / (high - low) * area.height())
            if count == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        p.setPen(QPen(QColor(palette['line']), 2.2))
        p.drawPath(path)
        p.setBrush(QColor(palette['line']))
        p.drawEllipse(point, 3, 3)
        if self.hover is not None and self.hover < len(self.samples):
            x = self.x_for(self.samples[self.hover].timestamp)
            p.setPen(QPen(foreground, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))


class Panel(QWidget):
    def __init__(self, letter, config):
        super().__init__()
        self.letter = letter
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.title = QLabel()
        self.title.setStyleSheet('font-size: 21px; font-weight: 600;')
        self.delta = QLabel('Waiting for first measurement')
        self.status = QLabel('Ready')
        self.status.setWordWrap(True)
        self.chart = Chart(letter, config)
        for widget in (self.title, self.delta):
            layout.addWidget(widget)
        layout.addWidget(self.chart, 1)
        layout.addWidget(self.status)
        self.refresh()

    def refresh(self):
        self.title.setText(f'{self.letter}:  ' + (format_size(self.chart.samples[-1].total) if self.chart.samples else '—'))
        if self.chart.samples:
            sample = self.chart.samples[-1]
            if self.chart.markers:
                stamp, baseline = self.chart.markers[-1]
                delta = sample.total - baseline
                color = ('#24b879' if delta > 0 else '#ef6461' if delta < 0 else colors_for(self.chart.config, self.letter)['excluded'])
                self.delta.setText(f'<span style="color:{color};font-weight:600">{format_size(delta, True)}</span> '
                                   f'since marker · {datetime.fromtimestamp(stamp):%H:%M:%S}')
        self.chart.update()


class Settings(QDialog):
    def __init__(self, config, letters, parent):
        super().__init__(parent)
        self.config = copy.deepcopy(config)
        self.setWindowTitle('Settings')
        self.resize(540, 510)
        outer = QVBoxLayout(self)
        tabs = QTabWidget()
        outer.addWidget(tabs)
        general = QWidget()
        form = QFormLayout(general)
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0.5, 86400)
        self.delay.setValue(config['delay'])
        self.delay.setSuffix(' seconds')
        form.addRow('Measurement interval', self.delay)
        self.bin = QCheckBox('Count Recycle Bin as free space')
        self.bin.setChecked(config['include_bin'])
        form.addRow(self.bin)
        self.restore = QCheckBox('Load previous session on startup')
        self.restore.setChecked(config['load_previous'])
        form.addRow(self.restore)
        self.close_action = QComboBox()
        for label, value in (('Ask every time', 'ask'), ('Hide to tray', 'hide'), ('Quit application', 'quit')):
            self.close_action.addItem(label, value)
        self.close_action.setCurrentIndex(max(0, self.close_action.findData(config['close_action'])))
        form.addRow('When clicking X', self.close_action)
        self.theme = QComboBox()
        self.theme.addItems(['dark', 'light'])
        self.theme.setCurrentText(config['theme'])
        form.addRow('Theme', self.theme)
        note = QLabel('Changes to Recycle Bin or ignored folders start a new session for affected drives. '
                      'Appearance changes keep your measurements and markers.')
        note.setWordWrap(True)
        form.addRow(note)
        tabs.addTab(general, 'General')
        folders = QWidget()
        folder_layout = QVBoxLayout(folders)
        hint = QLabel('Count files in these folders as free space, on their own drive only. '
                      'Nothing is deleted or moved.')
        hint.setWordWrap(True)
        folder_layout.addWidget(hint)
        self.folders = QListWidget()
        self.folders.addItems(config['folders'])
        folder_layout.addWidget(self.folders)
        row = QHBoxLayout()
        add = QPushButton('Add folder…')
        remove = QPushButton('Remove selected')
        add.clicked.connect(self.add_folder)
        remove.clicked.connect(lambda: self.folders.takeItem(self.folders.currentRow()))
        row.addWidget(add)
        row.addWidget(remove)
        folder_layout.addLayout(row)
        tabs.addTab(folders, 'Ignore folders')
        appearance = QWidget()
        appearance_form = QFormLayout(appearance)
        self.drive = QComboBox()
        self.drive.addItems(sorted(set(letters) | set(config['selected']) | {'C', 'D'}))
        appearance_form.addRow('Drive', self.drive)
        self.color_buttons = {}
        for key, label in (('background', 'Chart background'), ('line', 'Drive / line color'), ('excluded', 'Recycle Bin / ignored color')):
            button = QPushButton()
            button.clicked.connect(lambda checked=False, k=key: self.pick_color(k))
            self.color_buttons[key] = button
            appearance_form.addRow(label, button)
        reset = QPushButton('Restore automatic colors for this drive')
        reset.clicked.connect(self.reset_colors)
        appearance_form.addRow(reset)
        hint = QLabel('Colors are saved separately for each drive and theme. '
                      'The Recycle Bin color is used in details and tooltips; the chart has one line.')
        hint.setWordWrap(True)
        appearance_form.addRow(hint)
        tabs.addTab(appearance, 'Colors')
        self.drive.currentTextChanged.connect(self.refresh_colors)
        self.theme.currentTextChanged.connect(self.refresh_colors)
        self.refresh_colors()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, 'Choose a folder to count as free space')
        if not path:
            return
        try:
            folders = normalize_folders([self.folders.item(i).text() for i in range(self.folders.count())] + [path])
        except ValueError as exc:
            QMessageBox.warning(self, 'Folder not supported', str(exc))
            return
        self.folders.clear()
        self.folders.addItems(folders)

    def refresh_colors(self):
        self.config['theme'] = self.theme.currentText()
        for key, color in colors_for(self.config, self.drive.currentText()).items():
            self.color_buttons[key].setText(color)
            text = '#172334' if QColor(color).lightnessF() > 0.5 else '#ffffff'
            self.color_buttons[key].setStyleSheet(f'background-color:{color};color:{text};')

    def pick_color(self, key):
        color = QColorDialog.getColor(QColor(colors_for(self.config, self.drive.currentText())[key]), self, 'Choose color')
        if color.isValid():
            self.config['colors'].setdefault(self.theme.currentText(), {}).setdefault(self.drive.currentText(), {})[key] = color.name()
            self.refresh_colors()

    def reset_colors(self):
        self.config['colors'].setdefault(self.theme.currentText(), {}).pop(self.drive.currentText(), None)
        self.refresh_colors()

    def result_config(self):
        self.config.update(delay=self.delay.value(), include_bin=self.bin.isChecked(),
                           close_action=self.close_action.currentData(),
                           load_previous=self.restore.isChecked(), theme=self.theme.currentText(),
                           folders=normalize_folders([self.folders.item(i).text() for i in range(self.folders.count())]))
        return self.config


class Reader(QThread):
    measured = Signal(str, int, object)
    failed = Signal(str, int, str)

    def __init__(self, letter, sid, config, parent):
        super().__init__(parent)
        self.letter, self.sid, self.config = letter, sid, copy.deepcopy(config)

    def run(self):
        try:
            sample = measure(self.letter, self.config['include_bin'], self.config['folders'], self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.measured.emit(self.letter, self.sid, sample)
        except InterruptedError:
            pass
        except Exception as exc:
            self.failed.emit(self.letter, self.sid, str(exc))


class Window(QMainWindow):
    def __init__(self, store):
        super().__init__()
        self.store, self.config = store, store.config()
        self.panels, self.sessions, self.readers, self.buttons = {}, {}, {}, {}
        self.pending_markers = set()
        self.closing = False
        self.quitting = False
        self.setWindowTitle(TITLE)
        self.setWindowIcon(QIcon(str(ASSETS / 'icon.svg')))
        self.resize(1150, 650)
        apply_theme(QApplication.instance(), self.config['theme'])
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        row = QHBoxLayout()
        logo = QLabel('KrzysiuFreeSpace')
        logo.setStyleSheet('font-size: 20px; font-weight: 700;')
        row.addWidget(logo)
        row.addStretch()
        self.now = QPushButton('Measure now')
        self.now.clicked.connect(self.sample)
        marker = QPushButton('Add marker')
        marker.setToolTip('Set a new baseline at the next successful measurement for each active drive')
        marker.clicked.connect(self.add_marker)
        settings = QPushButton('Settings')
        settings.clicked.connect(self.settings)
        about = QPushButton('About')
        about.clicked.connect(self.about)
        for widget in (self.now, marker, settings, about):
            row.addWidget(widget)
        layout.addLayout(row)
        drive_row = QHBoxLayout()
        drive_row.addWidget(QLabel('Drives'))
        self.drive_buttons = QHBoxLayout()
        drive_row.addLayout(self.drive_buttons)
        drive_row.addStretch()
        refresh = QPushButton('Refresh drives')
        refresh.clicked.connect(self.refresh_drives)
        drive_row.addWidget(refresh)
        layout.addLayout(drive_row)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.splitter)
        layout.addWidget(scroll, 1)
        self.empty = QLabel('Turn on a drive above to start logging.')
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.status = QLabel('One line per drive. Hover for details. Add a marker to track your next cleanup.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sample)
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip(TITLE)
        tray_menu = QMenu(self)
        for text, callback in (('Show window', self.show_window), ('Add marker', self.add_marker),
                               ('Settings', self.open_settings_from_tray), ('About', self.about), ('Quit', self.quit_application)):
            action = QAction(text, self)
            action.triggered.connect(callback)
            tray_menu.addAction(action)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self.tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self.refresh_drives()
        self.timer.start(round(self.config['delay'] * 1000))
        QTimer.singleShot(0, self.sample)

    def save_config(self):
        try:
            self.store.set('config_v2', json.dumps(self.config))
        except Exception as exc:
            QMessageBox.warning(self, 'Settings could not be saved', str(exc))

    def refresh_drives(self):
        letters = sorted(set(drives()) | set(self.config['selected']))
        for letter, button in self.buttons.items():
            self.drive_buttons.removeWidget(button)
            button.deleteLater()
        self.buttons.clear()
        for letter in letters:
            button = QPushButton(letter + ':')
            button.setCheckable(True)
            button.setChecked(letter in self.config['selected'])
            button.toggled.connect(lambda enabled, disk=letter: self.toggle(disk, enabled))
            self.buttons[letter] = button
            self.drive_buttons.addWidget(button)
        self.sync_panels()

    def sync_panels(self):
        for letter, panel in list(self.panels.items()):
            if letter not in self.config['selected']:
                panel.setParent(None)
                panel.deleteLater()
                del self.panels[letter]
        for letter in sorted(self.config['selected']):
            if letter not in self.sessions:
                self.sessions[letter] = self.store.session(letter, self.config['include_bin'], self.config['folders'], self.config['load_previous'])
            if letter not in self.panels:
                panel = Panel(letter, self.config)
                self.panels[letter] = panel
                self.splitter.addWidget(panel)
                panel.chart.samples = self.store.history(self.sessions[letter])
                panel.chart.markers = self.store.markers(self.sessions[letter])
                if panel.chart.samples:
                    panel.status.setText('Restored history · waiting for a current measurement')
            self.panels[letter].chart.config = self.config
            self.panels[letter].refresh()
        for letter, button in self.buttons.items():
            color = colors_for(self.config, letter)['line']
            text = '#172334' if QColor(color).lightnessF() > 0.5 else '#ffffff'
            button.setStyleSheet(f'QPushButton {{ border: 2px solid {color}; border-radius: 5px; }} '
                                 f'QPushButton:checked {{ background: {color}; color: {text}; }}')
        self.splitter.setSizes([1000] * len(self.panels))
        self.empty.setVisible(not self.panels)
        self.splitter.setVisible(bool(self.panels))

    def toggle(self, letter, enabled):
        if enabled and letter not in self.config['selected']:
            self.config['selected'].append(letter)
        elif not enabled:
            self.config['selected'].remove(letter)
            self.pending_markers.discard(letter)
        self.save_config()
        self.sync_panels()
        self.sample()

    def sample(self):
        if self.closing:
            return
        for letter in self.config['selected']:
            if letter in self.readers:
                continue
            worker = Reader(letter, self.sessions[letter], self.config, self)
            self.readers[letter] = worker
            worker.measured.connect(self.record)
            worker.failed.connect(self.failed)
            worker.finished.connect(lambda disk=letter: self.reader_done(disk))
            self.panels[letter].status.setText('Measuring…' + (' New marker pending.' if letter in self.pending_markers else ''))
            worker.start()

    def record(self, letter, sid, sample):
        try:
            self.store.add(sid, sample)
            if sid == self.sessions.get(letter) and letter in self.pending_markers:
                self.store.mark(sid, sample)
                self.pending_markers.discard(letter)
        except Exception as exc:
            self.failed(letter, sid, f'Could not save measurement: {exc}')
            return
        panel = self.panels.get(letter)
        if panel and sid == self.sessions[letter]:
            panel.chart.samples.append(sample)
            panel.chart.samples = panel.chart.samples[-10000:]
            panel.chart.markers = self.store.markers(sid)
            panel.refresh()
            panel.status.setText(f'Saved {datetime.fromtimestamp(sample.timestamp):%H:%M:%S}')
            summary = [f'{disk}: {format_size(p.chart.samples[-1].total)}' for disk, p in self.panels.items() if p.chart.samples]
            self.tray.setToolTip(TITLE + '\n' + '\n'.join(summary))

    def failed(self, letter, sid, message):
        if letter in self.panels and self.sessions[letter] == sid:
            self.panels[letter].status.setText(f'{message} Retrying automatically. Last reading kept.')

    def reader_done(self, letter):
        worker = self.readers.pop(letter)
        old_sid = worker.sid
        worker.deleteLater()
        if self.closing and not self.readers:
            self.close()
        elif not self.closing and self.sessions.get(letter) != old_sid:
            self.sample()

    def add_marker(self):
        self.pending_markers.update(self.config['selected'])
        for letter in self.config['selected']:
            self.panels[letter].status.setText('New marker pending at the next successful measurement…')
        self.sample()

    def settings(self):
        dialog = Settings(self.config, self.buttons, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        old = self.config
        self.config = dialog.result_config()
        for letter in list(self.sessions):
            old_folders = [p for p in old['folders'] if p[:2].upper() == letter + ':']
            new_folders = [p for p in self.config['folders'] if p[:2].upper() == letter + ':']
            if Store.profile(old['include_bin'], old_folders) != Store.profile(self.config['include_bin'], new_folders):
                self.sessions[letter] = self.store.session(letter, self.config['include_bin'], self.config['folders'], False)
                if letter in self.panels:
                    self.panels[letter].setParent(None)
                    self.panels[letter].deleteLater()
                    del self.panels[letter]
        self.save_config()
        apply_theme(QApplication.instance(), self.config['theme'])
        self.sync_panels()
        self.timer.start(round(self.config['delay'] * 1000))
        self.sample()

    def about(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(f'About {APP_NAME}')
        dialog.setMinimumWidth(400)
        layout = QVBoxLayout(dialog)
        icon = QLabel()
        icon.setPixmap(self.windowIcon().pixmap(64, 64))
        layout.addWidget(icon)
        text = QLabel(
            f'<h2>{TITLE}</h2>'
            '<p>Live feedback while cleaning up your drives.</p>'
            '<p>Count files in the Recycle Bin as cleanup progress '
            'without having to empty it. Your files remain recoverable.</p>'
            '<p>Created by Krzysiu with AI assistance (OpenAI Codex).<br>MIT license.</p>'
            f'<p><a href="{GITHUB_URL}">Krzysiu on GitHub</a><br>'
            f'<a href="{GITHUB_URL}/KrzysiuFreeSpace">Project on GitHub</a><br>'
            f'<a href="{COFFEE_URL}">Buy Me a Coffee</a></p>'
        )
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def open_settings_from_tray(self):
        self.show_window()
        self.settings()

    def quit_application(self):
        self.quitting = True
        self.close()

    def closeEvent(self, event):
        if not self.quitting and not self.closing:
            action = self.config['close_action']
            if action == 'ask' and QSystemTrayIcon.isSystemTrayAvailable():
                prompt = QMessageBox(self)
                prompt.setWindowTitle(TITLE)
                prompt.setText('Do you want to hide application to the tray?')
                prompt.setInformativeText('Monitoring will continue in the background.')
                hide = prompt.addButton('Hide to tray', QMessageBox.ButtonRole.YesRole)
                quit_button = prompt.addButton('Quit application', QMessageBox.ButtonRole.NoRole)
                prompt.addButton(QMessageBox.StandardButton.Cancel)
                remember = QCheckBox('Save as default', prompt)
                prompt.setCheckBox(remember)
                prompt.setDefaultButton(hide)
                prompt.exec()
                if prompt.clickedButton() not in (hide, quit_button):
                    event.ignore()
                    return
                action = 'hide' if prompt.clickedButton() == hide else 'quit'
                if remember.isChecked():
                    self.config['close_action'] = action
                    self.save_config()
            if action == 'hide' and QSystemTrayIcon.isSystemTrayAvailable():
                self.tray.show()
                self.hide()
                event.ignore()
                return
        self.timer.stop()
        self.closing = True
        if self.readers:
            for worker in self.readers.values():
                worker.requestInterruption()
            self.status.setText('Finishing active measurements…')
            event.ignore()
            return
        self.store.close()
        self.tray.hide()
        event.accept()
        QApplication.instance().quit()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(ASSETS / 'icon.svg')))
    app.setFont(QFont('Segoe UI', 10))
    app.setStyle('Fusion')
    path = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'DiskSpaceLogger' / 'history.sqlite3'
    try:
        window = Window(Store(path))
    except Exception as exc:
        QMessageBox.critical(None, TITLE, f'Could not start the application:\n{exc}')
        return 1
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
