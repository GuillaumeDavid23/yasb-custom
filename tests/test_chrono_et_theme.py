"""Récapitulatif du chrono et bascule jour/nuit sans redémarrage complet."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from core.utils import mode_dev, theme_auto
from core.validation.widgets.yasb.projets import ProjetsConfig
from core.widgets.services.chrono import chrono
from core.widgets.yasb import projets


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


def test_veille_arrete_et_propose_de_reprendre(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chrono, "_FICHIER", str(tmp_path / "chrono.json"))
    horloge = SimpleNamespace(t=1_000_000_000.0)
    monkeypatch.setattr(chrono, "time", SimpleNamespace(time=lambda: horloge.t))
    c = chrono.Chrono()
    c.demarrer("hexoria.fr")
    horloge.t += 600
    assert not c.battement()
    horloge.t += 3600  # veille
    assert c.battement()
    assert c.en_cours is None
    assert [s["fin"] - s["debut"] for s in c.seances] == [600.0]
    assert not c.battement()  # annoncé une seule fois

    c = chrono.Chrono()  # la proposition survit à un redémarrage de YASB
    assert c.a_reprendre is not None and c.a_reprendre["projet"] == "hexoria.fr"
    c.reprendre()
    assert c.en_cours is not None and c.en_cours["debut"] == horloge.t
    assert c.a_reprendre is None

    horloge.t += 3600  # YASB fermé trop longtemps
    c = chrono.Chrono()
    assert c.en_cours is None and c.a_reprendre is not None
    c.arreter()  # ignorer
    assert chrono.Chrono().a_reprendre is None


def test_projets_propose_de_reprendre(qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chrono, "_FICHIER", str(tmp_path / "chrono.json"))
    c = chrono.Chrono()
    c.a_reprendre = {"projet": "Work", "fin": 1_000_000_000.0}
    monkeypatch.setattr(chrono.Chrono, "_instance", c)
    widget = projets.ProjetsWidget(ProjetsConfig())
    try:
        assert not widget._etiquette_chrono.isHidden()
        assert widget._etiquette_chrono.text() == "Reprendre Work ?"
        bloc = widget._bloc_chrono()
        assert bloc is not None
        boutons = {b.text(): b for b in bloc.findChildren(QPushButton)}
        assert set(boutons) == {"Copier", "Reprendre", "Ignorer"}
        boutons["Reprendre"].click()
        assert c.en_cours is not None and c.en_cours["projet"] == "Work"
        assert widget._etiquette_chrono.text().startswith("\u25cf Work")
    finally:
        widget._minuteur.stop()
        widget.close()
