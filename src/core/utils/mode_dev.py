"""Mode dev : YASB lancé depuis les sources redémarre tout seul quand le code change.

Activé par YASB_DEV_RELOAD=1 dans ~/.config/yasb/.env, uniquement hors version installée.
Un fichier .py qui ne compile pas ne déclenche pas de redémarrage : l'erreur est
journalisée et la barre actuelle continue de tourner jusqu'à la correction.
"""

from __future__ import annotations

import logging
import os
import py_compile
import subprocess
import threading

from settings import IS_FROZEN, SCRIPT_PATH

_EXTENSIONS = (".py", ".json")
_IGNORES = {"__pycache__", "build", "dist", ".venv", "venv"}
_INTERVALLE_MS = 1000

_INTERVALLE_PULL_MS = 30_000

_timer = None
_timer_pull = None
_pull_en_cours = threading.Lock()
_etat: dict[str, float] = {}


def _instantane() -> dict[str, float]:
    etat: dict[str, float] = {}
    for racine, dossiers, fichiers in os.walk(SCRIPT_PATH):
        dossiers[:] = [d for d in dossiers if d not in _IGNORES and not d.startswith(".")]
        for nom in fichiers:
            if nom.endswith(_EXTENSIONS):
                chemin = os.path.join(racine, nom)
                try:
                    etat[chemin] = os.path.getmtime(chemin)
                except OSError:
                    pass
    return etat


def _compile(chemin: str) -> bool:
    if not chemin.endswith(".py"):
        return True
    try:
        py_compile.compile(chemin, doraise=True)
        return True
    except py_compile.PyCompileError as e:
        logging.error("Mode dev : %s ne compile pas, redémarrage annulé\n%s", chemin, e.msg)
        return False


def _verifier() -> None:
    global _etat
    nouvel = _instantane()
    modifies = [c for c, t in nouvel.items() if _etat.get(c) != t]
    if not modifies:
        return
    _etat = nouvel
    if all(_compile(c) for c in modifies):
        from core.utils.controller import reload_application

        noms = ", ".join(os.path.relpath(c, SCRIPT_PATH) for c in modifies[:3])
        reload_application(f"Mode dev : {noms} modifié, redémarrage...")


def _git_pull() -> None:
    """Récupère les commits poussés sur le fork ; le changement de fichiers déclenche ensuite
    le redémarrage par la surveillance habituelle. Ne touche à rien en cas de modifs locales."""
    if not _pull_en_cours.acquire(blocking=False):
        return
    depot = os.path.dirname(SCRIPT_PATH)

    def tache() -> None:
        try:
            r = subprocess.run(
                ["git", "-C", depot, "pull", "--ff-only", "--quiet"],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode != 0 and r.stderr.strip():
                logging.warning("Mode dev : git pull a échoué : %s", r.stderr.strip())
        except Exception as e:
            logging.warning("Mode dev : git pull impossible : %s", e)
        finally:
            _pull_en_cours.release()

    threading.Thread(target=tache, daemon=True, name="ModeDevPull").start()


def demarrer() -> None:
    global _timer, _etat
    if IS_FROZEN or os.environ.get("YASB_DEV_RELOAD", "").strip().lower() not in ("1", "true", "oui", "yes"):
        return
    from PyQt6.QtCore import QTimer

    _etat = _instantane()
    _timer = QTimer()
    _timer.timeout.connect(_verifier)
    _timer.start(_INTERVALLE_MS)
    if os.environ.get("YASB_DEV_PULL", "1").strip().lower() not in ("0", "false", "non", "no"):
        global _timer_pull
        _timer_pull = QTimer()
        _timer_pull.timeout.connect(_git_pull)
        _timer_pull.start(_INTERVALLE_PULL_MS)
        _git_pull()
    logging.info("Mode dev actif : redémarrage automatique à chaque modification de %s", SCRIPT_PATH)
