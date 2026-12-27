"""Widgets Home Assistant : « Maison » (thermostat, énergie, scripts) et « Appareils »
(batteries du téléphone, de la montre et des accessoires Bluetooth du PC)."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import subprocess
import threading
import time
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.utils.fichiers import ecrire_json
from core.utils.tooltip import set_tooltip
from core.utils.utilities import PopupWidget, ToastNotifier
from core.validation.widgets.yasb.home_assistant import AppareilsConfig, MaisonConfig
from core.widgets.base import BaseWidget
from core.widgets.services.home_assistant.client import HomeAssistant, configure
from settings import DEFAULT_CONFIG_DIRECTORY, SCRIPT_PATH

_MODES = {
    "off": "Arrêt",
    "heat": "Chauffe",
    "cool": "Froid",
    "auto": "Auto",
    "heat_cool": "Auto",
    "dry": "Déshumidif.",
    "fan_only": "Ventilation",
}
_ACTIONS = {
    "heating": "Chauffe en cours",
    "idle": "En veille",
    "off": "Arrêté",
    "cooling": "Refroidit",
    "fan": "Ventile",
    "preheating": "Préchauffe",
}
# Commande à confirmer : durée d'attente du second clic, et délai avant de l'accepter pour
# qu'un double-clic ne confirme pas tout seul (secondes)
_CONFIRMATION_S = 5.0
_ANTI_DOUBLE_CLIC_S = 0.4
_TEMPO = {"blue": ("Bleu", "bleu"), "white": ("Blanc", "blanc"), "red": ("Rouge", "rouge")}
# Date du dernier jour rouge annoncé : survit aux redémarrages du mode dev
_FICHIER_TEMPO = os.path.join(DEFAULT_CONFIG_DIRECTORY, "tempo-alerte.json")

# Navigateur Zen, pour ouvrir Home Assistant depuis la fenêtre Maison
_ZEN = [
    os.path.expandvars(r"%ProgramFiles%\Zen Browser\zen.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Zen Browser\zen.exe"),
]


def _ouvrir_home_assistant() -> None:
    """Ouvre Home Assistant dans Zen, ou dans le navigateur par défaut si Zen est absent."""
    url = os.environ.get("HA_URL", "").rstrip("/")
    if not url:
        return
    zen = next((c for c in _ZEN if os.path.isfile(c)), "")
    try:
        if zen:
            subprocess.Popen([zen, url], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.startfile(url)  # type: ignore[attr-defined]
    except OSError as e:
        logging.warning("Maison : ouverture de Home Assistant impossible : %s", e)


def _nombre(v: Any, decimales: int = 1, unite: str = "") -> str:
    try:
        f = float(v)
    except TypeError, ValueError:
        return "--"
    texte = f"{f:.{decimales}f}".replace(".", ",")
    if decimales and texte.endswith(",0"):
        texte = texte[:-2]
    return f"{texte}{unite}"


class _BaseHa(BaseWidget):
    """Libellé à morceaux, menu, rythme rapide pendant que la fenêtre est ouverte."""

    def _preparer(self, config: Any) -> None:
        self._show_alt_label = False
        self._menu: PopupWidget | None = None
        self._init_container()
        self.build_widget_label(config.label, config.label_alt)
        self.register_callback("toggle_menu", self._basculer_menu)
        self.register_callback("toggle_label", self._basculer_libelle)
        self.callback_left = config.callbacks.on_left
        self.callback_right = config.callbacks.on_right
        self.callback_middle = config.callbacks.on_middle

    def _ecrire_libelle(self, valeurs: dict[str, str]) -> None:
        widgets = self._widgets_alt if self._show_alt_label else self._widgets
        contenu = self.config.label_alt if self._show_alt_label else self.config.label
        morceaux = [m for m in re.split("(<span.*?>.*?</span>)", contenu) if m.strip()]
        for i, morceau in enumerate(morceaux):
            if i >= len(widgets):
                break
            texte = re.sub(r"<span.*?>|</span>", "", morceau).strip() if "<span" in morceau else morceau
            for cle, valeur in valeurs.items():
                texte = texte.replace("{" + cle + "}", valeur)
            widgets[i].setText(texte)

    # ----- Home Assistant hors ligne -----

    def _suivre_connexion(self) -> None:
        HomeAssistant.instance().connexion.connect(self._sur_connexion)

    def _sur_connexion(self, _en_ligne: bool) -> None:
        try:
            self._mettre_a_jour()
            if self._menu_ouvert():
                self._remplir()
        except RuntimeError:
            pass

    @staticmethod
    def _message_hors_ligne() -> str:
        """Vide tant que Home Assistant répond."""
        if not configure():
            return ""
        ha = HomeAssistant.instance()
        if ha.en_ligne:
            return ""
        texte = f"Home Assistant {ha.motif}."
        if ha.derniere_lecture is not None:
            texte += f" Valeurs de {datetime.fromtimestamp(ha.derniere_lecture):%H:%M}."
        return texte

    def _bandeau_hors_ligne(self, layout: QVBoxLayout) -> None:
        message = self._message_hors_ligne()
        if not message:
            return
        bandeau = QLabel(message)
        bandeau.setWordWrap(True)
        bandeau.setProperty("class", "hors-ligne")
        # style par défaut, surchargeable par .ha-menu .hors-ligne
        bandeau.setStyleSheet("color: #ff8a9b; font-size: 12px; padding: 10px 16px 4px 16px;")
        layout.addWidget(bandeau)

    def _basculer_libelle(self) -> None:
        self._show_alt_label = not self._show_alt_label
        for w in self._widgets:
            w.setVisible(not self._show_alt_label)
        for w in self._widgets_alt:
            w.setVisible(self._show_alt_label)
        self._mettre_a_jour()

    def _menu_ouvert(self) -> bool:
        try:
            return self._menu is not None and self._menu.isVisible()
        except RuntimeError:
            self._menu = None
            return False

    def _basculer_menu(self) -> None:
        if self._menu_ouvert():
            self._menu.hide()  # type: ignore[union-attr]
            return
        m = self.config.menu
        self._menu = PopupWidget(self, m.blur, m.round_corners, m.round_corners_type, m.border_color)
        self._menu.setProperty("class", self._classe_menu)
        layout = QVBoxLayout(self._menu)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._remplir()
        self._menu.adjustSize()
        self._menu.setPosition(
            alignment=m.alignment, direction=m.direction, offset_left=m.offset_left, offset_top=m.offset_top
        )
        HomeAssistant.instance().rythme_rapide(True)
        self._menu.destroyed.connect(lambda *_: HomeAssistant.instance().rythme_rapide(False))
        self._menu.show()

    def _vider_menu(self) -> QVBoxLayout | None:
        if self._menu is None:
            return None
        layout = self._menu.layout()
        if not isinstance(layout, QVBoxLayout):
            return None
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        return layout

    @staticmethod
    def _entete(titre: str, droite: str = "", classe_droite: str = "summary") -> QWidget:
        entete = QFrame()
        entete.setProperty("class", "header")
        h = QHBoxLayout(entete)
        h.setContentsMargins(0, 0, 0, 0)
        t = QLabel(titre)
        t.setProperty("class", "title")
        h.addWidget(t)
        h.addStretch()
        if droite:
            d = QLabel(droite)
            d.setProperty("class", classe_droite)
            h.addWidget(d)
        return entete

    def _non_configure(self, layout: QVBoxLayout) -> None:
        msg = QLabel(
            "Home Assistant n'est pas configuré : ajoute HA_URL et HA_TOKEN dans "
            "~/.config/yasb/.env, puis relance YASB."
        )
        msg.setWordWrap(True)
        msg.setProperty("class", "empty")
        layout.addWidget(msg)

    # à définir
    _classe_menu = ""

    def _mettre_a_jour(self) -> None: ...

    def _remplir(self) -> None: ...


class MaisonWidget(_BaseHa):
    validation_schema = MaisonConfig
    _classe_menu = "ha-menu maison"

    def __init__(self, config: MaisonConfig):
        super().__init__(class_name=f"ha-maison {config.class_name}")
        self.config = config
        self._etats: dict[str, dict] = {}
        # Commande qui attend son second clic : (entité, heure du premier). Gardée ici et non sur le
        # bouton, que chaque relevé de Home Assistant détruit et recrée.
        self._a_confirmer: tuple[str, float] | None = None
        self._timer_confirmation = QTimer(self)
        self._timer_confirmation.setSingleShot(True)
        self._timer_confirmation.timeout.connect(self._annuler_confirmation)
        self._preparer(config)
        self._icone_toast = os.path.join(SCRIPT_PATH, "assets", "images", "app_transparent.png")
        # Pastille jour rouge : style par défaut, surchargeable par .ha-maison .tempo-alerte
        self._pastille_tempo = QLabel("\u25cf")
        self._pastille_tempo.setProperty("class", "tempo-alerte")
        self._pastille_tempo.setStyleSheet("color: #e5484d; font-size: 10px; padding: 0 0 0 4px;")
        self._pastille_tempo.hide()
        self._widget_container_layout.addWidget(self._pastille_tempo)
        self._marque_hors_ligne = QLabel("hors ligne")
        self._marque_hors_ligne.setProperty("class", "hors-ligne")
        self._marque_hors_ligne.setStyleSheet("color: #ff8a9b; font-size: 10px; padding: 0 0 0 5px;")
        self._marque_hors_ligne.hide()
        self._widget_container_layout.addWidget(self._marque_hors_ligne)
        # État avant chaque commande affichée d'avance, remis en place si elle échoue
        self._avant_commande: dict[str, dict] = {}
        self._ha = HomeAssistant.instance()
        self._ha.etats.connect(self._sur_etats)
        self._ha.erreur.connect(self._sur_erreur)
        self._suivre_connexion()
        if self._ha.dernier:
            self._etats = self._ha.dernier
        self._mettre_a_jour()

    # ----- jour rouge Tempo -----

    def _couleur(self, entity: str) -> str:
        return str(self._etats.get(entity, {}).get("state", "")).lower() if entity else ""

    def _alerte_tempo(self) -> None:
        if not self.config.tempo_alerte:
            self._pastille_tempo.hide()
            return
        auj = self._couleur(self.config.tempo) == "red"
        demain = self._couleur(self.config.tempo_demain) == "red"
        if demain:
            info = "Demain : jour rouge Tempo. Pense à décaler les gros consommateurs."
        elif auj:
            info = "Aujourd'hui : jour rouge Tempo (6 h à 22 h)."
        else:
            info = ""
        self._pastille_tempo.setVisible(bool(info))
        if info:
            set_tooltip(self._pastille_tempo, info)
        if demain and datetime.now().hour >= self.config.tempo_heure_notification:
            self._notifier_rouge((date.today() + timedelta(days=1)).isoformat())

    def _notifier_rouge(self, jour: str) -> None:
        try:
            with open(_FICHIER_TEMPO, encoding="utf-8") as f:
                if json.load(f).get("jour") == jour:
                    return
        except OSError, ValueError:
            pass
        try:
            ecrire_json(_FICHIER_TEMPO, {"jour": jour})
        except OSError as e:
            logging.debug("Maison : %s non enregistré : %s", _FICHIER_TEMPO, e)
        try:
            ToastNotifier().show(
                self._icone_toast,
                "Demain : jour rouge Tempo",
                "Électricité au prix fort de 6 h à 22 h. Lance lave-linge et lave-vaisselle ce soir.",
            )
        except Exception as e:
            logging.debug("Maison : notification Tempo impossible : %s", e)

    def _climat(self) -> dict | None:
        if self.config.climate:
            return self._etats.get(self.config.climate)
        for eid, e in self._etats.items():
            if eid.startswith("climate."):
                return e
        return None

    def _retenir(self, e: dict) -> None:
        self._avant_commande.setdefault(e["entity_id"], copy.deepcopy(e))

    def _sur_erreur(self, _detail: str) -> None:
        self._etats.update(self._avant_commande)
        self._avant_commande.clear()
        self._sur_connexion(False)
        try:
            ToastNotifier().show(
                self._icone_toast,
                "Commande non confirmée",
                "Home Assistant n'a pas confirmé la commande. Vérifie l'état avant de réessayer.",
            )
        except Exception as e:
            logging.debug("Maison : notification impossible : %s", e)

    def _sur_etats(self, etats: dict) -> None:
        self._etats = etats
        self._avant_commande.clear()
        try:
            self._mettre_a_jour()
            if self._menu_ouvert():
                self._remplir()
        except RuntimeError:
            pass

    def _mettre_a_jour(self) -> None:
        self._alerte_tempo()
        c = self._climat()
        a = (c or {}).get("attributes", {})
        action = a.get("hvac_action") or ""
        self._ecrire_libelle(
            {
                "temperature": _nombre(a.get("current_temperature"), 1, " °C") if c else "--",
                "temperature_courte": _nombre(a.get("current_temperature"), 1, "°") if c else "--",
                "consigne": _nombre(a.get("temperature"), 1, " °C") if c else "--",
                "etat": _ACTIONS.get(action, ""),
            }
        )
        etat = (
            "chauffe" if action in ("heating", "preheating") else ("eteint" if (c or {}).get("state") == "off" else "")
        )
        self._widget_container.setProperty("class", f"widget-container {etat}".strip())
        self._widget_container.setStyleSheet(self._widget_container.styleSheet())
        hors_ligne = self._message_hors_ligne()
        self._marque_hors_ligne.setVisible(bool(hors_ligne))
        if self.config.tooltip and hors_ligne:
            set_tooltip(self._widget_container, hors_ligne)
        elif self.config.tooltip and c:
            set_tooltip(
                self._widget_container,
                f"{a.get('friendly_name', 'Chauffage')} : {_nombre(a.get('current_temperature'), 1, ' °C')}, "
                f"consigne {_nombre(a.get('temperature'), 1, ' °C')}",
            )

    def _consigne(self, delta: float) -> None:
        c = self._climat()
        if not c:
            return
        a = c.get("attributes", {})
        try:
            actuelle = float(a.get("temperature"))
        except TypeError, ValueError:
            return
        cible = round((actuelle + delta) / self.config.step) * self.config.step
        cible = max(float(a.get("min_temp", 5)), min(float(a.get("max_temp", 35)), cible))
        self._retenir(c)
        a["temperature"] = cible  # affichage immédiat, confirmé au prochain relevé
        self._remplir()
        self._ha.appeler("climate", "set_temperature", {"entity_id": c["entity_id"], "temperature": cible})

    def _mode(self, mode: str) -> None:
        c = self._climat()
        if c:
            self._retenir(c)
            c["state"] = mode
            self._remplir()
            self._ha.appeler("climate", "set_hvac_mode", {"entity_id": c["entity_id"], "hvac_mode": mode})

    def _script(self, entity: str) -> None:
        dom = entity.split(".", 1)[0]
        service = "turn_on"
        self._ha.appeler(dom, service, {"entity_id": entity})

    # ----- mise en page large -----

    def _valeur(self, entity: str, dec: int | None = None) -> str:
        e = self._etats.get(entity) if entity else None
        if not e:
            return "--"
        unite = e.get("attributes", {}).get("unit_of_measurement", "")
        if dec is None:
            dec = 0 if unite in ("W", "j", "%") else 2 if unite in ("€", "EUR") else 1
        unite = "€" if unite == "EUR" else unite
        return _nombre(e.get("state"), dec, f" {unite}" if unite else "")

    @staticmethod
    def _carte(classe: str = "card") -> tuple[QFrame, QVBoxLayout]:
        f = QFrame()
        f.setProperty("class", classe)
        v = QVBoxLayout(f)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        return f, v

    @staticmethod
    def _titre(texte: str) -> QLabel:
        t = QLabel(texte)
        t.setProperty("class", "card-title")
        return t

    def _tuile_valeur(self, libelle: str, valeur: str, classe: str = "") -> QFrame:
        f = QFrame()
        f.setProperty("class", f"tile {classe}".strip())
        v = QVBoxLayout(f)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        l1 = QLabel(libelle)
        l1.setProperty("class", "tile-label")
        l2 = QLabel(valeur)
        l2.setProperty("class", f"tile-value {classe}".strip())
        v.addWidget(l1)
        v.addWidget(l2)
        return f

    def _etat_commande(self, e: dict) -> tuple[str, str, bool]:
        """(libellé d'état, classe, actif) selon le domaine de l'entité."""
        dom = e["entity_id"].split(".", 1)[0]
        st = str(e.get("state", ""))
        if st == "unavailable":
            return "Indisponible", "off", False
        if dom in ("light", "switch", "fan", "input_boolean"):
            return ("Allumé", "on", True) if st == "on" else ("Éteint", "off", False)
        if dom == "cover":
            return {
                "open": ("Ouvert", "on", True),
                "closed": ("Fermé", "off", False),
                "opening": ("Ouverture…", "on", True),
                "closing": ("Fermeture…", "off", False),
            }.get(st, ("Inconnu", "off", False))
        if dom == "lock":
            return ("Verrouillé", "off", False) if st == "locked" else ("Ouvert", "on", True)
        if dom == "binary_sensor":
            return ("Ouverte", "warn", True) if st == "on" else ("Fermée", "off", False)
        if dom == "alarm_control_panel":
            return {
                "disarmed": ("Désarmée", "off", False),
                "armed_away": ("Armée (absence)", "on", True),
                "armed_home": ("Armée (présence)", "on", True),
                "armed_night": ("Armée (nuit)", "on", True),
                "pending": ("Armement…", "warn", True),
                "arming": ("Armement…", "warn", True),
                "triggered": ("Déclenchée !", "alert", True),
            }.get(st, (st, "off", False))
        if dom in ("sensor",):
            return self._valeur(e["entity_id"]), "off", False
        return "", "off", False

    @staticmethod
    def _icone_defaut(e: dict) -> str:
        dom = e["entity_id"].split(".", 1)[0]
        st = e.get("state")
        return {
            "light": "",
            "switch": "",
            "fan": "",
            "cover": "" if st in ("open", "opening") else "",
            "lock": "" if st == "locked" else "",
            "alarm_control_panel": "",
            "binary_sensor": "",
            "sensor": "",
            "script": "",
            "scene": "",
        }.get(dom, "")

    @staticmethod
    def _icone_image(cmd: Any, e: dict) -> str:
        """Icônes dessinées pour ce que Segoe Fluent n'a pas (volet, fenêtre, portail)."""
        if cmd.icon and cmd.icon.lower().endswith(".png"):
            return cmd.icon if os.path.isfile(cmd.icon) else ""
        if cmd.icon:
            return ""
        dossier = os.path.join(DEFAULT_CONFIG_DIRECTORY, "icones", "maison")
        eid = e["entity_id"]
        dom = eid.split(".", 1)[0]
        nom = ""
        if dom == "cover":
            nom = "portail" if "portail" in eid or "gate" in eid else "volet"
        elif dom == "binary_sensor" and e.get("attributes", {}).get("device_class") in ("window", "opening", "door"):
            nom = "fenetre"
        chemin = os.path.join(dossier, f"{nom}.png") if nom else ""
        return chemin if chemin and os.path.isfile(chemin) else ""

    @staticmethod
    def _teinter(chemin: str, classe: str) -> QPixmap:
        couleur = {"on": "#ffb36b", "warn": "#ffc46b", "alert": "#ff6b81"}.get(classe, "#c9bfff")
        source = QPixmap(chemin)
        dpr = 2.0
        cote = int(18 * dpr)
        source = source.scaled(
            cote, cote, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        resultat = QPixmap(source.size())
        resultat.fill(Qt.GlobalColor.transparent)
        p = QPainter(resultat)
        p.drawPixmap(0, 0, source)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        p.fillRect(resultat.rect(), QColor(couleur))
        p.end()
        resultat.setDevicePixelRatio(dpr)
        return resultat

    def _agir(self, cmd: Any) -> None:
        e = self._etats.get(cmd.entity)
        if not e:
            return
        dom = cmd.entity.split(".", 1)[0]
        st = e.get("state")
        self._retenir(e)
        if dom in ("script", "scene"):
            self._ha.appeler(dom, "turn_on", {"entity_id": cmd.entity})
        elif dom in ("light", "switch", "fan", "input_boolean"):
            self._ha.appeler(dom, "toggle", {"entity_id": cmd.entity})
            e["state"] = "off" if st == "on" else "on"
        elif dom == "cover":
            service = "stop_cover" if st in ("opening", "closing") else "close_cover" if st == "open" else "open_cover"
            self._ha.appeler("cover", service, {"entity_id": cmd.entity})
            e["state"] = {"open_cover": "opening", "close_cover": "closing"}.get(service, st)
        elif dom == "lock":
            self._ha.appeler("lock", "unlock" if st == "locked" else "lock", {"entity_id": cmd.entity})
        else:
            return
        self._remplir()

    def _confirmer(self, cmd: Any) -> None:
        """Premier clic : demande confirmation. Second clic sur la même commande : agit."""
        maintenant = time.monotonic()
        if self._a_confirmer is not None and self._a_confirmer[0] == cmd.entity:
            if maintenant - self._a_confirmer[1] < _ANTI_DOUBLE_CLIC_S:
                return
            self._a_confirmer = None
            self._timer_confirmation.stop()
            self._agir(cmd)
            return
        self._a_confirmer = (cmd.entity, maintenant)
        self._timer_confirmation.start(int(_CONFIRMATION_S * 1000))
        self._remplir()

    def _annuler_confirmation(self) -> None:
        self._a_confirmer = None
        if self._menu_ouvert():
            self._remplir()

    def _tuile_commande(self, cmd: Any) -> QPushButton | None:
        e = self._etats.get(cmd.entity)
        if not e:
            return None
        etat, classe, _actif = self._etat_commande(e)
        nom = cmd.label or e.get("attributes", {}).get("friendly_name", cmd.entity)
        b = QPushButton()
        b.setProperty("class", f"command {classe}")
        dom = cmd.entity.split(".", 1)[0]
        cliquable = dom in ("script", "scene", "light", "switch", "fan", "input_boolean", "cover", "lock")
        lay = QHBoxLayout(b)
        lay.setContentsMargins(6, 0, 0, 0)  # un peu d'air entre le bord de la tuile et l'icône
        lay.setSpacing(10)
        image = self._icone_image(cmd, e)
        if image:
            ic = QLabel()
            ic.setPixmap(self._teinter(image, classe))
            ic.setFixedWidth(22)
        else:
            ic = QLabel(cmd.icon or self._icone_defaut(e))
        ic.setProperty("class", f"command-icon {classe}")
        lay.addWidget(ic)
        txt = QVBoxLayout()
        txt.setSpacing(0)
        attend = cmd.confirm and self._a_confirmer is not None and self._a_confirmer[0] == cmd.entity
        l1 = QLabel("Cliquer pour confirmer" if attend else nom)
        l1.setProperty("class", "command-name")
        txt.addWidget(l1)
        if etat and dom not in ("script", "scene"):
            l2 = QLabel(etat)
            l2.setProperty("class", f"command-state {classe}")
            txt.addWidget(l2)
        lay.addLayout(txt, 1)
        for w in (ic, l1):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        if cliquable:
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if cmd.confirm:
                b.clicked.connect(partial(self._confirmer, cmd))
            else:
                b.clicked.connect(partial(self._agir, cmd))
        else:
            b.setEnabled(False)
        b.setMinimumHeight(46)
        return b

    def _grille_commandes(self, titre: str, commandes: list) -> QFrame | None:
        tuiles = [t for t in (self._tuile_commande(c) for c in commandes) if t is not None]
        if not tuiles:
            return None
        f, v = self._carte("section")
        v.addWidget(self._titre(titre))
        g = QGridLayout()
        g.setSpacing(8)
        for i, t in enumerate(tuiles):
            g.addWidget(t, i // 3, i % 3)
        for c in range(3):
            g.setColumnStretch(c, 1)
        v.addLayout(g)
        return f

    def _ouvrir_ha(self) -> None:
        _ouvrir_home_assistant()
        if self._menu is not None:
            try:
                self._menu.hide()
            except RuntimeError:
                pass

    def _remplir(self) -> None:
        layout = self._vider_menu()
        if layout is None:
            return
        c = self._climat()
        a = (c or {}).get("attributes", {})
        action = a.get("hvac_action") or ""
        alarme = self._etats.get(self.config.alarme) if self.config.alarme else None
        droite_entete = _ACTIONS.get(action, "")
        entete = self._entete("Maison", droite_entete, f"summary {action}")
        if configure():
            lien = QPushButton("\ue774  Ouvrir Home Assistant")
            lien.setProperty("class", "open-ha")
            lien.setCursor(Qt.CursorShape.PointingHandCursor)
            set_tooltip(lien, "Ouvrir Home Assistant dans Zen")
            lien.clicked.connect(self._ouvrir_ha)
            entete_layout = entete.layout()
            if entete_layout is not None:
                entete_layout.insertWidget(1, lien)
        layout.addWidget(entete)
        if not configure():
            self._non_configure(layout)
            return
        self._bandeau_hors_ligne(layout)
        if not self._etats:
            if self._message_hors_ligne():
                return
            attente = QLabel("Connexion à Home Assistant…")
            attente.setProperty("class", "empty")
            layout.addWidget(attente)
            return

        corps = QFrame()
        corps.setProperty("class", "body")
        colonnes = QHBoxLayout(corps)
        colonnes.setContentsMargins(0, 0, 0, 0)
        colonnes.setSpacing(14)

        # --- colonne gauche : thermostat ---
        if c:
            from core.widgets.services.home_assistant.jauge import JaugeThermostat

            carte, v = self._carte("card thermostat")
            v.addWidget(self._titre(a.get("friendly_name", "Chauffage")))
            jauge = JaugeThermostat()
            jauge.setFixedSize(220, 220)

            def _f(x: Any) -> float | None:
                try:
                    return float(x)
                except TypeError, ValueError:
                    return None

            jauge.definir(
                _f(a.get("current_temperature")),
                _f(a.get("temperature")),
                action,
                mini=max(5.0, (_f(a.get("min_temp")) or 10.0)),
                maxi=min(30.0, (_f(a.get("max_temp")) or 28.0)),
            )
            v.addWidget(jauge, 0, Qt.AlignmentFlag.AlignHCenter)
            reglage = QHBoxLayout()
            reglage.setSpacing(10)
            moins = QPushButton("")
            moins.setProperty("class", "round-btn")
            moins.clicked.connect(lambda: self._consigne(-self.config.step))
            valeur = QLabel(_nombre(a.get("temperature"), 1, " °C"))
            valeur.setProperty("class", "setpoint")
            valeur.setAlignment(Qt.AlignmentFlag.AlignCenter)
            plus = QPushButton("")
            plus.setProperty("class", "round-btn")
            plus.clicked.connect(lambda: self._consigne(self.config.step))
            for w in (moins, plus):
                w.setCursor(Qt.CursorShape.PointingHandCursor)
            reglage.addStretch()
            reglage.addWidget(moins)
            reglage.addWidget(valeur)
            reglage.addWidget(plus)
            reglage.addStretch()
            v.addLayout(reglage)
            modes = [m for m in a.get("hvac_modes", []) if m in _MODES]
            if modes:
                ligne = QFrame()
                ligne.setProperty("class", "modes")
                h = QHBoxLayout(ligne)
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(4)
                for m in modes:
                    b = QPushButton(_MODES[m])
                    b.setProperty("class", "mode active" if c.get("state") == m else "mode")
                    b.setCursor(Qt.CursorShape.PointingHandCursor)
                    b.clicked.connect(partial(self._mode, m))
                    h.addWidget(b, 1)
                v.addWidget(ligne)
            colonnes.addWidget(carte)

        # --- colonne droite : températures, énergie, Tempo ---
        droite = QVBoxLayout()
        droite.setSpacing(14)
        temps = self.config.temperatures or [s for s in self.config.sensors if "°" in self._valeur(s.entity)]
        if temps or alarme:
            ligne_t = QHBoxLayout()
            ligne_t.setSpacing(8)
            for t in temps[:3]:
                e = self._etats.get(t.entity, {})
                ligne_t.addWidget(
                    self._tuile_valeur(
                        t.label or e.get("attributes", {}).get("friendly_name", ""), self._valeur(t.entity, 1)
                    ),
                    1,
                )
            if alarme:
                etat, classe, _ = self._etat_commande(alarme)
                ligne_t.addWidget(self._tuile_valeur("Alarme", etat, classe), 1)
            droite.addLayout(ligne_t)

        en = self.config.energie
        if en.puissance or en.cout_jour:
            carte, v = self._carte("card energie")
            haut = QHBoxLayout()
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(self._titre("Puissance instantanée"))
            p = QLabel(self._valeur(en.puissance, 0))
            p.setProperty("class", "big-value")
            col.addWidget(p)
            haut.addLayout(col, 1)
            tempo_l = QVBoxLayout()
            tempo_l.setSpacing(4)
            for ent, titre in ((self.config.tempo, "Aujourd'hui"), (self.config.tempo_demain, "Demain")):
                e = self._etats.get(ent) if ent else None
                if e:
                    texte, classe = _TEMPO.get(str(e.get("state")).lower(), (str(e.get("state")), ""))
                    pastille = QLabel(f"{titre} : {texte}")
                    pastille.setProperty("class", f"tempo-pill {classe}")
                    pastille.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    tempo_l.addWidget(pastille)
            haut.addLayout(tempo_l)
            v.addLayout(haut)
            tuiles = QHBoxLayout()
            tuiles.setSpacing(8)
            for ent, lib in ((en.cout_jour, "Aujourd'hui"), (en.cout_mois, "Ce mois"), (en.cout_prevu, "Fin de mois")):
                if ent:
                    tuiles.addWidget(self._tuile_valeur(lib, self._valeur(ent, 2)), 1)
            v.addLayout(tuiles)
            if en.rouges_restants:
                r = QLabel(
                    f"{self._valeur(en.rouges_restants, 0).replace(' j', '')} jours rouges restants cette saison"
                )
                r.setProperty("class", "footnote")
                v.addWidget(r)
            droite.addWidget(carte)
        elif self.config.sensors:
            carte, v = self._carte("card")
            v.addWidget(self._titre("Relevés"))
            g = QGridLayout()
            for i, s in enumerate(self.config.sensors):
                l1 = QLabel(s.label)
                l1.setProperty("class", "row-label")
                l2 = QLabel(self._valeur(s.entity))
                l2.setProperty("class", "row-value")
                g.addWidget(l1, i, 0)
                g.addWidget(l2, i, 1, Qt.AlignmentFlag.AlignRight)
            v.addLayout(g)
            droite.addWidget(carte)
        droite.addStretch()
        colonnes.addLayout(droite, 1)
        layout.addWidget(corps)

        for titre, liste in (("Bureau", self.config.bureau), ("Maison", self.config.commandes)):
            bloc = self._grille_commandes(titre, liste)
            if bloc is not None:
                layout.addWidget(bloc)
        if self.config.scripts:
            bloc = self._grille_commandes(
                "Scènes",
                [
                    type("C", (), {"entity": s.entity, "label": s.label, "icon": s.icon, "confirm": False})()
                    for s in self.config.scripts
                ],
            )
            if bloc is not None:
                layout.addWidget(bloc)
        if self._menu is not None:
            self._menu.adjustSize()


# ------------------------------------------------------------------ Appareils

_ICONES = {
    "phone": "",
    "watch": "",
    "headphones": "",
    "earbuds": "",
    "headset": "",
    "speaker": "",
    "mouse": "",
    "keyboard": "",
    "controller": "",
    "tablet": "",
}


def _age_secondes(e: dict) -> float | None:
    from datetime import datetime

    brut = e.get("last_reported") or e.get("last_updated") or e.get("last_changed")
    if not brut:
        return None
    try:
        quand = datetime.fromisoformat(str(brut).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (datetime.now(UTC) - quand).total_seconds()


def _duree(s: float) -> str:
    h = int(s // 3600)
    if h >= 48:
        return f"{h // 24} jours"
    if h >= 1:
        return f"{h} h"
    return f"{int(s // 60)} min"


def _bluetooth() -> list[dict]:
    """Accessoires Bluetooth connectés au PC qui donnent leur niveau de batterie."""
    try:
        from core.widgets.services.bluetooth.bluetooth_api import BluetoothNativeApi, read_battery
    except Exception as e:
        logging.debug("Appareils : Bluetooth indisponible : %s", e)
        return []
    sortie = []
    try:
        for d in BluetoothNativeApi().enumerate_devices(inquiry=False):
            if not d.connected:
                continue
            niveau = read_battery(d.address_int) if d.address_int else None
            if niveau is None:
                continue
            sortie.append(
                {
                    "id": f"bt:{d.address}",
                    "nom": d.name,
                    "type": str(getattr(d.device_type, "value", d.device_type)),
                    "niveau": niveau,
                    "charge": None,
                    "source": "Bluetooth du PC",
                }
            )
    except Exception as e:
        logging.debug("Appareils : lecture Bluetooth impossible : %s", e)
    return sortie


class _Messager(QObject):
    bluetooth = pyqtSignal(list)


class AppareilsWidget(_BaseHa):
    validation_schema = AppareilsConfig
    _classe_menu = "ha-menu appareils"

    def __init__(self, config: AppareilsConfig):
        super().__init__(class_name=f"ha-appareils {config.class_name}")
        self.config = config
        self._etats: dict[str, dict] = {}
        self._bt: list[dict] = []
        self._alertes: set[str] = set()
        self._icone_toast = os.path.join(SCRIPT_PATH, "assets", "images", "app_transparent.png")
        self._preparer(config)
        self._messager = _Messager()
        self._messager.bluetooth.connect(self._sur_bluetooth)
        self._verrou_bt = threading.Lock()
        if configure():
            self._ha = HomeAssistant.instance()
            self._ha.etats.connect(self._sur_etats)
            self._suivre_connexion()
            self._etats = self._ha.dernier
        if config.bluetooth:
            self._timer_bt = QTimer(self)
            self._timer_bt.timeout.connect(self._lire_bluetooth)
            self._timer_bt.start(60_000)
            self._lire_bluetooth()
        self._mettre_a_jour()

    def _lire_bluetooth(self) -> None:
        if not self._verrou_bt.acquire(blocking=False):
            return

        def tache() -> None:
            try:
                res = _bluetooth()
            finally:
                self._verrou_bt.release()
            try:
                self._messager.bluetooth.emit(res)
            except RuntimeError:
                pass

        threading.Thread(target=tache, daemon=True, name="AppareilsBT").start()

    def _sur_bluetooth(self, res: list) -> None:
        self._bt = res
        self._actualiser()

    def _sur_etats(self, etats: dict) -> None:
        self._etats = etats
        self._actualiser()

    def _actualiser(self) -> None:
        try:
            self._mettre_a_jour()
            self._alerter()
            if self._menu_ouvert():
                self._remplir()
        except RuntimeError:
            pass

    def _appareils(self) -> list[dict]:
        liste: list[dict] = []
        vus: set[str] = set()
        for d in self.config.devices:
            e = self._etats.get(d.entity)
            vus.add(d.entity)
            if not e:
                continue
            liste.append(self._depuis_ha(e, d.name, d.kind, d.charging))
        if self.config.auto_ha:
            for eid, e in sorted(self._etats.items()):
                if eid in vus or not eid.startswith("sensor.") or not eid.endswith("_battery_level"):
                    continue
                if e.get("attributes", {}).get("unit_of_measurement") != "%":
                    continue
                liste.append(self._depuis_ha(e, "", "", eid.removesuffix("_battery_level") + "_battery_state"))
        liste.extend(self._bt)
        return liste

    def _depuis_ha(self, e: dict, nom: str, type_: str, capteur_charge: str) -> dict:
        at = e.get("attributes", {})
        nom = nom or at.get("friendly_name", e["entity_id"]).replace(" Battery Level", "").replace(
            " Niveau de batterie", ""
        )
        if not type_:
            n = (nom + e["entity_id"]).lower()
            type_ = "watch" if "watch" in n or "montre" in n else "earbuds" if "buds" in n else "phone"
        etat_charge = str(self._etats.get(capteur_charge, {}).get("state", "")).lower() if capteur_charge else ""
        try:
            niveau: int | None = round(float(e.get("state")))
        except TypeError, ValueError:
            niveau = None
        # Une montre ou un téléphone qui ne remonte plus rien garde son dernier état dans HA
        # (souvent « plein, en charge ») : au-delà de 2 h sans nouvelle, l'info est signalée
        # comme ancienne et la charge n'est plus affichée.
        age = _age_secondes(e)
        ancien = age is not None and age > 2 * 3600
        source = "via Home Assistant"
        if ancien:
            source = f"pas de nouvelles depuis {_duree(age)} : vérifie l'appli Home Assistant de l'appareil"
        return {
            "id": e["entity_id"],
            "nom": nom,
            "type": type_,
            "niveau": niveau,
            "charge": (etat_charge in ("charging", "full", "en charge")) and not ancien,
            "ancien": ancien,
            "source": source,
        }

    def _mettre_a_jour(self) -> None:
        apps = [a for a in self._appareils() if a["niveau"] is not None]
        tel = next((a for a in apps if a["type"] == "phone"), None)
        bas = [a for a in apps if a["niveau"] < self.config.low_threshold and not a["charge"]]
        self._ecrire_libelle(
            {
                "telephone": f"{tel['niveau']} %" if tel else "--",
                "min": f"{min(a['niveau'] for a in apps)} %" if apps else "--",
                "resume": " · ".join(f"{a['nom'].split()[0]} {a['niveau']} %" for a in apps[:3]) or "aucun appareil",
            }
        )
        # Seul le téléphone compte ici : c'est son niveau que le libellé affiche
        self._signaler_utile(tel is not None and tel in bas and not tel.get("ancien"))
        classe = "bas" if bas else ("charge" if tel and tel["charge"] else "")
        self._widget_container.setProperty("class", f"widget-container {classe}".strip())
        self._widget_container.setStyleSheet(self._widget_container.styleSheet())
        if self.config.tooltip:
            lignes = [f"{a['nom']} : {a['niveau']} %{' (en charge)' if a['charge'] else ''}" for a in apps]
            hors_ligne = self._message_hors_ligne()
            if hors_ligne:
                lignes.append(hors_ligne)
            set_tooltip(self._widget_container, "\n".join(lignes) or "Aucun appareil")

    def _alerter(self) -> None:
        if not self.config.notifications:
            return
        for a in self._appareils():
            if a["niveau"] is None or a.get("ancien"):
                continue
            if a["niveau"] < self.config.low_threshold and not a["charge"]:
                if a["id"] not in self._alertes:
                    self._alertes.add(a["id"])
                    try:
                        ToastNotifier().show(
                            self._icone_toast, f"Batterie faible : {a['nom']}", f"Il reste {a['niveau']} %."
                        )
                    except Exception as e:
                        logging.debug("Appareils : notification impossible : %s", e)
            elif a["niveau"] >= self.config.low_threshold + 5 or a["charge"]:
                self._alertes.discard(a["id"])

    def _remplir(self) -> None:
        layout = self._vider_menu()
        if layout is None:
            return
        apps = self._appareils()
        layout.addWidget(self._entete("Appareils", f"{len(apps)} connecté{'s' if len(apps) > 1 else ''}"))
        if not configure() and not apps:
            self._non_configure(layout)
        self._bandeau_hors_ligne(layout)
        if not apps:
            vide = QLabel("Aucun appareil ne remonte sa batterie pour l'instant.")
            vide.setProperty("class", "empty")
            vide.setWordWrap(True)
            layout.addWidget(vide)
        for a in apps:
            ligne = QFrame()
            niveau = a["niveau"] if a["niveau"] is not None else 0
            etat = (
                "ancien"
                if a.get("ancien")
                else "charge"
                if a["charge"]
                else "bas"
                if niveau < self.config.low_threshold
                else ""
            )
            ligne.setProperty("class", f"device {etat}".strip())
            g = QGridLayout(ligne)
            g.setContentsMargins(0, 0, 0, 0)
            g.setHorizontalSpacing(10)
            g.setVerticalSpacing(4)
            icone = QLabel(_ICONES.get(a["type"], ""))
            icone.setProperty("class", "device-icon")
            g.addWidget(icone, 0, 0, 2, 1)
            nom = QLabel(a["nom"])
            nom.setProperty("class", "device-name")
            g.addWidget(nom, 0, 1)
            pct = QLabel((("  " if a["charge"] else "") + f"{a['niveau']} %") if a["niveau"] is not None else "--")
            pct.setProperty("class", f"device-level {etat}".strip())
            pct.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            g.addWidget(pct, 0, 2)
            barre = QFrame()
            barre.setProperty("class", "level-bar")
            barre.setFixedHeight(5)
            remplissage = QFrame(barre)
            remplissage.setProperty("class", f"level-fill {etat}".strip())
            barre.resizeEvent = lambda ev, b=barre, r=remplissage, n=niveau: r.setGeometry(  # type: ignore[method-assign]
                0, 0, int(b.width() * n / 100), b.height()
            )
            g.addWidget(barre, 1, 1, 1, 2)
            source = QLabel(a["source"])
            source.setProperty("class", f"device-source {etat}".strip())
            source.setWordWrap(True)
            g.addWidget(source, 2, 1, 1, 2)
            g.setColumnStretch(1, 1)
            layout.addWidget(ligne)
        if self._menu is not None:
            self._menu.adjustSize()
