"""Quelle fenêtre appartient à quelle icône du dock."""

from types import SimpleNamespace
from typing import Any

import pytest

from core.widgets.services.dock import epingles
from core.widgets.services.dock.epingles import Correspondance, correspond, correspondance_pour

EXPLORATEUR = ("explorer.exe", "CabinetWClass", "")
WT = ("WindowsTerminal.exe", "CASCADIA_HOSTING_WINDOW_CLASS", "microsoft.windowsterminal_8wekyb3d8bbwe!app")
CMD = ("cmd.exe", "ConsoleWindowClass", "")


@pytest.fixture(autouse=True)
def aumids(monkeypatch: pytest.MonkeyPatch) -> dict[int, str]:
    connus: dict[int, str] = {}
    monkeypatch.setattr(epingles.cache_aumid, "lire", lambda hwnd: connus.get(hwnd, ""))
    return connus


def _appartient(c: Correspondance, fenetre: tuple[str, str, str], aumids: dict[int, str]) -> bool:
    exe, classe, aumid = fenetre
    aumids[1] = aumid
    donnees: dict[str, Any] = {"process_name": exe, "class_name": classe, "title": "Titre"}
    return correspond(1, donnees, c)


def _raccourci(monkeypatch: pytest.MonkeyPatch, cible: str, arguments: str) -> None:
    """Faux .lnk : la cible et les arguments que Windows renverrait."""
    vrai = epingles._depuis_programme
    monkeypatch.setattr(epingles, "_depuis_raccourci", lambda chemin: vrai(cible, arguments))


APPS = r"shell:AppsFolder" + "\\"


@pytest.mark.parametrize("forme", ["raccourci", "commande"])
def test_terminal_lance_par_explorer_ne_prend_pas_l_explorateur(
    monkeypatch: pytest.MonkeyPatch, aumids: dict[int, str], forme: str
):
    visee = APPS + "Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"
    if forme == "raccourci":
        _raccourci(monkeypatch, r"C:\Windows\explorer.exe", visee)
        c = correspondance_pour(r"C:\dock\terminal.lnk", None, "Terminal")
    else:
        c = correspondance_pour(f"explorer.exe {visee}", None, "Terminal")
    assert not _appartient(c, EXPLORATEUR, aumids)
    assert _appartient(c, WT, aumids)
    assert _appartient(c, CMD, aumids)


@pytest.mark.parametrize(
    ("visee", "nom", "exe"),
    [
        ("Microsoft.Windows.Explorer", "Explorateur de fichiers", "explorer.exe"),
        ("Microsoft.VisualStudioCode", "Visual Studio Code", "Code.exe"),
        ("Docker.DockerForWindows.Settings", "Docker Desktop", "Docker Desktop.exe"),
        ("F0DC299D809B9700", "Zen", "zen.exe"),
        ("com.readdle.SparkDesktop", "Spark Desktop", "Spark Desktop.exe"),
        (
            r"{6D809377-6AF0-444B-8957-A3773F02200E}\JetBrains\PhpStorm 2025.3.2\bin\phpstorm64.exe",
            "PhpStorm 2026.1.3",
            "phpstorm64.exe",
        ),
    ],
)
def test_applis_du_dock(aumids: dict[int, str], visee: str, nom: str, exe: str):
    c = correspondance_pour(f"explorer.exe {APPS}{visee}", None, nom)
    assert _appartient(c, (exe, "Fenetre", ""), aumids)
    assert _appartient(c, EXPLORATEUR, aumids) == (exe == "explorer.exe")


def test_l_explorateur_reste_reconnu(aumids: dict[int, str]):
    for launch in ("explorer.exe", "explorer", r"explorer.exe C:\Projets"):
        assert _appartient(correspondance_pour(launch), EXPLORATEUR, aumids)


def test_nom_d_icone_mot_entier():
    def correspond_nom(nom: str, exe: str) -> bool:
        return epingles._nom_correspond(epingles._reduire(nom), exe)

    assert correspond_nom("Zen", "zen.exe")
    assert correspond_nom("Spark", "Spark Desktop.exe")
    assert not correspond_nom("Code", "CodeSetup-x64.exe")
    assert not correspond_nom("Slack", "Slack Setup.exe")
    assert not correspond_nom("Note", "notepad.exe")


def test_registre_detruit_avant_le_dock(monkeypatch: pytest.MonkeyPatch):
    def emettre() -> None:
        raise RuntimeError("wrapped C/C++ object of type _RegistreDock has been deleted")

    registre = epingles._RegistreDock()
    registre._par_dock[1] = [Correspondance({"slack.exe"})]
    monkeypatch.setattr(epingles._RegistreDock, "modifie", SimpleNamespace(emit=emettre))
    registre.retirer(1)
    assert registre._par_dock == {}
