"""Retrouver l'endroit où tourne une session Claude Code et y amener l'utilisateur.

Session lancée dans un terminal : on cherche, par UI Automation, l'onglet Windows Terminal
dont le titre désigne le projet, on le sélectionne et on passe la fenêtre au premier plan.
Les onglets ouverts par YASB gardent le nom du projet comme titre
(``--suppressApplicationTitle``), ce qui les rend faciles à retrouver.

Session pilotée à distance (Remote Control, entrée ``sdk-cli``) : elle n'a pas d'onglet ;
on ouvre son fil, lu au début de sa transcription, dans l'app Claude Desktop
(lien claude://claude.ai/...) ou à défaut dans le navigateur.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import webbrowser

_CLASSE_WT = "CASCADIA_HOSTING_WINDOW_CLASS"
_UIA_CLASSNAME = 30012
_UIA_CONTROLTYPE = 30003
_UIA_ONGLET = 50019
_UIA_SELECTIONITEM = 10010

_LIEN_FIL = re.compile(r"https://claude\.ai/code/project/chan_[A-Za-z0-9]+\?thread=cmsg_[A-Za-z0-9]+")
_LIEN_SESSION = re.compile(r"https://claude\.ai/code/session_[A-Za-z0-9]+")

_uia = None


def _automation():
    global _uia
    if _uia is None:
        import comtypes.client

        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation

        _uia = comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)
    return _uia


def _score(titre: str, projet: str, cwd: str) -> int:
    """Plus le score est haut, plus l'onglet a de chances d'être celui de la session."""
    t = titre.strip().lower()
    p = projet.lower()
    if not t or not p:
        return 0
    if t == p:
        return 3
    # Titre du shell, par exemple « volkyrias@pc: ~/project/hexoria »
    chemin = cwd.rstrip("/\\").lower()
    formes = [chemin] if chemin else []
    morceaux = chemin.split("/")
    if len(morceaux) > 3 and morceaux[1] == "home":
        formes.append("~/" + "/".join(morceaux[3:]))
    if any(t.endswith(f) for f in formes):
        return 2
    if re.search(rf"(^|[\s/\\:]){re.escape(p)}($|[\s/\\])", t):
        return 1
    return 0


def aller_a_l_onglet(projet: str, cwd: str) -> bool:
    """Sélectionne l'onglet Windows Terminal du projet et l'affiche. Renvoie False s'il est introuvable."""
    try:
        from comtypes.gen.UIAutomationClient import TreeScope_Children, TreeScope_Descendants

        uia = _automation()
        fenetres = uia.GetRootElement().FindAll(
            TreeScope_Children, uia.CreatePropertyCondition(_UIA_CLASSNAME, _CLASSE_WT)
        )
        cond_onglet = uia.CreatePropertyCondition(_UIA_CONTROLTYPE, _UIA_ONGLET)
        meilleur = None
        for i in range(fenetres.Length):
            fenetre = fenetres.GetElement(i)
            onglets = fenetre.FindAll(TreeScope_Descendants, cond_onglet)
            for j in range(onglets.Length):
                onglet = onglets.GetElement(j)
                s = _score(onglet.CurrentName or "", projet, cwd)
                if s and (meilleur is None or s > meilleur[0]):
                    meilleur = (s, fenetre, onglet)
        if meilleur is None:
            return False
        _, fenetre, onglet = meilleur
        from comtypes.gen.UIAutomationClient import IUIAutomationSelectionItemPattern

        motif = onglet.GetCurrentPattern(_UIA_SELECTIONITEM)
        if motif:
            motif.QueryInterface(IUIAutomationSelectionItemPattern).Select()
        _premier_plan(int(fenetre.CurrentNativeWindowHandle))
        return True
    except Exception as e:
        logging.warning("Sessions Claude : recherche de l'onglet impossible : %s", e)
        return False


def _premier_plan(hwnd: int) -> None:
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)


def lien_distant(chemin_transcription: str) -> str:
    """Lien claude.ai du fil d'une session pilotée à distance, lu au début de sa transcription."""
    try:
        with open(chemin_transcription, encoding="utf-8", errors="ignore") as f:
            debut = f.read(512 * 1024)
    except OSError:
        return ""
    for motif in (_LIEN_FIL, _LIEN_SESSION):
        m = motif.search(debut)
        if m:
            return m.group(0)
    return ""


def _app_claude_installee() -> bool:
    """L'app Claude Desktop déclare le protocole claude:// à son installation."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\claude"):
            return True
    except OSError:
        return False


def ouvrir_lien(url: str) -> None:
    """Ouvre un lien claude.ai dans l'app Claude Desktop si elle est installée, sinon dans le navigateur."""
    if url.startswith("https://claude.ai/") and _app_claude_installee():
        try:
            os.startfile("claude://" + url.removeprefix("https://"))  # type: ignore[attr-defined]
            return
        except OSError as e:
            logging.debug("Sessions Claude : app Claude injoignable (%s), passage par le navigateur", e)
    try:
        os.startfile(url)  # type: ignore[attr-defined]
    except OSError:
        webbrowser.open(url)
