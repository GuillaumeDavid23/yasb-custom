"""Sessions Claude Code : qui travaille, qui attend ta réponse ou ton autorisation.

Le libellé accepte {actives}, {travaille}, {attend}, {total}. Une notification Windows part
quand une session passe de « travaille » à « attend » (Claude a fini) ou à « autorisation ».
Une session inactive peut être reprise d'un clic (claude --continue dans son dossier WSL).
Un clic sur une session mène à elle : son onglet Windows Terminal, ou son fil sur claude.ai
pour une session pilotée à distance. Une session lancée depuis la racine des projets est
nommée d'après son fil (ou sa première demande) plutôt que d'après ce dossier.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
from typing import override

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.utils.tooltip import set_tooltip
from core.utils.traduction import brut
from core.utils.utilities import PopupWidget, ToastNotifier
from core.validation.widgets.yasb.claude_sessions import ClaudeSessionsConfig
from core.widgets.base import BaseWidget
from core.widgets.services.claude_sessions.scanner import (
    ATTEND,
    AUTORISATION,
    INACTIVE,
    TRAVAILLE,
    Session,
    _resumer,
    dossier_generique,
    scanner,
)
from core.widgets.services.claude_sessions.terminal import aller_a_l_onglet, lien_distant, ouvrir_lien
from settings import SCRIPT_PATH

_LIBELLES = {
    TRAVAILLE: "Travaille",
    ATTEND: "Attend ta réponse",
    AUTORISATION: "Attend ton autorisation",
    INACTIVE: "Inactive",
}


def _il_y_a(horodatage: float) -> str:
    s = int(time.time() - horodatage)
    if s < 60:
        return "à l'instant"
    if s < 3600:
        return f"il y a {s // 60} min"
    return f"il y a {s // 3600} h {(s % 3600) // 60:02d}"


class _Messager(QObject):
    resultat = pyqtSignal(list)


class ClaudeSessionsWidget(BaseWidget):
    validation_schema = ClaudeSessionsConfig

    def __init__(self, config: ClaudeSessionsConfig):
        super().__init__(int(config.update_interval * 1000), class_name=f"claude-sessions {config.class_name}")
        self.config = config
        self._show_alt_label = False
        self._sessions: list[Session] = []
        self._etats_precedents: dict[str, str] = {}
        self._premier_scan = True
        self._scan_en_cours = threading.Lock()
        self._messager = _Messager()
        self._messager.resultat.connect(self._sur_resultat)
        self._menu: PopupWidget | None = None
        self._icone = os.path.join(SCRIPT_PATH, "assets", "images", "app_transparent.png")

        self._init_container()
        self.build_widget_label(self.config.label, self.config.label_alt)
        self.register_callback("toggle_menu", self._basculer_menu)
        self.register_callback("toggle_label", self._basculer_libelle)
        self.register_callback("update_label", self._lancer_scan)
        self.callback_left = self.config.callbacks.on_left
        self.callback_right = self.config.callbacks.on_right
        self.callback_middle = self.config.callbacks.on_middle
        self.callback_timer = "update_label"

        self._mettre_a_jour_libelle()
        self.start_timer()
        self._lancer_scan()

    # ----- lecture en arrière-plan -----

    def _lancer_scan(self) -> None:
        if not self._scan_en_cours.acquire(blocking=False):
            return
        c = self.config

        def tache() -> None:
            try:
                sessions = scanner(c.window_minutes * 60, c.idle_minutes * 60, c.permission_seconds)
            except Exception as e:
                logging.warning("Sessions Claude : lecture impossible : %s", e)
                sessions = []
            finally:
                self._scan_en_cours.release()
            try:
                self._messager.resultat.emit(sessions)
            except RuntimeError:
                pass

        threading.Thread(target=tache, daemon=True, name="ClaudeSessions").start()

    def _sur_resultat(self, sessions: list[Session]) -> None:
        self._sessions = sessions
        if self.config.notifications and not self._premier_scan:
            self._notifier(sessions)
        self._etats_precedents = {s.id: s.etat for s in sessions}
        self._premier_scan = False
        self._mettre_a_jour_libelle()
        self._adapter_rythme()
        if self._menu is not None:
            try:
                if self._menu.isVisible():
                    self._remplir_menu()
            except RuntimeError:
                self._menu = None

    def _adapter_rythme(self) -> None:
        """Lecture rapide seulement quand une session vit ; sinon toutes les 30 s (moins de
        réveils de WSL et de lectures réseau sur \\\\wsl.localhost)."""
        actif = any(s.etat in (TRAVAILLE, AUTORISATION) for s in self._sessions)
        intervalle = self.config.update_interval * 1000 if actif else max(30_000, self.config.update_interval * 1000)
        if self.timer.interval() != intervalle:
            self.timer.setInterval(intervalle)

    def _notifier(self, sessions: list[Session]) -> None:
        for s in sessions:
            avant = self._etats_precedents.get(s.id)
            if avant != TRAVAILLE or s.etat not in (ATTEND, AUTORISATION):
                continue
            try:
                nom = _nom(s)
                titre = f"Claude a fini : {nom}" if s.etat == ATTEND else f"{nom} : autorisation demandée"
                ToastNotifier().show(self._icone, titre, s.extrait or _LIBELLES[s.etat])
            except Exception as e:
                logging.debug("Sessions Claude : notification impossible : %s", e)

    # ----- libellé -----

    def _compteurs(self) -> dict[str, int]:
        travaille = sum(1 for s in self._sessions if s.etat == TRAVAILLE)
        attend = sum(1 for s in self._sessions if s.etat in (ATTEND, AUTORISATION))
        return {
            "travaille": travaille,
            "attend": attend,
            "actives": travaille + attend,
            "total": len(self._sessions),
        }

    def _basculer_libelle(self) -> None:
        self._show_alt_label = not self._show_alt_label
        for w in self._widgets:
            w.setVisible(not self._show_alt_label)
        for w in self._widgets_alt:
            w.setVisible(self._show_alt_label)
        self._mettre_a_jour_libelle()

    def _mettre_a_jour_libelle(self) -> None:
        valeurs = self._compteurs()
        widgets = self._widgets_alt if self._show_alt_label else self._widgets
        contenu = self.config.label_alt if self._show_alt_label else self.config.label
        morceaux = [m for m in re.split("(<span.*?>.*?</span>)", contenu) if m.strip()]
        for i, morceau in enumerate(morceaux):
            if i >= len(widgets):
                break
            texte = re.sub(r"<span.*?>|</span>", "", morceau).strip() if "<span" in morceau else morceau
            for cle, valeur in valeurs.items():
                texte = texte.replace("{" + cle + "}", str(valeur))
            widgets[i].setText(texte)

        if any(s.etat == AUTORISATION for s in self._sessions):
            etat = "autorisation"
        elif valeurs["attend"]:
            etat = "attend"
        elif valeurs["travaille"]:
            etat = "travaille"
        else:
            etat = "vide"
        self._widget_container.setProperty("class", f"widget-container {etat}")
        self._widget_container.setStyleSheet(self._widget_container.styleSheet())
        if self.config.hide_when_empty:
            self.setVisible(bool(self._sessions))
        if self.config.tooltip:
            if not self._sessions:
                bulle = "Aucune session Claude Code récente"
            else:
                bulle = f"{valeurs['travaille']} en cours, {valeurs['attend']} en attente"
            set_tooltip(self._widget_container, bulle)

    # ----- fenêtre -----

    def _basculer_menu(self) -> None:
        if self._menu is not None:
            try:
                if self._menu.isVisible():
                    self._menu.hide()
                    self._menu = None
                    return
            except RuntimeError:
                pass
        self._ouvrir_menu()

    def _ouvrir_menu(self) -> None:
        m = self.config.menu
        self._menu = PopupWidget(self, m.blur, m.round_corners, m.round_corners_type, m.border_color)
        self._menu.setProperty("class", "claude-sessions-menu")
        layout = QVBoxLayout(self._menu)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._remplir_menu()
        self._menu.adjustSize()
        self._menu.setPosition(
            alignment=m.alignment,
            direction=m.direction,
            offset_left=m.offset_left,
            offset_top=m.offset_top,
        )
        self._menu.show()
        self._lancer_scan()

    def _remplir_menu(self) -> None:
        if self._menu is None:
            return
        layout = self._menu.layout()
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        entete = QFrame()
        entete.setProperty("class", "header")
        h = QHBoxLayout(entete)
        h.setContentsMargins(0, 0, 0, 0)
        titre = QLabel("Sessions Claude Code")
        titre.setProperty("class", "title")
        h.addWidget(titre)
        h.addStretch()
        c = self._compteurs()
        resume = QLabel(f"{c['actives']} active{'s' if c['actives'] > 1 else ''}")
        resume.setProperty("class", "summary")
        h.addWidget(resume)
        layout.addWidget(entete)

        if not self._sessions:
            vide = QLabel(f"Aucune session sur les {self.config.window_minutes // 60} dernières heures.")
            vide.setProperty("class", "empty")
            vide.setWordWrap(True)
            layout.addWidget(vide)
        for s in self._sessions[:12]:
            layout.addWidget(self._ligne(s))

        self._menu.adjustSize()

    def _ligne(self, s: Session) -> QWidget:
        ligne = _LigneSession(s, self)
        ligne.setProperty("class", f"session {s.etat}")
        v = QVBoxLayout(ligne)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        haut = QHBoxLayout()
        haut.setContentsMargins(0, 0, 0, 0)
        point = QLabel("●")
        point.setProperty("class", f"dot {s.etat}")
        haut.addWidget(point)
        # Nom raccourci pour ne pas passer sous l'étiquette d'état ; le nom complet est dans l'infobulle
        nom = QLabel(brut(_resumer(_nom(s), 30)))
        nom.setProperty("class", "name")
        haut.addWidget(nom)
        haut.addStretch()
        etat = QLabel(_LIBELLES.get(s.etat, s.etat))
        etat.setProperty("class", f"state {s.etat}")
        haut.addWidget(etat)
        v.addLayout(haut)

        bas = QHBoxLayout()
        bas.setContentsMargins(0, 0, 0, 0)
        details = QLabel(brut(f"{_il_y_a(s.derniere_activite)}{'  ·  ' + s.extrait if s.extrait else ''}"))
        details.setProperty("class", "details")
        details.setWordWrap(True)
        bas.addWidget(details, 1)
        if s.etat == INACTIVE and s.cwd.startswith("/"):
            bouton = QPushButton("Reprendre")
            bouton.setProperty("class", "resume")
            bouton.setCursor(Qt.CursorShape.PointingHandCursor)
            bouton.clicked.connect(lambda _=False, cwd=s.cwd: self._reprendre(cwd))
            bas.addWidget(bouton, 0, Qt.AlignmentFlag.AlignBottom)
        v.addLayout(bas)
        infos = [s.cwd] if s.cwd else []
        if s.titre:
            infos.insert(0, s.titre)
        if infos:
            set_tooltip(ligne, brut("\n".join(infos)))
        return ligne

    def _distro(self) -> str:
        if self.config.wsl_distro:
            return self.config.wsl_distro
        racine = os.environ.get("CLAUDE_CONFIG_DIR", "")
        m = re.match(r"^\\\\wsl(?:\.localhost|\$)\\([^\\]+)\\", racine, re.IGNORECASE)
        return m.group(1) if m else ""

    def _aller_a(self, s: Session) -> None:
        """Mène à la session : son fil sur claude.ai, sinon son onglet de terminal."""
        if s.distante:
            ouvrir_lien(lien_distant(s.chemin) or "https://claude.ai/code")
        elif not aller_a_l_onglet(s.projet, s.cwd):
            if s.etat == INACTIVE and s.cwd.startswith("/"):
                self._reprendre(s.cwd)
                return
            logging.info("Sessions Claude : aucun onglet de terminal trouvé pour %s", s.projet)
            return
        if self._menu is not None:
            try:
                self._menu.hide()
            except RuntimeError:
                pass
            self._menu = None

    def _reprendre(self, cwd: str) -> None:
        """Rouvre la dernière conversation du projet dans un nouvel onglet Windows Terminal."""
        distro = self._distro()
        wsl = (
            ["wsl.exe"]
            + (["-d", distro] if distro else [])
            # Pas de « ; » : wt.exe le prend pour un séparateur de commandes.
            + ["--cd", cwd, "--", "bash", "-lic", "claude --continue && exec bash || exec bash"]
        )
        try:
            subprocess.Popen(
                ["wt.exe", "-w", "0", "new-tab", "--title", os.path.basename(cwd), "--suppressApplicationTitle"] + wsl,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            subprocess.Popen(wsl, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        if self._menu is not None:
            self._menu.hide()


class _LigneSession(QFrame):
    """Ligne cliquable : un clic mène à la session (onglet de terminal ou fil claude.ai)."""

    def __init__(self, session: Session, parent_widget: ClaudeSessionsWidget):
        super().__init__()
        self._session = session
        self._parent_widget = parent_widget
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @override
    def mouseReleaseEvent(self, a0: QMouseEvent | None) -> None:
        if a0 is None or a0.button() != Qt.MouseButton.LeftButton:
            return
        self._parent_widget._aller_a(self._session)


def _nom(s: Session) -> str:
    """Nom affiché : le fil quand la session tourne depuis un dossier qui ne dit rien du projet."""
    if s.titre and (not s.cwd or dossier_generique(s.cwd)):
        return s.titre
    return s.projet
