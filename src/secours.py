"""Retour automatique au dernier code qui a démarré (mode dev).

Le mode dev met YASB à jour tout seul. Si le nouveau code plante au démarrage, plus rien ne
tourne pour récupérer un correctif : la barre reste absente. Ce module, importé avant tout le
reste, revient alors au dernier commit qui a tenu une minute, l'écarte des mises à jour, et
relance YASB.

Uniquement la bibliothèque standard : il doit fonctionner même si le reste ne s'importe plus.
Rien ne se passe sans commit de secours noté, sur une version installée, ou si le dépôt
contient des commits qui ne sont pas encore sur GitHub.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from types import TracebackType

from settings import DEFAULT_CONFIG_DIRECTORY, IS_FROZEN, SCRIPT_PATH

DEPOT = os.path.dirname(SCRIPT_PATH)
_FICHIER = os.path.join(DEFAULT_CONFIG_DIRECTORY, "mise-a-jour.json")

charge: str | None = None  # commit du code en mémoire, connu une fois le mode dev lancé
_fini = False  # démarrage réussi, ou retour déjà tenté


def git(*args: str, delai: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", DEPOT, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=delai,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def lire_etat() -> dict[str, str]:
    """« bon » : dernier commit qui a démarré. « refuse » : commit écarté. « motif » : à annoncer."""
    try:
        with open(_FICHIER, encoding="utf-8") as f:
            etat = json.load(f)
    except OSError, ValueError:
        return {}
    return etat if isinstance(etat, dict) else {}


def ecrire_etat(etat: dict[str, str]) -> None:
    temp = _FICHIER + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(etat, f, ensure_ascii=False, indent=1)
    os.replace(temp, _FICHIER)


def confirmer() -> None:
    """Le code en mémoire tourne : c'est lui qu'on retrouvera si une mise à jour plante."""
    global _fini
    _fini = True
    if charge is None:
        return
    etat = lire_etat()
    if etat.get("bon") != charge:
        etat["bon"] = charge
        try:
            ecrire_etat(etat)
        except OSError as e:
            logging.warning("Mode dev : commit de secours non enregistré : %s", e)


def desarmer() -> None:
    """Arrêt ou redémarrage voulu : une erreur pendant la fermeture n'accuse pas le code."""
    global _fini
    _fini = True


def _revenir(erreur: BaseException) -> bool:
    etat = lire_etat()
    bon = etat.get("bon")
    if not bon:
        return False
    tete = git("rev-parse", "HEAD").stdout.strip()
    if not tete or tete == bon or (charge is not None and charge != tete):
        return False
    # Ne jamais perdre un commit fait sur le PC et pas encore poussé.
    if git("merge-base", "--is-ancestor", tete, "@{upstream}").returncode != 0:
        return False
    if git("merge-base", "--is-ancestor", bon, tete).returncode != 0:
        return False
    # --keep : garde les fichiers modifiés à la main, et refuse d'agir s'ils sont concernés.
    r = git("reset", "--keep", bon)
    if r.returncode != 0:
        logging.error("Mode dev : retour au commit %s impossible : %s", bon[:8], r.stderr.strip())
        return False
    etat["refuse"] = tete
    etat["motif"] = f"{type(erreur).__name__} : {erreur}"[:200]
    ecrire_etat(etat)
    logging.error("Mode dev : %s plante au démarrage, retour à %s", tete[:8], bon[:8])
    return True


def echec(erreur: BaseException) -> bool:
    """À appeler quand YASB va s'arrêter sur une erreur. Vrai si une version saine est relancée."""
    global _fini
    if _fini or IS_FROZEN:
        return False
    _fini = True
    try:
        if not _revenir(erreur):
            return False
        args = list(sys.argv)
        if "--restart-wait" not in args:
            args.append("--restart-wait")
        subprocess.Popen([sys.executable, *args])
        return True
    except (OSError, subprocess.SubprocessError) as e:
        logging.error("Mode dev : retour à la version précédente impossible : %s", e)
        return False


def _erreur_import(type_: type[BaseException], valeur: BaseException, trace: TracebackType | None) -> None:
    sys.__excepthook__(type_, valeur, trace)
    if issubclass(type_, Exception):
        echec(valeur)


# Actif dès l'import, jusqu'à ce que main.py pose son propre gestionnaire.
if os.path.basename(sys.argv[0]).lower() == "main.py":
    sys.excepthook = _erreur_import
