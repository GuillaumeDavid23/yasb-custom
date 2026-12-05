from pydantic import Field

from core.validation.widgets.base_model import CallbacksConfig, CustomBaseModel


class ClaudeSessionsMenuConfig(CustomBaseModel):
    blur: bool = True
    round_corners: bool = True
    round_corners_type: str = "normal"
    border_color: str = "System"
    alignment: str = "right"
    direction: str = "down"
    offset_top: int = 6
    offset_left: int = 0


class ClaudeSessionsCallbacksConfig(CallbacksConfig):
    on_left: str = "toggle_menu"
    on_middle: str = "do_nothing"
    on_right: str = "toggle_label"


class ClaudeSessionsConfig(CustomBaseModel):
    """Sessions Claude Code en cours, lues dans les transcriptions de CLAUDE_CONFIG_DIR/projects."""

    label: str = "<span></span>{actives}"
    label_alt: str = "<span></span>{travaille} en cours, {attend} en attente"
    class_name: str = ""
    update_interval: int = Field(default=5, ge=2, le=300)
    # Sessions listées : modifiées dans cette fenêtre (minutes)
    window_minutes: int = Field(default=180, ge=5, le=1440)
    # Au-delà, une session sans activité est considérée inactive (minutes)
    idle_minutes: int = Field(default=15, ge=1, le=240)
    # Outil lancé sans retour depuis ce délai : Claude attend sans doute une autorisation (secondes)
    permission_seconds: int = Field(default=40, ge=10, le=600)
    notifications: bool = True
    hide_when_empty: bool = False
    wsl_distro: str = ""
    tooltip: bool = True
    menu: ClaudeSessionsMenuConfig = ClaudeSessionsMenuConfig()
    callbacks: ClaudeSessionsCallbacksConfig = ClaudeSessionsCallbacksConfig()
