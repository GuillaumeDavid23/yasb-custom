"""Écriture sans risque des réglages et rechargement du style après un remplacement."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from watchdog.events import FileMovedEvent

from core import watcher
from core.utils.fichiers import ecrire_json, ecrire_texte


def test_echec_garde_l_ancien_contenu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fichier = tmp_path / "dock.json"
    ecrire_json(str(fichier), {"ordre": ["é"]})
    avant = fichier.read_text(encoding="utf-8")

    def refuse(*_a: object) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(PermissionError):
        ecrire_texte(str(fichier), "nouveau")
    assert fichier.read_text(encoding="utf-8") == avant
    assert [f.name for f in tmp_path.iterdir()] == ["dock.json"]


def test_style_recharge_apres_remplacement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    styles = tmp_path / "styles.css"
    styles.write_text(".a { color: red; }", encoding="utf-8")
    monkeypatch.setattr(watcher, "get_stylesheet_path", lambda: str(styles))
    monkeypatch.setattr(watcher, "get_config_path", lambda: str(tmp_path / "config.yaml"))
    recharges: list[bool] = []
    barre = SimpleNamespace(
        config=SimpleNamespace(watch_stylesheet=True, watch_config=True),
        styles_modified=SimpleNamespace(emit=lambda: recharges.append(True)),
    )
    gestionnaire = watcher.FileModifiedEventHandler(barre)  # type: ignore[arg-type]
    gestionnaire.dispatch(FileMovedEvent(str(styles) + ".tmp", str(styles)))
    assert recharges == [True]
