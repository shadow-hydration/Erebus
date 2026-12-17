"""Combat page (native): playstyle config editor + recent / import / export / apply.

`widget_tags['combat_config']` is the editor (backend fills it through UpdateWindow)."""
from __future__ import annotations

from src.i18n import t
from src.ui.controller import Controller
from src.ui.pages._editor import EditorPage


class CombatPage(EditorPage):
    CATEGORY, TAG, WIKI = "combat", "combat_config", "Playstyles"
    LIBRARY_SUB = "combat"
    DEFAULT_NAME, IMPORT_KEY, EXPORT_KEY = "playstyle.txt", "import_playstyle", "export_playstyle"

    def __init__(self, ctl: Controller, widget_tags: dict | None = None):
        super().__init__(ctl, widget_tags, t("page.combat.title"), t("page.combat.subtitle"))
        tl = self.tl
        self.recent_btn = self._action(tl("recent_imports"), "recent", self.show_recent)
        self.import_btn = self._action(tl("import_playstyle"), "import", self.import_file)
        self.export_btn = self._action(tl("export_playstyle"), "export", self.export_file)
        self.apply_btn = self._action(tl("set_playstyles"), "refresh", self.apply, primary=True)
        self._fill_row([self.recent_btn, self.import_btn, self.export_btn, self.apply_btn])

    def apply(self):
        self.ctl.set_playstyles(self.editor.toPlainText())

    def exports(self) -> dict:
        return {}
