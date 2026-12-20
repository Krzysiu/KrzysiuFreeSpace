"""KrzysiuFreeSpace 0.3.1 — a small Windows disk cleanup logger."""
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
from translations import LANGUAGES, select_language, tr
from core import ALERTS, Extremes, Store, drives, format_size, measure, normalize_folders, relative_time

APP_NAME = 'KrzysiuFreeSpace'
VERSION = '0.3.1'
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
CUSTOM_ICONS = Path(sys.executable).parent / 'icons' if getattr(sys, 'frozen', False) else ICONS


def icon_files():
    files = {p.name: p for directory in (ICONS, CUSTOM_ICONS)
             for p in directory.glob('*') if p.suffix.lower() in ('.svg', '.ico', '.png')}
    return sorted(files.values(),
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
        change = tr('marker_change', change=format_size(sample.total - marker[1], True)) if marker else ''
        text = tr('tooltip', drive=self.letter, age=relative_time(sample.timestamp),
                  date=datetime.fromtimestamp(sample.timestamp), total=format_size(sample.total),
                  without_bin=format_size(sample.total - sample.recycled), actual=format_size(sample.free),
                  color=palette['excluded'], bin=format_size(sample.recycled), ignored=format_size(sample.ignored),
                  added=format_size(sample.recycled + sample.ignored), change=change)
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
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr('waiting_for_a_measurement'))
            return
        low = min(s.free for s in self.samples)
        high = max(s.total for s in self.samples)
        margin = max((high - low) * 0.1, 1024**2)
        low, high = max(0, low - margin), high + margin
        step = (high - low) / 4
        unit = 1024**3 if high >= 1024**3 else 1024**2
        suffix = tr('units')[3 if unit == 1024**3 else 2]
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
                       Qt.AlignmentFlag.AlignCenter, datetime.fromtimestamp(stamp).strftime(tr('time_format')))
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
        self.delta = QLabel(tr('waiting_for_first_measurement'))
        self.status = QLabel(tr('ready'))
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
        parts = [tr('free')]
        if config['include_bin']:
            parts.append(tr('recycle_bin'))
        if any(path[:2].upper() == self.letter + ':' for path in config['folders']):
            parts.append(tr('ignored_folders'))
        for index, (line, label) in enumerate(self.legend):
            visible = index == 0 or len(parts) > 1
            line.setVisible(visible)
            label.setVisible(visible)
            label.setText(' + '.join(parts) if index else tr('actual_free'))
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
                self.delta.setText(tr('delta', color=color, change=format_size(delta, True),
                                      stamp=datetime.fromtimestamp(stamp)))
        self.chart.update()


class Settings(QDialog):
    def __init__(self, config, letters, parent):
        super().__init__(parent)
        self.config = copy.deepcopy(config)
        self.setWindowTitle(tr('settings'))
        self.resize(540, 510)
        outer = QVBoxLayout(self)
        tabs = QTabWidget()
        outer.addWidget(tabs)
        general = QWidget()
        form = QFormLayout(general)
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0.5, 86400)
        self.delay.setValue(config['delay'])
        self.delay.setSuffix(tr('seconds_label'))
        form.addRow(tr('measurement_interval'), self.delay)
        self.bin = QCheckBox(tr('count_recycle_bin_as_free'))
        self.bin.setChecked(config['include_bin'])
        form.addRow(self.bin)
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 1440)
        self.minutes.setValue(config['window_minutes'])
        self.minutes.setSuffix(tr('min'))
        form.addRow(tr('rolling_time_window'), self.minutes)
        refresh = QPushButton(tr('refresh_drives'))
        refresh.clicked.connect(parent.refresh_drives)
        form.addRow(refresh)
        self.close_action = QComboBox()
        for label, value in ((tr('ask_every_time'), 'ask'), (tr('hide_to_tray'), 'hide'), (tr('quit_application'), 'quit')):
            self.close_action.addItem(label, value)
        self.close_action.setCurrentIndex(max(0, self.close_action.findData(config['close_action'])))
        form.addRow(tr('when_clicking_x'), self.close_action)
        self.theme = QComboBox()
        for code in ('dark', 'light'):
            self.theme.addItem(tr(code), code)
        self.theme.setCurrentIndex(self.theme.findData(config['theme']))
        self.startup = QComboBox()
        for code, key in [('ask', 'ask_every_time'), ('restore', 'always_restore'), ('fresh', 'start_fresh')]:
            self.startup.addItem(tr(key), code)
        self.startup.setCurrentIndex(max(0, self.startup.findData(config['startup'])))
        form.addRow(tr('startup'), self.startup)
        self.language = QComboBox()
        for code, path in sorted(LANGUAGES.items()):
            name = json.loads(path.read_text(encoding='utf-8'))['language_name']
            self.language.addItem(f'{name} ({code})', code)
        self.language.setCurrentIndex(max(0, self.language.findData(config['language'])))
        form.addRow(tr('language'), self.language)
        form.addRow(tr('theme'), self.theme)
        note = QLabel(tr('changes_to_recycle_bin_or'))
        note.setWordWrap(True)
        form.addRow(note)
        tabs.addTab(general, tr('general'))
        folders = QWidget()
        folder_layout = QVBoxLayout(folders)
        hint = QLabel(tr('count_files_in_these_folders'))
        hint.setWordWrap(True)
        folder_layout.addWidget(hint)
        self.folders = QListWidget()
        self.folders.addItems(config['folders'])
        folder_layout.addWidget(self.folders)
        row = QHBoxLayout()
        add = QPushButton(tr('add_folder'))
        remove = QPushButton(tr('remove_selected'))
        add.clicked.connect(self.add_folder)
        remove.clicked.connect(lambda: self.folders.takeItem(self.folders.currentRow()))
        row.addWidget(add)
        row.addWidget(remove)
        folder_layout.addLayout(row)
        tabs.addTab(folders, tr('ignore_folders'))
        appearance = QWidget()
        appearance_form = QFormLayout(appearance)
        self.drive = QComboBox()
        self.drive.addItems(sorted(set(letters) | set(config['selected']) | {'C', 'D'}))
        appearance_form.addRow(tr('drive'), self.drive)
        self.color_buttons = {}
        for key, label in (('background', tr('chart_background')), ('line', tr('drive_line_color')), ('excluded', tr('recycle_bin_ignored_color'))):
            button = QPushButton()
            button.clicked.connect(lambda checked=False, k=key: self.pick_color(k))
            self.color_buttons[key] = button
            appearance_form.addRow(label, button)
        reset = QPushButton(tr('restore_automatic_colors_for_this'))
        reset.clicked.connect(self.reset_colors)
        appearance_form.addRow(reset)
        hint = QLabel(tr('colors_are_saved_separately_for'))
        hint.setWordWrap(True)
        appearance_form.addRow(hint)
        tabs.addTab(appearance, tr('colors'))
        alerts = QWidget()
        grid = QGridLayout(alerts)
        self.rules = {}
        for col, label in enumerate((tr('alert'), tr('ticks'), tr('mib'), tr('color'), tr('icon'))):
            grid.addWidget(QLabel(label), 0, col)
        for row, key in enumerate(ALERTS, 1):
            enabled = QCheckBox(tr(key.lower().replace(' ', '_')))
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
        defaults = QPushButton(tr('reset_to_defaults'))
        defaults.clicked.connect(lambda: self.load_rules(ALERTS))
        grid.addWidget(defaults, 5, 0, 1, 5)
        grid.setRowStretch(6, 1)
        self.load_rules(config['alerts'])
        tabs.addTab(alerts, tr('extremes_alerts'))
        self.drive.currentTextChanged.connect(self.refresh_colors)
        self.theme.currentTextChanged.connect(self.refresh_colors)
        self.refresh_colors()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr('save'))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('cancel'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    @staticmethod
    def set_alert_color(button, value):
        button.setText(value)
        button.setStyleSheet(f'border: 3px solid {value}; border-radius: 4px;')

    def choose_alert_color(self, button):
        color = QColorDialog.getColor(QColor(button.text()), self, tr('alert_color'))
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
        path = QFileDialog.getExistingDirectory(self, tr('choose_a_folder_to_count'))
        if not path:
            return
        try:
            folders = normalize_folders([self.folders.item(i).text() for i in range(self.folders.count())] + [path])
        except ValueError as exc:
            QMessageBox.warning(self, tr('folder_not_supported'), str(exc))
            return
        self.folders.clear()
        self.folders.addItems(folders)

    def refresh_colors(self):
        self.config['theme'] = self.theme.currentData()
        for key, color in colors_for(self.config, self.drive.currentText()).items():
            self.color_buttons[key].setText(color)
            text = '#172334' if QColor(color).lightnessF() > 0.5 else '#ffffff'
            self.color_buttons[key].setStyleSheet(f'background-color:{color};color:{text};')

    def pick_color(self, key):
        color = QColorDialog.getColor(QColor(colors_for(self.config, self.drive.currentText())[key]), self, tr('choose_color'))
        if color.isValid():
            self.config['colors'].setdefault(self.theme.currentData(), {}).setdefault(self.drive.currentText(), {})[key] = color.name()
            self.refresh_colors()

    def reset_colors(self):
        self.config['colors'].setdefault(self.theme.currentData(), {}).pop(self.drive.currentText(), None)
        self.refresh_colors()

    def result_config(self):
        for key, (enabled, ticks, mb, color, icon) in self.rules.items():
            self.config['alerts'][key] = dict(enabled=enabled.isChecked(), ticks=ticks.value(),
                mb=mb.value(), color=color.text(), icon=icon.currentData() or ALERTS[key]['icon'])
        self.config.update(startup=self.startup.currentData(), language=self.language.currentData(),
                           delay=self.delay.value(), include_bin=self.bin.isChecked(),
                           close_action=self.close_action.currentData(),
                           window_minutes=self.minutes.value(), theme=self.theme.currentData(),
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
        select_language(self.config['language'])
        self.restore = self.config['startup'] == 'restore'
        if self.config['startup'] == 'ask' and store.db.execute('SELECT 1 FROM readings LIMIT 1').fetchone():
            self.restore = QMessageBox.question(
                self, TITLE, tr('load_previous_sessions_and_markers'),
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
        logo = QLabel(APP_NAME)
        logo.setStyleSheet('font-size: 20px; font-weight: 700;')
        row.addWidget(logo)
        row.addStretch()
        self.now = QPushButton(tr('measure_now'))
        self.now.clicked.connect(self.sample)
        marker = QPushButton(tr('add_marker'))
        marker.setToolTip(tr('set_a_new_baseline_at'))
        marker.clicked.connect(self.add_marker)
        settings = QPushButton(tr('settings'))
        settings.clicked.connect(self.settings)
        about = QPushButton(tr('about'))
        about.clicked.connect(self.about)
        reset = QPushButton(tr('reset_charts'))
        reset.clicked.connect(self.reset_charts)
        reset.setToolTip(tr('start_fresh_on_all_active'))
        for widget in (self.now, marker, reset, settings, about):
            row.addWidget(widget)
        layout.addLayout(row)
        drive_row = QHBoxLayout()
        drive_row.addWidget(QLabel(tr('drives')))
        self.drive_buttons = QHBoxLayout()
        drive_row.addLayout(self.drive_buttons)
        drive_row.addStretch()
        layout.addLayout(drive_row)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.splitter)
        layout.addWidget(scroll, 1)
        self.empty = QLabel(tr('turn_on_a_drive_above'))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sample)
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip(TITLE)
        tray_menu = QMenu(self)
        for text, callback in ((tr('show_window'), self.show_window), (tr('add_marker'), self.add_marker),
                               (tr('settings'), self.open_settings_from_tray), (tr('about'), self.about), (tr('quit'), self.quit_application)):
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
            panel.delta.setText(tr('waiting_for_first_measurement'))
            panel.status.clear()
            panel.refresh()
        self.sample()

    def save_config(self):
        try:
            self.store.set('config_v2', json.dumps(self.config))
        except Exception as exc:
            QMessageBox.warning(self, tr('settings_could_not_be_saved'), str(exc))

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
                    panel.status.setText(tr('restored_history_waiting_for_a'))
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
            self.panels[letter].status.setText(tr('measuring') + (tr('new_marker_pending') if letter in self.pending_markers else ''))
            worker.start()

    def record(self, letter, sid, sample):
        try:
            pending = sid == self.sessions.get(letter) and letter in self.pending_markers
            self.store.add(sid, sample, manual=pending)
            if pending:
                self.pending_markers.discard(letter)
        except Exception as exc:
            self.failed(letter, sid, tr('save_error', error=exc))
            return
        panel = self.panels.get(letter)
        if panel and sid == self.sessions[letter]:
            panel.chart.samples.append(sample)
            panel.chart.detector.feed(sample)
            panel.chart.advance(sample.timestamp)
            panel.chart.markers = self.store.markers(sid)
            panel.refresh()
            panel.status.setText(tr('saved', stamp=datetime.fromtimestamp(sample.timestamp)))
            summary = [f'{disk}: {format_size(p.chart.samples[-1].total)}' for disk, p in self.panels.items() if p.chart.samples]
            self.tray.setToolTip(TITLE + '\n' + '\n'.join(summary))

    def failed(self, letter, sid, message):
        if letter in self.panels and self.sessions[letter] == sid:
            self.panels[letter].status.setText(tr('retry', message=message))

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
            self.panels[letter].status.setText(tr('new_marker_pending_at_the'))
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
        dialog.setWindowTitle(tr('about_title', name=APP_NAME))
        dialog.setMinimumWidth(400)
        layout = QVBoxLayout(dialog)
        icon = QLabel()
        icon.setPixmap(self.windowIcon().pixmap(64, 64))
        layout.addWidget(icon)
        text = QLabel(
            tr('about_body', TITLE=TITLE, GITHUB_URL=GITHUB_URL, COFFEE_URL=COFFEE_URL)
        )
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr('close'))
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
                prompt.setText(tr('do_you_want_to_hide'))
                prompt.setInformativeText(tr('monitoring_will_continue_in_the'))
                hide = prompt.addButton(tr('hide_to_tray'), QMessageBox.ButtonRole.YesRole)
                quit_button = prompt.addButton(tr('quit_application'), QMessageBox.ButtonRole.NoRole)
                prompt.addButton(QMessageBox.StandardButton.Cancel).setText(tr('cancel'))
                remember = QCheckBox(tr('save_as_default'), prompt)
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
        QMessageBox.critical(None, TITLE, tr('start_error', error=exc))
        return 1
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
