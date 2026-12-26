"""
Traduction de l'interface de YASB.

Les textes de YASB sont écrits en dur, en anglais, dans le code des widgets.
Plutôt que de modifier chaque widget, ce module traduit les textes au moment
où ils sont donnés à Qt (libellés, boutons, champs, infobulles, menus).

Les traductions viennent de fichiers JSON :
  - fourni avec YASB :            src/translations/<langue>.json
  - personnel (prioritaire) :     ~/.config/yasb/translations/<langue>.json

La langue se règle dans config.yaml (clé « language », par ex. "fr") ou avec la
variable d'environnement YASB_LANGUAGE. Sans réglage, rien n'est traduit.

Format d'un fichier :
  {
    "exact":   { "Texte anglais": "Texte traduit", ... },
    "regex":   [ ["^Resets in (.+)$", "Réinitialisation dans \\1"], ... ],
    "mots":    { "Dec": "déc.", ... },   # retouches mot à mot après une règle regex
    "heure_24h": true                    # 1:59 PM -> 13:59 après une règle regex
  }

Un texte inconnu est laissé tel quel.

Ce que Guillaume ou une appli a écrit (tâche, projet, titre de fenêtre, notification...)
ne doit jamais être traduit : une tâche « Work » deviendrait « Travail ». Ces textes sont
donnés à Qt avec ``brut(...)``, qui les fait passer intacts.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

_exact: dict[str, str] = {}
_regex: list[tuple[re.Pattern[str], str]] = []
_mots: list[tuple[re.Pattern[str], str]] = []
_heure_24h = False
_actif = False
_AMPM = re.compile(r"\b(\d{1,2}):(\d{2})(:\d{2})? ?(AM|PM)\b")


def _vers_24h(m: re.Match[str]) -> str:
    h = int(m.group(1)) % 12 + (12 if m.group(4) == "PM" else 0)
    return f"{h:02d}:{m.group(2)}{m.group(3) or ''}"


def _finir(texte: str) -> str:
    """Retouches après une règle : mots isolés (mois, jours...) et heures en 24 h."""
    for motif, remplacement in _mots:
        texte = motif.sub(remplacement, texte)
    if _heure_24h:
        texte = _AMPM.sub(_vers_24h, texte)
    return texte


def _dossier_integre() -> Path:
    # version compilée (cx_Freeze) : à côté de yasb.exe ; sinon : src/translations
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "translations"
    return Path(__file__).resolve().parents[2] / "translations"


def _dossier_perso() -> Path:
    racine = os.environ.get("YASB_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config", "yasb")
    return Path(racine) / "translations"


def _charger(fichier: Path) -> None:
    try:
        data = json.loads(fichier.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except Exception as e:  # fichier mal formé : on le signale sans bloquer YASB
        logging.warning("Traduction ignorée (%s) : %s", fichier, e)
        return
    global _heure_24h
    _exact.update({k: v for k, v in data.get("exact", {}).items() if isinstance(v, str)})
    _heure_24h = bool(data.get("heure_24h", _heure_24h))
    for mot, remplacement in data.get("mots", {}).items():
        try:
            _mots.append((re.compile(rf"(?<![\w]){re.escape(mot)}(?![\w])"), remplacement))
        except re.error:
            pass
    for paire in data.get("regex", []):
        try:
            _regex.append((re.compile(paire[0], re.S), paire[1]))
        except (re.error, IndexError, TypeError) as e:
            logging.warning("Règle de traduction ignorée %r : %s", paire, e)


_A_DES_LETTRES = re.compile(r"[A-Za-z]")
_SEPARATEURS = re.compile(r"(\s*\u2022\s*|\n|\s+\u00b7\s+)")


class _TexteBrut(str):
    """Texte à afficher tel quel, sans traduction."""

    __slots__ = ()


def brut(texte: str) -> str:
    """Marque un texte qui ne vient pas de l'interface de YASB. À poser en dernier : une
    f-string, un ``strip()`` ou un ``replace()`` rend un texte ordinaire, donc traduit."""
    return _TexteBrut(texte)


def traduire(texte: str) -> str:
    """Traduit un texte d'interface. Renvoie le texte d'origine s'il est inconnu ou brut."""
    # avant le cache : un texte brut y serait confondu avec le même texte ordinaire
    if not _actif or not texte or not isinstance(texte, str) or isinstance(texte, _TexteBrut):
        return texte
    return _chercher(texte)


@lru_cache(maxsize=4096)
def _chercher(texte: str) -> str:
    if not _A_DES_LETTRES.search(texte):
        return texte
    t = _exact.get(texte)
    if t is not None:
        return t
    propre = texte.strip()
    if propre != texte and propre in _exact:
        return texte.replace(propre, _exact[propre])
    # Texte composé (« Humidité 94% • Pression ... » ou plusieurs lignes) : chaque
    # morceau est traduit séparément, sinon une règle avalerait toute la phrase.
    morceaux = _SEPARATEURS.split(texte)
    if len(morceaux) > 1:
        return "".join(m if i % 2 else traduire(m) for i, m in enumerate(morceaux))
    for motif, remplacement in _regex:
        if motif.search(texte):
            return _finir(motif.sub(remplacement, texte))
    return texte


def _texte(args: tuple, index: int = 0) -> tuple:
    if len(args) > index and isinstance(args[index], str):
        args = args[:index] + (traduire(args[index]),) + args[index + 1 :]
    return args


def _envelopper_methode(classe, nom: str, index: int = 0) -> None:
    origine = getattr(classe, nom, None)
    if origine is None or getattr(origine, "_traduit", False):
        return

    def methode(self, *args, **kwargs):
        return origine(self, *_texte(args, index), **kwargs)

    methode._traduit = True
    setattr(classe, nom, methode)


def _envelopper_draw_text(classe) -> None:
    """Textes dessinés à la main (graphiques météo...) : le dernier argument texte est traduit."""
    origine = classe.drawText
    if getattr(origine, "_traduit", False):
        return

    def draw_text(self, *args, **kwargs):
        args = tuple(traduire(a) if isinstance(a, str) else a for a in args)
        return origine(self, *args, **kwargs)

    draw_text._traduit = True
    classe.drawText = draw_text


def _envelopper_init(classe) -> None:
    origine = classe.__init__
    if getattr(origine, "_traduit", False):
        return

    def init(self, *args, **kwargs):
        if "text" in kwargs and isinstance(kwargs["text"], str):
            kwargs["text"] = traduire(kwargs["text"])
        # le texte est le 1er argument, ou le 2e après une icône (QAction(icône, texte))
        index = 1 if len(args) > 1 and not isinstance(args[0], str) and isinstance(args[1], str) else 0
        origine(self, *_texte(args, index), **kwargs)

    init._traduit = True
    classe.__init__ = init


def _envelopper_add_action(classe) -> None:
    origine = classe.addAction
    if getattr(origine, "_traduit", False):
        return

    def add_action(self, *args, **kwargs):
        # addAction(str) ou addAction(QIcon, str)
        nouveaux = list(args)
        for i, a in enumerate(nouveaux[:2]):
            if isinstance(a, str):
                nouveaux[i] = traduire(a)
                break
        return origine(self, *nouveaux, **kwargs)

    add_action._traduit = True
    classe.addAction = add_action


def installer(langue: str | None) -> None:
    """Active la traduction pour la langue donnée (ex. « fr »). Sans langue, ne fait rien."""
    global _actif
    langue = (os.environ.get("YASB_LANGUAGE") or langue or "").strip().lower()
    if not langue or langue.startswith("en"):
        return

    _exact.clear()
    _regex.clear()
    _mots.clear()
    _charger(_dossier_integre() / f"{langue}.json")
    _charger(_dossier_perso() / f"{langue}.json")  # les traductions perso passent devant
    if not _exact and not _regex:
        logging.warning("Aucune traduction trouvée pour la langue « %s »", langue)
        return

    from PyQt6.QtGui import QAction, QPainter
    from PyQt6.QtWidgets import (
        QAbstractButton,
        QCheckBox,
        QLabel,
        QLineEdit,
        QMenu,
        QPlainTextEdit,
        QPushButton,
        QRadioButton,
        QTextEdit,
        QToolButton,
        QWidget,
    )

    for classe in (QLabel, QPushButton, QCheckBox, QRadioButton, QToolButton, QAction, QMenu):
        _envelopper_init(classe)
    for classe in (QLabel, QAbstractButton, QAction):
        _envelopper_methode(classe, "setText")
    for classe in (QLineEdit, QTextEdit, QPlainTextEdit):
        _envelopper_methode(classe, "setPlaceholderText")
    _envelopper_methode(QWidget, "setWindowTitle")
    _envelopper_methode(QWidget, "setToolTip")
    _envelopper_methode(QAction, "setToolTip")
    _envelopper_methode(QMenu, "setTitle")
    _envelopper_draw_text(QPainter)
    _envelopper_add_action(QMenu)
    _envelopper_methode(QMenu, "addMenu", 0)

    _chercher.cache_clear()
    _actif = True
    logging.info("Traduction « %s » active (%d textes, %d règles)", langue, len(_exact), len(_regex))
