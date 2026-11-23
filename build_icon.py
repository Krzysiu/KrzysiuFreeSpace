"""Generate PNG/ICO assets from the editable SVG. Requires PySide6."""
from pathlib import Path
import struct
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

app = QGuiApplication([])
assets = Path(__file__).resolve().parent / 'assets'
renderer = QSvgRenderer(str(assets / 'icon.svg'))
images = []
for size in (16, 24, 32, 48, 64, 128, 256):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    images.append((size, bytes(data)))
    if size == 256:
        image.save(str(assets / 'icon.png'))
offset = 6 + 16 * len(images)
header = struct.pack('<HHH', 0, 1, len(images))
for size, data in images:
    header += struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
    offset += len(data)
(assets / 'icon.ico').write_bytes(header + b''.join(data for _, data in images))
