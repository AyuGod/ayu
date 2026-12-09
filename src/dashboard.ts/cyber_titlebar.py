"""
A.Y.U. Minimal Pure-Black Frameless TitleBar
═══════════════════════════════════════════════════════════════════════════════
Ultra-clean pure-black (#000000) window chrome for PySide6 / PyQt6:
- No duplicate heading (lets the WebGL2 HUD's own brand bar be the single header)
- Subtle centered drag-grip pill that lights up on hover
- Crisp, properly styled Minimize / Maximize / Close buttons
- Double-click anywhere on the bar to Maximize / Restore
- Multi-edge frameless resize support via FramelessContainer
═══════════════════════════════════════════════════════════════════════════════
"""

from __future__ import annotations

try:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import (
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    from PyQt6.QtCore import QPoint, Qt  # type: ignore[no-redef]
    from PyQt6.QtWidgets import (  # type: ignore[no-redef]
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )


class CyberTitleBar(QWidget):
    """Pure-black minimal frameless title bar with centered drag pill & window controls."""

    def __init__(
        self,
        parent: QMainWindow,
        title: str = "",
        subtitle: str = "",
        accent_color: str = "#38bdf8",
        dot_color: str = "#38bdf8",
    ) -> None:
        super().__init__(parent)
        self._host_window = parent
        self.accent_color = accent_color
        self._drag_pos: QPoint | None = None
        # Keep a hidden QLabel for API compatibility if callers read title_label
        self.title_label = QLabel(title, self)
        self.title_label.hide()

        self.setFixedHeight(30)
        self.setObjectName("CyberTitleBar")
        self.setStyleSheet(f"""
            QWidget#CyberTitleBar {{
                background-color: #000000;
                border: none;
            }}
            QLabel#DragGrip {{
                background-color: rgba(255, 255, 255, 0.14);
                border-radius: 2px;
                min-width: 44px;
                max-width: 44px;
                min-height: 3px;
                max-height: 3px;
            }}
            QWidget#CyberTitleBar:hover QLabel#DragGrip {{
                background-color: {accent_color};
            }}
            QPushButton#MinBtn,
            QPushButton#MaxBtn,
            QPushButton#CloseBtn {{
                background-color: transparent;
                border: none;
                border-radius: 6px;
                color: rgba(226, 232, 240, 0.65);
                font-family: 'Segoe UI', system-ui, sans-serif;
                font-size: 12px;
                font-weight: 500;
                min-width: 34px;
                max-width: 34px;
                min-height: 22px;
                max-height: 22px;
                padding: 0px;
            }}
            QPushButton#MinBtn:hover,
            QPushButton#MaxBtn:hover {{
                background-color: rgba(255, 255, 255, 0.11);
                color: #ffffff;
            }}
            QPushButton#CloseBtn:hover {{
                background-color: #e11d48;
                color: #ffffff;
            }}
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 6, 3)
        layout.setSpacing(4)

        # Balance left side so drag grip stays dead-center
        left_spacer = QWidget(self)
        left_spacer.setFixedWidth(110)
        left_spacer.setStyleSheet("background: transparent;")
        layout.addWidget(left_spacer)

        layout.addStretch()

        self.drag_grip = QLabel(self)
        self.drag_grip.setObjectName("DragGrip")
        layout.addWidget(self.drag_grip, 0, Qt.AlignmentFlag.AlignCenter)

        layout.addStretch()

        self.min_btn = QPushButton("—", self)
        self.min_btn.setObjectName("MinBtn")
        self.min_btn.setToolTip("Minimize")
        self.min_btn.clicked.connect(self._host_window.showMinimized)
        layout.addWidget(self.min_btn)

        self.max_btn = QPushButton("□", self)
        self.max_btn.setObjectName("MaxBtn")
        self.max_btn.setToolTip("Maximize / Restore")
        self.max_btn.clicked.connect(self._toggle_max_restore)
        layout.addWidget(self.max_btn)

        self.close_btn = QPushButton("✕", self)
        self.close_btn.setObjectName("CloseBtn")
        self.close_btn.setToolTip("Close")
        self.close_btn.clicked.connect(self._host_window.close)
        layout.addWidget(self.close_btn)

    def set_title(self, text: str) -> None:
        self.title_label.setText(text)

    def set_subtitle(self, text: str) -> None:
        pass

    def _toggle_max_restore(self) -> None:
        if self._host_window.isMaximized():
            self._host_window.showNormal()
            self.max_btn.setText("□")
        else:
            self._host_window.showMaximized()
            self.max_btn.setText("❐")

    def mousePressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self._host_window.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.buttons() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            if self._host_window.isMaximized():
                normal_geom = self._host_window.normalGeometry()
                self._host_window.showNormal()
                self.max_btn.setText("□")
                self._drag_pos = QPoint(int(normal_geom.width() * 0.5), 15)
            self._host_window.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self._drag_pos = None
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_max_restore()
            event.accept()


class FramelessContainer(QWidget):
    """Pure-black container with subtle outer border and multi-edge resize handles."""

    BORDER_WIDTH = 5

    def __init__(self, title_bar: CyberTitleBar, content_widget: QWidget, parent: QMainWindow) -> None:
        super().__init__(parent)
        self._host_window = parent
        self.title_bar = title_bar
        self.content_widget = content_widget
        self._resize_drag = False
        self._resize_edge = 0

        self.setObjectName("FramelessContainer")
        self.setStyleSheet("""
            QWidget#FramelessContainer {
                background-color: #000000;
                border: 1px solid rgba(255, 255, 255, 0.10);
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        layout.addWidget(self.title_bar)
        layout.addWidget(self.content_widget)

        self.setMouseTracking(True)
        self.title_bar.setMouseTracking(True)

    def mousePressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.button() == Qt.MouseButton.LeftButton:
            edge = self._detect_edge(event.position().toPoint())
            if edge != 0:
                self._resize_drag = True
                self._resize_edge = edge
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        pos = event.position().toPoint()
        if not self._resize_drag:
            edge = self._detect_edge(pos)
            self._update_cursor(edge)
        else:
            self._perform_resize(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self._resize_drag = False
        self._resize_edge = 0
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseReleaseEvent(event)

    def _detect_edge(self, pos: QPoint) -> int:
        if self._host_window.isMaximized():
            return 0
        w = self.width()
        h = self.height()
        b = self.BORDER_WIDTH
        edge = 0
        if pos.x() <= b:
            edge |= 1
        elif pos.x() >= w - b:
            edge |= 2
        if pos.y() <= b:
            edge |= 4
        elif pos.y() >= h - b:
            edge |= 8
        return edge

    def _update_cursor(self, edge: int) -> None:
        if edge in (1 | 4, 2 | 8):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edge in (2 | 4, 1 | 8):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif edge in (1, 2):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif edge in (4, 8):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _perform_resize(self, global_pos: QPoint) -> None:
        geom = self._host_window.geometry()
        min_w = self._host_window.minimumWidth()
        min_h = self._host_window.minimumHeight()

        new_x = geom.x()
        new_y = geom.y()
        new_w = geom.width()
        new_h = geom.height()

        if self._resize_edge & 1:
            diff = global_pos.x() - geom.x()
            if geom.width() - diff >= min_w:
                new_x += diff
                new_w -= diff
        elif self._resize_edge & 2:
            new_w = max(min_w, global_pos.x() - geom.x())

        if self._resize_edge & 4:
            diff = global_pos.y() - geom.y()
            if geom.height() - diff >= min_h:
                new_y += diff
                new_h -= diff
        elif self._resize_edge & 8:
            new_h = max(min_h, global_pos.y() - geom.y())

        self._host_window.setGeometry(new_x, new_y, new_w, new_h)
