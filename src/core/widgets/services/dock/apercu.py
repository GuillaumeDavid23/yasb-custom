"""Aperçu des fenêtres ouvertes au survol d'une icône du dock.

Reprend les miniatures en direct de la barre des tâches (TaskbarThumbnailManager) : une
miniature par fenêtre, un clic l'affiche, la croix la ferme. ApercuDock joue pour ce composant
le rôle que tient le widget de la barre des tâches.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QWidget

from core.utils.tooltip import TooltipEventFilter

if TYPE_CHECKING:
    from core.validation.widgets.yasb.applications import ApercuConfig
    from core.widgets.services.taskbar.thumbnail import TaskbarThumbnailManager
    from core.widgets.services.taskbar.window_manager import TaskbarWindowManager
    from core.widgets.yasb.applications import ApplicationsWidget, ClickableLabel

# D'une icône à sa voisine, aperçu déjà ouvert : le suivant arrive plus vite
_DELAI_VOISINE_MS = 120
_DELAI_SORTIE_MS = 200


class ApercuDock(QWidget):
    """Widget invisible, enfant du dock : parent des miniatures et relais vers le dock."""

    def __init__(self, dock: ApplicationsWidget, config: ApercuConfig):
        super().__init__(dock)
        self.hide()
        self._dock = dock
        self._config = config
        self._survolee: ClickableLabel | None = None
        self._ancre: ClickableLabel | None = None
        self._gestionnaire: TaskbarThumbnailManager | None = None
        # Attendus par TaskbarThumbnailManager
        self.task_manager: TaskbarWindowManager | None = None
        self.window_buttons: dict[int, tuple[str | None, QPixmap | None, int, str]] = {}

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._montrer)
        self._timer_sortie = QTimer(self)
        self._timer_sortie.setSingleShot(True)
        self._timer_sortie.setInterval(_DELAI_SORTIE_MS)
        self._timer_sortie.timeout.connect(self._verifier_sortie)

    # ----- attendu par TaskbarThumbnailManager -----

    def get_container_class(self, _hwnd: int) -> str:
        return ""

    def bring_to_foreground(self, hwnd: int) -> None:
        self._dock.montrer_fenetre(hwnd)

    # ----- survol des icônes -----

    def _ouvert(self) -> bool:
        popup = self._gestionnaire.preview_popup if self._gestionnaire is not None else None
        return popup is not None and popup.isVisible()

    def entrer(self, label: ClickableLabel) -> None:
        self._survolee = label
        self._timer_sortie.stop()
        ouvert = self._ouvert()
        if ouvert and self._ancre is label and self._gestionnaire is not None:
            self._timer.stop()
            if self._gestionnaire.preview_popup is not None:
                self._gestionnaire.preview_popup.cancel_hide()
            return
        if not self._dock.fenetres_de(label):
            self.fermer()
            return
        self._timer.start(min(_DELAI_VOISINE_MS, self._config.delay) if ouvert else self._config.delay)

    def sortir(self) -> None:
        self._survolee = None
        self._timer.stop()
        if self._ouvert():
            self._timer_sortie.start()

    def fermer(self) -> None:
        self._timer.stop()
        self._timer_sortie.stop()
        self._ancre = None
        if self._gestionnaire is not None:
            self._gestionnaire.hide_preview()

    def _verifier_sortie(self) -> None:
        """La souris a quitté l'icône : l'aperçu reste tant qu'elle est dessus ou qu'elle y va."""
        if self._survolee is not None or not self._ouvert():
            return
        from PyQt6.QtGui import QCursor

        popup = self._gestionnaire.preview_popup if self._gestionnaire is not None else None
        dock_visible = self._ancre is not None and self._ancre.isVisible()
        if popup is not None and dock_visible and popup.keeps_hover(QCursor.pos()):
            self._timer_sortie.start()
            return
        self.fermer()

    def _montrer(self) -> None:
        label = self._survolee
        if label is None or not label.isVisible():
            return
        hwnds = self._dock.fenetres_de(label)
        if not hwnds:
            self.fermer()
            return
        gestionnaire = self._gestionnaire
        if gestionnaire is None:
            try:
                from core.widgets.services.taskbar.thumbnail import TaskbarThumbnailManager
                from core.widgets.services.taskbar.window_manager import get_shared_task_manager
            except Exception as e:
                logging.error("Dock : aperçus indisponibles : %s", e)
                return
            c = self._config
            self.task_manager = get_shared_task_manager()
            gestionnaire = TaskbarThumbnailManager(self, c.width, c.padding, c.margin, c.blur, c.peek)
            self._gestionnaire = gestionnaire
        # Le nom de l'appli laisse la place à l'aperçu, qui porte le titre de chaque fenêtre
        infobulle = getattr(label, "_tooltip_filter", None)
        if isinstance(infobulle, TooltipEventFilter):
            infobulle.cleanup()
        fenetres = self.task_manager.get_windows() if self.task_manager is not None else {}
        icone = label.image()
        self.window_buttons = {h: (fenetres[h].title if h in fenetres else None, icone, h, "") for h in hwnds}
        self._ancre = label
        gestionnaire.show_preview_for_hwnds(hwnds, label)
