"""Dock : icônes retirées et aperçu des fenêtres au survol."""

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication

from core.validation.widgets.yasb.applications import ApplicationsWidgetConfig
from core.widgets.services.dock import epingles
from core.widgets.services.taskbar import window_manager
from core.widgets.yasb import applications
from core.widgets.yasb.applications import ApplicationsWidget, ClickableLabel

type FaireDock = Callable[..., ApplicationsWidget]


class _Fenetre:
    def __init__(self, exe: str, titre: str):
        self.title = titre
        self._exe = exe

    def as_dict(self) -> dict[str, Any]:
        return {"title": self.title, "process_name": self._exe, "class_name": "X", "is_app_window": True}


FENETRES = {11: _Fenetre("slack.exe", "Slack"), 12: _Fenetre("zen.exe", "Page 1"), 13: _Fenetre("zen.exe", "Page 2")}


@pytest.fixture
def faire_dock(qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[FaireDock]:
    gestionnaire = SimpleNamespace(get_windows=lambda: FENETRES, get_window=FENETRES.get)
    monkeypatch.setattr(window_manager, "get_shared_task_manager", lambda: gestionnaire)
    monkeypatch.setattr(applications, "_FICHIER_DOCK", str(tmp_path / "dock.json"))
    monkeypatch.setattr(epingles, "_registre", None)
    monkeypatch.setattr(epingles.cache_aumid, "lire", lambda _hwnd: "")
    monkeypatch.setattr(ApplicationsWidget, "fenetres_de", lambda self, lab: list(self._fenetres.get(lab, [])))
    docks: list[ApplicationsWidget] = []

    def faire(**options: Any) -> ApplicationsWidget:
        applis = [{"icon": n[0], "launch": f"{n}.exe", "name": n.title()} for n in ("slack", "zen", "spotify")]
        config = ApplicationsWidgetConfig.model_validate({"label": "", "app_list": applis, **options})
        dock = ApplicationsWidget(config)
        dock._suivi_fenetres = True  # fenêtres fournies par le faux gestionnaire
        dock._appliquer_preferences()
        docks.append(dock)
        return dock

    yield faire
    for dock in docks:
        dock.close()


def _icone(dock: ApplicationsWidget, nom: str) -> ClickableLabel:
    return next(lab for lab in dock._labels if lab.nom == nom)


def _dans_le_dock(hwnd: int) -> bool:
    return epingles.registre().est_dans_le_dock(hwnd, FENETRES[hwnd].as_dict())


def test_appli_retiree_revient_dans_la_barre_des_taches(faire_dock: FaireDock):
    dock = faire_dock()
    assert _dans_le_dock(11)
    dock.retirer(_icone(dock, "Slack"))
    assert not _dans_le_dock(11)
    assert _dans_le_dock(12)
    dock.tout_reafficher()
    assert _dans_le_dock(11)
    assert dock._fenetres[_icone(dock, "Slack")] == [11]


def test_appli_retiree_le_reste_au_redemarrage(faire_dock: FaireDock):
    premier = faire_dock()
    premier.retirer(_icone(premier, "Slack"))
    epingles.registre().retirer(id(premier))
    faire_dock()
    assert not _dans_le_dock(11)
    assert _dans_le_dock(12)


def test_apercu_montre_toutes_les_fenetres(faire_dock: FaireDock):
    dock = faire_dock()
    dock.show()
    apercu = dock.apercu
    assert apercu is not None
    demandes: list[tuple[list[int], object]] = []
    apercu._gestionnaire = SimpleNamespace(  # pyright: ignore[reportAttributeAccessIssue]
        preview_popup=None,
        hide_preview=lambda: None,
        show_preview_for_hwnds=lambda hwnds, ancre: demandes.append((hwnds, ancre)),
    )
    zen = _icone(dock, "Zen")
    apercu.entrer(zen)
    assert apercu._timer.isActive()
    apercu._montrer()
    assert demandes == [([12, 13], zen)]

    apercu.entrer(_icone(dock, "Spotify"))
    assert not apercu._timer.isActive(), "rien d'ouvert : pas d'aperçu"


def test_apercu_desactivable(faire_dock: FaireDock):
    assert faire_dock(preview={"enabled": False}).apercu is None
    assert faire_dock(show_running=False).apercu is None
