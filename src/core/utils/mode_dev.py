"""Mode dev : YASB lancé depuis les sources redémarre tout seul quand le code change.

Les commits du fork sont récupérés une fois vérifiés (mises_a_jour_dev), et un code qui plante
au démarrage est annulé (secours).

Activé par YASB_DEV_RELOAD=1 dans ~/.config/yasb/.env, uniquement hors version installée.
Un fichier .py qui ne compile pas ne déclenche pas de redémarrage : l'erreur est
journalisée et la barre actuelle continue de tourner jusqu'à la correction.
"""

from __future__ import annotations

import logging
import os
import py_compile
import threading

import secours
from core.utils import mises_a_jour_dev
from settings import IS_FROZEN, SCRIPT_PATH

_EXTENSIONS = (".py", ".json")
_IGNORES = {"__pycache__", "build", "dist", ".venv", "venv"}
_INTERVALLE_MS = 1000

_INTERVALLE_PULL_MS = 30_000
_DELAI_CONFIRMATION_MS = 60_000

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


def _dossier_captures() -> str:
    racine = os.environ.get("YASB_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config", "yasb")
    return os.path.join(racine, "captures")


def _captures() -> None:
    """Outil d'audit : si le fichier captures/demande existe, chaque fenêtre de premier niveau
    de YASB (barres, dock, menus ouverts) est enregistrée en PNG avec sa géométrie, sans
    toucher à l'écran de l'utilisateur. Le fichier demande est ensuite supprimé."""
    dossier = _dossier_captures()
    demande = os.path.join(dossier, "demande")
    if not os.path.exists(demande):
        return
    from PyQt6.QtWidgets import QApplication

    lignes = []
    for i, w in enumerate(QApplication.topLevelWidgets()):
        if w.width() < 4 or w.height() < 4:
            continue
        classe = type(w).__name__
        nom = f"{i:02d}-{classe}-{(w.property('class') or w.objectName() or '').split(' ')[0]}".rstrip("-")
        try:
            w.grab().save(os.path.join(dossier, nom + ".png"))
            g = w.geometry()
            lignes.append(f"{nom}\tvisible={w.isVisible()}\t{g.x()},{g.y()} {g.width()}x{g.height()}")
        except Exception as e:
            lignes.append(f"{nom}\terreur {e}")
    with open(os.path.join(dossier, "index.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lignes) + "\n")
    try:
        os.remove(demande)
    except OSError:
        pass
    logging.info("Mode dev : %d captures enregistrées dans %s", len(lignes), dossier)


_modifies: set[str] = set()
_verrou_modifies = threading.Lock()
_observateur = None


def _surveiller() -> bool:
    """Surveillance par événements du système de fichiers : rien ne tourne tant que rien ne change."""
    global _observateur
    try:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer
    except ImportError:
        return False

    class _Gestionnaire(FileSystemEventHandler):
        def on_any_event(self, event) -> None:
            chemin = str(getattr(event, "dest_path", "") or event.src_path)
            if event.is_directory or not chemin.endswith(_EXTENSIONS):
                return
            if any(part in _IGNORES for part in chemin.replace("\\", "/").split("/")):
                return
            with _verrou_modifies:
                _modifies.add(chemin)

    _observateur = Observer()
    _observateur.schedule(_Gestionnaire(), SCRIPT_PATH, recursive=True)
    _observateur.daemon = True
    _observateur.start()
    return True


_config_mtimes: dict[str, float] = {}


def deja_applique(chemin: str) -> None:
    """À appeler après avoir écrit soi-même un fichier de configuration que YASB recharge à
    chaud (thème jour/nuit dans styles.css) : le redémarrage complet serait inutile."""
    try:
        _config_mtimes[chemin] = os.path.getmtime(chemin)
    except OSError:
        pass


def _config_modifiee() -> str | None:
    """Les modifications faites depuis une autre machine (partage, bridge) n'émettent pas
    toujours d'événement système : on compare aussi les dates de config.yaml, styles.css, .env."""
    from settings import DEFAULT_CONFIG_DIRECTORY

    change = None
    for nom in ("config.yaml", "styles.css", ".env"):
        chemin = os.path.join(DEFAULT_CONFIG_DIRECTORY, nom)
        try:
            m = os.path.getmtime(chemin)
        except OSError:
            continue
        avant = _config_mtimes.get(chemin)
        _config_mtimes[chemin] = m
        if avant is not None and m != avant:
            change = nom
    return change


def _verifier() -> None:
    global _etat
    if mises_a_jour_dev.application.is_set():
        return
    nom = _config_modifiee()
    if nom:
        from core.utils.controller import reload_application

        reload_application(f"Mode dev : {nom} modifié, redémarrage...")
        return
    if os.path.exists(os.path.join(_dossier_captures(), "demande")):
        try:
            _captures()
        except Exception as e:
            logging.warning("Mode dev : captures impossibles : %s", e)
    if _observateur is not None:
        with _verrou_modifies:
            modifies = sorted(c for c in _modifies if os.path.exists(c))
            _modifies.clear()
        if not modifies:
            return
    else:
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
    le redémarrage par la surveillance habituelle."""
    if not _pull_en_cours.acquire(blocking=False):
        return

    def tache() -> None:
        try:
            mises_a_jour_dev.verifier()
        except Exception as e:
            logging.warning("Mode dev : mise à jour impossible : %s", e)
        finally:
            _pull_en_cours.release()

    threading.Thread(target=tache, daemon=True, name="ModeDevPull").start()


_timer_mesure = None
_cpu_precedent: tuple[float, float] | None = None


def _mesurer() -> None:
    """Journalise la consommation de YASB (mode dev uniquement) pour suivre les optimisations."""
    global _cpu_precedent
    try:
        import time

        import psutil
        from PyQt6.QtWidgets import QApplication

        p = psutil.Process()
        t = p.cpu_times()
        cpu_total = t.user + t.system
        maintenant = time.monotonic()
        cpu_pct = None
        if _cpu_precedent is not None:
            duree = maintenant - _cpu_precedent[1]
            if duree > 0:
                cpu_pct = (cpu_total - _cpu_precedent[0]) / duree * 100
        _cpu_precedent = (cpu_total, maintenant)
        mem = p.memory_full_info() if hasattr(p, "memory_full_info") else p.memory_info()
        prive = getattr(mem, "private", None) or getattr(mem, "uss", 0)
        nb_widgets = len(QApplication.allWidgets())
        logging.info(
            "Mesure : CPU %s %% (1 cœur), RAM privée %.0f Mo, ensemble de travail %.0f Mo, %d threads, %d widgets Qt",
            f"{cpu_pct:.2f}" if cpu_pct is not None else "?",
            prive / 1048576,
            mem.rss / 1048576,
            p.num_threads(),
            nb_widgets,
        )
    except Exception as e:
        logging.debug("Mesure impossible : %s", e)


def _profiler(duree_s: float = 60.0, pas_s: float = 0.01) -> None:
    """Profileur par échantillonnage (mode dev) : relève ce que fait le thread principal toutes
    les 10 ms pendant une minute, puis journalise les fonctions les plus présentes. Les
    échantillons où Qt attend des événements sont comptés à part (temps au repos)."""
    import sys
    import time
    from collections import Counter

    principal = threading.main_thread().ident

    def tache() -> None:
        pile_counts: Counter[str] = Counter()
        feuilles: Counter[str] = Counter()
        total = 0
        fin = time.monotonic() + duree_s
        while time.monotonic() < fin:
            time.sleep(pas_s)
            frame = sys._current_frames().get(principal)
            if frame is None:
                continue
            total += 1
            vus = set()
            f = frame
            premiere = True
            while f is not None:
                code = f.f_code
                cle = f"{os.path.basename(code.co_filename)}:{code.co_name}"
                if premiere:
                    feuilles[cle] += 1
                    premiere = False
                if cle not in vus:
                    pile_counts[cle] += 1
                    vus.add(cle)
                f = f.f_back
        lignes = [f"Profil sur {total} échantillons du thread principal"]
        lignes.append("  Fonctions en cours (feuille) :")
        for cle, n in feuilles.most_common(12):
            lignes.append(f"    {n * 100 / max(total, 1):5.1f} %  {cle}")
        lignes.append("  Présentes dans la pile (cumulé) :")
        for cle, n in pile_counts.most_common(25):
            lignes.append(f"    {n * 100 / max(total, 1):5.1f} %  {cle}")
        logging.info("\n".join(lignes))

    threading.Thread(target=tache, daemon=True, name="ModeDevProfil").start()


def _annoncer_retour() -> None:
    """Après un retour automatique : dit pourquoi la dernière mise à jour n'est pas là."""
    etat = secours.lire_etat()
    motif = etat.pop("motif", None)
    if not motif:
        return
    logging.warning("Mode dev : %s annulé, il plantait au démarrage (%s)", etat.get("refuse", "")[:8], motif)
    try:
        secours.ecrire_etat(etat)
        from core.utils.utilities import ToastNotifier

        ToastNotifier().show(
            os.path.join(SCRIPT_PATH, "assets", "images", "app_transparent.png"),
            "Mise à jour de YASB annulée",
            "La nouvelle version plantait au démarrage. La précédente est de retour, le détail est dans yasb.log.",
        )
    except Exception as e:
        logging.warning("Mode dev : annonce impossible : %s", e)


def demarrer() -> None:
    global _timer, _etat
    if IS_FROZEN or os.environ.get("YASB_DEV_RELOAD", "").strip().lower() not in ("1", "true", "oui", "yes"):
        return
    from PyQt6.QtCore import QTimer

    if not _surveiller():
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
        QTimer.singleShot(_DELAI_CONFIRMATION_MS, secours.confirmer)
        _annoncer_retour()
    if os.environ.get("YASB_DEV_MESURE", "1").strip().lower() not in ("0", "false", "non", "no"):
        global _timer_mesure
        _timer_mesure = QTimer()
        _timer_mesure.timeout.connect(_mesurer)
        _timer_mesure.start(30_000)
        _mesurer()
    if os.environ.get("YASB_DEV_PROFIL", "").strip().lower() in ("1", "true", "oui", "yes"):
        QTimer.singleShot(20_000, _profiler)
    logging.info("Mode dev actif : redémarrage automatique à chaque modification de %s", SCRIPT_PATH)
