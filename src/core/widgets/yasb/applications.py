import json
import logging
import os
import subprocess
from functools import partial
from typing import Any, override

from PyQt6.QtCore import QEasingCurve, QMimeData, QPoint, QPointF, QPropertyAnimation, QSize, Qt, QTimer, pyqtProperty
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QDrag,
    QDragEnterEvent,
    QDropEvent,
    QEnterEvent,
    QMouseEvent,
    QPainter,
    QPixmap,
    QShowEvent,
)
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMenu, QWidget

from core.utils.tooltip import set_tooltip
from core.utils.win32.system_function import function_map
from core.validation.widgets.yasb.applications import ApplicationsWidgetConfig
from core.widgets.base import BaseWidget
from core.widgets.services.dock.apercu import ApercuDock
from core.widgets.services.dock.epingles import (
    Correspondance,
    cache_aumid,
    correspond,
    correspondance_pour,
    fenetre_valide,
    registre,
)
from settings import DEFAULT_CONFIG_DIRECTORY

_MIME = "application/x-yasb-dock"
# Ordre et icônes retirées, par widget : modifiés depuis le dock lui-même (glisser, clic droit)
_FICHIER_DOCK = os.path.join(DEFAULT_CONFIG_DIRECTORY, "dock.json")


def _lire_preferences() -> dict:
    try:
        with open(_FICHIER_DOCK, encoding="utf-8") as f:
            return json.load(f)
    except OSError, ValueError:
        return {}


def _ecrire_preferences(prefs: dict) -> None:
    try:
        with open(_FICHIER_DOCK, "w", encoding="utf-8") as f:
            json.dump(prefs, f, ensure_ascii=False, indent=2)
    except OSError as e:
        logging.warning("Dock : préférences non enregistrées : %s", e)


class ApplicationsWidget(BaseWidget):
    validation_schema = ApplicationsWidgetConfig

    def __init__(self, config: ApplicationsWidgetConfig):
        super().__init__(class_name=f"apps-widget {config.class_name}")
        self.config = config

        self._labels: list[ClickableLabel] = []
        # Glisser-déposer en direct : ordre de départ (pour annuler), animations de
        # glissement en cours et centre final de chaque icône (sans l'animation)
        self._ordre_initial: list[ClickableLabel] | None = None
        self._anims_place: dict[QWidget, QPropertyAnimation] = {}
        self._centres: dict[ClickableLabel, int] = {}
        # Fenêtres ouvertes de chaque icône, la plus récemment active en premier
        self._fenetres: dict[ClickableLabel, list[int]] = {}
        self._suivi_fenetres = False
        self.apercu: ApercuDock | None = None

        # Construct container
        self._init_container()
        self._update_label()
        if self.config.show_running:
            # La barre des tâches n'affiche plus ces applis : le dock les remplace
            self._declarer()
            if config.preview.enabled:
                self.apercu = ApercuDock(self, config.preview)
        self.setAcceptDrops(True)
        # widget_name est connu après la construction : préférences appliquées juste après
        QTimer.singleShot(0, self._appliquer_preferences)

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
                label.nom = app_data.name or app_data.launch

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
                label.correspondance = correspondance_pour(app_data.launch, app_data.process, app_data.name)
                label.container = label_container  # Store reference to container

                # Add label to its container
                label_layout.addWidget(label)

                # Add container to main layout
                self._widget_container_layout.addWidget(label_container)
                self._labels.append(label)

    # ----- ordre et icônes retirées (dock.json) -----

    def _cle(self) -> str:
        return self.widget_name or "|".join(lab.nom for lab in self._labels)

    def _appliquer_preferences(self) -> None:
        prefs = _lire_preferences().get(self._cle(), {})
        ordre = prefs.get("ordre", [])
        retires = set(prefs.get("retires", []))
        if ordre:
            rang = {nom: i for i, nom in enumerate(ordre)}
            self._labels.sort(key=lambda lab: rang.get(lab.nom, len(rang)))
        self._replacer()
        for lab in self._labels:
            if lab.container is not None:
                lab.container.setVisible(lab.nom not in retires)

        self._reclasser()

    def _declarer(self) -> None:
        """Annonce les icônes visibles à la barre des tâches. Une appli retirée du dock n'en fait
        plus partie : ses fenêtres doivent réapparaître dans la barre des tâches."""
        registre().declarer(self, [lab.correspondance for lab in self._visibles()])

    def _reclasser(self) -> None:
        """Icônes retirées ou réaffichées : le dock et la barre des tâches se partagent de nouveau
        les fenêtres ouvertes."""
        if not self.config.show_running:
            return
        if self._suivi_fenetres:
            from core.widgets.services.taskbar.window_manager import get_shared_task_manager

            self._fenetres.clear()
            for lab in self._labels:
                lab.set_ouverte(False)
            for hwnd, fenetre in list(get_shared_task_manager().get_windows().items()):
                self._on_window_added(hwnd, fenetre.as_dict())
        self._declarer()

    def _enregistrer(self) -> None:
        prefs = _lire_preferences()
        entree = prefs.setdefault(self._cle(), {})
        entree["ordre"] = [lab.nom for lab in self._labels]
        entree["retires"] = [lab.nom for lab in self._labels if lab.container is not None and lab.container.isHidden()]
        _ecrire_preferences(prefs)

    def _replacer(self) -> None:
        for lab in self._labels:
            if lab.container is not None:
                self._widget_container_layout.removeWidget(lab.container)
        for lab in self._labels:
            if lab.container is not None:
                self._widget_container_layout.addWidget(lab.container)

    def deplacer(self, label: ClickableLabel, index: int) -> None:
        if label not in self._labels:
            return
        self._labels.remove(label)
        self._labels.insert(max(0, min(index, len(self._labels))), label)
        self._replacer()
        self._enregistrer()

    def retirer(self, label: ClickableLabel) -> None:
        if label.container is not None:
            label.container.setVisible(False)
        self.survol(None)
        self._enregistrer()
        self._reclasser()

    def tout_reafficher(self) -> None:
        for lab in self._labels:
            if lab.container is not None:
                lab.container.setVisible(True)
        self._enregistrer()
        self._reclasser()

    def nb_retires(self) -> int:
        return sum(1 for lab in self._labels if lab.container is not None and lab.container.isHidden())

    # ----- glisser-déposer -----

    def _visibles(self) -> list[ClickableLabel]:
        return [lab for lab in self._labels if lab.container is not None and not lab.container.isHidden()]

    def _noter_centres(self) -> None:
        self._centres = {
            lab: lab.container.mapTo(self, QPoint(lab.container.width() // 2, 0)).x()
            for lab in self._visibles()
            if lab.container is not None
        }

    def _reordonner_anime(self, ordre: list[ClickableLabel]) -> None:
        """Applique un nouvel ordre : chaque icône glisse de sa place actuelle vers la nouvelle."""
        if ordre == self._labels:
            return
        visibles = self._visibles()
        # place affichée en ce moment (y compris au milieu d'un glissement)
        avant = {lab: lab.container.pos() for lab in visibles if lab.container is not None}
        for anim in self._anims_place.values():
            anim.stop()
        self._labels = ordre
        self._replacer()
        self._widget_container_layout.activate()
        self._noter_centres()
        for lab in visibles:
            conteneur = lab.container
            if conteneur is None:
                continue
            depart, arrivee = avant[lab], conteneur.pos()
            if depart == arrivee:
                continue
            anim = self._anims_place.get(conteneur)
            if anim is None:
                anim = QPropertyAnimation(conteneur, b"pos", self)
                anim.setDuration(220)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                self._anims_place[conteneur] = anim
            conteneur.move(depart)
            anim.setStartValue(depart)
            anim.setEndValue(arrivee)
            anim.start()

    def _source_valide(self, evenement) -> ClickableLabel | None:
        if evenement is None:
            return None
        source = evenement.source()
        if isinstance(source, ClickableLabel) and source in self._labels:
            return source
        return None

    @override
    def dragEnterEvent(self, a0: QDragEnterEvent | None) -> None:
        if a0 is None:
            return
        source = self._source_valide(a0)
        if source is None or a0.mimeData() is None or not a0.mimeData().hasFormat(_MIME):
            a0.ignore()
            return
        if self._ordre_initial is None:
            self._ordre_initial = list(self._labels)
            self._noter_centres()
        a0.acceptProposedAction()

    @override
    def dragMoveEvent(self, a0) -> None:
        source = self._source_valide(a0)
        if source is None:
            return
        a0.acceptProposedAction()
        # Les autres icônes s'écartent en direct pour laisser la place sous le curseur
        x = int(a0.position().x())
        autres = [lab for lab in self._visibles() if lab is not source]
        rang = sum(1 for lab in autres if self._centres.get(lab, 0) < x)
        ordre = [lab for lab in self._labels if lab is not source]
        if rang < len(autres):
            ordre.insert(ordre.index(autres[rang]), source)
        else:
            ordre.append(source)
        self._reordonner_anime(ordre)

    @override
    def dragLeaveEvent(self, a0) -> None:
        # Hors du dock : chaque icône revient à sa place de départ
        self.annuler_glisser()

    @override
    def dropEvent(self, a0: QDropEvent | None) -> None:
        if a0 is None:
            return
        if self._source_valide(a0) is None:
            a0.ignore()
            return
        # L'ordre est déjà en place depuis le survol : il ne reste qu'à l'enregistrer
        self._ordre_initial = None
        self._enregistrer()
        a0.acceptProposedAction()

    def annuler_glisser(self) -> None:
        if self._ordre_initial is not None:
            self._reordonner_anime(self._ordre_initial)

    def fin_glisser(self) -> None:
        self.annuler_glisser()
        self._ordre_initial = None

    # ----- effet dock -----

    def survol(self, label: ClickableLabel | None) -> None:
        """Effet dock macOS : l'icône survolée grossit, ses voisines un peu, les autres reviennent."""
        zoom = self.config.hover_zoom
        if zoom <= 1.0:
            return
        visibles = [lab for lab in self._labels if lab.container is None or lab.container.isVisible()]
        index = visibles.index(label) if label in visibles else -1
        for i, lab in enumerate(visibles):
            distance = abs(i - index) if index >= 0 else 99
            echelle = zoom if distance == 0 else 1.0 + (zoom - 1.0) * 0.4 if distance == 1 else 1.0
            lab.animer_echelle(echelle)

    # ----- applis ouvertes -----

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:
        super().showEvent(a0)
        if self.config.show_running and not self._suivi_fenetres:
            self._suivi_fenetres = True
            try:
                from core.widgets.services.taskbar.window_manager import connect_taskbar

                # Même suivi des fenêtres que la barre des tâches (partagé, démarré une fois)
                connect_taskbar(self)
            except Exception as e:
                logging.error("Dock : suivi des fenêtres impossible : %s", e)

    def _label_de(self, hwnd: int, window_data: dict[str, Any]) -> ClickableLabel | None:
        if not fenetre_valide(window_data):
            return None
        for lab in self._visibles():
            if correspond(hwnd, window_data, lab.correspondance):
                return lab
        return None

    def _oublier_fenetre(self, hwnd: int) -> None:
        for lab, hwnds in self._fenetres.items():
            if hwnd in hwnds:
                hwnds.remove(hwnd)
                lab.set_ouverte(bool(hwnds))

    def _on_window_added(self, hwnd: int, window_data: dict[str, Any]) -> None:
        lab = self._label_de(hwnd, window_data)
        if lab is None:
            return
        hwnds = self._fenetres.setdefault(lab, [])
        if hwnd not in hwnds:
            hwnds.insert(0, hwnd) if window_data.get("is_active") else hwnds.append(hwnd)
        lab.set_ouverte(True)

    def _on_window_removed(self, hwnd: int, window_data: dict[str, Any]) -> None:
        self._oublier_fenetre(hwnd)
        cache_aumid.oublier(hwnd)

    def _on_window_updated(self, hwnd: int, window_data: dict[str, Any]) -> None:
        lab = self._label_de(hwnd, window_data)
        if lab is None or hwnd not in self._fenetres.get(lab, []):
            self._oublier_fenetre(hwnd)
            if lab is not None:
                self._on_window_added(hwnd, window_data)
            return
        if window_data.get("is_active"):
            hwnds = self._fenetres[lab]
            hwnds.remove(hwnd)
            hwnds.insert(0, hwnd)

    def fenetres_de(self, label: ClickableLabel) -> list[int]:
        from core.utils.win32.bindings.user32 import IsWindow

        hwnds = [h for h in self._fenetres.get(label, []) if IsWindow(h)]
        self._fenetres[label] = hwnds
        label.set_ouverte(bool(hwnds))
        return hwnds

    def activer(self, label: ClickableLabel) -> bool:
        """Clic sur une appli ouverte : ramène sa fenêtre (ou passe à la suivante,
        ou la réduit si c'est déjà la seule au premier plan). Faux si rien n'est ouvert."""
        hwnds = self.fenetres_de(label)
        if not hwnds:
            return False
        from core.utils.win32.bindings.user32 import GetForegroundWindow
        from core.utils.win32.window_actions import (
            can_minimize,
            minimize_window,
            resolve_base_and_focus,
        )

        try:
            premier_plan = resolve_base_and_focus(GetForegroundWindow())[0]
        except Exception:
            premier_plan = GetForegroundWindow()
        if premier_plan in hwnds:
            if len(hwnds) == 1:
                if can_minimize(premier_plan):
                    minimize_window(premier_plan)
                return True
            # Ordre fixe pour le tour des fenêtres (l'ordre « récent » change à chaque clic)
            tour = sorted(hwnds)
            cible = tour[(tour.index(premier_plan) + 1) % len(tour)]
        else:
            cible = hwnds[0]
        self.montrer_fenetre(cible)
        return True

    @staticmethod
    def montrer_fenetre(hwnd: int) -> None:
        from core.utils.win32.bindings.user32 import IsIconic
        from core.utils.win32.window_actions import resolve_base_and_focus, restore_window, set_foreground, show_window

        try:
            base, focus = resolve_base_and_focus(hwnd)
            if IsIconic(base):
                restore_window(base)
            else:
                show_window(base)
            set_foreground(focus or base)
        except Exception as e:
            logging.debug("Dock : fenêtre %s non affichée : %s", hwnd, e)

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
        self.nom = ""
        self.container: QWidget | None = None
        self.correspondance = Correspondance()
        self._ouverte = False
        self._appui: QPoint | None = None
        # Mode dock (hover_zoom > 1) : icône dessinée à la main, centrée, mise à l'échelle animée
        self._source: QPixmap | None = None
        self._taille = 0
        self._echelle = 1.0
        self._saut = 0.0
        self._anim_echelle: QPropertyAnimation | None = None
        self._anim_saut: QPropertyAnimation | None = None
        # Pendant le glisser, l'icône quitte sa place : seul un emplacement vide reste
        self._en_vol = False

    def set_dock_icon(self, pixmap: QPixmap, taille: int, zoom: float) -> None:
        dpr = self.devicePixelRatioF() or 1.0
        cote = int(taille * zoom * dpr * 2)
        self._source = pixmap.scaled(
            cote, cote, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self._taille = taille
        # Emplacement fixe : l'icône grossit autour de son centre sans faire bouger le dock
        self.setFixedSize(QSize(int(taille * (1 + (zoom - 1) * 0.55)) + 6, int(taille * zoom) + 4))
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

    def image(self) -> QPixmap | None:
        """Image de l'icône, pour l'aperçu des fenêtres ; rien quand c'est un glyphe."""
        pm = self._source if self._source is not None else self.pixmap()
        return None if pm.isNull() else pm

    def set_ouverte(self, ouverte: bool) -> None:
        if ouverte != self._ouverte:
            self._ouverte = ouverte
            self.update()

    def _dessiner_point(self) -> None:
        """Point sous l'icône d'une appli ouverte, de la couleur du texte de la barre."""
        if not self._ouverte or self._en_vol:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        couleur = QColor(self.palette().color(self.foregroundRole()))
        couleur.setAlphaF(0.85)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(couleur)
        taille = self._taille or self.config_taille()
        d = max(3.0, taille * 0.12)
        p.drawEllipse(QPointF(self.width() / 2, self.height() - d / 2 - 0.5), d / 2, d / 2)
        p.end()

    def config_taille(self) -> int:
        pm = self.pixmap()
        return 16 if pm.isNull() else pm.height()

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
        if self._en_vol:
            return
        if self._source is None:
            super().paintEvent(a0)
            self._dessiner_point()
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        cote = self._taille * self._echelle
        x = (self.width() - cote) / 2
        y = (self.height() - cote) / 2 - self._saut * self._taille * 0.3
        p.drawPixmap(QPointF(x, y), self._pixmap_a(cote))
        p.end()
        self._dessiner_point()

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
            if self.parent_widget.apercu is not None:
                self.parent_widget.apercu.entrer(self)
        super().enterEvent(event)

    @override
    def leaveEvent(self, a0) -> None:
        if self.parent_widget is not None:
            self.parent_widget.survol(None)
            if self.parent_widget.apercu is not None:
                self.parent_widget.apercu.sortir()
        super().leaveEvent(a0)

    @override
    def mousePressEvent(self, ev: QMouseEvent | None) -> None:
        # Clic, glisser ou menu : l'aperçu laisse la place
        if self.parent_widget is not None and self.parent_widget.apercu is not None:
            self.parent_widget.apercu.fermer()
        if ev is not None:
            if ev.button() == Qt.MouseButton.LeftButton:
                self._appui = ev.position().toPoint()
            ev.accept()

    @override
    def mouseMoveEvent(self, ev: QMouseEvent | None) -> None:
        if ev is None or self._appui is None or not (ev.buttons() & Qt.MouseButton.LeftButton):
            return
        if (ev.position().toPoint() - self._appui).manhattanLength() < QApplication.startDragDistance():
            return
        self._appui = None
        if self.parent_widget is not None:
            self.parent_widget.survol(None)
        mime = QMimeData()
        mime.setData(_MIME, self.nom.encode("utf-8"))
        glisser = QDrag(self)
        glisser.setMimeData(mime)
        if self._source is not None:
            image = self._pixmap_a(self._taille * 1.1)
            glisser.setPixmap(image)
            glisser.setHotSpot(QPoint(image.width() // 2, image.height() // 2))
        elif self.pixmap() is not None and not self.pixmap().isNull():
            glisser.setPixmap(self.pixmap())
        self._en_vol = True
        self.update()
        try:
            glisser.exec(Qt.DropAction.MoveAction)
        finally:
            self._en_vol = False
            if self.parent_widget is not None:
                # Lâcher hors du dock ou Échap : retour à l'ordre de départ
                self.parent_widget.fin_glisser()
            if self._anim_echelle is not None:
                # L'icône se pose dans son emplacement avec un petit rebond
                self._echelle = 0.6
                self._anim_echelle.setEasingCurve(QEasingCurve.Type.OutBack)
                self.animer_echelle(1.0)
                QTimer.singleShot(
                    self._anim_echelle.duration() + 20,
                    lambda: self._anim_echelle and self._anim_echelle.setEasingCurve(QEasingCurve.Type.OutCubic),
                )
            self.update()

    @override
    def mouseReleaseEvent(self, ev: QMouseEvent | None) -> None:
        if ev is None:
            return
        appui, self._appui = self._appui, None
        if ev.button() == Qt.MouseButton.LeftButton and appui is not None and self.data and self.parent_widget:
            if self.parent_widget.config.show_running and self.parent_widget.activer(self):
                ev.accept()
                return
            if self._anim_saut is not None:
                self._anim_saut.stop()
                self._anim_saut.start()
            self.parent_widget.execute_code(self.data)
        elif ev.button() == Qt.MouseButton.RightButton:
            self._menu()
        ev.accept()

    @override
    def contextMenuEvent(self, ev) -> None:
        # le menu du dock remplace celui de la barre
        if ev is not None:
            ev.accept()

    def _menu(self) -> None:
        dock = self.parent_widget
        if dock is None:
            return
        menu = QMenu(self.window())
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.setProperty("class", "context-menu")
        titre = menu.addAction(self.nom)
        titre.setEnabled(False)
        menu.addSeparator()
        fenetres = dock.fenetres_de(self) if dock.config.show_running else []
        if fenetres:
            from core.utils.win32.bindings.user32 import GetWindowText
            from core.utils.win32.window_actions import close_application

            for hwnd in fenetres[:8]:
                try:
                    titre_fenetre = GetWindowText(hwnd) or self.nom
                except Exception:
                    titre_fenetre = self.nom
                if len(titre_fenetre) > 50:
                    titre_fenetre = titre_fenetre[:49] + "…"
                menu.addAction(titre_fenetre, partial(dock.montrer_fenetre, hwnd))
            menu.addSeparator()
            if self.data:
                menu.addAction("Nouvelle fenêtre", lambda: dock.execute_code(self.data or ""))
            texte_fermer = "Fermer la fenêtre" if len(fenetres) == 1 else f"Fermer les {len(fenetres)} fenêtres"
            menu.addAction(texte_fermer, lambda: [close_application(h) for h in fenetres])
        elif self.data:
            menu.addAction("Ouvrir", lambda: dock.execute_code(self.data or ""))
        i = dock._labels.index(self) if self in dock._labels else -1
        if i > 0:
            menu.addAction("Déplacer à gauche", lambda: dock.deplacer(self, i - 1))
        if 0 <= i < len(dock._labels) - 1:
            menu.addAction("Déplacer à droite", lambda: dock.deplacer(self, i + 1))
        menu.addSeparator()
        menu.addAction("Retirer du dock", lambda: dock.retirer(self))
        if dock.nb_retires():
            menu.addAction(f"Réafficher les icônes retirées ({dock.nb_retires()})", dock.tout_reafficher)
        # popup + activateWindow : le menu se ferme quand on clique ailleurs (même méthode
        # que le menu des applis ouvertes de YASB)
        menu.popup(QCursor.pos())
        menu.activateWindow()
