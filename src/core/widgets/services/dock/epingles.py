"""Applications épinglées dans le dock (widget applications).

Le dock déclare ici les applis qu'il affiche ; la barre des tâches s'en sert pour ne pas
afficher une deuxième fois une appli déjà présente dans le dock, et le dock pour savoir
quelles fenêtres appartiennent à chacune de ses icônes.

Une icône du dock est reconnue à partir de son `launch` :
- `shell:AppsFolder\\<AUMID>` : l'identifiant d'appli Windows (AUMID) de la fenêtre ;
- `explorer.exe` suivi d'une appli (`shell:AppsFolder\\...`, raccourci, programme) : l'appli
  visée, jamais l'Explorateur, qui n'est ici qu'un lanceur ;
- un chemin ou un nom d'exécutable (`C:\\...\\slack.exe`, `explorer.exe`) : le processus ;
- un raccourci `.lnk` : son AUMID et l'exécutable qu'il lance.
- `Update.exe --processStart appli.exe` (Slack, Claude, Discord) : l'appli lancée ;
- en plus, le nom de l'icône (`name`) comparé au nom du processus (Zen → zen.exe), utile
  quand `launch` passe par un raccourci ou un AUMID qui ne ressemble pas à la fenêtre.
Le champ `process` de la config force le ou les processus quand rien de tout ça ne suffit
(appli Chrome, script, URL).
"""

import logging
import ntpath
import re
import shlex
from typing import Any

from PyQt6.QtCore import QObject, pyqtSignal

# Lanceurs dont la fenêtre appartient à un autre processus
_ALIAS_EXE = {
    "wt.exe": "windowsterminal.exe",
    "code.cmd": "code.exe",
}
# Applis dont la fenêtre ne donne pas toujours l'AUMID : leur programme est connu
_AUMID_EXE = {
    "microsoft.windows.explorer": "explorer.exe",
    "microsoft.visualstudiocode": "code.exe",
    "docker.dockerforwindows.settings": "docker desktop.exe",
}
_PREFIXE_APPSFOLDER = re.compile(r'^"?shell:appsfolder[\\/]', re.IGNORECASE)
# Installateurs et outils de mise à jour : « Slack Setup.exe » n'est pas Slack
_MOTS_INSTALLATEUR = {"setup", "install", "installer", "uninstall", "uninstaller", "update", "updater"}
# Fenêtres de console (cmd, PowerShell, WSL) : leur processus est le shell, pas le
# terminal ; elles reviennent à l'icône Terminal du dock
_CLASSES_TERMINAL = {"consolewindowclass", "cascadia_hosting_window_class"}
# Navigateurs : `chrome.exe --app-id=...` ouvre une appli web, pas le navigateur entier
_NAVIGATEURS = {"chrome.exe", "chrome_proxy.exe", "msedge.exe", "msedge_proxy.exe", "brave.exe", "zen.exe"}


class Correspondance:
    """Ce qui permet de reconnaître les fenêtres d'une icône du dock."""

    def __init__(self, exes: set[str] | None = None, aumids: set[str] | None = None, nom: str = ""):
        self.exes = exes or set()
        self.aumids = aumids or set()
        self.classes: set[str] = set()
        # Nom de l'icône réduit aux lettres et chiffres (« Zen » → « zen »)
        self.nom = nom

    def vide(self) -> bool:
        return not self.exes and not self.aumids and not self.nom and not self.classes

    def __eq__(self, autre: object) -> bool:
        return isinstance(autre, Correspondance) and (self.exes, self.aumids, self.nom, self.classes) == (
            autre.exes,
            autre.aumids,
            autre.nom,
            autre.classes,
        )

    def __hash__(self) -> int:
        return hash((frozenset(self.exes), frozenset(self.aumids), self.nom, frozenset(self.classes)))


def _reduire(texte: str) -> str:
    return "".join(c for c in texte.lower() if c.isalnum())


def _nom_correspond(nom: str, exe: str) -> bool:
    """« Zen » ↔ zen.exe, « Spark » ↔ Spark Desktop.exe, « Slack » ↔ slack.exe.

    Le nom doit être tout le programme ou son premier mot entier : « Code » ne prend ni
    CodeSetup.exe ni codeium.exe."""
    if not nom or not exe:
        return False
    racine = exe.lower().removesuffix(".exe")
    if _reduire(racine) == nom:
        return True
    mots = re.findall(r"[^\W_]+", racine)
    return len(nom) >= 4 and bool(mots) and mots[0] == nom and not _MOTS_INSTALLATEUR.intersection(mots)


def _premier_element(commande: str) -> tuple[str, str]:
    """Sépare le programme de ses arguments, guillemets compris."""
    commande = commande.strip()
    if commande.startswith('"'):
        fin = commande.find('"', 1)
        if fin != -1:
            return commande[1:fin], commande[fin + 1 :].strip()
    # Chemin sans guillemets qui contient des espaces (C:\Program Files\...\appli.exe)
    fin_exe = commande.lower().find(".exe")
    if fin_exe != -1 and (len(commande) == fin_exe + 4 or commande[fin_exe + 4] == " "):
        return commande[: fin_exe + 4], commande[fin_exe + 4 :].strip()
    try:
        morceaux = shlex.split(commande, posix=False)
    except ValueError:
        morceaux = commande.split()
    if not morceaux:
        return "", ""
    return morceaux[0].strip('"'), commande[len(morceaux[0]) :].strip()


def _exe(nom: str) -> str:
    nom = ntpath.basename(nom.strip().strip('"')).lower()
    if nom and "." not in nom:
        # Commande sans extension (wt, code, notepad) : c'est l'exécutable du même nom
        nom += ".exe"
    return _ALIAS_EXE.get(nom, nom)


def _depuis_raccourci(chemin: str) -> Correspondance:
    resultat = Correspondance()
    try:
        from core.utils.win32.aumid import get_aumid_from_shortcut

        aumid = get_aumid_from_shortcut(chemin)
        if aumid:
            resultat.aumids.add(aumid.lower())
    except Exception as e:
        logging.debug("Dock : AUMID du raccourci %s illisible : %s", chemin, e)
    try:
        from core.utils.win32.bindings.ole32 import create_dispatch

        raccourci = create_dispatch("WScript.Shell").CreateShortcut(chemin)
        cible = str(raccourci.TargetPath or "")
        if cible.lower().endswith(".exe"):
            vise = _depuis_programme(cible, str(raccourci.Arguments or ""))
            resultat.exes |= vise.exes
            resultat.aumids |= vise.aumids
    except Exception as e:
        logging.debug("Dock : cible du raccourci %s illisible : %s", chemin, e)
    return resultat


def correspondance_pour(launch: str, process: str | list[str] | None = None, nom: str | None = None) -> Correspondance:
    """Construit la correspondance d'une icône à partir de sa config."""
    resultat = _depuis_lancement(launch, process)
    if not process and nom:
        resultat.nom = _reduire(nom)
    if (
        "windowsterminal.exe" in resultat.exes
        or any(a.startswith("microsoft.windowsterminal") for a in resultat.aumids)
        or resultat.nom in ("terminal", "windowsterminal")
    ):
        resultat.exes.update({"windowsterminal.exe", "openconsole.exe", "conhost.exe"})
        resultat.classes.update(_CLASSES_TERMINAL)
    return resultat


def _depuis_lancement(launch: str, process: str | list[str] | None) -> Correspondance:
    if process:
        noms = [process] if isinstance(process, str) else process
        return Correspondance(exes={_exe(n) for n in noms if n.strip()})

    launch = (launch or "").strip()
    if _PREFIXE_APPSFOLDER.match(launch):
        return _depuis_appsfolder(launch)

    programme, arguments = _premier_element(launch)
    if not programme or "://" in programme:
        return Correspondance()
    if programme.lower().endswith(".lnk"):
        return _depuis_raccourci(programme)
    return _depuis_programme(programme, arguments)


def _depuis_appsfolder(cible: str) -> Correspondance:
    """`shell:AppsFolder\\<AUMID>` : l'AUMID peut contenir des espaces (chemin d'une appli classique)."""
    aumid = _PREFIXE_APPSFOLDER.sub("", cible.strip()).strip().strip('"').lower()
    if not aumid:
        return Correspondance()
    resultat = Correspondance(aumids={aumid})
    # Applis classiques listées par leur chemin ({GUID}\Dossier\appli.exe)
    if aumid.endswith(".exe"):
        resultat.exes.add(_exe(aumid))
    elif aumid in _AUMID_EXE:
        resultat.exes.add(_AUMID_EXE[aumid])
    return resultat


def _depuis_programme(programme: str, arguments: str) -> Correspondance:
    exe = _exe(programme)
    if exe == "explorer.exe" and arguments.strip():
        # L'Explorateur ne sert que de lanceur : c'est l'appli visée qui compte
        if _PREFIXE_APPSFOLDER.match(arguments.strip()):
            return _depuis_appsfolder(arguments)
        vise = arguments.strip().strip('"')
        if vise.lower().endswith((".lnk", ".exe")) and not vise.startswith("/"):
            return _depuis_lancement(f'"{vise}"', None)
    if exe == "update.exe":
        # Lanceur Squirrel : Update.exe --processStart "slack.exe"
        morceaux = arguments.replace('"', " ").split()
        for i, m in enumerate(morceaux[:-1]):
            if m.lower() in ("--processstart", "--processstartandwait"):
                return Correspondance(exes={_exe(morceaux[i + 1])})
        return Correspondance()
    if exe in _NAVIGATEURS and "--app-id" in arguments.lower():
        return Correspondance()
    if exe.endswith(".exe"):
        return Correspondance(exes={exe})
    return Correspondance()


def fenetre_valide(window_data: dict[str, Any]) -> bool:
    """Fenêtre d'appli visible dans une barre des tâches (même filtre de base que la barre)."""
    return (
        bool((window_data.get("title") or "").strip())
        and window_data.get("process_name") is not None
        and bool(window_data.get("is_app_window", window_data.get("can_minimize", True)))
    )


class _CacheAumid:
    """L'AUMID d'une fenêtre ne change pas : lu une fois par fenêtre."""

    def __init__(self):
        self._valeurs: dict[int, str] = {}

    def lire(self, hwnd: int) -> str:
        if hwnd not in self._valeurs:
            try:
                from core.utils.win32.aumid import get_aumid_for_window

                self._valeurs[hwnd] = (get_aumid_for_window(hwnd) or "").lower()
            except Exception:
                self._valeurs[hwnd] = ""
        return self._valeurs[hwnd]

    def oublier(self, hwnd: int) -> None:
        self._valeurs.pop(hwnd, None)


cache_aumid = _CacheAumid()


def correspond(hwnd: int, window_data: dict[str, Any], c: Correspondance) -> bool:
    if c.vide():
        return False
    if c.exes:
        exe = (window_data.get("process_name") or "").lower()
        if not exe and window_data.get("process_path"):
            exe = ntpath.basename(window_data["process_path"]).lower()
        if exe in c.exes:
            return True
    if c.classes and (window_data.get("class_name") or "").lower() in c.classes:
        return True
    if c.nom:
        exe = (window_data.get("process_name") or "").lower()
        if _nom_correspond(c.nom, exe):
            return True
    return bool(c.aumids) and cache_aumid.lire(hwnd) in c.aumids


class _RegistreDock(QObject):
    """Applis épinglées de tous les docks ouverts (un dock par écran)."""

    modifie = pyqtSignal()

    def __init__(self):
        super().__init__()
        self._par_dock: dict[int, list[Correspondance]] = {}

    def declarer(self, dock: QObject, correspondances: list[Correspondance]) -> None:
        cle = id(dock)
        utiles = [c for c in correspondances if not c.vide()]
        if self._par_dock.get(cle) == utiles:
            return
        nouveau = cle not in self._par_dock
        self._par_dock[cle] = utiles
        if nouveau:
            dock.destroyed.connect(lambda *_: self.retirer(cle))
        self.modifie.emit()

    def retirer(self, cle: int) -> None:
        if self._par_dock.pop(cle, None) is None:
            return
        try:
            self.modifie.emit()
        except RuntimeError:
            pass  # fermeture de YASB : le registre est détruit avant les docks

    def est_dans_le_dock(self, hwnd: int, window_data: dict[str, Any]) -> bool:
        return any(correspond(hwnd, window_data, c) for liste in self._par_dock.values() for c in liste)


_registre: _RegistreDock | None = None


def registre() -> _RegistreDock:
    global _registre
    if _registre is None:
        _registre = _RegistreDock()
    return _registre
