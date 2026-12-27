from pydantic import Field

from core.validation.widgets.base_model import CustomBaseModel


class AppConfig(CustomBaseModel):
    icon: str
    launch: str
    name: str | None = None
    # Processus des fenêtres de l'appli, quand `launch` ne suffit pas à les reconnaître
    # (appli Chrome, script, URL) : "slack.exe" ou ["code.exe", "electron.exe"]
    process: str | list[str] | None = None


class ApercuConfig(CustomBaseModel):
    """Miniatures des fenêtres ouvertes au survol d'une icône (mêmes réglages que la barre des tâches)."""

    enabled: bool = True
    width: int = Field(default=280, ge=100)
    delay: int = Field(default=350, ge=0)
    padding: int = 8
    margin: int = 12
    blur: bool = True
    peek: bool = False


class ApplicationsWidgetConfig(CustomBaseModel):
    label: str
    class_name: str = ""
    image_icon_size: int = 14
    app_list: list[AppConfig]

    tooltip: bool = True
    # Agrandissement façon dock macOS : 1.0 = désactivé, 1.3 = l'icône survolée grossit de 30 %
    hover_zoom: float = Field(default=1.0, ge=1.0, le=2.0)
    # Point sous l'icône d'une appli ouverte ; un clic ramène sa fenêtre au lieu d'en ouvrir une autre
    show_running: bool = True
    # Aperçu des fenêtres au survol (il faut show_running)
    preview: ApercuConfig = ApercuConfig()
