import datetime
import json
import logging
import os
import re
import urllib.parse
from collections.abc import Callable
from functools import partial
from typing import TypedDict, override

from PyQt6.QtCore import QEasingCurve, QEvent, QMimeData, QObject, QPoint, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import (
    QAction,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QKeyEvent,
    QMouseEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.config import HOME_CONFIGURATION_DIR
from core.utils.qobject import is_valid_qobject
from core.utils.tooltip import set_tooltip
from core.utils.traduction import brut
from core.utils.utilities import PopupWidget, refresh_widget_style
from core.utils.win32.utils import apply_qmenu_style
from core.validation.widgets.yasb.todo import CategoryConfig, TodoConfig, TodoIconsConfig
from core.widgets.base import BaseWidget


class Task(TypedDict):
    id: int
    title: str
    description: str
    category: str
    created_at: str
    completed: bool
    order: int


class TodoWidget(BaseWidget):
    validation_schema = TodoConfig
    _instances: list[TodoWidget] = []

    def __init__(self, config: TodoConfig):
        super().__init__(class_name="todo-widget")
        TodoWidget._instances.append(self)
        self.config = config

        self._show_alt_label = False
        self._tasks: list[Task] = []
        self._menu: PopupWidget | None = None
        self.expanded_task_id: int | None = None
        self._show_completed = False
        self._category_filter: str | None = None
        # Compositeur d'ajout et de modification intégré à la liste
        self._compositeur: CompositeurTache | None = None

        self._init_container()
        self.build_widget_label(self.config.label, self.config.label_alt)

        self.register_callback("toggle_label", self._toggle_label)
        self.register_callback("toggle_menu", self._toggle_menu)
        self.callback_left = self.config.callbacks.on_left
        self.callback_right = self.config.callbacks.on_right
        self.callback_middle = self.config.callbacks.on_middle

        self._load_tasks()
        self._update_label()

    @classmethod
    def update_all(cls) -> None:
        for instance in cls._instances:
            instance._load_tasks()
            instance._update_label()

    def _get_tasks_file_path(self) -> str:
        if self.config.data_path and self.config.data_path.strip():
            return os.path.expanduser(self.config.data_path)
        return os.path.join(HOME_CONFIGURATION_DIR, "todo.json")

    def _load_tasks(self):
        try:
            tasks_file = self._get_tasks_file_path()
            if os.path.exists(tasks_file):
                with open(tasks_file, encoding="utf-8") as f:
                    self._tasks = json.load(f)
                self._tasks.sort(key=lambda t: t["order"], reverse=True)
            else:
                self._tasks = []
        except Exception as e:
            logging.error("Error loading tasks: %s", e)
            self._tasks = []

    def _save_tasks(self):
        try:
            tasks_file = self._get_tasks_file_path()
            with open(tasks_file, "w", encoding="utf-8") as f:
                json.dump(self._tasks, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logging.error("Error saving tasks: %s", e)

    def _enregistrer_tache(self, titre: str, description: str, categorie: str, tache_id: int | None) -> None:
        """Ajoute ou modifie une tâche depuis le compositeur de la liste, sans fermer la fenêtre."""
        if not titre:
            return
        if tache_id is None:
            # Ids et ordres uniques même en ajoutant plusieurs tâches dans la même seconde
            nouvel_id = int(datetime.datetime.now().timestamp())
            if self._tasks:
                nouvel_id = max(nouvel_id, max(t["id"] for t in self._tasks) + 1)
            ordre = max((t.get("order", 0) for t in self._tasks), default=-1) + 1
            task_data: Task = {
                "id": nouvel_id,
                "title": titre,
                "description": description,
                "category": categorie,
                "created_at": datetime.datetime.now().isoformat(),
                "completed": False,
                "order": ordre,
            }
            self._tasks.insert(0, task_data)
            self.expanded_task_id = nouvel_id
        else:
            for t in self._tasks:
                if t["id"] == tache_id:
                    t["title"] = titre
                    t["description"] = description
                    t["category"] = categorie
                    break
            self.expanded_task_id = tache_id
        self._save_tasks()
        TodoWidget.update_all()
        if self._show_completed and tache_id is None:
            self._set_show_completed(False)
        else:
            self._refresh_menu_task_list()
        self._remonter_liste()

    def _remonter_liste(self) -> None:
        """Ramène la liste en haut pour montrer la tâche ajoutée."""
        if self._menu is None or not is_valid_qobject(self._menu):
            return
        zones = self._menu.findChildren(QScrollArea)
        if zones and (barre := zones[0].verticalScrollBar()) is not None:
            barre.setValue(0)

    def _compositeur_actif(self) -> CompositeurTache | None:
        if self._compositeur is not None and is_valid_qobject(self._compositeur):
            return self._compositeur
        return None

    def _toggle_label(self):

        self._show_alt_label = not self._show_alt_label

        for widget in self._widgets:
            widget.setVisible(not self._show_alt_label)

        for widget in self._widgets_alt:
            widget.setVisible(self._show_alt_label)

        self._update_label()

    def _get_filtered_tasks(self, completed: bool | None = None, category: str | None = None) -> list[Task]:
        """Return tasks filtered by completed status and/or category."""
        tasks = self._tasks
        if completed is not None:
            tasks = [t for t in tasks if t.get("completed", False) == completed]
        if category:
            tasks = [t for t in tasks if t.get("category") == category]
        return tasks

    def _update_label(self):
        active_widgets = self._widgets_alt if self._show_alt_label else self._widgets
        active_label_content = self.config.label_alt if self._show_alt_label else self.config.label

        label_parts = re.split("(<span.*?>.*?</span>)", active_label_content)
        label_parts = [part for part in label_parts if part]

        active_tasks = self._get_filtered_tasks(completed=False)
        completed_tasks = self._get_filtered_tasks(completed=True)
        total_tasks = len(self._tasks)
        active_count = len(active_tasks)
        completed_count = len(completed_tasks)

        for widget_index, part in enumerate(label_parts):
            if widget_index >= len(active_widgets):
                continue

            current_widget = active_widgets[widget_index]

            if "<span" in part and "</span>" in part:
                icon = re.sub(r"<span.*?>|</span>", "", part).strip()
                current_widget.setText(icon)
            else:
                formatted_text = (
                    part.replace("{count}", str(active_count))
                    .replace("{total}", str(total_tasks))
                    .replace("{completed}", str(completed_count))
                )
                current_widget.setText(formatted_text)
            widget_index += 1

        # Tooltip: show number of tasks per category, skip 0s
        category_counts: dict[str, int] = {}
        for cat_key, cat_conf in self.config.categories.items():
            count = len([t for t in self._tasks if t.get("category") == cat_key and not t.get("completed", False)])
            if count > 0:
                category_counts[cat_conf.label] = count
        if category_counts:
            tooltip_lines = [f"{label}: {count}" for label, count in category_counts.items()]
            tooltip_text = "\n".join(tooltip_lines)
        else:
            tooltip_text = "No tasks."
        set_tooltip(self._widget_container, tooltip_text)
        self._signaler_utile(active_count > 0)

    def _toggle_menu(self):
        self._show_completed = False
        self.expanded_task_id = None
        self._show_menu()

    def _show_menu(self):
        self._menu = PopupWidget(
            self,
            self.config.menu.blur,
            self.config.menu.round_corners,
            self.config.menu.round_corners_type,
            self.config.menu.border_color,
        )
        self._menu.setProperty("class", "todo-menu")

        main_layout = QVBoxLayout(self._menu)
        main_layout.setSpacing(0)
        main_layout.setContentsMargins(0, 0, 0, 0)

        header_container = QFrame()
        header_container.setProperty("class", "header")
        header_layout = QHBoxLayout(header_container)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(0)

        add_task_button = QPushButton(self.config.icons.add)
        add_task_button.setProperty("class", "add-task-button")
        add_task_button.clicked.connect(self._basculer_compositeur)

        header_layout.addWidget(add_task_button, alignment=Qt.AlignmentFlag.AlignLeft)
        header_layout.addStretch()

        self._in_progress_btn = QPushButton("In Progress")
        self._in_progress_btn.setCheckable(True)
        self._in_progress_btn.setChecked(not self._show_completed)
        self._in_progress_btn.setProperty("class", "tab-buttons in-progress")
        self._in_progress_btn.clicked.connect(lambda: self._set_show_completed(False))

        self._completed_btn = QPushButton("Completed")
        self._completed_btn.setCheckable(True)
        self._completed_btn.setChecked(self._show_completed)
        self._completed_btn.setProperty("class", "tab-buttons completed")
        self._completed_btn.clicked.connect(lambda: self._set_show_completed(True))

        self._order_btn = QPushButton(self.config.icons.sort)
        self._order_btn.setProperty("class", "tab-buttons sort")
        self._order_btn.clicked.connect(self._show_sort_menu)

        header_layout.addWidget(self._in_progress_btn)
        header_layout.addWidget(self._completed_btn)
        header_layout.addWidget(self._order_btn)

        main_layout.addWidget(header_container)

        self._compositeur = CompositeurTache(self.config.categories, self._enregistrer_tache, self.widget_context_menu)
        self._compositeur.setVisible(not self._show_completed)
        self._compositeur.masquer_au_repos = self._show_completed
        main_layout.addWidget(self._compositeur)

        scroll_area = QScrollArea()
        scroll_area.setViewportMargins(0, 0, -4, 0)
        scroll_area.setStyleSheet("""
            QScrollArea { background: transparent; border: none; border-radius:0; }
            QScrollBar:vertical { border: none; background:transparent; width: 4px; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
            QScrollBar::handle:vertical { background: rgba(255, 255, 255, 0.2); min-height: 10px; border-radius: 2px; }
            QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.35); }
            QScrollBar::sub-line:vertical, QScrollBar::add-line:vertical { height: 0px; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        """)
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        scroll_widget = QWidget()
        scroll_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        scroll_widget.setProperty("class", "scroll-widget")
        scroll_layout = QVBoxLayout(scroll_widget)
        scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll_layout.setContentsMargins(0, 0, 0, 0)
        scroll_layout.setSpacing(0)

        tasks = self._get_filtered_tasks(completed=False, category=self._category_filter)
        if self.expanded_task_id is None and tasks:
            self.expanded_task_id = tasks[0]["id"]

        self._refresh_task_list(scroll_layout, tasks)

        scroll_area.setWidget(scroll_widget)
        main_layout.addWidget(scroll_area)

        self._menu.adjustSize()
        self._menu.setPosition(
            alignment=self.config.menu.alignment,
            direction=self.config.menu.direction,
            offset_left=self.config.menu.offset_left,
            offset_top=self.config.menu.offset_top,
        )
        self._menu.show()
        if not self._show_completed:
            # Le curseur attend dans le champ : on ouvre, on tape, Entrée.
            QTimer.singleShot(0, self._compositeur.donner_focus)

    def _basculer_compositeur(self) -> None:
        compositeur = self._compositeur_actif()
        if compositeur is None:
            return
        if self._show_completed:
            self._set_show_completed(False)
            compositeur.ouvrir()
        elif compositeur.est_deploye():
            compositeur.reinitialiser()
        else:
            compositeur.ouvrir()

    def _show_sort_menu(self):
        menu = QMenu(self._order_btn.window())
        menu.setProperty("class", "context-menu")
        menu.setStyleSheet("""
            QMenu::indicator:checked { background: transparent;color:transparent }
        """)
        apply_qmenu_style(menu)
        sort_by_date = QAction("Sort by date (Newest)", self)
        sort_by_date_old = QAction("Sort by date (Oldest)", self)
        sort_reset = QAction("Reset sorting", self)

        menu.addAction(sort_by_date)
        menu.addAction(sort_by_date_old)
        menu.addAction(sort_reset)

        sort_by_date.triggered.connect(lambda: self._sort_and_filter_tasks(sort_mode="date"))
        sort_by_date_old.triggered.connect(lambda: self._sort_and_filter_tasks(sort_mode="date", reverse=True))
        sort_reset.triggered.connect(lambda: self._sort_and_filter_tasks(sort_mode="default"))
        menu.addSeparator()

        show_all_action = QAction("Show all categories", self)
        show_all_action.triggered.connect(self._clear_category_filter)
        show_all_action.setCheckable(True)
        show_all_action.setChecked(self._category_filter is None)
        menu.addAction(show_all_action)
        for cat_key, cat_config in self.config.categories.items():
            action = QAction(f"Show only {cat_config.label}", self)
            action.setCheckable(True)
            action.setChecked(self._category_filter == cat_key)
            action.triggered.connect(partial(self._filter_by_category, cat_key))
            menu.addAction(action)

        button_pos = self._order_btn.mapToGlobal(self._order_btn.rect().bottomLeft())
        menu_width = menu.sizeHint().width()
        pos = button_pos - QPoint(menu_width - self._order_btn.sizeHint().width(), -6)
        menu.exec(pos)

    def _filter_by_category(self, category_key: str, checked: bool = False) -> None:
        self._sort_and_filter_tasks(category_key=category_key)

    def _sort_and_filter_tasks(
        self, sort_mode: str | None = None, category_key: str | None = None, reverse: bool = False
    ) -> None:
        if category_key is not None:
            self._category_filter = category_key

        if sort_mode == "date" and not reverse:
            self._tasks.sort(key=lambda t: t.get("created_at", ""), reverse=True)
        elif sort_mode == "date" and reverse:
            self._tasks.sort(key=lambda t: t.get("created_at", ""), reverse=False)
        elif sort_mode == "default":
            self._tasks.sort(key=lambda t: t.get("order", ""), reverse=True)
            self._category_filter = None

        # Reset expanded task ID when sorting or filtering
        self.expanded_task_id = None

        self._refresh_menu_task_list()

    def _clear_category_filter(self):
        self._category_filter = None
        TodoWidget.update_all()
        self._refresh_menu_task_list()

    def _set_show_completed(self, show_completed: bool) -> None:
        self._show_completed = show_completed
        self._in_progress_btn.setChecked(not show_completed)
        self._completed_btn.setChecked(show_completed)
        if show_completed:
            self.expanded_task_id = None  # Collapse all when switching to completed
        if (compositeur := self._compositeur_actif()) is not None:
            compositeur.masquer_au_repos = show_completed
            if show_completed:
                compositeur.reinitialiser()
            compositeur.setVisible(not show_completed)
        self._refresh_menu_task_list()

    def _refresh_task_list(self, layout: QLayout, tasks: list[Task] | None = None) -> None:
        """Refresh the task list."""
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)

        if tasks is None:
            if not self._show_completed:
                tasks = self._get_filtered_tasks(completed=False, category=self._category_filter)
            else:
                tasks = self._get_filtered_tasks(completed=True, category=self._category_filter)

        if tasks:
            for task in tasks:
                self._add_task_to_menu(task, layout, completed=self._show_completed)
        else:
            category_label = ""
            if self._category_filter:
                cat_key = self._category_filter
                cat_conf = self.config.categories.get(cat_key)
                category_label = f" in <b>{cat_conf.label if cat_conf else cat_key}</b>"

            if not self._show_completed:
                categorie_fr = category_label.replace(" in ", " dans ", 1)
                msg = f"Aucune tâche{categorie_fr}.<br>Écris la première dans le champ juste au-dessus."
            else:
                msg = f"No completed tasks{category_label} yet."

            no_tasks_icon = QLabel(self.config.icons.no_tasks)
            no_tasks_icon.setProperty("class", "no-tasks-icon")
            no_tasks_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)

            no_tasks_label = QLabel(msg)
            no_tasks_label.setProperty("class", "no-tasks")
            no_tasks_label.setWordWrap(True)
            no_tasks_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            no_tasks_label.setTextFormat(Qt.TextFormat.RichText)
            no_tasks_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(no_tasks_icon)
            layout.addWidget(no_tasks_label)

    def _refresh_menu_task_list(self):
        """Refresh the task list in the menu if it exists."""
        if hasattr(self, "_menu") and self._menu:
            scroll_areas = self._menu.findChildren(QScrollArea)
            if scroll_areas:
                scroll_area = scroll_areas[0]
                scroll_widget = scroll_area.widget()
                if scroll_widget:
                    # Use filtered tasks for refresh
                    if not self._show_completed:
                        tasks = self._get_filtered_tasks(completed=False, category=self._category_filter)
                    else:
                        tasks = self._get_filtered_tasks(completed=True, category=self._category_filter)
                    layout = scroll_widget.layout()
                    if layout is not None:
                        self._refresh_task_list(layout, tasks)

    def _expand_task(self, task_id: int) -> None:
        self.expanded_task_id = task_id
        self._refresh_menu_task_list()

    def _show_edit_task_dialog(self, task: Task) -> None:
        compositeur = self._compositeur_actif()
        if compositeur is None:
            return
        compositeur.setVisible(True)
        compositeur.modifier(task)
        self._remonter_liste()

    def widget_context_menu(self, widget: QLineEdit | QTextEdit) -> None:
        def show_custom_menu(point: QPoint) -> None:
            standard_menu = widget.createStandardContextMenu()
            if standard_menu is None:
                return
            menu = QMenu(widget.window())
            menu.setProperty("class", "context-menu")
            menu.addActions(standard_menu.actions())
            standard_menu.deleteLater()
            apply_qmenu_style(menu)
            for action in menu.actions():
                action.setIconVisibleInMenu(False)
                action.setIcon(QIcon())
            menu.exec(widget.mapToGlobal(point))

        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        widget.customContextMenuRequested.connect(show_custom_menu)

    def _add_task_to_menu(self, task: Task, layout: QLayout, completed: bool = False) -> None:
        container = TaskFrame(
            self,
            task,
            completed,
            self.config.icons,
            self.config.categories,
            expand_callback=self._expand_task,
            archive_callback=self._archive_task,
            delete_callback=self._delete_task,
            reorder_callback=self._reorder_tasks,
        )
        expanded = self.expanded_task_id == task["id"]
        class_list = [
            "task-item",
            "completed" if completed else "",
            task.get("category", "default"),
            "expanded" if expanded else "",
        ]
        container.setProperty("class", " ".join(filter(None, class_list)))
        container.setContentsMargins(0, 0, 0, 0)
        container_layout = QHBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        checkbox = QPushButton(self.config.icons.checked if completed else self.config.icons.unchecked)
        checkbox.setChecked(completed)
        checkbox.setProperty("class", "task-checkbox")
        if completed:
            checkbox.setCheckable(True)
            checkbox.setChecked(True)

            def uncomplete_task():
                self._uncomplete_task(task)

            checkbox.clicked.connect(uncomplete_task)
        if not completed:
            checkbox.setCheckable(True)
            checkbox.setChecked(False)

            def delayed_archive(checked: bool, t: Task = task, cb: QPushButton = checkbox) -> None:
                cb.setChecked(True)
                cb.setEnabled(False)
                container.setProperty("class", f"task-item completed {task.get('category', 'default')}")
                refresh_widget_style(container)
                checkbox.setText(self.config.icons.checked)

                def do_archive():
                    for i, existing_task in enumerate(self._tasks):
                        if existing_task["id"] == t["id"]:
                            self._tasks[i]["completed"] = True
                            break
                    self._save_tasks()
                    TodoWidget.update_all()
                    try:
                        if hasattr(self, "_menu") and self._menu and self._menu.isVisible():
                            self._refresh_menu_task_list()
                    except RuntimeError:
                        pass

                QTimer.singleShot(200, do_archive)

            checkbox.clicked.connect(delayed_archive)
        container_layout.addWidget(checkbox, alignment=Qt.AlignmentFlag.AlignTop)

        text_container = QWidget()
        text_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        text_layout = QVBoxLayout(text_container)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(0)

        title_label = QLabel(brut(task["title"]))
        title_label.setProperty("class", "title")
        title_label.setWordWrap(True)

        text_layout.addWidget(title_label)

        if self.expanded_task_id == task["id"]:
            if task.get("description"):
                desc_label = QLabel()
                desc_label.setProperty("class", "description")
                desc_label.setWordWrap(True)
                desc_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
                desc_label.setOpenExternalLinks(True)
                desc = task["description"]

                if not bool(re.search(r"<a\s+href=", desc, re.IGNORECASE)):

                    def replacer(match: re.Match[str]) -> str:
                        url = match.group(1)
                        domain = urllib.parse.urlparse(url).netloc or "link"
                        return f'<a style="text-decoration:none" href="{url}">{domain}</a>'

                    desc = re.sub(r"(https?://[^\s]+)", replacer, desc)
                desc_label.setText(brut(desc))
                if completed:
                    desc_label.setProperty("class", "description completed")
                text_layout.addWidget(desc_label)
            try:
                created_at = datetime.datetime.fromisoformat(task["created_at"])
                now = datetime.datetime.now()
                delta = now - created_at
                if delta.days == 0:
                    if delta.seconds < 60:
                        friendly_date = "Just now"
                    elif delta.seconds < 3600:
                        minutes = delta.seconds // 60
                        friendly_date = f"{minutes} min ago"
                    else:
                        hours = delta.seconds // 3600
                        friendly_date = f"{hours} hour{'s' if hours != 1 else ''} ago"
                elif delta.days == 1:
                    friendly_date = "Yesterday"
                elif 1 < delta.days < 30:
                    friendly_date = f"{delta.days} days ago"
                else:
                    friendly_date = created_at.strftime("%Y-%m-%d")
                date_label_icon = QLabel(self.config.icons.date)
                date_label_icon.setProperty("class", "date-icon")
                date_label = QLabel(friendly_date)
                date_label.setProperty("class", "date-text")

                category = task.get("category", "default")
                category_config = self.config.categories.get(category)
                cat_label_icon = QLabel(self.config.icons.category)
                cat_label_icon.setProperty("class", f"category-icon {category}")
                cat_label = QLabel(brut(category_config.label if category_config else category))
                cat_label.setProperty("class", f"category-text {category}")

                edit_btn = QPushButton(self.config.icons.edit)
                edit_btn.setProperty("class", "edit-task-button")
                edit_btn.clicked.connect(lambda: self._show_edit_task_dialog(task))

                delete_btn = QPushButton(self.config.icons.delete)
                delete_btn.setProperty("class", "delete-task-button")
                delete_btn.clicked.connect(lambda: self._delete_task(task))

                info_row = QFrame()
                info_row.setProperty("class", "task-info-row")
                info_layout = QHBoxLayout(info_row)
                info_layout.setContentsMargins(0, 0, 0, 0)
                info_layout.setSpacing(0)
                info_layout.addWidget(date_label_icon)
                info_layout.addWidget(date_label)
                info_layout.addWidget(cat_label_icon)
                info_layout.addWidget(cat_label)
                info_layout.addStretch()
                info_layout.addWidget(edit_btn)
                info_layout.addWidget(delete_btn)
                text_layout.addWidget(info_row)
            except (ValueError, TypeError) as e:
                logging.error("Error formatting task info: %s", e)

        container_layout.addWidget(text_container)
        container.setAcceptDrops(True)

        layout.addWidget(container)

    def _uncomplete_task(self, task: Task) -> None:
        for i, existing_task in enumerate(self._tasks):
            if existing_task["id"] == task["id"]:
                self._tasks[i]["completed"] = False
                break
        self._save_tasks()
        TodoWidget.update_all()
        self._refresh_menu_task_list()

    def _archive_task(self, task: Task) -> None:
        for i, existing_task in enumerate(self._tasks):
            if existing_task["id"] == task["id"]:
                self._tasks[i]["completed"] = True
                break
        self._save_tasks()
        TodoWidget.update_all()
        self._remove_task_widget_from_menu(task["id"])

    def _delete_task(self, task: Task) -> None:
        self._tasks = [t for t in self._tasks if t["id"] != task["id"]]
        self._save_tasks()
        TodoWidget.update_all()
        self._remove_task_widget_from_menu(task["id"])

    def _remove_task_widget_from_menu(self, task_id: int) -> None:
        """Remove the widget for a given task_id from the menu, and refresh if needed."""
        if hasattr(self, "_menu") and self._menu:
            scroll_areas = self._menu.findChildren(QScrollArea)
            if scroll_areas:
                scroll_area = scroll_areas[0]
                scroll_widget = scroll_area.widget()
                if scroll_widget:
                    layout = scroll_widget.layout()
                    if layout is None:
                        return
                    widget_to_remove = next((w for w in _task_frames(layout) if w.task_id == task_id), None)
                    if widget_to_remove:
                        widget_to_remove.setParent(None)
                    # Only refresh if no task items left after removal
                    if not _task_frames(layout):
                        self._refresh_menu_task_list()

    def _reorder_tasks(self, source_id: str, target_id: str) -> None:
        try:
            tasks_sorted = sorted(self._tasks, key=lambda t: t["order"], reverse=True)
            source_index = next((i for i, t in enumerate(tasks_sorted) if str(t["id"]) == source_id), -1)
            target_index = next((i for i, t in enumerate(tasks_sorted) if str(t["id"]) == target_id), -1)
            if source_index != -1 and target_index != -1 and source_index != target_index:
                task = tasks_sorted.pop(source_index)
                tasks_sorted.insert(target_index, task)
                for idx, t in enumerate(tasks_sorted):
                    t["order"] = len(tasks_sorted) - idx - 1

                self._tasks = sorted(tasks_sorted, key=lambda t: t["order"], reverse=True)
                self._save_tasks()
                self._refresh_menu_task_list()
        except Exception as e:
            logging.error("Failed to reorder tasks: %s", e)


def _task_frames(layout: QLayout) -> list[TaskFrame]:
    frames: list[TaskFrame] = []
    for i in range(layout.count()):
        item = layout.itemAt(i)
        widget = item.widget() if item is not None else None
        if isinstance(widget, TaskFrame):
            frames.append(widget)
    return frames


class TaskFrame(QFrame):
    def __init__(
        self,
        main_widget: TodoWidget,
        task: Task,
        completed: bool,
        icons: TodoIconsConfig,
        categories: dict[str, CategoryConfig],
        expand_callback: Callable[[int], None],
        archive_callback: Callable[[Task], None],
        delete_callback: Callable[[Task], None],
        reorder_callback: Callable[[str, str], None],
    ) -> None:
        super().__init__(main_widget)
        self._main_widget = main_widget
        self._drag_start_position: QPoint | None = None
        self.task_id = task["id"]
        self._drop_highlight = False
        self._task = task
        self._completed = completed
        self._icons = icons
        self._categories = categories
        self._expand_callback = expand_callback
        self._archive_callback = archive_callback
        self._delete_callback = delete_callback
        self._reorder_callback = reorder_callback

    @override
    def mousePressEvent(self, a0: QMouseEvent | None) -> None:
        if a0 is None:
            return
        if a0.button() == Qt.MouseButton.LeftButton:
            self._drag_start_position = a0.pos()
            if self._main_widget.expanded_task_id != self.task_id:
                self._expand_callback(self.task_id)

    @override
    def mouseMoveEvent(self, a0: QMouseEvent | None) -> None:
        if a0 is None:
            return
        if self._drag_start_position is not None and a0.buttons() & Qt.MouseButton.LeftButton:
            if (a0.pos() - self._drag_start_position).manhattanLength() >= 1:
                drag = QDrag(self)
                mime_data = QMimeData()
                mime_data.setText(str(self.task_id))
                drag.setMimeData(mime_data)
                drag.exec(Qt.DropAction.MoveAction)

    @override
    def dragEnterEvent(self, a0: QDragEnterEvent | None) -> None:
        if a0 is None:
            return
        mime_data = a0.mimeData()
        if mime_data is not None and mime_data.hasText():
            self._drop_highlight = True
            self.setProperty("class", f"task-item drop-highlight {self._task.get('category', 'default')}")
            refresh_widget_style(self)
            self.update()
            a0.acceptProposedAction()
        else:
            a0.ignore()

    @override
    def dragLeaveEvent(self, a0: QDragLeaveEvent | None) -> None:
        self._drop_highlight = False
        self.setProperty("class", f"task-item {self._task.get('category', 'default')}")
        refresh_widget_style(self)
        self.update()

    @override
    def dragMoveEvent(self, a0: QDragMoveEvent | None) -> None:
        if a0 is None:
            return
        scroll_area: QObject | None = self
        while scroll_area and not isinstance(scroll_area, QScrollArea):
            scroll_area = scroll_area.parent()
        if isinstance(scroll_area, QScrollArea):
            viewport = scroll_area.viewport()
            scroll_bar = scroll_area.verticalScrollBar()
            if viewport is not None and scroll_bar is not None:
                global_pos = self.mapToGlobal(a0.position().toPoint())
                viewport_pos = viewport.mapFromGlobal(global_pos)
                margin = 40
                if viewport_pos.y() < margin:
                    scroll_bar.setValue(scroll_bar.value() - 20)
                elif viewport_pos.y() > viewport.height() - margin:
                    scroll_bar.setValue(scroll_bar.value() + 20)
        a0.acceptProposedAction()

    @override
    def dropEvent(self, a0: QDropEvent | None) -> None:
        if a0 is None:
            return
        self._drop_highlight = False
        self.setProperty("class", f"task-item {self._task.get('category', 'default')}")
        refresh_widget_style(self)
        self.update()
        mime_data = a0.mimeData()
        source_id = mime_data.text() if mime_data is not None else None
        target_id = str(self.task_id)
        if source_id is not None and source_id != target_id:
            self._reorder_callback(source_id, target_id)
        a0.acceptProposedAction()


# Couleur de chaque catégorie connue, les autres prennent l'accent
COULEURS_CATEGORIES = {
    "default": "#9b8cff",
    "urgent": "#ff583b",
    "important": "#ff2600",
    "soon": "#7fffd4",
    "today": "#f9e2af",
}
ACCENT = "#9b8cff"
TITRE_MAX = 100
DESCRIPTION_MAX = 500
HAUTEUR_LIBRE = 16777215


def _style_compositeur(categories: dict[str, CategoryConfig]) -> str:
    puces = "\n".join(
        f"""
        QPushButton#puce_{cle} {{ color: {COULEURS_CATEGORIES.get(cle, ACCENT)}; }}
        QPushButton#puce_{cle}:checked {{
            background: {COULEURS_CATEGORIES.get(cle, ACCENT)}; color: #15151b;
            border-color: {COULEURS_CATEGORIES.get(cle, ACCENT)};
        }}"""
        for cle in categories
    )
    return f"""
        QFrame#compositeur {{
            background: rgba(255, 255, 255, 0.04);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 10px;
            margin: 0 12px 10px 12px;
        }}
        QFrame#compositeur[deploye="true"] {{
            background: rgba(155, 140, 255, 0.08);
            border-color: rgba(155, 140, 255, 0.55);
        }}
        QFrame#compositeur[edition="true"] {{
            border-color: #f9e2af;
        }}
        QWidget#compositeurExtras, QFrame#compositeur QLabel {{ background: transparent; }}
        QLabel#compositeurMode {{
            color: #f9e2af; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700;
            padding: 8px 10px 0 12px;
        }}
        QLineEdit#compositeurTitre {{
            background: transparent; border: none; color: #ebebeb;
            font-family: 'Segoe UI'; font-size: 13px; font-weight: 600;
            padding: 9px 4px 9px 12px; min-height: 18px;
            selection-background-color: {ACCENT};
        }}
        QPushButton#compositeurValider {{
            background: {ACCENT}; color: #15151b; border: none; border-radius: 13px;
            font-family: 'Segoe UI'; font-size: 12px; font-weight: 700;
            min-height: 26px; max-height: 26px; padding: 0 12px; margin: 0 6px 0 0;
        }}
        QPushButton#compositeurValider:hover {{ background: #b2a6ff; }}
        QPushButton#compositeurValider:disabled {{ background: rgba(255, 255, 255, 0.08); color: #7e7f88; }}
        QTextEdit#compositeurDescription {{
            background: rgba(0, 0, 0, 0.18); border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 6px; color: #d4d4dc;
            font-family: 'Segoe UI'; font-size: 12px; padding: 4px 6px;
            min-height: 56px; max-height: 56px; margin: 0 12px 0 12px;
            selection-background-color: {ACCENT};
        }}
        QTextEdit#compositeurDescription:focus {{ border-color: rgba(155, 140, 255, 0.6); }}
        QPushButton[puce="true"] {{
            background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.10);
            border-radius: 11px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700;
            min-height: 22px; max-height: 22px; padding: 0 7px;
        }}
        QPushButton[puce="true"]:hover {{ background: rgba(255, 255, 255, 0.12); }}
        {puces}
        QPushButton#compositeurLien {{
            background: transparent; border: none; color: #a7a8b3;
            font-family: 'Segoe UI'; font-size: 11px; font-weight: 600; padding: 2px 4px;
        }}
        QPushButton#compositeurLien:hover {{ color: #ebebeb; }}
        QLabel#compositeurAide, QLabel#compositeurCompteur {{
            color: #7e7f88; font-family: 'Segoe UI'; font-size: 10px; font-weight: 600;
        }}
        QLabel#compositeurCompteur[limite="true"] {{ color: #ff583b; }}
    """


class CompositeurTache(QFrame):
    """Champ d'ajout rapide en haut de la liste : on tape, Entrée, la tâche apparaît.

    Il se déploie (catégories, description) dès qu'on écrit ou qu'on clique dedans,
    et sert aussi à modifier une tâche existante sans quitter la liste.
    """

    def __init__(
        self,
        categories: dict[str, CategoryConfig],
        enregistrer: Callable[[str, str, str, int | None], None],
        menu_contextuel: Callable[[QLineEdit | QTextEdit], None],
    ) -> None:
        super().__init__()
        self.setObjectName("compositeur")
        self.setStyleSheet(_style_compositeur(categories))
        self._enregistrer = enregistrer
        self._categories = categories
        self._categorie = "default" if "default" in categories else next(iter(categories), "default")
        self._tache_id: int | None = None
        self._deploye = False
        # Onglet « Terminées » : le compositeur n'apparaît que le temps d'une modification
        self.masquer_au_repos = False

        disposition = QVBoxLayout(self)
        disposition.setContentsMargins(0, 0, 0, 0)
        disposition.setSpacing(0)

        self._mode = QLabel("Modifier la tâche")
        self._mode.setObjectName("compositeurMode")
        self._mode.hide()
        disposition.addWidget(self._mode)

        ligne = QHBoxLayout()
        ligne.setContentsMargins(0, 0, 0, 0)
        ligne.setSpacing(0)
        self._titre = QLineEdit()
        self._titre.setObjectName("compositeurTitre")
        self._titre.setPlaceholderText("Ajouter une tâche…")
        self._titre.setMaxLength(TITRE_MAX)
        menu_contextuel(self._titre)
        self._titre.textChanged.connect(self._titre_modifie)
        self._titre.returnPressed.connect(self._valider)
        self._titre.installEventFilter(self)
        ligne.addWidget(self._titre, 1)

        self._bouton_valider = QPushButton("Ajouter")
        self._bouton_valider.setObjectName("compositeurValider")
        self._bouton_valider.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bouton_valider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._bouton_valider.clicked.connect(self._valider)
        self._bouton_valider.setEnabled(False)
        self._bouton_valider.hide()
        ligne.addWidget(self._bouton_valider)
        disposition.addLayout(ligne)

        # Partie dépliante : description, catégories, raccourcis
        self._extras = QWidget()
        self._extras.setObjectName("compositeurExtras")
        self._extras.setMaximumHeight(0)
        extras = QVBoxLayout(self._extras)
        extras.setContentsMargins(0, 0, 0, 8)
        extras.setSpacing(8)

        self._description = QTextEdit()
        self._description.setObjectName("compositeurDescription")
        self._description.setPlaceholderText("Détails, lien… (500 caractères max.)")
        self._description.setAcceptRichText(False)
        menu_contextuel(self._description)
        self._description.textChanged.connect(self._description_modifiee)
        self._description.installEventFilter(self)
        self._description.hide()
        extras.addWidget(self._description)

        ligne_puces = QHBoxLayout()
        ligne_puces.setContentsMargins(12, 0, 12, 0)
        ligne_puces.setSpacing(4)
        self._puces: dict[str, QPushButton] = {}
        for cle, conf in categories.items():
            puce = QPushButton(brut(conf.label))
            puce.setObjectName(f"puce_{cle}")
            puce.setProperty("puce", True)
            puce.setCheckable(True)
            puce.setCursor(Qt.CursorShape.PointingHandCursor)
            puce.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            puce.clicked.connect(partial(self._choisir_categorie, cle))
            ligne_puces.addWidget(puce)
            self._puces[cle] = puce
        ligne_puces.addStretch()
        extras.addLayout(ligne_puces)

        ligne_bas = QHBoxLayout()
        ligne_bas.setContentsMargins(8, 0, 12, 0)
        ligne_bas.setSpacing(6)
        self._lien_description = QPushButton("+ Description")
        self._lien_description.setObjectName("compositeurLien")
        self._lien_description.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lien_description.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._lien_description.clicked.connect(self._basculer_description)
        ligne_bas.addWidget(self._lien_description)
        self._lien_annuler = QPushButton("Annuler")
        self._lien_annuler.setObjectName("compositeurLien")
        self._lien_annuler.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lien_annuler.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._lien_annuler.clicked.connect(self.reinitialiser)
        ligne_bas.addWidget(self._lien_annuler)
        ligne_bas.addStretch()
        self._compteur = QLabel("")
        self._compteur.setObjectName("compositeurCompteur")
        ligne_bas.addWidget(self._compteur)
        self._aide = QLabel("Entrée pour ajouter, Échap pour fermer")
        self._aide.setObjectName("compositeurAide")
        ligne_bas.addWidget(self._aide)
        extras.addLayout(ligne_bas)
        disposition.addWidget(self._extras)

        self._animation = QPropertyAnimation(self._extras, b"maximumHeight", self)
        self._animation.setDuration(170)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.finished.connect(self._fin_animation)

        self._marquer_categorie()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.focusChanged.connect(self._focus_change)

    # États

    def est_deploye(self) -> bool:
        return self._deploye

    def donner_focus(self) -> None:
        if is_valid_qobject(self._titre) and self.isVisible():
            self._titre.setFocus(Qt.FocusReason.OtherFocusReason)

    def ouvrir(self) -> None:
        self.donner_focus()
        self._deployer(True)

    def modifier(self, tache: Task) -> None:
        self._tache_id = tache["id"]
        self._titre.setText(tache["title"])
        self._description.setPlainText(tache.get("description", ""))
        self._categorie = tache.get("category", "default")
        self._marquer_categorie()
        self._afficher_description(bool(tache.get("description")))
        self.ouvrir()
        self._titre.selectAll()

    def reinitialiser(self) -> None:
        self._tache_id = None
        self._titre.clear()
        self._description.clear()
        self._afficher_description(False)
        self._deployer(False)
        if self.masquer_au_repos:
            self.hide()

    def _deployer(self, deploye: bool) -> None:
        edition = self._tache_id is not None
        self._mode.setVisible(edition)
        self._bouton_valider.setText("Enregistrer" if edition else "Ajouter")
        self._aide.setText(
            "Entrée pour enregistrer, Échap pour annuler" if edition else "Entrée pour ajouter, Échap pour fermer"
        )
        self._lien_annuler.setVisible(edition)
        self._bouton_valider.setVisible(deploye)
        self.setProperty("edition", edition)
        if deploye != self._deploye:
            self._deploye = deploye
            self.setProperty("deploye", deploye)
            self._animation.stop()
            self._animation.setStartValue(self._extras.height() if self._extras.isVisible() else 0)
            self._animation.setEndValue(self._extras.sizeHint().height() if deploye else 0)
            self._animation.start()
        refresh_widget_style(self)

    def _fin_animation(self) -> None:
        # Une fois ouvert, la zone suit son contenu (description affichée ou non)
        if self._deploye:
            self._extras.setMaximumHeight(HAUTEUR_LIBRE)

    def _afficher_description(self, visible: bool) -> None:
        self._description.setVisible(visible)
        self._lien_description.setText("- Description" if visible else "+ Description")

    # Réactions

    def _titre_modifie(self, texte: str) -> None:
        self._bouton_valider.setEnabled(bool(texte.strip()))
        self._maj_compteur()
        if texte and not self._deploye:
            self._deployer(True)

    def _description_modifiee(self) -> None:
        texte = self._description.toPlainText()
        if len(texte) > DESCRIPTION_MAX:
            curseur = self._description.textCursor()
            self._description.blockSignals(True)
            self._description.setPlainText(texte[:DESCRIPTION_MAX])
            self._description.blockSignals(False)
            curseur.setPosition(DESCRIPTION_MAX)
            self._description.setTextCursor(curseur)
        self._maj_compteur()

    def _maj_compteur(self) -> None:
        titre = len(self._titre.text())
        description = len(self._description.toPlainText())
        texte = ""
        limite = False
        if titre >= TITRE_MAX * 0.8:
            texte = f"{titre}/{TITRE_MAX}"
            limite = titre >= TITRE_MAX
        elif description >= DESCRIPTION_MAX * 0.8:
            texte = f"{description}/{DESCRIPTION_MAX}"
            limite = description >= DESCRIPTION_MAX
        self._compteur.setText(texte)
        self._compteur.setVisible(bool(texte))
        self._aide.setVisible(not texte)
        self._compteur.setProperty("limite", limite)
        refresh_widget_style(self._compteur)

    def _choisir_categorie(self, cle: str, _coche: bool = False) -> None:
        self._categorie = cle
        self._marquer_categorie()
        self._titre.setFocus()

    def _marquer_categorie(self) -> None:
        for cle, puce in self._puces.items():
            puce.setChecked(cle == self._categorie)

    def _basculer_description(self) -> None:
        visible = not self._description.isVisible()
        self._afficher_description(visible)
        (self._description if visible else self._titre).setFocus()

    def _valider(self) -> None:
        titre = self._titre.text().strip()
        if not titre:
            return
        description = self._description.toPlainText().strip()
        tache_id = self._tache_id
        self._enregistrer(titre, description, self._categorie, tache_id)
        if not is_valid_qobject(self):
            return
        if tache_id is not None:
            self.reinitialiser()
        else:
            # Saisie en rafale : le champ se vide, la catégorie reste, le curseur aussi
            self._titre.clear()
            self._description.clear()
            self._afficher_description(False)
            self._titre.setFocus()

    def _focus_change(self, _ancien: QWidget | None, nouveau: QWidget | None) -> None:
        try:
            if not self._deploye or self._tache_id is not None or self._titre.text():
                return
            if nouveau is not None and (nouveau is self or self.isAncestorOf(nouveau)):
                return
            # Le focus est parti ailleurs et rien n'est saisi : on replie
            self._deployer(False)
        except RuntimeError:
            pass

    @override
    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        if a1 is not None:
            if a1.type() == QEvent.Type.MouseButtonPress and a0 is self._titre and not self._deploye:
                self._deployer(True)
            elif a1.type() == QEvent.Type.KeyPress and isinstance(a1, QKeyEvent):
                touche = a1.key()
                if touche == Qt.Key.Key_Escape and (self._deploye or self._titre.text()):
                    self.reinitialiser()
                    self._titre.setFocus()
                    return True
                if (
                    a0 is self._description
                    and touche in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                    and a1.modifiers() & Qt.KeyboardModifier.ControlModifier
                ):
                    self._valider()
                    return True
        return super().eventFilter(a0, a1)
