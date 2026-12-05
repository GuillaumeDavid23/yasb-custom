"""Widgets Home Assistant : « Maison » (thermostat, énergie, scripts) et « Appareils »
(batteries du téléphone, de la montre et des accessoires Bluetooth du PC)."""

from __future__ import annotations

import logging
import os
import re
import threading
from functools import partial
from typing import Any

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.utils.tooltip import set_tooltip
from core.utils.utilities import PopupWidget, ToastNotifier
from core.validation.widgets.yasb.home_assistant import AppareilsConfig, MaisonConfig
from core.widgets.base import BaseWidget
from core.widgets.services.home_assistant.client import HomeAssistant, configure
from settings import SCRIPT_PATH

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
_TEMPO = {"blue": ("Bleu", "bleu"), "white": ("Blanc", "blanc"), "red": ("Rouge", "rouge")}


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
        self._preparer(config)
        self._ha = HomeAssistant.instance()
        self._ha.etats.connect(self._sur_etats)
        if self._ha.dernier:
            self._etats = self._ha.dernier
        self._mettre_a_jour()

    def _climat(self) -> dict | None:
        if self.config.climate:
            return self._etats.get(self.config.climate)
        for eid, e in self._etats.items():
            if eid.startswith("climate."):
                return e
        return None

    def _sur_etats(self, etats: dict) -> None:
        self._etats = etats
        try:
            self._mettre_a_jour()
            if self._menu_ouvert():
                self._remplir()
        except RuntimeError:
            pass

    def _mettre_a_jour(self) -> None:
        c = self._climat()
        a = (c or {}).get("attributes", {})
        action = a.get("hvac_action") or ""
        self._ecrire_libelle(
            {
                "temperature": _nombre(a.get("current_temperature"), 1, " °C") if c else "--",
                "consigne": _nombre(a.get("temperature"), 1, " °C") if c else "--",
                "etat": _ACTIONS.get(action, ""),
            }
        )
        etat = (
            "chauffe" if action in ("heating", "preheating") else ("eteint" if (c or {}).get("state") == "off" else "")
        )
        self._widget_container.setProperty("class", f"widget-container {etat}".strip())
        self._widget_container.setStyleSheet(self._widget_container.styleSheet())
        if self.config.tooltip and c:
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
        a["temperature"] = cible  # affichage immédiat, confirmé au prochain relevé
        self._remplir()
        self._ha.appeler("climate", "set_temperature", {"entity_id": c["entity_id"], "temperature": cible})

    def _mode(self, mode: str) -> None:
        c = self._climat()
        if c:
            c["state"] = mode
            self._remplir()
            self._ha.appeler("climate", "set_hvac_mode", {"entity_id": c["entity_id"], "hvac_mode": mode})

    def _script(self, entity: str) -> None:
        dom = entity.split(".", 1)[0]
        service = "turn_on"
        self._ha.appeler(dom, service, {"entity_id": entity})

    def _remplir(self) -> None:
        layout = self._vider_menu()
        if layout is None:
            return
        c = self._climat()
        a = (c or {}).get("attributes", {})
        action = a.get("hvac_action") or ""
        layout.addWidget(self._entete("Maison", _ACTIONS.get(action, ""), f"summary {action}"))
        if not configure():
            self._non_configure(layout)
            return
        if not self._etats:
            attente = QLabel("Connexion à Home Assistant…")
            attente.setProperty("class", "empty")
            layout.addWidget(attente)
            return

        if c:
            carte = QFrame()
            carte.setProperty("class", "thermostat")
            g = QHBoxLayout(carte)
            g.setContentsMargins(0, 0, 0, 0)
            gauche = QVBoxLayout()
            nom = QLabel(a.get("friendly_name", "Chauffage"))
            nom.setProperty("class", "card-title")
            gauche.addWidget(nom)
            actuelle = QLabel(_nombre(a.get("current_temperature"), 1, "°"))
            actuelle.setProperty("class", "big-temp")
            gauche.addWidget(actuelle)
            g.addLayout(gauche, 1)

            droite = QVBoxLayout()
            droite.setSpacing(6)
            titre_consigne = QLabel("Consigne")
            titre_consigne.setProperty("class", "card-title")
            titre_consigne.setAlignment(Qt.AlignmentFlag.AlignCenter)
            droite.addWidget(titre_consigne)
            reglage = QHBoxLayout()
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
            reglage.addWidget(moins)
            reglage.addWidget(valeur, 1)
            reglage.addWidget(plus)
            droite.addLayout(reglage)
            g.addLayout(droite)
            layout.addWidget(carte)

            modes = [m for m in a.get("hvac_modes", []) if m in _MODES]
            if modes:
                ligne = QFrame()
                ligne.setProperty("class", "modes")
                h = QHBoxLayout(ligne)
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(6)
                for m in modes:
                    b = QPushButton(_MODES[m])
                    b.setProperty("class", "mode active" if c.get("state") == m else "mode")
                    b.setCursor(Qt.CursorShape.PointingHandCursor)
                    b.clicked.connect(partial(self._mode, m))
                    h.addWidget(b, 1)
                layout.addWidget(ligne)

        lignes = []
        for s in self.config.sensors:
            e = self._etats.get(s.entity)
            if not e:
                continue
            at = e.get("attributes", {})
            unite = at.get("unit_of_measurement", "")
            dec = 0 if unite == "W" else 2 if unite == "€" else 1
            val = _nombre(e.get("state"), dec, f" {unite}" if unite else "")
            lignes.append((s.label or at.get("friendly_name", s.entity), val, ""))
        for ent, titre in ((self.config.tempo, "Tempo aujourd'hui"), (self.config.tempo_demain, "Tempo demain")):
            e = self._etats.get(ent) if ent else None
            if e:
                texte, classe = _TEMPO.get(str(e.get("state")).lower(), (str(e.get("state")), ""))
                lignes.append((titre, texte, classe))
        if lignes:
            sec = QFrame()
            sec.setProperty("class", "section")
            v = QVBoxLayout(sec)
            v.setContentsMargins(0, 0, 0, 0)
            t = QLabel("Énergie")
            t.setProperty("class", "section-title")
            v.addWidget(t)
            grille = QGridLayout()
            grille.setHorizontalSpacing(12)
            grille.setVerticalSpacing(5)
            grille.setColumnStretch(0, 1)
            for i, (lib, val, classe) in enumerate(lignes):
                l1 = QLabel(lib)
                l1.setProperty("class", "row-label")
                l2 = QLabel(("●  " if classe else "") + val)
                l2.setProperty("class", f"row-value {classe}".strip())
                l2.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                grille.addWidget(l1, i, 0)
                grille.addWidget(l2, i, 1)
            v.addLayout(grille)
            layout.addWidget(sec)

        if self.config.scripts:
            sec = QFrame()
            sec.setProperty("class", "section")
            v = QVBoxLayout(sec)
            v.setContentsMargins(0, 0, 0, 0)
            t = QLabel("Raccourcis")
            t.setProperty("class", "section-title")
            v.addWidget(t)
            grille = QGridLayout()
            grille.setSpacing(6)
            for i, s in enumerate(self.config.scripts):
                e = self._etats.get(s.entity, {})
                libelle = s.label or e.get("attributes", {}).get("friendly_name", s.entity)
                b = QPushButton(f"{s.icon}  {libelle}" if s.icon else libelle)
                b.setProperty("class", "script")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(partial(self._script, s.entity))
                grille.addWidget(b, i // 2, i % 2)
            v.addLayout(grille)
            layout.addWidget(sec)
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
        return {
            "id": e["entity_id"],
            "nom": nom,
            "type": type_,
            "niveau": niveau,
            "charge": etat_charge in ("charging", "full", "en charge"),
            "source": "via Home Assistant",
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
        classe = "bas" if bas else ("charge" if tel and tel["charge"] else "")
        self._widget_container.setProperty("class", f"widget-container {classe}".strip())
        self._widget_container.setStyleSheet(self._widget_container.styleSheet())
        if self.config.tooltip:
            set_tooltip(
                self._widget_container,
                "\n".join(f"{a['nom']} : {a['niveau']} %{' (en charge)' if a['charge'] else ''}" for a in apps)
                or "Aucun appareil",
            )

    def _alerter(self) -> None:
        if not self.config.notifications:
            return
        for a in self._appareils():
            if a["niveau"] is None:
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
        if not apps:
            vide = QLabel("Aucun appareil ne remonte sa batterie pour l'instant.")
            vide.setProperty("class", "empty")
            vide.setWordWrap(True)
            layout.addWidget(vide)
        for a in apps:
            ligne = QFrame()
            niveau = a["niveau"] if a["niveau"] is not None else 0
            etat = "charge" if a["charge"] else "bas" if niveau < self.config.low_threshold else ""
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
            source.setProperty("class", "device-source")
            g.addWidget(source, 2, 1, 1, 2)
            g.setColumnStretch(1, 1)
            layout.addWidget(ligne)
        if self._menu is not None:
            self._menu.adjustSize()
