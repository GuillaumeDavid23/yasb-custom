"""Sessions Claude : seules les lignes ajoutées sont relues."""

import builtins
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from core.widgets.services.claude_sessions import scanner


def _ligne(type_: str, contenu: Any, arret: str | None = None, **plus: Any) -> bytes:
    entree = {"type": type_, "cwd": "/home/moi/project/site", "message": {"content": contenu, "stop_reason": arret}}
    return json.dumps(entree | plus, ensure_ascii=False).encode() + b"\n"


@pytest.fixture
def lectures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    monkeypatch.setattr(scanner, "_suivis", {})
    monkeypatch.setattr(scanner, "_titres", {})
    monkeypatch.setattr(scanner, "_titre_depuis_debut", lambda _c: "Titre")
    lues: list[int] = []
    vrai = builtins.open

    class Espion:
        def __init__(self, f: Any) -> None:
            self.f = f

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *_a: object) -> None:
            self.f.close()

        def seek(self, n: int) -> None:
            self.f.seek(n)

        def read(self, n: int) -> bytes:
            donnees = self.f.read(n)
            lues.append(len(donnees))
            return donnees

    monkeypatch.setattr(scanner, "open", lambda *a: Espion(vrai(*a)), raising=False)
    yield lues


def _lire(chemin: Path) -> scanner.Session:
    s = scanner.lire_session(str(chemin), os.path.getmtime(chemin), 900, 60)
    assert s is not None
    return s


def test_ne_relit_que_les_ajouts(tmp_path: Path, lectures: list[int]) -> None:
    f = tmp_path / "a.jsonl"
    f.write_bytes(_ligne("user", "bonjour") + _ligne("assistant", "Voilà, c'est fait.", "end_turn"))
    s = _lire(f)
    assert (s.etat, s.extrait, s.projet) == (scanner.ATTEND, "Voilà, c'est fait.", "site")
    _lire(f)
    assert len(lectures) == 1  # fichier inchangé : pas rouvert

    ajout = _ligne("user", "encore")
    with f.open("ab") as h:
        h.write(ajout)
    s = _lire(f)
    assert lectures[1:] == [len(ajout)]
    assert (s.etat, s.extrait) == (scanner.TRAVAILLE, "Voilà, c'est fait.")


def test_ligne_en_cours_d_ecriture(tmp_path: Path, lectures: list[int]) -> None:
    f = tmp_path / "a.jsonl"
    fin = _ligne("assistant", "Terminé", "end_turn")
    f.write_bytes(_ligne("user", "bonjour") + fin[:20])
    assert _lire(f).etat == scanner.TRAVAILLE
    with f.open("ab") as h:
        h.write(fin[20:])
    s = _lire(f)
    assert (s.etat, s.extrait) == (scanner.ATTEND, "Terminé")


def test_gros_fichier_et_fichier_reecrit(tmp_path: Path, lectures: list[int]) -> None:
    f = tmp_path / "a.jsonl"
    f.write_bytes(_ligne("user", "é" * 300_000) + _ligne("assistant", "Fini", "end_turn"))
    assert _lire(f).extrait == "Fini"
    assert lectures == [scanner._TAILLE_FIN]
    f.write_bytes(_ligne("user", "[Request interrupted by user]"))
    s = _lire(f)
    assert (s.etat, s.extrait) == (scanner.ATTEND, "")
