"""原生控件通过代理缩放，文字、头像、图表与点击位置一起变化。"""
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QTransform, QPainter, QKeySequence, QShortcut, QColor
from PySide6.QtWidgets import QGraphicsView, QGraphicsScene


class ZoomScrollArea(QGraphicsView):
    zoomChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._zoom = 1.0
        self._content = self._proxy = None
        self._syncing = False
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.timeout.connect(self._sync_content)
        self.setScene(QGraphicsScene(self))
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setBackgroundBrush(QColor('#101322'))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.NoAnchor)
        self._reset_shortcut = QShortcut(QKeySequence('Ctrl+0'), self)
        self._reset_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self._reset_shortcut.activated.connect(lambda: self.set_zoom(1.0))

    @property
    def zoom_factor(self):
        return self._zoom

    def setWidgetResizable(self, enabled):
        pass  # 内容始终按缩放后的视口宽度自动布局。

    def setWidget(self, widget):
        self._content = widget
        self._proxy = self.scene().addWidget(widget)
        widget.installEventFilter(self)
        self.sync_content()

    def widget(self):
        return self._content

    def sync_content(self):
        self._sync_timer.start(0)

    def _sync_content(self):
        if self._content is None or self._syncing:
            return
        self._syncing = True
        try:
            body = self._content
            body.ensurePolished()
            layout = body.layout()
            width = max(body.minimumSizeHint().width(), round(self.viewport().width() / self._zoom), 1)
            if body.width() != width:
                body.resize(width, body.height())
                layout.activate()
            preferred = layout.heightForWidth(width)
            height = max(layout.minimumSize().height(), preferred if preferred >= 0 else layout.sizeHint().height(),
                         round(self.viewport().height() / self._zoom), 1)
            body.resize(width, height)
            layout.activate()
            self._proxy.resize(body.size())
            self.scene().setSceneRect(self._proxy.boundingRect())
        finally:
            self._syncing = False

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if watched is self._content and event.type() == QEvent.LayoutRequest and not self._syncing:
            self.sync_content()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_content()

    def set_zoom(self, value):
        value = round(max(.4, min(2.0, float(value))), 2)
        if value == self._zoom:
            return
        scroll = self.verticalScrollBar()
        ratio = scroll.value() / max(1, scroll.maximum())
        self._zoom = value
        self.setTransform(QTransform.fromScale(value, value))
        self._sync_content()
        scroll.setValue(round(ratio * scroll.maximum()))
        self.zoomChanged.emit(value)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self.set_zoom(self._zoom + (.1 if delta > 0 else -.1))
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        if event.modifiers() & Qt.ControlModifier and event.key() == Qt.Key_0:
            self.set_zoom(1)
            event.accept()
            return
        super().keyPressEvent(event)
