import logging
import os
import subprocess
from typing import override

from PyQt6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QSize, Qt, pyqtProperty
from PyQt6.QtGui import QEnterEvent, QMouseEvent, QPainter, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QWidget

from core.utils.tooltip import set_tooltip
from core.utils.win32.system_function import function_map
from core.validation.widgets.yasb.applications import ApplicationsWidgetConfig
from core.widgets.base import BaseWidget


class ApplicationsWidget(BaseWidget):
    validation_schema = ApplicationsWidgetConfig

    def __init__(self, config: ApplicationsWidgetConfig):
        super().__init__(class_name=f"apps-widget {config.class_name}")
        self.config = config

        self._labels: list[ClickableLabel] = []

        # Construct container
        self._init_container()
        self._update_label()

    def _update_label(self):
        for app_data in self.config.app_list:
            if app_data.icon and app_data.launch:
                # Create a container widget for each label
                label_container = QWidget()
                label_layout = QHBoxLayout(label_container)
                label_layout.setContentsMargins(0, 0, 0, 0)
                label_layout.setSpacing(0)

                # Create the label
                label = ClickableLabel(self)
                label.setProperty("class", "label")

                app_name = app_data.name
                if app_name and self.config.tooltip:
                    set_tooltip(label, app_name, 0)

                # Set icon
                icon = app_data.icon
                if os.path.isfile(icon) and self.config.hover_zoom > 1.0:
                    label.set_dock_icon(QPixmap(icon), self.config.image_icon_size, self.config.hover_zoom)
                elif os.path.isfile(icon):
                    pixmap = QPixmap(icon).scaled(
                        self.config.image_icon_size,
                        self.config.image_icon_size,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    label.setPixmap(pixmap)
                else:
                    label.setText(icon)

                label.data = app_data.launch
                label.container = label_container  # Store reference to container

                # Add label to its container
                label_layout.addWidget(label)

                # Add container to main layout
                self._widget_container_layout.addWidget(label_container)
                self._labels.append(label)

    def survol(self, label: ClickableLabel | None) -> None:
        """Effet dock macOS : l'icône survolée grossit, ses voisines un peu, les autres reviennent."""
        zoom = self.config.hover_zoom
        if zoom <= 1.0:
            return
        index = self._labels.index(label) if label in self._labels else -1
        for i, lab in enumerate(self._labels):
            distance = abs(i - index) if index >= 0 else 99
            echelle = zoom if distance == 0 else 1.0 + (zoom - 1.0) * 0.4 if distance == 1 else 1.0
            lab.animer_echelle(echelle)

    def execute_code(self, data: str):
        try:
            if data in function_map:
                function_map[data]()
            else:
                try:
                    cmd_args: str | list[str] = data
                    if not any(param in data for param in ["-new-tab", "-new-window", "-private-window"]):
                        cmd_args = data.split()
                    subprocess.Popen(cmd_args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=True)
                except Exception as e:
                    logging.error("Error starting app: %s", e)
        except Exception as e:
            logging.error('Exception occurred: %s "%s"', e, data)


class ClickableLabel(QLabel):
    def __init__(self, parent: ApplicationsWidget | None = None):
        super().__init__(parent)
        self.parent_widget = parent
        self.data: str | None = None
        self.container: QWidget | None = None
        # Mode dock (hover_zoom > 1) : icône dessinée à la main, ancrée en bas, mise à l'échelle animée
        self._source: QPixmap | None = None
        self._taille = 0
        self._echelle = 1.0
        self._saut = 0.0
        self._anim_echelle: QPropertyAnimation | None = None
        self._anim_saut: QPropertyAnimation | None = None

    def set_dock_icon(self, pixmap: QPixmap, taille: int, zoom: float) -> None:
        dpr = self.devicePixelRatioF() or 1.0
        cote = int(taille * zoom * dpr * 2)
        self._source = pixmap.scaled(
            cote, cote, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self._taille = taille
        # Emplacement fixe : l'icône grossit vers le haut sans faire bouger le dock
        self.setFixedSize(QSize(int(taille * (1 + (zoom - 1) * 0.55)) + 6, int(taille * zoom) + 8))
        self._anim_echelle = QPropertyAnimation(self, b"echelle", self)
        self._anim_echelle.setDuration(140)
        self._anim_echelle.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_saut = QPropertyAnimation(self, b"saut", self)
        self._anim_saut.setDuration(520)
        self._anim_saut.setKeyValueAt(0.0, 0.0)
        self._anim_saut.setKeyValueAt(0.35, 1.0)
        self._anim_saut.setKeyValueAt(0.7, 0.0)
        self._anim_saut.setKeyValueAt(0.85, 0.3)
        self._anim_saut.setKeyValueAt(1.0, 0.0)

    def _get_echelle(self) -> float:
        return self._echelle

    def _set_echelle(self, v: float) -> None:
        self._echelle = v
        self.update()

    echelle = pyqtProperty(float, fget=_get_echelle, fset=_set_echelle)

    def _get_saut(self) -> float:
        return self._saut

    def _set_saut(self, v: float) -> None:
        self._saut = v
        self.update()

    saut = pyqtProperty(float, fget=_get_saut, fset=_set_saut)

    def animer_echelle(self, cible: float) -> None:
        if self._anim_echelle is None:
            return
        self._anim_echelle.stop()
        self._anim_echelle.setStartValue(self._echelle)
        self._anim_echelle.setEndValue(cible)
        self._anim_echelle.start()

    @override
    def paintEvent(self, a0) -> None:
        if self._source is None:
            super().paintEvent(a0)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        cote = self._taille * self._echelle
        x = (self.width() - cote) / 2
        y = self.height() - cote - 4 - self._saut * self._taille * 0.35
        p.drawPixmap(QPointF(x, y), self._pixmap_a(cote))
        p.end()

    def _pixmap_a(self, cote: float) -> QPixmap:
        dpr = self.devicePixelRatioF() or 1.0
        assert self._source is not None
        pm = self._source.scaled(
            max(1, int(cote * dpr)),
            max(1, int(cote * dpr)),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pm.setDevicePixelRatio(dpr)
        return pm

    @override
    def enterEvent(self, event: QEnterEvent | None) -> None:
        if self.parent_widget is not None:
            self.parent_widget.survol(self)
        super().enterEvent(event)

    @override
    def leaveEvent(self, a0) -> None:
        if self.parent_widget is not None:
            self.parent_widget.survol(None)
        super().leaveEvent(a0)

    @override
    def mousePressEvent(self, ev: QMouseEvent | None) -> None:
        if ev is not None:
            ev.accept()

    @override
    def mouseReleaseEvent(self, ev: QMouseEvent | None) -> None:
        if ev is None:
            return
        if ev.button() == Qt.MouseButton.LeftButton and self.data and self.parent_widget:
            if self._anim_saut is not None:
                self._anim_saut.stop()
                self._anim_saut.start()
            self.parent_widget.execute_code(self.data)
        ev.accept()
