"""Lecture des sessions Claude Code à partir de leurs transcriptions JSONL.

Chaque session écrit ``<CLAUDE_CONFIG_DIR>/projects/<dossier encodé>/<id>.jsonl``, une ligne
par message. Le dernier message suffit à savoir si Claude travaille, attend une réponse ou
attend une autorisation pour un outil. Au premier passage, seule la fin du fichier est lue ;
ensuite, uniquement ce qui a été ajouté, et rien si le fichier n'a pas changé.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any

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


@dataclass(slots=True)
class _Suivi:
    """Ce qu'on sait d'une transcription, et jusqu'où elle a été lue."""

    mtime: float = 0.0
    taille: int = 0
    position: int = 0
    cwd: str = ""
    distante: bool = False
    dernier: str = ""  # "user" ou "assistant"
    arret: str = ""
    interrompu: bool = False
    extrait: str = ""
    renomme: str = ""

    def ajouter(self, brute: bytes) -> bool:
        """Prend en compte une ligne du fichier. Faux si elle n'est pas complète ou illisible."""
        try:
            entree: Any = json.loads(brute)
        except ValueError:
            return False
        if not isinstance(entree, dict) or entree.get("isSidechain"):
            return True
        if entree.get("cwd"):
            self.cwd = entree["cwd"]
            self.distante = entree.get("entrypoint") == "sdk-cli"
        if entree.get("type") not in ("user", "assistant"):
            return True
        message = entree.get("message") or {}
        self.dernier = entree["type"]
        self.arret = message.get("stop_reason") or ""
        self.interrompu = "[Request interrupted" in json.dumps(message.get("content", ""))[:400]
        if self.dernier == "assistant":
            self.extrait = _resumer(_texte_assistant(message)) or self.extrait
            self.renomme = _titre_renomme(entree) or self.renomme
        return True


_suivis: dict[str, _Suivi] = {}


def _suivre(chemin: str) -> _Suivi:
    """Met à jour le suivi d'une transcription en ne lisant que les octets nouveaux."""
    st = os.stat(chemin)
    suivi = _suivis.get(chemin)
    if suivi is not None and (suivi.mtime, suivi.taille) == (st.st_mtime, st.st_size):
        return suivi
    if suivi is None or st.st_size < suivi.position:
        suivi = _Suivi()  # nouveau fichier, ou fichier réécrit plus court
    debut = max(suivi.position, st.st_size - _TAILLE_FIN)
    with open(chemin, "rb") as f:
        f.seek(debut)
        donnees = f.read(st.st_size - debut)
    if debut > suivi.position:  # on arrive au milieu d'une ligne
        coupe = donnees.find(b"\n") + 1
        debut += coupe
        donnees = donnees[coupe:]
    fin = donnees.rfind(b"\n") + 1
    for brute in donnees[:fin].split(b"\n"):
        if brute.strip():
            suivi.ajouter(brute)
    # Dernière ligne sans retour : peut-être encore en cours d'écriture, relue sinon au prochain passage
    reste = donnees[fin:]
    complet = not reste.strip() or suivi.ajouter(reste)
    suivi.position = debut + (len(donnees) if complet else fin)
    suivi.mtime, suivi.taille = st.st_mtime, st.st_size
    _suivis[chemin] = suivi
    return suivi


def lire_session(chemin: str, maintenant: float, idle_s: float, permission_s: float) -> Session | None:
    try:
        suivi = _suivre(chemin)
    except OSError:
        return None
    if not suivi.dernier:
        return None

    mtime, cwd = suivi.mtime, suivi.cwd
    inactif_depuis = maintenant - mtime
    if inactif_depuis > idle_s:
        etat = INACTIVE
    elif suivi.dernier == "assistant":
        if suivi.arret == "tool_use":
            etat = AUTORISATION if inactif_depuis > permission_s else TRAVAILLE
        elif suivi.arret in ("end_turn", "stop_sequence", "max_tokens"):
            etat = ATTEND
        else:
            etat = TRAVAILLE
    elif suivi.interrompu:
        etat = ATTEND
    else:
        etat = TRAVAILLE

    projet = os.path.basename(cwd.rstrip("/\\")) if cwd else os.path.basename(os.path.dirname(chemin))
    if suivi.renomme:
        _titres[chemin] = suivi.renomme
    elif chemin not in _titres:
        _titres[chemin] = _titre_depuis_debut(chemin)
    return Session(
        id=os.path.splitext(os.path.basename(chemin))[0],
        chemin=chemin,
        cwd=cwd,
        projet=projet or "?",
        etat=etat,
        derniere_activite=mtime,
        extrait=suivi.extrait,
        titre=_titres.get(chemin, ""),
        distante=suivi.distante,
    )


def scanner(fenetre_s: float, idle_s: float, permission_s: float) -> list[Session]:
    racine = os.path.join(claude_config_dir(), "projects")
    maintenant = time.time()
    sessions: list[Session] = []
    vus: set[str] = set()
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
            vus.add(f.path)
            s = lire_session(f.path, maintenant, idle_s, permission_s)
            if s is not None:
                sessions.append(s)
    for chemin in _suivis.keys() - vus:
        del _suivis[chemin]
    ordre = {AUTORISATION: 0, ATTEND: 1, TRAVAILLE: 2, INACTIVE: 3}
    sessions.sort(key=lambda s: (ordre.get(s.etat, 9), -s.derniere_activite))
    return sessions
