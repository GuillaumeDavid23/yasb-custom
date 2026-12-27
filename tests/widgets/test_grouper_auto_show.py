# pyright: reportPrivateUsage=false

from collections.abc import Iterator
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication

from core.validation.widgets.yasb.grouper import GrouperWidgetConfig
from core.widgets.base import BaseWidget
from core.widgets.yasb import grouper as module
from core.widgets.yasb.grouper import GrouperWidget

NOMS = ["sessions", "serveurs", "taches", "mises_a_jour"]


class _FauxBuilder:
    def __init__(self, _configs: Any) -> None: ...

    def build_widget(self, _nom: str) -> BaseWidget:
        return BaseWidget()

    def raise_alerts_if_errors_present(self) -> None: ...


@pytest.fixture
def groupe(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[GrouperWidget]:
    monkeypatch.setattr(module, "WidgetBuilder", _FauxBuilder)
    config = GrouperWidgetConfig.model_validate(
        {
            "widgets": NOMS,
            "collapse_options": {
                "enabled": True,
                "exclude_widgets": ["sessions"],
                "auto_show": ["serveurs", "taches"],
            },
        }
    )
    widget = GrouperWidget(config)
    widget.show()
    qapp.processEvents()
    yield widget
    widget.close()


def _visibles(groupe: GrouperWidget) -> list[str]:
    return [groupe._child_widget_names[w] for w in groupe._child_widgets if w.isVisible()]


def _enfant(groupe: GrouperWidget, nom: str) -> BaseWidget:
    return next(w for w, n in groupe._child_widget_names.items() if n == nom)


def test_replie_au_demarrage(groupe: GrouperWidget) -> None:
    assert _visibles(groupe) == ["sessions"]


def test_apparait_puis_disparait_selon_l_utilite(groupe: GrouperWidget) -> None:
    _enfant(groupe, "taches")._signaler_utile(True)
    assert _visibles(groupe) == ["sessions", "taches"]
    _enfant(groupe, "taches")._signaler_utile(False)
    assert _visibles(groupe) == ["sessions"]


def test_hors_auto_show_reste_replie(groupe: GrouperWidget) -> None:
    enfant = _enfant(groupe, "mises_a_jour")
    enfant._signaler_utile(True)
    enfant.show()
    assert _visibles(groupe) == ["sessions"]


def test_deplier_puis_replier(groupe: GrouperWidget) -> None:
    groupe._toggle_collapsed()
    assert _visibles(groupe) == NOMS
    _enfant(groupe, "serveurs")._signaler_utile(True)
    groupe._toggle_collapsed()
    assert _visibles(groupe) == ["sessions", "serveurs"]
