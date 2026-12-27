"""Projets WSL dans la barre : recherche instantanée, branche git, favoris, ouverture
dans Claude Code, VS Code, PhpStorm ou l'Explorateur, et chrono de facturation.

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
from html import escape

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication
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

from core.utils.fichiers import ecrire_json
from core.utils.tooltip import set_tooltip
from core.utils.traduction import brut
from core.utils.utilities import PopupWidget, ToastNotifier
from core.validation.widgets.yasb.projets import ProjetsConfig
from core.widgets.base import BaseWidget
from core.widgets.services.chrono.chrono import Chrono, duree
from settings import DEFAULT_CONFIG_DIRECTORY, SCRIPT_PATH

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


def _moment(epoque: float) -> str:
    quand = time.localtime(epoque)
    motif = "%H:%M" if quand[:3] == time.localtime()[:3] else "%H:%M le %d/%m"
    return time.strftime(motif, quand)


def _lire_favoris() -> list[str]:
    try:
        with open(_FICHIER_FAVORIS, encoding="utf-8") as f:
            return list(json.load(f).get("favoris", []))
    except OSError, ValueError:
        return []


def _ecrire_favoris(favoris: list[str]) -> None:
    try:
        ecrire_json(_FICHIER_FAVORIS, {"favoris": favoris})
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
        self._bouton_copier: QPushButton | None = None
        self._bloc: QVBoxLayout | None = None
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
        self._chrono = Chrono.instance()
        self._etiquette_chrono = QLabel("")
        self._etiquette_chrono.setProperty("class", "chrono")
        self._etiquette_chrono.hide()
        self._widget_container_layout.addWidget(self._etiquette_chrono)
        if config.chrono:
            self._minuteur = QTimer(self)
            self._minuteur.timeout.connect(self._tic)
            self._minuteur.start(20_000)
            self._tic()
        self.register_callback("toggle_menu", self._basculer)
        self.register_callback("arreter_chrono", self._arreter_chrono)
        self.callback_left = config.callbacks.on_left
        self.callback_right = config.callbacks.on_right
        self.callback_middle = config.callbacks.on_middle

    # ----- chrono -----

    def _tic(self) -> None:
        if self._chrono.battement():
            self._annoncer_veille()
        ec = self._chrono.en_cours
        ar = self._chrono.a_reprendre
        try:
            self._etiquette_chrono.setVisible(ec is not None or ar is not None)
            if ec is None and ar is not None:
                self._etiquette_chrono.setText(brut(f"Reprendre {ar['projet']} ?"))
                set_tooltip(
                    self._etiquette_chrono,
                    brut(
                        f"Chrono arrêté à {_moment(ar['fin'])}, le PC s'est mis en veille.\n"
                        "Clic : reprendre ou ignorer. Clic milieu : ignorer"
                    ),
                )
            if ec is not None:
                self._etiquette_chrono.setText(brut(f"\u25cf {ec['projet']} {duree(self._chrono.ecoule())}"))
                set_tooltip(
                    self._etiquette_chrono,
                    brut(
                        f"Chrono en cours sur {ec['projet']}\nAujourd'hui : "
                        f"{duree(sum(self._chrono.totaux(Chrono.debut_jour()).values()))}\nClic milieu : arrêter"
                    ),
                )
        except RuntimeError:
            pass

    def _annoncer_veille(self) -> None:
        ar = self._chrono.a_reprendre
        if ar is None:
            return
        try:
            ToastNotifier().show(
                os.path.join(SCRIPT_PATH, "assets", "images", "app_transparent.png"),
                "Chrono arrêté pendant la veille",
                f"{escape(ar['projet'])} est compté jusqu'à {_moment(ar['fin'])}. Ouvre Projets pour reprendre.",
            )
        except Exception as e:
            logging.debug("Projets : notification impossible : %s", e)

    def _reprendre_chrono(self) -> None:
        self._chrono.reprendre()
        self._tic()
        self._remplir()

    def _demarrer_chrono(self, nom: str) -> None:
        if self._chrono.en_cours is not None and self._chrono.en_cours["projet"] == nom:
            self._chrono.arreter()
        else:
            self._chrono.demarrer(nom)
        self._tic()
        self._remplir()

    def _arreter_chrono(self) -> None:
        self._chrono.arreter()
        self._tic()
        self._remplir()

    def _copier_recap(self) -> None:
        texte = (
            self._chrono.recap(Chrono.debut_jour(), "Aujourd'hui")
            + "\n\n"
            + self._chrono.recap(Chrono.debut_semaine(), "Cette semaine")
        )
        QGuiApplication.clipboard().setText(texte)
        if self._bouton_copier is not None:
            try:
                self._bouton_copier.setText("Copié")
                QTimer.singleShot(1500, lambda: self._remplir())
            except RuntimeError:
                pass

    def _bloc_chrono(self) -> QFrame | None:
        jour = self._chrono.totaux(Chrono.debut_jour())
        ec = self._chrono.en_cours
        ar = self._chrono.a_reprendre
        if not jour and ec is None and ar is None:
            return None
        bloc = QFrame()
        bloc.setProperty("class", "chrono-recap")
        h = QHBoxLayout(bloc)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        textes = QVBoxLayout()
        textes.setSpacing(1)
        if ec is not None:
            haut = QLabel(brut(f"\u25cf  {ec['projet']}   {duree(self._chrono.ecoule())}"))
            haut.setProperty("class", "chrono-actif")
            textes.addWidget(haut)
        elif ar is not None:
            haut = QLabel(brut(f"{ar['projet']} : arrêté à {_moment(ar['fin'])} (PC en veille)"))
            haut.setProperty("class", "chrono-actif")
            textes.addWidget(haut)
        semaine = sum(self._chrono.totaux(Chrono.debut_semaine()).values())
        bas = QLabel(f"Aujourd'hui {duree(sum(jour.values()))}   ·   Semaine {duree(semaine)}")
        bas.setProperty("class", "chrono-total")
        set_tooltip(bas, brut("\n".join(f"{p} : {duree(t)}" for p, t in jour.items()) or "Rien aujourd'hui"))
        textes.addWidget(bas)
        h.addLayout(textes, 1)
        self._bouton_copier = QPushButton("Copier")
        self._bouton_copier.setProperty("class", "open copy")
        self._bouton_copier.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bouton_copier.setToolTip("Copier le récapitulatif du jour et de la semaine")
        self._bouton_copier.clicked.connect(self._copier_recap)
        h.addWidget(self._bouton_copier)
        if ec is not None:
            stop = QPushButton("Arrêter")
            stop.setProperty("class", "open stop")
            stop.setCursor(Qt.CursorShape.PointingHandCursor)
            stop.clicked.connect(self._arreter_chrono)
            h.addWidget(stop)
        elif ar is not None:
            for texte, action in (("Reprendre", self._reprendre_chrono), ("Ignorer", self._arreter_chrono)):
                bouton = QPushButton(texte)
                bouton.setProperty("class", "open")
                bouton.setCursor(Qt.CursorShape.PointingHandCursor)
                bouton.clicked.connect(action)
                h.addWidget(bouton)
        return bloc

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

        zone_chrono = QWidget()
        self._bloc = QVBoxLayout(zone_chrono)
        self._bloc.setContentsMargins(0, 0, 0, 0)
        self._bloc.setSpacing(0)
        racine.addWidget(zone_chrono)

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
        if self._bloc is not None and self.config.chrono:
            try:
                while self._bloc.count():
                    item = self._bloc.takeAt(0)
                    w = item.widget() if item is not None else None
                    if w is not None:
                        w.setParent(None)
                        w.deleteLater()
                self._bouton_copier = None
                bloc = self._bloc_chrono()
                if bloc is not None:
                    self._bloc.addWidget(bloc)
            except RuntimeError:
                pass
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
        nom = QLabel(brut(p.nom))
        nom.setProperty("class", "project-name")
        texte.addWidget(nom)
        details = []
        if p.branche:
            details.append(f"  {p.branche}")
        if p.modifie:
            details.append(_il_y_a(p.modifie))
        if self.config.chrono:
            jour = self._chrono.totaux(Chrono.debut_jour()).get(p.nom, 0.0)
            if jour >= 60:
                details.append(f"aujourd'hui {duree(jour)}")
        info = QLabel(brut("   ·   ".join(details)))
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
        if self.config.chrono:
            actif = self._chrono.en_cours is not None and self._chrono.en_cours["projet"] == p.nom
            chrono = QPushButton("\ue71a" if actif else "\ue768")
            chrono.setProperty("class", "open chrono on" if actif else "open chrono")
            chrono.setCursor(Qt.CursorShape.PointingHandCursor)
            chrono.setToolTip("Arrêter le chrono" if actif else "Démarrer le chrono sur ce projet")
            chrono.clicked.connect(partial(self._demarrer_chrono, p.nom))
            h.addWidget(chrono)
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
                        ["wt.exe", "-w", "0", "new-tab", "--title", p.nom, "--suppressApplicationTitle"] + wsl,
                        creationflags=_PAS_DE_FENETRE,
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
        else:
            if self.config.chrono and self.config.chrono_auto and action != "dossier" and not self._chrono.en_cours:
                self._chrono.demarrer(p.nom)
                self._tic()
        if self._menu is not None:
            try:
                self._menu.hide()
            except RuntimeError:
                pass
