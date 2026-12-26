"""Chrono de facturation par projet.

Les séances sont enregistrées dans ``~/.config/yasb/chrono.json`` : la mesure survit aux
redémarrages du mode dev. Un chrono resté ouvert pendant que le PC était éteint ou en
veille est clos au dernier signe de vie connu, pour ne pas facturer la nuit.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta

from settings import DEFAULT_CONFIG_DIRECTORY

_FICHIER = os.path.join(DEFAULT_CONFIG_DIRECTORY, "chrono.json")
_SILENCE_MAX = 15 * 60  # au-delà, le PC dormait : la séance s'arrête au dernier battement
_CONSERVATION = 400  # jours de séances gardées


def duree(secondes: float) -> str:
    m = int(secondes) // 60
    h, m = divmod(m, 60)
    return f"{h} h {m:02d}" if h else f"{m} min"


class Chrono:
    _instance: Chrono | None = None

    @classmethod
    def instance(cls) -> Chrono:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self) -> None:
        self.seances: list[dict] = []  # {"projet", "debut", "fin"} en secondes epoch
        self.en_cours: dict | None = None  # {"projet", "debut", "vu"}
        self._dernier_enregistrement = 0.0
        self._charger()

    # ----- fichier -----

    def _charger(self) -> None:
        try:
            with open(_FICHIER, encoding="utf-8") as f:
                d = json.load(f)
        except OSError, ValueError:
            return
        self.seances = [s for s in d.get("seances", []) if {"projet", "debut", "fin"} <= s.keys()]
        ec = d.get("en_cours")
        if isinstance(ec, dict) and {"projet", "debut", "vu"} <= ec.keys():
            if time.time() - ec["vu"] > _SILENCE_MAX:
                self._clore(ec, ec["vu"])
                self._enregistrer()
            else:
                self.en_cours = ec

    def _enregistrer(self) -> None:
        limite = time.time() - _CONSERVATION * 86400
        self.seances = [s for s in self.seances if s["fin"] >= limite]
        try:
            temp = _FICHIER + ".tmp"
            with open(temp, "w", encoding="utf-8") as f:
                json.dump({"seances": self.seances, "en_cours": self.en_cours}, f, ensure_ascii=False, indent=1)
            os.replace(temp, _FICHIER)
            self._dernier_enregistrement = time.time()
        except OSError as e:
            logging.warning("Chrono : %s non enregistré : %s", _FICHIER, e)

    def _clore(self, ec: dict, fin: float) -> None:
        if fin - ec["debut"] >= 60:  # moins d'une minute : clic par erreur
            self.seances.append({"projet": ec["projet"], "debut": ec["debut"], "fin": fin})

    # ----- actions -----

    def demarrer(self, projet: str) -> None:
        maintenant = time.time()
        if self.en_cours is not None:
            if self.en_cours["projet"] == projet:
                return
            self._clore(self.en_cours, maintenant)
        self.en_cours = {"projet": projet, "debut": maintenant, "vu": maintenant}
        self._enregistrer()

    def arreter(self) -> None:
        if self.en_cours is None:
            return
        self._clore(self.en_cours, time.time())
        self.en_cours = None
        self._enregistrer()

    def battement(self) -> None:
        """Appelé régulièrement : détecte une veille et garde le fichier à jour."""
        if self.en_cours is None:
            return
        maintenant = time.time()
        if maintenant - self.en_cours["vu"] > _SILENCE_MAX:
            projet = self.en_cours["projet"]
            self._clore(self.en_cours, self.en_cours["vu"])
            # Au réveil, on reprend sur le même projet : il suffit de l'arrêter si besoin.
            self.en_cours = {"projet": projet, "debut": maintenant, "vu": maintenant}
            self._enregistrer()
            return
        self.en_cours["vu"] = maintenant
        if maintenant - self._dernier_enregistrement > 120:
            self._enregistrer()

    # ----- lecture -----

    def ecoule(self) -> float:
        return time.time() - self.en_cours["debut"] if self.en_cours else 0.0

    def totaux(self, depuis: float) -> dict[str, float]:
        """Temps par projet depuis ``depuis`` (séance en cours comprise), du plus long au plus court."""
        tot: dict[str, float] = {}
        seances = list(self.seances)
        if self.en_cours is not None:
            seances.append({"projet": self.en_cours["projet"], "debut": self.en_cours["debut"], "fin": time.time()})
        for s in seances:
            d = max(s["debut"], depuis)
            if s["fin"] > d:
                tot[s["projet"]] = tot.get(s["projet"], 0.0) + s["fin"] - d
        return dict(sorted(tot.items(), key=lambda kv: -kv[1]))

    @staticmethod
    def debut_jour() -> float:
        return datetime.combine(date.today(), datetime.min.time()).timestamp()

    @staticmethod
    def debut_semaine() -> float:
        lundi = date.today() - timedelta(days=date.today().weekday())
        return datetime.combine(lundi, datetime.min.time()).timestamp()

    def recap(self, depuis: float, titre: str) -> str:
        tot = self.totaux(depuis)
        lignes = [f"{titre} : {duree(sum(tot.values()))}"]
        for projet, s in tot.items():
            heures = f"{s / 3600:.2f}".replace(".", ",")  # virgule sur le nombre, pas sur « hexoria.fr »
            lignes.append(f"- {projet} : {duree(s)} ({heures} h)")
        return "\n".join(lignes)
