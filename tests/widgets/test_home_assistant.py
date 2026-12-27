"""Fenêtre Maison : commandes à confirmer (portail, arrêt du PC) et Home Assistant hors ligne."""

import copy
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from core.validation.widgets.yasb.home_assistant import MaisonConfig
from core.widgets.services.home_assistant.client import HomeAssistant
from core.widgets.yasb import home_assistant
from core.widgets.yasb.home_assistant import MaisonWidget

PORTAIL = {"cover.portail": {"entity_id": "cover.portail", "state": "closed", "attributes": {}}}


@pytest.fixture
def maison(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    appels: list[tuple[str, str]] = []
    faux = SimpleNamespace(
        etats=SimpleNamespace(connect=lambda _f: None),
        erreur=SimpleNamespace(connect=lambda _f: None),
        connexion=SimpleNamespace(connect=lambda _f: None),
        en_ligne=True,
        motif="",
        derniere_lecture=None,
        dernier=copy.deepcopy(PORTAIL),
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

    yield SimpleNamespace(widget=widget, tuile=tuile, texte=texte, appels=appels, horloge=horloge, ha=faux)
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
    maison.widget._sur_etats(copy.deepcopy(PORTAIL))
    assert maison.texte() == "Cliquer pour confirmer"


def test_la_confirmation_expire(maison: Any):
    maison.tuile().click()
    maison.widget._annuler_confirmation()
    assert maison.texte() == "Portail"
    maison.horloge.t += 10
    maison.tuile().click()
    assert maison.appels == []


def test_commande_ratee_remet_l_etat(maison: Any, monkeypatch: pytest.MonkeyPatch):
    toasts: list[str] = []
    monkeypatch.setattr(
        home_assistant, "ToastNotifier", lambda: SimpleNamespace(show=lambda _i, titre, _m: toasts.append(titre))
    )
    maison.tuile().click()
    maison.horloge.t += 1
    maison.tuile().click()
    assert maison.widget._etats["cover.portail"]["state"] == "opening"
    maison.widget._sur_erreur("délai dépassé")
    assert maison.widget._etats["cover.portail"]["state"] == "closed"
    assert toasts == ["Commande non confirmée"]


def test_hors_ligne_visible(maison: Any, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(home_assistant, "configure", lambda: True)
    widget = maison.widget
    assert widget._marque_hors_ligne.isHidden()
    maison.ha.en_ligne, maison.ha.motif, maison.ha.derniere_lecture = False, "ne répond pas", 0.0
    widget._sur_connexion(False)
    assert not widget._marque_hors_ligne.isHidden()
    assert widget._message_hors_ligne().startswith("Home Assistant ne répond pas. Valeurs de ")
    maison.ha.en_ligne = True
    widget._sur_connexion(True)
    assert widget._marque_hors_ligne.isHidden()


def test_un_echec_isole_n_est_pas_une_panne(qapp: QApplication):
    ha = HomeAssistant()
    ha._timer.stop()
    ha.dernier = copy.deepcopy(PORTAIL)
    recus: list[bool] = []
    ha.connexion.connect(recus.append)
    ha._noter_echec(OSError("délai"))
    assert ha.en_ligne and recus == []
    ha._noter_echec(OSError("délai"))
    ha._noter_echec(OSError("délai"))
    assert not ha.en_ligne and recus == [False]
    ha._noter_succes()
    assert ha.en_ligne and recus == [False, True]
