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
        # 始终保留滚动条宽度，避免它出现/消失后反过来改变内容宽度并形成抖动。
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        scrollbar = self.verticalScrollBar()
        scrollbar.setSingleStep(42)
        scrollbar.setStyleSheet('''
            QScrollBar:vertical {background:transparent;width:8px;margin:5px 1px 5px 0;}
            QScrollBar::handle:vertical {background:rgba(143,155,191,100);min-height:36px;border-radius:3px;}
            QScrollBar::handle:vertical:hover {background:rgba(197,213,247,160);}
            QScrollBar::handle:vertical:disabled {background:transparent;}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;width:0;}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
        ''')
        self.horizontalScrollBar().setStyleSheet('''
            QScrollBar:horizontal {background:transparent;height:8px;margin:0 5px 1px 5px;}
            QScrollBar::handle:horizontal {background:rgba(143,155,191,100);min-width:36px;border-radius:3px;}
            QScrollBar::handle:horizontal:hover {background:rgba(197,213,247,160);}
            QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0;height:0;}
            QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal {background:transparent;}
        ''')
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
            # 向下取整，保证缩放后的内容不超过视口；round 可能多出 1px 并触发横向反馈。
            width = max(body.minimumSizeHint().width(), int(self.viewport().width() / self._zoom), 1)
            if body.width() != width:
                body.resize(width, body.height())
                layout.activate()
            preferred = layout.heightForWidth(width)
            height = max(layout.minimumSize().height(), preferred if preferred >= 0 else layout.sizeHint().height(),
                         int(self.viewport().height() / self._zoom), 1)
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
