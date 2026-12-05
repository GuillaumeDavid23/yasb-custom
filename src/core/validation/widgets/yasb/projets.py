from core.validation.widgets.base_model import CallbacksConfig, CustomBaseModel


class ProjetsMenuConfig(CustomBaseModel):
    blur: bool = True
    round_corners: bool = True
    round_corners_type: str = "normal"
    border_color: str = "System"
    alignment: str = "left"
    direction: str = "down"
    offset_top: int = 6
    offset_left: int = 0


class ProjetsCallbacksConfig(CallbacksConfig):
    on_left: str = "toggle_menu"
    on_middle: str = "arreter_chrono"
    on_right: str = "do_nothing"


class ProjetsConfig(CustomBaseModel):
    """Projets WSL : recherche, branche git, ouverture dans Claude Code, VS Code, PhpStorm."""

    label: str = "<span></span>Projets"
    class_name: str = ""
    wsl_distro: str = ""  # vide : déduit de CLAUDE_CONFIG_DIR, sinon Ubuntu
    projects_dir: str = ""  # chemin Linux, ex. /home/moi/project
    claude: bool = True
    vscode: bool = True
    phpstorm: bool = True
    max_height: int = 560
    chrono: bool = True  # chrono de facturation par projet
    chrono_auto: bool = True  # ouvrir un projet (Claude, VS Code, PhpStorm) démarre son chrono si aucun ne tourne
    menu: ProjetsMenuConfig = ProjetsMenuConfig()
    callbacks: ProjetsCallbacksConfig = ProjetsCallbacksConfig()
