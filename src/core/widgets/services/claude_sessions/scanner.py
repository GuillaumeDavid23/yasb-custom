"""Lecture des sessions Claude Code à partir de leurs transcriptions JSONL.

Chaque session écrit ``<CLAUDE_CONFIG_DIR>/projects/<dossier encodé>/<id>.jsonl``, une ligne
par message. Seule la fin du fichier est lue : le dernier message suffit à savoir si Claude
travaille, attend une réponse ou attend une autorisation pour un outil.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
from dataclasses import dataclass

from core.widgets.services.claude_usage.claude_api import claude_config_dir

_TAILLE_FIN = 256 * 1024

TRAVAILLE = "travaille"
ATTEND = "attend"
AUTORISATION = "autorisation"
INACTIVE = "inactive"


@dataclass(slots=True)
class Session:
    id: str
    chemin: str
    cwd: str
    projet: str
    etat: str
    derniere_activite: float
    extrait: str
    titre: str = ""  # nom du fil (rename_thread) ou, à défaut, début de la demande
    distante: bool = False  # pilotée à distance (Remote Control), sans onglet de terminal


# Titre déjà trouvé pour chaque transcription : évite de relire son début à chaque scan.
_titres: dict[str, str] = {}
_TAILLE_DEBUT = 96 * 1024
# Sessions à distance : le message de la personne, puis une citation de la personne.
_BALISES_DEMANDE = (
    re.compile(r"<message\s[^>]*>(.*?)</message>", re.DOTALL),
    re.compile(r"<cited\s[^>]*author=\"user\"[^>]*>(.*?)</cited>", re.DOTALL),
)


def _texte_utilisateur(message: dict) -> str:
    contenu = message.get("content")
    if isinstance(contenu, str):
        return contenu
    if isinstance(contenu, list):
        return " ".join(b.get("text", "") for b in contenu if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _demande(texte: str) -> str:
    """Ce que la personne a demandé, sans l'enveloppe XML des sessions à distance."""
    if texte.lstrip().startswith("<"):
        m = next((m for motif in _BALISES_DEMANDE if (m := motif.search(texte))), None)
        if m is None:
            return ""
        texte = m.group(1)
    texte = re.sub(r"<[^>]+>", " ", texte)
    return html.unescape(" ".join(texte.split()))


def _titre_depuis_debut(chemin: str) -> str:
    """Nom du fil s'il a été renommé au début, sinon la première demande de la session."""
    try:
        with open(chemin, "rb") as f:
            debut = f.read(_TAILLE_DEBUT).decode("utf-8", errors="replace")
    except OSError:
        return ""
    premiere = ""
    for brute in debut.splitlines():
        try:
            entree = json.loads(brute)
        except ValueError:
            continue
        if not isinstance(entree, dict) or entree.get("isSidechain"):
            continue
        if entree.get("type") == "assistant":
            renomme = _titre_renomme(entree)
            if renomme:
                return renomme
        elif entree.get("type") == "user" and not premiere:
            texte = _demande(_texte_utilisateur(entree.get("message") or {}))
            if texte and not texte.startswith("[Image"):
                premiere = _resumer(texte, 48)
    return premiere


def _titre_renomme(entree: dict) -> str:
    """Titre donné au fil par l'outil rename_thread, s'il figure dans ce message."""
    contenu = (entree.get("message") or {}).get("content")
    if not isinstance(contenu, list):
        return ""
    for bloc in contenu:
        if (
            isinstance(bloc, dict)
            and bloc.get("type") == "tool_use"
            and str(bloc.get("name", "")).endswith("rename_thread")
            and isinstance(bloc.get("input"), dict)
        ):
            return str(bloc["input"].get("title", "")).strip()
    return ""


def dossier_generique(cwd: str) -> bool:
    """Dossier de lancement qui ne dit rien du projet (racine des projets, dossier personnel)."""
    c = cwd.rstrip("/\\")
    if c.startswith("/"):
        return len(c.split("/")) <= 4  # /home/<utilisateur>/<racine>
    return os.path.normcase(c) == os.path.normcase(os.path.expanduser("~"))


def _lignes_de_fin(chemin: str) -> list[str]:
    with open(chemin, "rb") as f:
        f.seek(0, os.SEEK_END)
        taille = f.tell()
        f.seek(max(0, taille - _TAILLE_FIN))
        donnees = f.read()
    lignes = donnees.decode("utf-8", errors="replace").splitlines()
    return lignes[1:] if taille > _TAILLE_FIN else lignes


def _texte_assistant(message: dict) -> str:
    contenu = message.get("content")
    if isinstance(contenu, str):
        return contenu
    if isinstance(contenu, list):
        for bloc in reversed(contenu):
            if isinstance(bloc, dict) and bloc.get("type") == "text" and bloc.get("text"):
                return bloc["text"]
    return ""


def _resumer(texte: str, n: int = 110) -> str:
    texte = " ".join(texte.split())
    return texte if len(texte) <= n else texte[: n - 1].rstrip() + "…"


def lire_session(chemin: str, maintenant: float, idle_s: float, permission_s: float) -> Session | None:
    try:
        mtime = os.path.getmtime(chemin)
        lignes = _lignes_de_fin(chemin)
    except OSError:
        return None

    cwd = ""
    dernier: dict | None = None
    extrait = ""
    renomme = ""
    distante = False
    for brute in reversed(lignes):
        try:
            entree = json.loads(brute)
        except ValueError:
            continue
        if not isinstance(entree, dict) or entree.get("isSidechain"):
            continue
        if not cwd and entree.get("cwd"):
            cwd = entree["cwd"]
            distante = entree.get("entrypoint") == "sdk-cli"
        if not renomme and entree.get("type") == "assistant":
            renomme = _titre_renomme(entree)
        if entree.get("type") in ("user", "assistant"):
            if dernier is None:
                dernier = entree
            if not extrait and entree.get("type") == "assistant":
                extrait = _texte_assistant(entree.get("message") or {})
        if dernier is not None and cwd and extrait and renomme:
            break
    if dernier is None:
        return None

    inactif_depuis = maintenant - mtime
    message = dernier.get("message") or {}
    if inactif_depuis > idle_s:
        etat = INACTIVE
    elif dernier.get("type") == "assistant":
        arret = message.get("stop_reason")
        if arret == "tool_use":
            etat = AUTORISATION if inactif_depuis > permission_s else TRAVAILLE
        elif arret in ("end_turn", "stop_sequence", "max_tokens"):
            etat = ATTEND
        else:
            etat = TRAVAILLE
    elif "[Request interrupted" in json.dumps(message.get("content", ""))[:400]:
        etat = ATTEND
    else:
        etat = TRAVAILLE

    projet = os.path.basename(cwd.rstrip("/\\")) if cwd else os.path.basename(os.path.dirname(chemin))
    if renomme:
        _titres[chemin] = renomme
    elif chemin not in _titres:
        _titres[chemin] = _titre_depuis_debut(chemin)
    return Session(
        id=os.path.splitext(os.path.basename(chemin))[0],
        chemin=chemin,
        cwd=cwd,
        projet=projet or "?",
        etat=etat,
        derniere_activite=mtime,
        extrait=_resumer(extrait),
        titre=_titres.get(chemin, ""),
        distante=distante,
    )


def scanner(fenetre_s: float, idle_s: float, permission_s: float) -> list[Session]:
    racine = os.path.join(claude_config_dir(), "projects")
    maintenant = time.time()
    sessions: list[Session] = []
    try:
        dossiers = list(os.scandir(racine))
    except OSError:
        return []
    for dossier in dossiers:
        if not dossier.is_dir():
            continue
        try:
            fichiers = list(os.scandir(dossier.path))
        except OSError:
            continue
        for f in fichiers:
            if not f.name.endswith(".jsonl"):
                continue
            try:
                if maintenant - f.stat().st_mtime > fenetre_s:
                    continue
            except OSError:
                continue
            s = lire_session(f.path, maintenant, idle_s, permission_s)
            if s is not None:
                sessions.append(s)
    ordre = {AUTORISATION: 0, ATTEND: 1, TRAVAILLE: 2, INACTIVE: 3}
    sessions.sort(key=lambda s: (ordre.get(s.etat, 9), -s.derniere_activite))
    return sessions
