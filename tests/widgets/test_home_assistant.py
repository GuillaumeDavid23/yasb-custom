"""Fenêtre Maison : commandes à confirmer (portail, arrêt du PC)."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from core.validation.widgets.yasb.home_assistant import MaisonConfig
from core.widgets.yasb import home_assistant
from core.widgets.yasb.home_assistant import MaisonWidget

PORTAIL = {"cover.portail": {"entity_id": "cover.portail", "state": "closed", "attributes": {}}}


@pytest.fixture
def maison(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    appels: list[tuple[str, str]] = []
    faux = SimpleNamespace(
        etats=SimpleNamespace(connect=lambda _f: None),
        dernier=dict(PORTAIL),
        appeler=lambda domaine, service, _donnees: appels.append((domaine, service)),
    )
    monkeypatch.setattr(home_assistant.HomeAssistant, "instance", classmethod(lambda _cls: faux))
    horloge = SimpleNamespace(t=100.0)
    monkeypatch.setattr(home_assistant, "time", SimpleNamespace(monotonic=lambda: horloge.t))
    config = MaisonConfig.model_validate(
        {"commandes": [{"entity": "cover.portail", "label": "Portail", "confirm": True}]}
    )
    widget = MaisonWidget(config)
    cmd = config.commandes[0]

    def tuile() -> QPushButton:
        bouton = widget._tuile_commande(cmd)
        assert bouton is not None
        return bouton

    def texte() -> str:
        bouton = tuile()  # gardé : sans référence, Qt détruit ses libellés
        return next(lab.text() for lab in bouton.findChildren(QLabel) if lab.property("class") == "command-name")

    yield SimpleNamespace(widget=widget, tuile=tuile, texte=texte, appels=appels, horloge=horloge)
    widget._timer_confirmation.stop()
    widget.close()


def test_second_clic_agit_une_seule_fois(maison: Any):
    maison.tuile().click()
    assert maison.appels == []
    assert maison.texte() == "Cliquer pour confirmer"
    maison.horloge.t += 1
    maison.tuile().click()
    assert maison.appels == [("cover", "open_cover")]
    assert maison.texte() == "Portail"
    assert not maison.widget._timer_confirmation.isActive()


def test_un_double_clic_ne_confirme_pas(maison: Any):
    maison.tuile().click()
    maison.horloge.t += 0.1
    maison.tuile().click()
    assert maison.appels == []


def test_un_releve_ne_perd_pas_la_confirmation(maison: Any):
    maison.tuile().click()
    maison.widget._sur_etats(dict(PORTAIL))
    assert maison.texte() == "Cliquer pour confirmer"


def test_la_confirmation_expire(maison: Any):
    maison.tuile().click()
    maison.widget._annuler_confirmation()
    assert maison.texte() == "Portail"
    maison.horloge.t += 10
    maison.tuile().click()
    assert maison.appels == []
