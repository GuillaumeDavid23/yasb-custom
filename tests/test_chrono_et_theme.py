"""Récapitulatif du chrono et bascule jour/nuit sans redémarrage complet."""

import os
from pathlib import Path

import pytest

from core.utils import mode_dev, theme_auto
from core.widgets.services.chrono import chrono


def test_recap_garde_les_noms_de_projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chrono, "_FICHIER", str(tmp_path / "chrono.json"))
    c = chrono.Chrono()
    c.seances = [{"projet": "hexoria.fr", "debut": 1000.0, "fin": 1000.0 + 5400}]
    assert c.recap(0.0, "Aujourd'hui") == "Aujourd'hui : 1 h 30\n- hexoria.fr : 1 h 30 (1,50 h)"


def test_bascule_nuit_sans_redemarrage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    styles = tmp_path / "styles.css"
    styles.write_text(".a { color: white; }\n", encoding="utf-8")
    (tmp_path / "theme-nuit.css").write_text(".a { color: black; }", encoding="utf-8")
    os.utime(styles, (1000, 1000))
    monkeypatch.setattr("settings.DEFAULT_CONFIG_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(theme_auto, "DEFAULT_CONFIG_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(mode_dev, "_config_mtimes", {})
    assert mode_dev._config_modifiee() is None

    assert theme_auto._appliquer_css("nuit")
    assert "color: black" in styles.read_text(encoding="utf-8")
    assert mode_dev._config_modifiee() is None

    os.utime(styles, (2000, 2000))  # retouche faite par quelqu'un d'autre
    assert mode_dev._config_modifiee() == "styles.css"
