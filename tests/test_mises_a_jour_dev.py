"""Mode dev : seuls les commits vérifiés sont appliqués, et un code qui plante est annulé."""

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import secours
from core.utils import mises_a_jour_dev as maj


def _git(dossier: Path, *args: str) -> str:
    identite = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.autocrlf=false"]
    r = subprocess.run(["git", "-C", str(dossier), *identite, *args], capture_output=True, text=True, check=True)
    return r.stdout.strip()


@pytest.fixture
def pc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Un dépôt « GitHub » (amont), sa copie sur le « PC », et de quoi publier un commit."""
    amont, copie = tmp_path / "amont", tmp_path / "pc"
    amont.mkdir()
    _git(amont, "init", "-q", "-b", "fr")

    def publier(contenu: str, nom: str = "a.py") -> str:
        (amont / "src").mkdir(exist_ok=True)
        (amont / "src" / nom).write_text(contenu, encoding="utf-8")
        _git(amont, "add", "-A")
        _git(amont, "commit", "-qm", "x")
        return _git(amont, "rev-parse", "HEAD")

    premier = publier("x = 1\n")
    _git(tmp_path, "clone", "-q", str(amont), str(copie))

    monkeypatch.setattr(secours, "DEPOT", str(copie))
    monkeypatch.setattr(secours, "_FICHIER", str(tmp_path / "mise-a-jour.json"))
    monkeypatch.setattr(secours, "charge", None)
    monkeypatch.setattr(secours, "_fini", False)
    lances: list[Any] = []
    vrai_popen = subprocess.Popen

    def popen(args: Any, *a: Any, **k: Any) -> Any:
        if args[0] == "git":
            return vrai_popen(args, *a, **k)
        lances.append(args)
        return None

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(maj, "_vu", {})
    monkeypatch.setattr(maj, "_pas_avant", {})
    horloge = SimpleNamespace(t=1000.0)
    monkeypatch.setattr(maj, "time", SimpleNamespace(monotonic=lambda: horloge.t))
    verdict = SimpleNamespace(valeur="vert")
    monkeypatch.setattr(maj, "verdict_github", lambda _c: verdict.valeur)
    tete: Callable[[], str] = lambda: _git(copie, "rev-parse", "HEAD")
    return SimpleNamespace(
        copie=copie, premier=premier, publier=publier, tete=tete, horloge=horloge, verdict=verdict, lances=lances
    )


def test_commit_vert_applique(pc: Any) -> None:
    nouveau = pc.publier("x = 2\n")
    maj.verifier()
    assert pc.tete() == nouveau
    assert not maj.application.is_set()


def test_attend_la_verification(pc: Any) -> None:
    nouveau = pc.publier("x = 2\n")
    pc.verdict.valeur = "attente"
    maj.verifier()
    assert pc.tete() == pc.premier
    pc.horloge.t += 301  # GitHub muet : le contrôle local suffit
    maj.verifier()
    assert pc.tete() == nouveau


def test_verification_rouge_puis_correctif(pc: Any) -> None:
    pc.publier("x = 2\n")
    pc.verdict.valeur = "rouge"
    maj.verifier()
    pc.horloge.t += 3600
    maj.verifier()
    assert pc.tete() == pc.premier
    correctif = pc.publier("x = 3\n")
    pc.verdict.valeur = "vert"
    maj.verifier()
    assert pc.tete() == correctif


@pytest.mark.parametrize(("nom", "contenu"), [("a.py", "def (\n"), ("fr.json", "{")])
def test_fichier_invalide_refuse(pc: Any, nom: str, contenu: str) -> None:
    pc.publier(contenu, nom)
    maj.verifier()
    assert pc.tete() == pc.premier


def test_plantage_au_demarrage_annule(pc: Any) -> None:
    maj.verifier()
    secours.confirmer()
    mauvais = pc.publier("x = 2\n")
    maj.verifier()
    assert pc.tete() == mauvais

    # redémarrage sur le nouveau code, qui plante
    secours.charge, secours._fini = None, False
    assert secours.echec(RuntimeError("boum"))
    assert pc.tete() == pc.premier
    assert len(pc.lances) == 1 and "--restart-wait" in pc.lances[0]
    etat = secours.lire_etat()
    assert etat["refuse"] == mauvais and "boum" in etat["motif"]

    maj.verifier()  # le commit fautif n'est pas repris, le correctif si
    assert pc.tete() == pc.premier
    correctif = pc.publier("x = 3\n")
    maj.verifier()
    assert pc.tete() == correctif


def test_pas_de_retour_sans_raison(pc: Any) -> None:
    assert not secours.echec(RuntimeError("aucun commit de secours"))
    secours._fini = False
    maj.verifier()
    secours.confirmer()
    secours._fini = False
    assert not secours.echec(RuntimeError("le code n'a pas changé"))
    assert pc.lances == []


def test_commit_local_jamais_perdu(pc: Any) -> None:
    maj.verifier()
    secours.confirmer()
    (pc.copie / "src" / "a.py").write_text("x = 9\n", encoding="utf-8")
    _git(pc.copie, "commit", "-qam", "local")
    local = pc.tete()
    secours.charge, secours._fini = None, False
    assert not secours.echec(RuntimeError("boum"))
    assert pc.tete() == local


def test_arret_voulu(pc: Any) -> None:
    maj.verifier()
    secours.confirmer()
    pc.publier("x = 2\n")
    maj.verifier()
    secours.charge, secours._fini = None, False
    secours.desarmer()
    assert not secours.echec(RuntimeError("erreur pendant la fermeture"))


@pytest.mark.parametrize(
    ("passages", "attendu"),
    [
        ([], "attente"),
        ([{"conclusion": None}], "attente"),
        ([{"conclusion": "success"}], "vert"),
        ([{"conclusion": "success"}, {"conclusion": "failure"}], "rouge"),
    ],
)
def test_verdict_github(monkeypatch: pytest.MonkeyPatch, passages: list[Any], attendu: str) -> None:
    import io

    monkeypatch.setattr(
        secours, "git", lambda *_a, **_k: SimpleNamespace(stdout="https://github.com/exemple/depot.git\n")
    )
    monkeypatch.setattr(
        maj.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(json.dumps({"check_runs": passages}).encode())
    )
    assert maj.verdict_github("abc") == attendu
