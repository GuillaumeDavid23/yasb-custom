"""Mise à jour du code en mode dev : seulement un commit vérifié.

Avant d'appliquer un commit du fork, on attend le résultat de la vérification GitHub, puis on
contrôle les fichiers modifiés sur place (compilation, JSON). Si GitHub ne répond pas ou ne
donne rien en cinq minutes, le contrôle local décide seul.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request

import secours

_VERIFICATION = "Ruff, compilation, traductions"  # nom du job dans .github/workflows/verifier.yaml
_PATIENCE = 5 * 60
_RELANCE_ROUGE = 5 * 60  # une vérification rouge peut être relancée : on regarde de temps en temps

application = threading.Event()  # fichiers en cours de remplacement : ne pas redémarrer au milieu

_vu: dict[str, float] = {}
_pas_avant: dict[str, float] = {}
_dernier_avis = ""


def _avertir(message: str) -> None:
    """Une seule fois par situation : la vérification tourne toutes les 30 s."""
    global _dernier_avis
    if message != _dernier_avis:
        _dernier_avis = message
        logging.warning("Mode dev : %s", message)


def verdict_github(commit: str) -> str:
    """« vert », « rouge », ou « attente » (pas fini, pas lancé, ou GitHub injoignable)."""
    m = re.search(
        r"github\.com[/:]([^/]+)/(.+?)(?:\.git)?/?$", secours.git("remote", "get-url", "origin").stdout.strip()
    )
    if m is None:
        return "attente"
    url = (
        f"https://api.github.com/repos/{m[1]}/{m[2]}/commits/{commit}/check-runs"
        f"?check_name={urllib.parse.quote(_VERIFICATION)}"
    )
    try:
        requete = urllib.request.Request(url, headers={"User-Agent": "yasb", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(requete, timeout=10) as r:
            passages = json.load(r).get("check_runs", [])
    except (OSError, ValueError) as e:
        logging.debug("Mode dev : vérification GitHub illisible : %s", e)
        return "attente"
    resultats = {p.get("conclusion") for p in passages}
    if "failure" in resultats or "timed_out" in resultats:
        return "rouge"
    return "vert" if "success" in resultats else "attente"


def erreur_locale(avant: str, apres: str) -> str | None:
    """Premier fichier modifié qui ne compile pas ou n'est pas un JSON valide."""
    noms = secours.git("diff", "--name-only", "-z", "--diff-filter=d", avant, apres, "--", "src").stdout
    for nom in filter(None, noms.split("\0")):
        if not nom.endswith((".py", ".json")):
            continue
        contenu = secours.git("show", f"{apres}:{nom}").stdout
        try:
            if nom.endswith(".py"):
                compile(contenu.removeprefix("\ufeff"), nom, "exec")
            else:
                json.loads(contenu)
        except (SyntaxError, ValueError) as e:
            return f"{nom} : {e}"
    return None


def verifier() -> None:
    """Un passage complet : récupère, contrôle, applique. Appelé hors du thread principal."""
    tete = secours.git("rev-parse", "HEAD").stdout.strip()
    if secours.charge is None and tete:
        secours.charge = tete
    r = secours.git("fetch", "--quiet", delai=60)
    if r.returncode != 0:
        _avertir(f"git fetch a échoué : {r.stderr.strip()}")
        return
    cible = secours.git("rev-parse", "@{upstream}").stdout.strip()
    if not tete or not cible or cible == tete:
        return
    if secours.git("merge-base", "--is-ancestor", tete, cible).returncode != 0:
        if secours.git("merge-base", "--is-ancestor", cible, tete).returncode != 0:
            _avertir("la branche du PC et celle de GitHub ont divergé, mise à jour impossible")
        return  # sinon : commits locaux pas encore poussés, rien à récupérer

    court = cible[:8]
    if cible == secours.lire_etat().get("refuse"):
        _avertir(f"{court} a planté au démarrage, j'attends le commit suivant")
        return
    maintenant = time.monotonic()
    if maintenant < _pas_avant.get(cible, 0.0):
        return
    verdict = verdict_github(cible)
    if verdict == "rouge":
        _pas_avant[cible] = maintenant + _RELANCE_ROUGE
        _avertir(f"{court} n'est pas appliqué, sa vérification GitHub est rouge")
        return
    if verdict == "attente" and maintenant - _vu.setdefault(cible, maintenant) < _PATIENCE:
        return
    erreur = erreur_locale(tete, cible)
    if erreur:
        _pas_avant[cible] = float("inf")
        _avertir(f"{court} n'est pas appliqué, {erreur}")
        return
    application.set()
    try:
        r = secours.git("merge", "--ff-only", "--quiet", cible, delai=60)
    finally:
        application.clear()
    if r.returncode != 0:
        _avertir(f"{court} n'est pas appliqué : {r.stderr.strip()}")
    else:
        logging.info("Mode dev : code mis à jour, %s (vérification GitHub : %s)", court, verdict)
