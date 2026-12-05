"""Masque la barre des tâches Windows tant que YASB tourne (YASB_HIDE_TASKBAR=1 dans .env).

Le masquage automatique de Windows fait réapparaître la barre native dès que la souris
touche le bas de l'écran, c'est-à-dire juste sous un dock YASB. Ici la barre est vraiment
cachée, re-cachée si l'Explorateur la réaffiche (redémarrage d'explorer.exe, changement
d'écran...), et rendue à la fermeture de YASB. Le menu Démarrer reste sur la touche Windows.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os

_CLASSES = ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")
_SW_HIDE = 0
_SW_SHOWNA = 8
_INTERVALLE_MS = 1500

_timer = None


def _fenetres_barre() -> list[int]:
    """Fenêtres de barre des tâches de l'Explorateur (pas la fausse barre du hook systray de YASB)."""
    user32 = ctypes.windll.user32
    moi = os.getpid()
    trouvees: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def visiter(hwnd, _):
        nom = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, nom, 64)
        if nom.value in _CLASSES:
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != moi:
                trouvees.append(hwnd)
        return True

    user32.EnumWindows(visiter, 0)
    return trouvees


def _cacher() -> None:
    user32 = ctypes.windll.user32
    for hwnd in _fenetres_barre():
        if user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, _SW_HIDE)


def _reafficher() -> None:
    try:
        for hwnd in _fenetres_barre():
            ctypes.windll.user32.ShowWindow(hwnd, _SW_SHOWNA)
    except Exception as e:
        logging.warning("Impossible de réafficher la barre des tâches : %s", e)


def demarrer(app) -> None:
    """Active le masquage si YASB_HIDE_TASKBAR vaut 1/true/oui."""
    global _timer
    if os.environ.get("YASB_HIDE_TASKBAR", "").strip().lower() not in ("1", "true", "oui", "yes"):
        return
    from PyQt6.QtCore import QTimer

    _cacher()
    _timer = QTimer()
    _timer.timeout.connect(_cacher)
    _timer.start(_INTERVALLE_MS)
    app.aboutToQuit.connect(_reafficher)
    logging.info("Barre des tâches Windows masquée (YASB_HIDE_TASKBAR)")
