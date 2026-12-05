from pydantic import Field

from core.validation.widgets.base_model import CallbacksConfig, CustomBaseModel


class HaMenuConfig(CustomBaseModel):
    blur: bool = True
    round_corners: bool = True
    round_corners_type: str = "normal"
    border_color: str = "System"
    alignment: str = "right"
    direction: str = "down"
    offset_top: int = 6
    offset_left: int = 0


class HaCallbacksConfig(CallbacksConfig):
    on_left: str = "toggle_menu"
    on_middle: str = "do_nothing"
    on_right: str = "toggle_label"


class HaCapteur(CustomBaseModel):
    entity: str
    label: str = ""


class HaScript(CustomBaseModel):
    entity: str
    label: str = ""
    icon: str = ""


class HaCommande(CustomBaseModel):
    entity: str
    label: str = ""
    icon: str = ""  # glyphe Segoe Fluent ; vide : icône selon le type d'entité
    confirm: bool = False  # demande un second clic (portail, arrêt du PC...)


class HaEnergie(CustomBaseModel):
    puissance: str = ""
    cout_jour: str = ""
    cout_mois: str = ""
    cout_prevu: str = ""
    rouges_restants: str = ""


class MaisonConfig(CustomBaseModel):
    """Thermostat, énergie et scripts Home Assistant (HA_URL et HA_TOKEN dans .env)."""

    label: str = "<span></span>{temperature}"
    label_alt: str = "<span></span>consigne {consigne}"
    class_name: str = ""
    climate: str = ""  # vide : premier climate.* trouvé
    step: float = Field(default=0.5, gt=0, le=5)
    sensors: list[HaCapteur] = []
    tempo: str = ""  # capteur de couleur Tempo (blue / white / red)
    tempo_demain: str = ""
    # Jour rouge : pastille dans la barre (veille et jour J) et notification la veille
    tempo_alerte: bool = True
    tempo_heure_notification: int = Field(default=18, ge=0, le=23)  # pas de notification avant cette heure
    scripts: list[HaScript] = []
    # Mise en page large : températures, énergie, commandes du bureau et de la maison
    temperatures: list[HaCapteur] = []
    energie: HaEnergie = HaEnergie()
    bureau: list[HaCommande] = []
    commandes: list[HaCommande] = []
    alarme: str = ""
    tooltip: bool = True
    menu: HaMenuConfig = HaMenuConfig()
    callbacks: HaCallbacksConfig = HaCallbacksConfig()


class AppareilHa(CustomBaseModel):
    entity: str  # capteur de batterie en %
    name: str = ""
    kind: str = ""  # phone, watch, headphones, earbuds, tablet...
    charging: str = ""  # capteur d'état de charge (charging / discharging / full...)


class AppareilsConfig(CustomBaseModel):
    """Batteries du téléphone et de la montre (via Home Assistant) et des accessoires
    Bluetooth reliés au PC (casque, écouteurs, souris, manette)."""

    label: str = "<span></span>{telephone}"
    label_alt: str = "<span></span>{resume}"
    class_name: str = ""
    devices: list[AppareilHa] = []
    auto_ha: bool = True  # ajoute les capteurs sensor.*_battery_level non listés
    bluetooth: bool = True
    low_threshold: int = Field(default=20, ge=1, le=99)
    notifications: bool = True
    tooltip: bool = True
    menu: HaMenuConfig = HaMenuConfig()
    callbacks: HaCallbacksConfig = HaCallbacksConfig()
