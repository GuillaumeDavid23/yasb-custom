"""Accès à Home Assistant par son API REST, partagé par tous les widgets.

Adresse et jeton lus dans ~/.config/yasb/.env : HA_URL et HA_TOKEN (jeton d'accès longue
durée). Les états sont relus toutes les 30 s, ou toutes les 5 s quand une fenêtre est
ouverte (rythme_rapide). Tout passe hors du thread de l'interface. Au premier relevé,
les entités utiles sont listées dans yasb.log pour régler la config.
"""

from __future__ import annotations

import json
import logging
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import certifi
from PyQt6.QtCore import QObject, QTimer, pyqtSignal


def configure() -> bool:
    return bool(os.environ.get("HA_URL") and os.environ.get("HA_TOKEN"))


def _requete(methode: str, chemin: str, donnees: dict | None = None, timeout: float = 8) -> Any:
    base = os.environ.get("HA_URL", "").rstrip("/")
    jeton = os.environ.get("HA_TOKEN", "")
    corps = json.dumps(donnees).encode("utf-8") if donnees is not None else None
    req = urllib.request.Request(
        f"{base}{chemin}",
        data=corps,
        method=methode,
        headers={"Authorization": f"Bearer {jeton}", "Content-Type": "application/json"},
    )
    contexte = ssl.create_default_context(cafile=certifi.where()) if base.startswith("https") else None
    with urllib.request.urlopen(req, timeout=timeout, context=contexte) as r:
        brut = r.read()
    return json.loads(brut) if brut else None


class HomeAssistant(QObject):
    """Singleton : un seul relevé partagé, quel que soit le nombre de widgets."""

    etats = pyqtSignal(dict)  # entity_id -> état complet
    connexion = pyqtSignal(bool)  # Home Assistant répond de nouveau, ou ne répond plus
    erreur = pyqtSignal(str)  # une commande n'a pas abouti

    _instance: HomeAssistant | None = None

    @classmethod
    def instance(cls) -> HomeAssistant:
        if cls._instance is None:
            cls._instance = HomeAssistant()
        return cls._instance

    def __init__(self) -> None:
        super().__init__()
        self.dernier: dict[str, dict] = {}
        self.en_ligne = True
        self.motif = ""  # pourquoi il est hors ligne, en clair
        self.derniere_lecture: float | None = None
        self._echecs = 0
        self._verrou = threading.Lock()
        self._rapides = 0
        self._entites_journalisees = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.rafraichir)
        self._timer.start(30_000)
        QTimer.singleShot(0, self.rafraichir)

    def rythme_rapide(self, actif: bool) -> None:
        self._rapides = max(0, self._rapides + (1 if actif else -1))
        self._timer.setInterval(5_000 if self._rapides else 30_000)
        if actif:
            self.rafraichir()

    def rafraichir(self) -> None:
        if not configure() or not self._verrou.acquire(blocking=False):
            return

        def tache() -> None:
            try:
                liste = _requete("GET", "/api/states")
                etats = {e["entity_id"]: e for e in liste if isinstance(e, dict) and "entity_id" in e}
                self.dernier = etats
                self.derniere_lecture = time.time()
                self._noter_succes()
                if not self._entites_journalisees:
                    self._entites_journalisees = True
                    self._journaliser(etats)
                self.etats.emit(etats)
            except (urllib.error.URLError, OSError, ValueError) as e:
                self._noter_echec(e)
            finally:
                self._verrou.release()

        threading.Thread(target=tache, daemon=True, name="HomeAssistant").start()

    def _noter_succes(self) -> None:
        self._echecs = 0
        if not self.en_ligne:
            self.en_ligne = True
            self.motif = ""
            logging.info("Home Assistant répond de nouveau")
            self.connexion.emit(True)

    def _noter_echec(self, e: Exception) -> None:
        """Hors ligne au deuxième échec de suite : un seul relevé perdu n'est pas une panne."""
        self._echecs += 1
        if not self.en_ligne or (self._echecs < 2 and self.dernier):
            return
        refuse = isinstance(e, urllib.error.HTTPError) and e.code in (401, 403)
        self.motif = "refuse le jeton d'accès" if refuse else "ne répond pas"
        self.en_ligne = False
        logging.warning("Home Assistant %s : %s", self.motif, e)
        self.connexion.emit(False)

    @staticmethod
    def _journaliser(etats: dict[str, dict]) -> None:
        """Une fois au démarrage : les entités utiles, pour régler la config sans deviner."""
        utiles = []
        for eid, e in sorted(etats.items()):
            dom = eid.split(".", 1)[0]
            attrs = e.get("attributes", {})
            if (
                dom in ("climate", "script", "scene", "cover", "light", "switch", "lock", "alarm_control_panel", "fan")
                or (
                    dom == "binary_sensor"
                    and attrs.get("device_class") in ("opening", "door", "window", "motion", "occupancy")
                )
                or (
                    dom == "sensor"
                    and (
                        attrs.get("device_class") in ("battery", "power", "energy", "monetary", "temperature", "enum")
                        or attrs.get("unit_of_measurement") in ("€", "EUR", "W", "kW", "%")
                        or "tempo" in eid
                    )
                )
            ):
                utiles.append(
                    f"  {eid} = {e.get('state')} {attrs.get('unit_of_measurement', '')} ({attrs.get('friendly_name', '')})"
                )
        # Liste complète dans un fichier à part (le journal reste lisible)
        try:
            from settings import DEFAULT_CONFIG_DIRECTORY

            with open(os.path.join(DEFAULT_CONFIG_DIRECTORY, "ha-entites.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(utiles) + "\n")
        except OSError:
            pass
        logging.info("Home Assistant : %d entités, %d utiles listées dans ha-entites.txt", len(etats), len(utiles))

    def appeler(self, domaine: str, service: str, donnees: dict) -> None:
        def tache() -> None:
            try:
                _requete("POST", f"/api/services/{domaine}/{service}", donnees)
            except (urllib.error.URLError, OSError, ValueError) as e:
                logging.warning("Home Assistant : %s.%s a échoué : %s", domaine, service, e)
                self.erreur.emit(str(e))
            # relecture rapide pour afficher le nouvel état
            threading.Timer(1.0, self.rafraichir).start()

        threading.Thread(target=tache, daemon=True, name="HomeAssistantAppel").start()
