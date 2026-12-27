"""Écriture de fichiers sans risque : l'ancien contenu reste intact tant que le nouveau n'est pas complet."""

from __future__ import annotations

import json
import os
import time
from typing import Any


def ecrire_texte(chemin: str, texte: str) -> None:
    """Écrit à côté puis remplace d'un coup : une coupure ou un plantage ne laisse jamais un
    fichier vide ou à moitié écrit. Lève OSError si l'écriture échoue."""
    temp = f"{chemin}.tmp"
    try:
        with open(temp, "w", encoding="utf-8") as f:
            f.write(texte)
            f.flush()
            os.fsync(f.fileno())
        for essai in range(5):
            try:
                os.replace(temp, chemin)
                return
            except PermissionError:
                # Windows refuse tant qu'un autre programme lit le fichier (éditeur, antivirus)
                if essai == 4:
                    raise
                time.sleep(0.05)
    except OSError:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def ecrire_json(chemin: str, donnees: Any) -> None:
    ecrire_texte(chemin, json.dumps(donnees, ensure_ascii=False, indent=2))
