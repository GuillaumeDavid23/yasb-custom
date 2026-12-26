"""Traduction : l'interface passe en français, les textes de Guillaume restent intacts."""

from collections.abc import Iterator

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from core.utils import traduction
from core.utils.traduction import brut, traduire
from core.utils.utilities import ElidedLabel


@pytest.fixture
def francais(monkeypatch: pytest.MonkeyPatch, qapp: QApplication) -> Iterator[None]:
    monkeypatch.setattr(traduction, "_exact", {})
    monkeypatch.setattr(traduction, "_regex", [])
    monkeypatch.setattr(traduction, "_mots", [])
    monkeypatch.setattr(traduction, "_actif", True)
    traduction._charger(traduction._dossier_integre() / "fr.json")
    traduction._chercher.cache_clear()
    yield
    traduction._chercher.cache_clear()


@pytest.mark.parametrize(
    ("anglais", "attendu"),
    [
        ("Bar: dock", "Barre : dock"),
        ("Active Widgets", "Widgets affichés"),
        ("Left Layout", "À gauche"),
        ("  No active widgets", "  Aucun widget"),
        ("Task Manager", "Gestionnaire des tâches"),
        ("Take Screenshot", "Capturer la barre"),
        ("Enable Auto Hide", "Masquer automatiquement"),
        ("Disable Auto Hide", "Ne plus masquer automatiquement"),
        ("Reload Bar", "Recharger la barre"),
    ],
)
def test_menu_de_la_barre(francais: None, anglais: str, attendu: str) -> None:
    assert traduire(anglais) == attendu


def test_texte_brut_jamais_traduit(francais: None) -> None:
    assert traduire("Work") == "Travail"
    assert traduire(brut("Work")) == "Work"  # même après mise en cache du texte ordinaire


def test_texte_brut_dans_un_libelle(francais: None, monkeypatch: pytest.MonkeyPatch) -> None:
    class Libelle(QLabel):
        pass

    traduction._envelopper_init(Libelle)
    traduction._envelopper_methode(Libelle, "setText")
    assert Libelle("Work").text() == "Travail"
    libelle = Libelle(brut("Work"))
    assert libelle.text() == "Work"
    libelle.setText(brut("Settings"))
    assert libelle.text() == "Settings"


def test_texte_brut_raccourci(francais: None, monkeypatch: pytest.MonkeyPatch) -> None:
    libelle = ElidedLabel(brut("Work"))
    libelle.resize(500, 20)
    affiche: list[str] = []
    monkeypatch.setattr(QLabel, "setText", lambda _self, texte: affiche.append(traduire(texte)))
    libelle._update_elided_text()
    libelle.setText("Work")
    assert affiche == ["Work", "Travail"]
