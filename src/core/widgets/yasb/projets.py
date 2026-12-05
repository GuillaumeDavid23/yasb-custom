"""Projets WSL dans la barre : recherche instantanée, branche git, favoris, et ouverture
dans Claude Code, VS Code, PhpStorm ou l'Explorateur.

Remplace les dizaines de profils « Projet (Claude) » de Windows Terminal. Le dossier des
projets n'est lu qu'à l'ouverture de la fenêtre (WSL n'est pas réveillé pour rien).
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from functools import partial

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.utils.utilities import PopupWidget
from core.validation.widgets.yasb.projets import ProjetsConfig
from core.widgets.base import BaseWidget
from settings import DEFAULT_CONFIG_DIRECTORY

_PAS_DE_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_FICHIER_FAVORIS = os.path.join(DEFAULT_CONFIG_DIRECTORY, "projets.json")


@dataclass(slots=True)
class Projet:
    nom: str
    chemin_linux: str
    chemin_windows: str
    branche: str
    modifie: float


def _il_y_a(t: float) -> str:
    s = int(time.time() - t)
    if s < 3600:
        return f"il y a {max(1, s // 60)} min"
    if s < 86400:
        return f"il y a {s // 3600} h"
    j = s // 86400
    return "hier" if j == 1 else f"il y a {j} jours" if j < 31 else f"il y a {j // 30} mois"


def _lire_favoris() -> list[str]:
    try:
        with open(_FICHIER_FAVORIS, encoding="utf-8") as f:
            return list(json.load(f).get("favoris", []))
    except OSError, ValueError:
        return []


def _ecrire_favoris(favoris: list[str]) -> None:
    try:
        with open(_FICHIER_FAVORIS, "w", encoding="utf-8") as f:
            json.dump({"favoris": favoris}, f, ensure_ascii=False, indent=2)
    except OSError as e:
        logging.warning("Projets : favoris non enregistrés : %s", e)


def _premier(motifs: list[str]) -> str:
    for m in motifs:
        trouves = sorted(glob.glob(os.path.expandvars(m)), reverse=True)
        if trouves:
            return trouves[0]
    return ""


class _Messager(QObject):
    liste = pyqtSignal(list, str)


class ProjetsWidget(BaseWidget):
    validation_schema = ProjetsConfig

    def __init__(self, config: ProjetsConfig):
        super().__init__(class_name=f"projets-widget {config.class_name}")
        self.config = config
        self._projets: list[Projet] = []
        self._favoris = _lire_favoris()
        self._menu: PopupWidget | None = None
        self._recherche: QLineEdit | None = None
        self._liste: QVBoxLayout | None = None
        self._messager = _Messager()
        self._messager.liste.connect(self._sur_liste)
        self._verrou = threading.Lock()
        self._erreur = ""
        self._essais = 0
        self._vscode = _premier(
            [r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe", r"%ProgramFiles%\Microsoft VS Code\Code.exe"]
        )
        self._phpstorm = _premier(
            [
                r"%ProgramFiles%\JetBrains\PhpStorm*\bin\phpstorm64.exe",
                r"%LOCALAPPDATA%\Programs\PhpStorm*\bin\phpstorm64.exe",
                r"%LOCALAPPDATA%\JetBrains\Toolbox\apps\PhpStorm\*\bin\phpstorm64.exe",
            ]
        )
        self._init_container()
        self.build_widget_label(config.label, None)
        self.register_callback("toggle_menu", self._basculer)
        self.callback_left = config.callbacks.on_left
        self.callback_right = config.callbacks.on_right
        self.callback_middle = config.callbacks.on_middle

    # ----- emplacement des projets -----

    def _distro(self) -> str:
        if self.config.wsl_distro:
            return self.config.wsl_distro
        m = re.match(r"^\\\\wsl(?:\.localhost|\$)\\([^\\]+)\\", os.environ.get("CLAUDE_CONFIG_DIR", ""), re.IGNORECASE)
        return m.group(1) if m else "Ubuntu"

    def _dossier_linux(self) -> str:
        if self.config.projects_dir:
            return self.config.projects_dir.rstrip("/")
        m = re.match(
            r"^\\\\wsl(?:\.localhost|\$)\\[^\\]+(\\home\\[^\\]+)",
            os.environ.get("CLAUDE_CONFIG_DIR", ""),
            re.IGNORECASE,
        )
        maison = m.group(1).replace("\\", "/") if m else "/home"
        return f"{maison}/project"

    def _unc(self, chemin_linux: str) -> str:
        return "\\\\wsl.localhost\\" + self._distro() + chemin_linux.replace("/", "\\")

    def _scanner(self) -> tuple[list[Projet], str]:
        racine_l = self._dossier_linux()
        racine = self._unc(racine_l)
        sortie: list[Projet] = []
        try:
            entrees = [e for e in os.scandir(racine) if e.is_dir() and not e.name.startswith(".")]
        except OSError as e:
            logging.warning("Projets : %s illisible : %s", racine, e)
            return [], str(e)
        for e in entrees:
            branche = ""
            modifie = 0.0
            try:
                with open(os.path.join(e.path, ".git", "HEAD"), encoding="utf-8") as f:
                    tete = f.read().strip()
                branche = tete.removeprefix("ref: refs/heads/") if tete.startswith("ref:") else tete[:7]
                modifie = os.path.getmtime(os.path.join(e.path, ".git", "index"))
            except OSError:
                pass
            if not modifie:
                try:
                    modifie = e.stat().st_mtime
                except OSError:
                    modifie = 0.0
            sortie.append(Projet(e.name, f"{racine_l}/{e.name}", e.path, branche, modifie))
        sortie.sort(key=lambda p: -p.modifie)
        return sortie, ""

    def _lancer_scan(self) -> None:
        if not self._verrou.acquire(blocking=False):
            return

        def tache() -> None:
            try:
                res, erreur = self._scanner()
            finally:
                self._verrou.release()
            try:
                self._messager.liste.emit(res, erreur)
            except RuntimeError:
                pass

        threading.Thread(target=tache, daemon=True, name="Projets").start()

    def _sur_liste(self, projets: list, erreur: str) -> None:
        # WSL arrêté : le premier accès au partage \\wsl.localhost le réveille mais échoue
        # souvent le temps qu'il démarre. On retente quelques fois avant d'afficher l'erreur,
        # et on garde la dernière liste connue pour ne pas vider la fenêtre.
        if erreur:
            if self._essais < 4 and self._menu_ouvert():
                self._essais += 1
                QTimer.singleShot(2500, self._lancer_scan)
                if not self._projets:
                    return
            self._erreur = erreur
        else:
            self._erreur = ""
            self._essais = 0
            self._projets = projets
        self._remplir()

    def _reessayer(self) -> None:
        self._erreur = ""
        self._essais = 0
        self._remplir()
        self._lancer_scan()

    # ----- fenêtre -----

    def _menu_ouvert(self) -> bool:
        try:
            return self._menu is not None and self._menu.isVisible()
        except RuntimeError:
            self._menu = None
            return False

    def _basculer(self) -> None:
        if self._menu_ouvert():
            self._menu.hide()  # type: ignore[union-attr]
            return
        m = self.config.menu
        self._menu = PopupWidget(self, m.blur, m.round_corners, m.round_corners_type, m.border_color)
        self._menu.setProperty("class", "projets-menu")
        racine = QVBoxLayout(self._menu)
        racine.setContentsMargins(0, 0, 0, 0)
        racine.setSpacing(0)

        entete = QFrame()
        entete.setProperty("class", "header")
        h = QHBoxLayout(entete)
        h.setContentsMargins(0, 0, 0, 0)
        titre = QLabel("Projets")
        titre.setProperty("class", "title")
        h.addWidget(titre)
        h.addStretch()
        self._compte = QLabel("")
        self._compte.setProperty("class", "summary")
        h.addWidget(self._compte)
        racine.addWidget(entete)

        zone_recherche = QFrame()
        zone_recherche.setProperty("class", "search")
        zr = QHBoxLayout(zone_recherche)
        zr.setContentsMargins(0, 0, 0, 0)
        self._recherche = QLineEdit()
        self._recherche.setPlaceholderText("Rechercher un projet…")
        self._recherche.setProperty("class", "search-input")
        self._recherche.textChanged.connect(lambda _t: self._remplir())
        self._recherche.returnPressed.connect(self._ouvrir_premier)
        zr.addWidget(self._recherche)
        racine.addWidget(zone_recherche)

        defil = QScrollArea()
        defil.setProperty("class", "scroll")
        defil.setWidgetResizable(True)
        defil.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        defil.setFrameShape(QFrame.Shape.NoFrame)
        defil.setMaximumHeight(self.config.max_height)
        defil.setMinimumHeight(min(self.config.max_height, 360))
        contenu = QWidget()
        contenu.setProperty("class", "list")
        self._liste = QVBoxLayout(contenu)
        self._liste.setContentsMargins(0, 0, 0, 0)
        self._liste.setSpacing(0)
        defil.setWidget(contenu)
        racine.addWidget(defil)

        self._remplir()
        self._menu.adjustSize()
        self._menu.setPosition(
            alignment=m.alignment, direction=m.direction, offset_left=m.offset_left, offset_top=m.offset_top
        )
        self._menu.show()
        QTimer.singleShot(50, lambda: self._recherche.setFocus() if self._recherche is not None else None)
        self._erreur = ""
        self._essais = 0
        self._lancer_scan()

    def _filtres(self) -> list[Projet]:
        texte = (self._recherche.text() if self._recherche is not None else "").strip().lower()
        liste = [p for p in self._projets if not texte or texte in p.nom.lower() or texte in p.branche.lower()]
        favoris = [p for p in liste if p.nom in self._favoris]
        autres = [p for p in liste if p.nom not in self._favoris]
        return favoris + autres

    def _remplir(self) -> None:
        if self._liste is None or not self._menu_ouvert() and self._menu is None:
            return
        try:
            while self._liste.count():
                item = self._liste.takeAt(0)
                w = item.widget() if item is not None else None
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()
        except RuntimeError:
            return
        projets = self._filtres()
        if hasattr(self, "_compte"):
            if self._projets:
                self._compte.setText(f"{len(self._projets)} projets")
            else:
                self._compte.setText("WSL injoignable" if self._erreur else "Lecture…")
        if self._erreur and not self._projets:
            vide = QLabel(
                "Le dossier des projets est injoignable.\nWSL est peut-être arrêté ou encore en train de démarrer."
            )
            vide.setProperty("class", "empty error")
            vide.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vide.setWordWrap(True)
            self._liste.addWidget(vide)
            reessayer = QPushButton("Réessayer")
            reessayer.setProperty("class", "retry")
            reessayer.setCursor(Qt.CursorShape.PointingHandCursor)
            reessayer.clicked.connect(self._reessayer)
            self._liste.addWidget(reessayer, 0, Qt.AlignmentFlag.AlignHCenter)
        elif not self._projets:
            vide = QLabel("Lecture du dossier des projets…\nLe premier accès réveille WSL, quelques secondes.")
            vide.setProperty("class", "empty")
            vide.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vide.setWordWrap(True)
            self._liste.addWidget(vide)
        elif not projets:
            vide = QLabel("Aucun projet ne correspond.")
            vide.setProperty("class", "empty")
            self._liste.addWidget(vide)
        for p in projets:
            self._liste.addWidget(self._ligne(p))
        self._liste.addStretch()

    def _ligne(self, p: Projet) -> QFrame:
        ligne = QFrame()
        favori = p.nom in self._favoris
        ligne.setProperty("class", "project favori" if favori else "project")
        h = QHBoxLayout(ligne)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)

        etoile = QPushButton("" if favori else "")
        etoile.setProperty("class", "star on" if favori else "star")
        etoile.setCursor(Qt.CursorShape.PointingHandCursor)
        etoile.clicked.connect(partial(self._basculer_favori, p.nom))
        h.addWidget(etoile)

        texte = QVBoxLayout()
        texte.setSpacing(1)
        nom = QLabel(p.nom)
        nom.setProperty("class", "project-name")
        texte.addWidget(nom)
        details = []
        if p.branche:
            details.append(f"  {p.branche}")
        if p.modifie:
            details.append(_il_y_a(p.modifie))
        info = QLabel("   ·   ".join(details))
        info.setProperty("class", "project-info")
        texte.addWidget(info)
        h.addLayout(texte, 1)

        boutons = [("Claude", "claude", self.config.claude)]
        boutons += [("VS Code", "vscode", self.config.vscode and bool(self._vscode))]
        boutons += [("PhpStorm", "phpstorm", self.config.phpstorm and bool(self._phpstorm))]
        for texte_b, action, actif in boutons:
            if not actif:
                continue
            b = QPushButton(texte_b)
            b.setProperty("class", f"open {action}")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(partial(self._ouvrir, p, action))
            h.addWidget(b)
        dossier = QPushButton("")
        dossier.setProperty("class", "open folder")
        dossier.setCursor(Qt.CursorShape.PointingHandCursor)
        dossier.setToolTip("Ouvrir le dossier")
        dossier.clicked.connect(partial(self._ouvrir, p, "dossier"))
        h.addWidget(dossier)
        return ligne

    def _basculer_favori(self, nom: str) -> None:
        if nom in self._favoris:
            self._favoris.remove(nom)
        else:
            self._favoris.append(nom)
        _ecrire_favoris(self._favoris)
        self._remplir()

    def _ouvrir_premier(self) -> None:
        projets = self._filtres()
        if projets:
            self._ouvrir(projets[0], "claude" if self.config.claude else "dossier")

    def _ouvrir(self, p: Projet, action: str) -> None:
        try:
            if action == "claude":
                wsl = [
                    "wsl.exe",
                    "-d",
                    self._distro(),
                    "--cd",
                    p.chemin_linux,
                    "--",
                    "bash",
                    "-lic",
                    # Pas de « ; » : wt.exe le prend pour un séparateur de commandes.
                    "claude && exec bash || exec bash",
                ]
                try:
                    subprocess.Popen(
                        ["wt.exe", "-w", "0", "new-tab", "--title", p.nom] + wsl, creationflags=_PAS_DE_FENETRE
                    )
                except OSError:
                    subprocess.Popen(wsl, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            elif action == "vscode":
                subprocess.Popen(
                    [self._vscode, "--remote", f"wsl+{self._distro()}", p.chemin_linux], creationflags=_PAS_DE_FENETRE
                )
            elif action == "phpstorm":
                subprocess.Popen([self._phpstorm, p.chemin_windows], creationflags=_PAS_DE_FENETRE)
            else:
                os.startfile(p.chemin_windows)  # type: ignore[attr-defined]
        except OSError as e:
            logging.warning("Projets : ouverture impossible (%s, %s) : %s", p.nom, action, e)
        if self._menu is not None:
            try:
                self._menu.hide()
            except RuntimeError:
                pass
