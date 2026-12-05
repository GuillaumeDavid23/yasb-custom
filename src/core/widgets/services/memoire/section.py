"""Section ajoutée à la fenêtre Mémoire : RAM de WSL, plus gros consommateurs, et actions
pour libérer de la mémoire.

Rien ne réveille WSL : on ne l'interroge que si sa machine virtuelle (vmmem) tourne déjà.
Les relevés se font hors du thread de l'interface, toutes les 5 s tant que la fenêtre est ouverte.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field

import psutil
from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

_PAS_DE_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NOMS_VMMEM = ("vmmem", "vmmemwsl", "vmmem.exe", "vmmemwsl.exe")


def taille(o: float) -> str:
    if o >= 1024**3:
        return f"{o / 1024**3:.1f} Go".replace(".", ",")
    return f"{o / 1024**2:.0f} Mo"


@dataclass
class Releve:
    wsl_actif: bool = False
    wsl_hote: int | None = None  # mémoire vue par Windows (processus vmmem)
    wsl_utilise: int | None = None  # vue de Linux : utilisée par les programmes
    wsl_cache: int | None = None  # vue de Linux : cache disque, libérable
    top: list[tuple[str, int]] = field(default_factory=list)


_DISTRO_CLAUDE = re.compile(r"^\\\\wsl(?:\.localhost|\$)\\([^\\]+)\\", re.IGNORECASE)


def _distro() -> list[str]:
    """Distribution de travail : celle de CLAUDE_CONFIG_DIR (\\\\wsl.localhost\\Ubuntu\\...) si
    elle y figure, sinon la distribution par défaut (qui peut être celle de Docker)."""
    m = _DISTRO_CLAUDE.match(os.environ.get("CLAUDE_CONFIG_DIR", ""))
    return ["-d", m.group(1)] if m else []


def _wsl(*args: str, timeout: float = 15, distro: bool = True) -> subprocess.CompletedProcess:
    cible = _distro() if distro else []
    return subprocess.run(
        ["wsl.exe", *cible, *args], capture_output=True, timeout=timeout, creationflags=_PAS_DE_FENETRE
    )


def relever() -> Releve:
    r = Releve()
    groupes: dict[str, int] = {}
    for p in psutil.process_iter(["name"]):
        nom = (p.info.get("name") or "").lower()
        try:
            mem = p.memory_info()
            prive = getattr(mem, "private", 0) or mem.rss
        except psutil.Error, OSError:
            prive = 0
        if nom in _NOMS_VMMEM:
            r.wsl_actif = True
            r.wsl_hote = (r.wsl_hote or 0) + prive if prive else r.wsl_hote
            continue
        if not prive or nom in ("system idle process", "system", "registry", "memory compression"):
            continue
        cle = nom.removesuffix(".exe")
        groupes[cle] = groupes.get(cle, 0) + prive
    r.top = sorted(groupes.items(), key=lambda kv: kv[1], reverse=True)[:5]

    if r.wsl_actif:
        try:
            sortie = _wsl("--", "cat", "/proc/meminfo", timeout=8).stdout.decode("utf-8", "replace")
            info = {}
            for ligne in sortie.splitlines():
                cle, _, reste = ligne.partition(":")
                parties = reste.split()
                if parties and parties[0].isdigit():
                    info[cle.strip()] = int(parties[0]) * 1024
            total, libre = info.get("MemTotal"), info.get("MemFree")
            cache = info.get("Cached", 0) + info.get("Buffers", 0) + info.get("SReclaimable", 0)
            if total and libre is not None:
                r.wsl_cache = cache
                r.wsl_utilise = max(0, total - libre - cache)
        except (OSError, subprocess.SubprocessError) as e:
            logging.debug("Mémoire WSL : lecture impossible : %s", e)
    return r


class _Messager(QObject):
    pret = pyqtSignal(object)
    action_finie = pyqtSignal(str)


class SectionMemoire(QFrame):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setProperty("class", "wsl-section")
        self._messager = _Messager()
        self._messager.pret.connect(self._afficher)
        self._messager.action_finie.connect(self._sur_action_finie)
        self._en_cours = threading.Lock()
        self._confirmation_arret = False
        self._deja_affiche = False

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # --- WSL ---
        titre = QLabel("WSL (Linux)")
        titre.setProperty("class", "section-title")
        v.addWidget(titre)
        self._etat_wsl = QLabel("Lecture…")
        self._etat_wsl.setProperty("class", "wsl-state")
        self._etat_wsl.setWordWrap(True)
        v.addWidget(self._etat_wsl)

        boutons = QHBoxLayout()
        boutons.setContentsMargins(0, 10, 0, 0)
        boutons.setSpacing(8)
        self._btn_cache = QPushButton("Vider le cache de WSL")
        self._btn_cache.setProperty("class", "action primary")
        self._btn_cache.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_cache.clicked.connect(self._vider_cache)
        self._btn_arret = QPushButton("Arrêter WSL")
        self._btn_arret.setProperty("class", "action danger")
        self._btn_arret.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_arret.clicked.connect(self._arreter_wsl)
        boutons.addWidget(self._btn_cache)
        boutons.addWidget(self._btn_arret)
        boutons.addStretch()
        self._ligne_boutons = QWidget()
        self._ligne_boutons.setProperty("class", "actions")
        self._ligne_boutons.setLayout(boutons)
        v.addWidget(self._ligne_boutons)
        self._message = QLabel("")
        self._message.setProperty("class", "action-message")
        self._message.setWordWrap(True)
        self._message.setVisible(False)
        v.addWidget(self._message)

        # --- Plus gros consommateurs ---
        titre_top = QLabel("Plus gros consommateurs")
        titre_top.setProperty("class", "section-title")
        v.addWidget(titre_top)
        self._grille = QGridLayout()
        self._grille.setContentsMargins(0, 0, 0, 0)
        self._grille.setHorizontalSpacing(12)
        self._grille.setVerticalSpacing(4)
        self._grille.setColumnStretch(0, 1)
        conteneur = QWidget()
        conteneur.setProperty("class", "top-list")
        conteneur.setLayout(self._grille)
        v.addWidget(conteneur)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.rafraichir)
        self._timer.start(5000)
        self.rafraichir()

    # ----- relevés -----

    def rafraichir(self) -> None:
        fenetre = self.window()
        if fenetre is not None and fenetre is not self and not fenetre.isVisible() and self._deja_affiche:
            return
        self._deja_affiche = True
        if not self._en_cours.acquire(blocking=False):
            return

        def tache() -> None:
            try:
                r = relever()
            except Exception as e:
                logging.debug("Section mémoire : %s", e)
                r = Releve()
            finally:
                self._en_cours.release()
            try:
                self._messager.pret.emit(r)
            except RuntimeError:
                pass

        threading.Thread(target=tache, daemon=True, name="MemoireWSL").start()

    def _afficher(self, r: Releve) -> None:
        try:
            if not r.wsl_actif:
                self._etat_wsl.setText("Arrêté : aucune mémoire utilisée.")
            else:
                morceaux = []
                if r.wsl_hote:
                    morceaux.append(f"<b>{taille(r.wsl_hote)}</b> réservés par Windows")
                if r.wsl_utilise is not None:
                    morceaux.append(f"{taille(r.wsl_utilise)} utilisés par les programmes")
                if r.wsl_cache is not None:
                    morceaux.append(f"{taille(r.wsl_cache)} de cache libérable")
                self._etat_wsl.setText(" · ".join(morceaux) or "En marche")
            self._btn_cache.setEnabled(r.wsl_actif)
            self._btn_arret.setEnabled(r.wsl_actif)

            while self._grille.count():
                item = self._grille.takeAt(0)
                w = item.widget() if item is not None else None
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()
            for i, (nom, octets) in enumerate(r.top):
                n = QLabel(nom)
                n.setProperty("class", "top-name")
                t = QLabel(taille(octets))
                t.setProperty("class", "top-size")
                t.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self._grille.addWidget(n, i, 0)
                self._grille.addWidget(t, i, 1)
            fenetre = self.window()
            if fenetre is not None:
                fenetre.adjustSize()
        except RuntimeError:
            self._timer.stop()

    # ----- actions -----

    def _lancer(self, libelle: str, commande: list[str], fin: str, distro: bool = True) -> None:
        self._btn_cache.setEnabled(False)
        self._btn_arret.setEnabled(False)
        self._message.setText(libelle)
        self._message.setVisible(True)

        def tache() -> None:
            try:
                res = _wsl(*commande, timeout=60, distro=distro)
                texte = fin if res.returncode == 0 else f"Échec : {res.stderr.decode('utf-8', 'replace').strip()[:120]}"
            except (OSError, subprocess.SubprocessError) as e:
                texte = f"Échec : {e}"
            try:
                self._messager.action_finie.emit(texte)
            except RuntimeError:
                pass

        threading.Thread(target=tache, daemon=True, name="MemoireWSLAction").start()

    def _vider_cache(self) -> None:
        self._lancer(
            "Vidage du cache de Linux…",
            ["-u", "root", "--", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"],
            "Cache vidé. Windows récupère la mémoire au fil des secondes.",
        )

    def _arreter_wsl(self) -> None:
        if not self._confirmation_arret:
            self._confirmation_arret = True
            self._btn_arret.setText("Confirmer l'arrêt")
            self._message.setText(
                "Arrêter WSL ferme toutes les sessions Linux en cours, Claude Code compris. Clique à nouveau pour confirmer."
            )
            self._message.setVisible(True)
            QTimer.singleShot(6000, self._annuler_confirmation)
            return
        self._confirmation_arret = False
        self._btn_arret.setText("Arrêter WSL")
        self._lancer(
            "Arrêt de WSL…", ["--shutdown"], distro=False, fin="WSL est arrêté, sa mémoire est rendue à Windows."
        )

    def _annuler_confirmation(self) -> None:
        try:
            if self._confirmation_arret:
                self._confirmation_arret = False
                self._btn_arret.setText("Arrêter WSL")
                self._message.setVisible(False)
        except RuntimeError:
            pass

    def _sur_action_finie(self, texte: str) -> None:
        try:
            self._message.setText(texte)
            self._message.setVisible(True)
            QTimer.singleShot(1500, self.rafraichir)
        except RuntimeError:
            pass
