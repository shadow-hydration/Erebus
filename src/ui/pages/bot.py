"""Bot page (native): script editor + search / recent / import / export / publish + run-kill toggle.

`widget_tags['bot_creator']` is the editor (backend fills it); `exports()['set_running']` is driven by
the backend `BotStatus` update. Hotkey ids are the legacy ones (`toggle_bot`, slugs of the button labels)."""
from __future__ import annotations

from src.i18n import t
from src.ui.controller import Controller
from src.ui.pages._editor import EditorPage


class BotPage(EditorPage):
    CATEGORY, TAG, WIKI = "bot", "bot_creator", "Bots"
    LIBRARY_SUB = "bot"
    USE_SCRIPTS_DIR = True
    DEFAULT_NAME, IMPORT_KEY, EXPORT_KEY = "bot.txt", "import_bot", "export_bot"

    def __init__(self, ctl: Controller, widget_tags: dict | None = None):
        super().__init__(ctl, widget_tags, t("page.bot.title"), t("page.bot.subtitle"))
        tl = self.tl
        self.running = False
        self.toggle_btn = self._action(tl("run_bot"), "play", self.toggle, primary=True, action_id="toggle_bot")
        self.recent_btn = self._action(tl("recent_imports"), "recent", self.show_recent)
        self.search_btn = self._action(tl("search_bots"), "search", ctl.search_bots)
        self.import_btn = self._action(tl("import_bot"), "import", self.import_file)
        self.export_btn = self._action(tl("export_bot"), "export", self.export_file)
        self.publish_btn = self._action(tl("publish_bot"), "upload", self.publish)
        self._fill_row([self.search_btn, self.recent_btn, self.import_btn, self.export_btn, self.publish_btn, self.toggle_btn])

    def toggle(self):
        if self.running:
            self.ctl.stop_bot()
        else:
            self.ctl.execute_bot(self.editor.toPlainText())

    def publish(self):
        text = self.editor.toPlainText()
        if text.strip():
            self.ctl.publish_bot(text)

    def set_running(self, running: bool):
        self.running = bool(running)
        self._set_toggle(self.toggle_btn, self.running, "run_bot", "kill_bot")

    def exports(self) -> dict:
        return {"set_running": self.set_running}
