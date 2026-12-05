from pydantic import Field

from core.validation.widgets.base_model import CustomBaseModel


class AppConfig(CustomBaseModel):
    icon: str
    launch: str
    name: str | None = None


class ApplicationsWidgetConfig(CustomBaseModel):
    label: str
    class_name: str = ""
    image_icon_size: int = 14
    app_list: list[AppConfig]

    tooltip: bool = True
    # Agrandissement façon dock macOS : 1.0 = désactivé, 1.3 = l'icône survolée grossit de 30 %
    hover_zoom: float = Field(default=1.0, ge=1.0, le=2.0)
