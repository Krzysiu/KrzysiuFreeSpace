"""KrzysiuFreeSpace 0.3 — a small Windows disk cleanup logger."""
import copy
import json
import os
from pathlib import Path
import sys
import time
from bisect import bisect_left
from datetime import datetime

from PySide6.QtCore import Qt, QThread, QTimer, Signal, QRectF, QPointF
from PySide6.QtGui import QPixmap, QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QListWidget,
    QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSplitter, QSystemTrayIcon, QTabWidget,
    QToolTip, QVBoxLayout, QWidget,
)
from PySide6.QtWidgets import QSpinBox, QGridLayout
from core import ALERTS, Extremes, Store, drives, format_size, measure, normalize_folders, relative_time

APP_NAME = 'KrzysiuFreeSpace'
VERSION = '0.3'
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


ICONS = ASSETS.parent / 'icons'


def icon_files():
    return sorted((p for p in ICONS.glob('*') if p.suffix.lower() in ('.svg', '.ico', '.png')),
                  key=lambda p: p.name.lower())


def alert_icon(name):
    for path in icon_files():
        if name in (path.name, path.stem):
            return QIcon(str(path))
    return QIcon()


class Chart(QWidget):
    def __init__(self, letter, config):
        super().__init__()
        self.letter, self.config = letter, config
        self.samples, self.markers = [], []
        self.hover = None
        self.end = time.time()
        self.origin = None
        self.axis_width = 80
        self.detector = Extremes(config)
        self.setMouseTracking(True)
        self.setMinimumSize(270, 140)

    def area(self):
        return QRectF(self.axis_width, 18, max(40, self.width() - self.axis_width - 20), max(60, self.height() - 65))

    @property
    def cutoff(self):
        return self.end - self.config['window_minutes'] * 60

    @property
    def start(self):
        if self.origin is None:
            return self.cutoff
        return max(self.cutoff, min(self.origin, self.end - 1))

    def advance(self, now):
        self.end = now
        first = bisect_left(self.samples, self.cutoff, key=lambda row: row.timestamp)
        if first:
            del self.samples[:first]
            self.hover = None
        if not self.samples:
            self.origin = None
        elif self.origin is None:
            self.origin = self.samples[0].timestamp
        self.detector.events = [e for e in self.detector.events if e[0] >= self.start]
        self.update()

    def reload(self, store, sid):
        self.end = time.time()
        self.hover = None
        self.detector = Extremes(self.config)
        ticks = max(rule['ticks'] for rule in self.config['alerts'].values())
        self.origin = None
        before, self.samples = store.recent(sid, self.cutoff, ticks)
        for sample in before + self.samples:
            self.detector.feed(sample)
        self.advance(self.samples[-1].timestamp if self.samples else self.end)

    def x_for(self, stamp):
        area = self.area()
        return area.left() + (stamp - self.start) / (self.end - self.start) * area.width()

    def mouseMoveEvent(self, event):
        if not self.samples or not self.area().contains(event.position()):
            self.leaveEvent(event)
            return
        fraction = (event.position().x() - self.area().left()) / self.area().width()
        target = self.start + fraction * (self.end - self.start)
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
        low = min(s.free for s in self.samples)
        high = max(s.total for s in self.samples)
        margin = max((high - low) * 0.1, 1024**2)
        low, high = max(0, low - margin), high + margin
        step = (high - low) / 4
        unit = 1024**3 if high >= 1024**3 else 1024**2
        suffix = 'GiB' if unit == 1024**3 else 'MiB'
        precision = 0
        while step / unit < 10 ** -precision:
            precision += 1
        labels = [f'{(low + step * i) / unit:.{precision}f} {suffix}' for i in range(5)]
        self.axis_width = max(80, 14 + max(p.fontMetrics().horizontalAdvance(t) for t in labels))
        area = self.area()
        for i in range(5):
            y = area.bottom() - area.height() * i / 4
            p.setPen(QColor('#d5dce6' if light else '#344258'))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            p.setPen(foreground)
            p.drawText(QRectF(2, y - 12, self.axis_width - 10, 24), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       labels[i])
        for fraction in (0, 0.5, 1):
            stamp = self.start + (self.end - self.start) * fraction
            x = self.x_for(stamp)
            p.drawText(QRectF(min(x - 45, self.width() - 92), area.bottom() + 6, 90, 30),
                       Qt.AlignmentFlag.AlignCenter, datetime.fromtimestamp(stamp).strftime('%H:%M:%S'))
        p.setPen(QPen(foreground, 1, Qt.PenStyle.DashLine))
        for stamp, _ in self.markers:
            if self.start <= stamp <= self.end:
                x = self.x_for(stamp)
                p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        scale = area.width() / (self.end - self.start)
        for field, color, style in [('free', palette['line'], Qt.PenStyle.SolidLine),
                                    ('total', palette['excluded'], Qt.PenStyle.DashLine)]:
            if field == 'total' and not (self.config['include_bin'] or any(path[:2].upper() == self.letter + ':' for path in self.config['folders'])):
                continue
            path = QPainterPath()
            previous = None
            p.setPen(QPen(QColor(color), 2, style))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for sample in self.samples:
                point = QPointF(area.left() + (sample.timestamp - self.start) * scale,
                                area.bottom() - (getattr(sample, field) - low) / (high - low) * area.height())
                if previous is None or sample.timestamp - previous > self.config['delay'] * 2.5:
                    path.moveTo(point)
                    p.drawPoint(point)
                else:
                    path.lineTo(point)
                previous = sample.timestamp
            p.drawPath(path)
            p.setBrush(QColor(color))
            p.drawEllipse(point, 3, 3)
        for stamp, key in self.detector.events:
            rule = self.config['alerts'][key]
            x = self.x_for(stamp)
            color = QColor(rule['color'])
            p.setPen(QPen(color, 1.5, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            pix = alert_icon(rule['icon']).pixmap(24, 24)
            if not pix.isNull():
                tint = QPainter(pix)
                tint.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                tint.fillRect(pix.rect(), color)
                tint.end()
                y = area.top() + area.height() * 0.3
                p.fillRect(QRectF(x - 12, y - 12, 24, 24), background)
                p.drawPixmap(round(x - 12), round(y - 12), 24, 24, pix)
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
        header = QHBoxLayout()
        header.addWidget(self.title)
        header.addStretch()
        self.legend = []
        for _ in range(2):
            line, label = QLabel(), QLabel()
            header.addWidget(line)
            header.addWidget(label)
            self.legend.append((line, label))
        layout.addLayout(header)
        layout.addWidget(self.delta)
        layout.addWidget(self.chart, 1)
        layout.addWidget(self.status)
        self.refresh()

    def refresh(self):
        config = self.chart.config
        colors = colors_for(config, self.letter)
        parts = ['Free']
        if config['include_bin']:
            parts.append('Recycle Bin')
        if any(path[:2].upper() == self.letter + ':' for path in config['folders']):
            parts.append('ignored folders')
        for index, (line, label) in enumerate(self.legend):
            visible = index == 0 or len(parts) > 1
            line.setVisible(visible)
            label.setVisible(visible)
            label.setText(' + '.join(parts) if index else 'Actual free')
            pix = QPixmap(32, 10)
            pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pix)
            style = Qt.PenStyle.DashLine if index else Qt.PenStyle.SolidLine
            painter.setPen(QPen(QColor(colors['excluded' if index else 'line']), 2, style))
            painter.drawLine(1, 5, 31, 5)
            painter.end()
            line.setPixmap(pix)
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
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 1440)
        self.minutes.setValue(config['window_minutes'])
        self.minutes.setSuffix(' min')
        form.addRow('Rolling time window', self.minutes)
        refresh = QPushButton('Refresh drives')
        refresh.clicked.connect(parent.refresh_drives)
        form.addRow(refresh)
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
        hint = QLabel('Colors are saved separately for each drive and theme.')
        hint.setWordWrap(True)
        appearance_form.addRow(hint)
        tabs.addTab(appearance, 'Colors')
        alerts = QWidget()
        grid = QGridLayout(alerts)
        self.rules = {}
        for col, label in enumerate(('Alert', 'Ticks', 'MiB', 'Color', 'Icon')):
            grid.addWidget(QLabel(label), 0, col)
        for row, key in enumerate(ALERTS, 1):
            enabled = QCheckBox(key)
            ticks, mb = QSpinBox(), QSpinBox()
            ticks.setRange(1, 10000)
            mb.setRange(1, 100000000)
            color = QPushButton()
            color.clicked.connect(lambda checked=False, b=color: self.choose_alert_color(b))
            icon = QComboBox()
            for path in icon_files():
                icon.addItem(QIcon(str(path)), path.stem, path.name)
            self.rules[key] = (enabled, ticks, mb, color, icon)
            for column, widget in enumerate(self.rules[key]):
                grid.addWidget(widget, row, column)
        defaults = QPushButton('Reset to defaults')
        defaults.clicked.connect(lambda: self.load_rules(ALERTS))
        grid.addWidget(defaults, 5, 0, 1, 5)
        grid.setRowStretch(6, 1)
        self.load_rules(config['alerts'])
        tabs.addTab(alerts, 'Extremes alerts')
        self.drive.currentTextChanged.connect(self.refresh_colors)
        self.theme.currentTextChanged.connect(self.refresh_colors)
        self.refresh_colors()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    @staticmethod
    def set_alert_color(button, value):
        button.setText(value)
        button.setStyleSheet(f'border: 3px solid {value}; border-radius: 4px;')

    def choose_alert_color(self, button):
        color = QColorDialog.getColor(QColor(button.text()), self, 'Alert color')
        if color.isValid():
            self.set_alert_color(button, color.name())

    def load_rules(self, rules):
        for key, (enabled, ticks, mb, color, icon) in self.rules.items():
            rule = rules[key]
            enabled.setChecked(rule['enabled'])
            ticks.setValue(rule['ticks'])
            mb.setValue(rule['mb'])
            self.set_alert_color(color, rule['color'])
            index = icon.findData(rule['icon'])
            icon.setCurrentIndex(max(0, index if index >= 0 else icon.findText(rule['icon'])))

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
        for key, (enabled, ticks, mb, color, icon) in self.rules.items():
            self.config['alerts'][key] = dict(enabled=enabled.isChecked(), ticks=ticks.value(),
                mb=mb.value(), color=color.text(), icon=icon.currentData() or ALERTS[key]['icon'])
        self.config.update(delay=self.delay.value(), include_bin=self.bin.isChecked(),
                           close_action=self.close_action.currentData(),
                           window_minutes=self.minutes.value(), theme=self.theme.currentText(),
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
        self.restore = False
        if store.db.execute('SELECT 1 FROM readings LIMIT 1').fetchone():
            self.restore = QMessageBox.question(
                self, TITLE, 'Load previous sessions and markers?\n'
                'Choose No to start fresh. Saved readings will be kept.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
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
        reset = QPushButton('Reset charts')
        reset.clicked.connect(self.reset_charts)
        reset.setToolTip('Start fresh on all active drives and keep older readings in the database')
        for widget in (self.now, marker, reset, settings, about):
            row.addWidget(widget)
        layout.addLayout(row)
        drive_row = QHBoxLayout()
        drive_row.addWidget(QLabel('Drives'))
        self.drive_buttons = QHBoxLayout()
        drive_row.addLayout(self.drive_buttons)
        drive_row.addStretch()
        layout.addLayout(drive_row)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.splitter)
        layout.addWidget(scroll, 1)
        self.empty = QLabel('Turn on a drive above to start logging.')
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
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

    def reset_charts(self):
        for letter, panel in self.panels.items():
            self.sessions[letter] = self.store.session(
                letter, self.config['include_bin'], self.config['folders'], False)
            self.pending_markers.discard(letter)
            panel.chart.reload(self.store, self.sessions[letter])
            panel.chart.markers = []
            panel.delta.setText('Waiting for first measurement')
            panel.status.clear()
            panel.refresh()
        self.sample()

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
                self.sessions[letter] = self.store.session(letter, self.config['include_bin'], self.config['folders'], self.restore)
            if letter not in self.panels:
                panel = Panel(letter, self.config)
                self.panels[letter] = panel
                self.splitter.addWidget(panel)
                panel.chart.reload(self.store, self.sessions[letter])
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
            panel.chart.detector.feed(sample)
            panel.chart.advance(sample.timestamp)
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
        for letter, panel in self.panels.items():
            panel.chart.config = self.config
            panel.chart.reload(self.store, self.sessions[letter])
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
