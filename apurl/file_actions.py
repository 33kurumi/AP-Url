"""定位本地文件与分块保存原生界面长图，不读取桌面截图。"""
from pathlib import Path
import struct
import subprocess
import sys
import zlib


def reveal_file(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError('当前账号还没有数据文件，请先完成采集或导入。')
    if sys.platform == 'win32':
        subprocess.Popen(['explorer.exe', '/select,', str(path)])
    else:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            raise OSError('无法打开数据文件所在目录')
    return path


def save_widget_png(widget, destination, *, band_height=1024):
    """逐条带渲染并压缩 PNG，超出屏幕及很长的界面也完整保存，内存不随长图增长。"""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage
    width, height = widget.width(), widget.height()
    if width <= 0 or height <= 0:
        raise ValueError('截图区域为空')
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + '.tmp')

    def chunk(stream, kind, data):
        stream.write(struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data) & 0xffffffff))

    try:
        with temporary.open('wb') as stream:
            stream.write(b'\x89PNG\r\n\x1a\n')
            chunk(stream, b'IHDR', struct.pack('!IIBBBBB', width, height, 8, 6, 0, 0, 0))
            compressor = zlib.compressobj(6)
            for top in range(0, height, band_height):
                rows = min(band_height, height - top)
                image = widget.grab(QRect(0, top, width, rows)).toImage()
                if image.isNull():
                    raise OSError('界面渲染失败')
                if image.width() != width or image.height() != rows:
                    image = image.scaled(width, rows, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                image = image.convertToFormat(QImage.Format_RGBA8888)
                pixels = image.constBits()
                compressed = bytearray()
                stride = image.bytesPerLine()
                for y in range(rows):
                    compressed.extend(compressor.compress(b'\0' + bytes(pixels[y * stride:y * stride + width * 4])))
                if compressed:
                    chunk(stream, b'IDAT', bytes(compressed))
            chunk(stream, b'IDAT', compressor.flush())
            chunk(stream, b'IEND', b'')
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return dict(path=str(destination), width=width, height=height)
