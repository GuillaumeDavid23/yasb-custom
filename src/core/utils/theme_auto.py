"""Thème jour / nuit automatique, calé sur le lever et le coucher du soleil.

Activé par YASB_THEME_AUTO=1 dans ~/.config/yasb/.env. À chaque changement de période :

- le bloc délimité par /* THEME-NUIT:DEBUT */ et /* THEME-NUIT:FIN */ à la fin de
  styles.css reçoit le contenu de theme-nuit.css la nuit, et se vide le jour (YASB recharge
  alors le style tout seul) ;
- le fond d'écran passe de YASB_FOND_JOUR à YASB_FOND_NUIT, s'ils sont indiqués.

Position : YASB_LATITUDE / YASB_LONGITUDE (Boufflers par défaut). Décalages en minutes :
YASB_NUIT_AVANT (la nuit commence N minutes avant le coucher, 20 par défaut) et
YASB_JOUR_APRES (le jour commence N minutes après le lever, 20 par défaut).
YASB_THEME_FORCE=jour|nuit fige la période (pratique pour régler le thème).
"""

from __future__ import annotations

import ctypes
import logging
import math
import os
import threading
from datetime import UTC, date, datetime, timedelta

from core.utils import mode_dev
from core.utils.fichiers import ecrire_texte
from settings import DEFAULT_CONFIG_DIRECTORY

DEBUT = "/* THEME-NUIT:DEBUT (géré automatiquement, ne pas modifier) */"
FIN = "/* THEME-NUIT:FIN */"

_timer = None
_periode: str | None = None
_mtime_source: float | None = None


def soleil(jour: date, lat: float, lon: float) -> tuple[datetime | None, datetime | None]:
    """Lever et coucher du soleil (UTC), algorithme de la NOAA, précision de l'ordre de la minute."""
    n = jour.timetuple().tm_yday
    gamma = 2 * math.pi / 365 * (n - 1)
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    phi = math.radians(lat)
    cos_ha = math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl)) - math.tan(phi) * math.tan(decl)
    if not -1 <= cos_ha <= 1:
        return None, None  # jour ou nuit polaire
    ha = math.degrees(math.acos(cos_ha))
    minuit = datetime(jour.year, jour.month, jour.day, tzinfo=UTC)
    lever = minuit + timedelta(minutes=720 - 4 * (lon + ha) - eqtime)
    coucher = minuit + timedelta(minutes=720 - 4 * (lon - ha) - eqtime)
    return lever, coucher


def _env_float(nom: str, defaut: float) -> float:
    try:
        return float(os.environ.get(nom, "").replace(",", ".") or defaut)
    except ValueError:
        return defaut


def periode_actuelle(maintenant: datetime | None = None) -> str:
    # relu dans le .env à chaque vérification : forcer ou libérer la période sans redémarrer
    force = os.environ.get("YASB_THEME_FORCE", "")
    try:
        from dotenv import dotenv_values

        force = dotenv_values(os.path.join(DEFAULT_CONFIG_DIRECTORY, ".env")).get("YASB_THEME_FORCE") or ""
    except Exception:
        pass
    force = force.strip().lower()
    if force in ("jour", "nuit"):
        return force
    maintenant = maintenant or datetime.now(UTC)
    lat = _env_float("YASB_LATITUDE", 50.262)
    lon = _env_float("YASB_LONGITUDE", 2.020)
    lever, coucher = soleil(maintenant.date(), lat, lon)
    if lever is None or coucher is None:
        return "jour"
    jour_debut = lever + timedelta(minutes=_env_float("YASB_JOUR_APRES", 20))
    nuit_debut = coucher - timedelta(minutes=_env_float("YASB_NUIT_AVANT", 20))
    return "jour" if jour_debut <= maintenant < nuit_debut else "nuit"


def _appliquer_css(periode: str) -> bool:
    styles = os.path.join(DEFAULT_CONFIG_DIRECTORY, "styles.css")
    source = os.path.join(DEFAULT_CONFIG_DIRECTORY, "theme-nuit.css")
    try:
        with open(styles, encoding="utf-8") as f:
            texte = f.read()
    except OSError:
        return False
    contenu = ""
    if periode == "nuit":
        try:
            with open(source, encoding="utf-8") as f:
                contenu = f.read().strip()
        except OSError:
            logging.warning("Thème nuit : %s introuvable", source)
    bloc = f"{DEBUT}\n{contenu}\n{FIN}" if contenu else f"{DEBUT}\n{FIN}"
    if DEBUT in texte and FIN in texte:
        a = texte.index(DEBUT)
        b = texte.index(FIN, a) + len(FIN)
        nouveau = texte[:a] + bloc + texte[b:]
    else:
        nouveau = texte.rstrip() + "\n\n" + bloc + "\n"
    if nouveau == texte:
        return False
    ecrire_texte(styles, nouveau)
    mode_dev.deja_applique(styles)
    return True


def _appliquer_fond(periode: str) -> None:
    chemin = os.environ.get("YASB_FOND_NUIT" if periode == "nuit" else "YASB_FOND_JOUR", "").strip().strip('"')
    if not chemin or not os.path.isfile(chemin):
        return

    def tache() -> None:
        # SPI_SETDESKWALLPAPER, mise à jour du profil et diffusion du changement
        ok = ctypes.windll.user32.SystemParametersInfoW(20, 0, chemin, 3)
        if not ok:
            logging.warning("Thème %s : fond d'écran non appliqué (%s)", periode, chemin)

    threading.Thread(target=tache, daemon=True, name="ThemeFond").start()


def _verifier() -> None:
    global _periode, _mtime_source
    try:
        p = periode_actuelle()
        try:
            mtime = os.path.getmtime(os.path.join(DEFAULT_CONFIG_DIRECTORY, "theme-nuit.css"))
        except OSError:
            mtime = None
        if p == _periode:
            # theme-nuit.css retouché pendant la nuit : on réinjecte sans attendre le lendemain
            if p == "nuit" and mtime != _mtime_source and _appliquer_css(p):
                logging.info("Thème nuit : style mis à jour")
            _mtime_source = mtime
            return
        _mtime_source = mtime
        _periode = p
        css_change = _appliquer_css(p)
        _appliquer_fond(p)
        logging.info("Thème %s appliqué%s", p, "" if css_change else " (style déjà à jour)")
    except Exception:
        logging.exception("Thème jour/nuit : échec")


def _actif() -> bool:
    return os.environ.get("YASB_THEME_AUTO", "").strip().lower() in ("1", "true", "oui", "yes")


def preparer() -> None:
    """À appeler avant la lecture de styles.css : la barre démarre directement avec le bon
    thème (sinon le changement écrit au démarrage passerait inaperçu)."""
    if _actif():
        _verifier()


def demarrer() -> None:
    global _timer
    if not _actif():
        return
    from PyQt6.QtCore import QTimer

    _verifier()
    _timer = QTimer()
    _timer.timeout.connect(_verifier)
    _timer.start(60_000)
    lever, coucher = soleil(date.today(), _env_float("YASB_LATITUDE", 50.262), _env_float("YASB_LONGITUDE", 2.020))
    if lever and coucher:
        logging.info(
            "Thème jour/nuit actif : lever %s, coucher %s",
            lever.astimezone().strftime("%H:%M"),
            coucher.astimezone().strftime("%H:%M"),
        )
