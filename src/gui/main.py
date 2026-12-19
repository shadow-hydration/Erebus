import os
import queue
import re
import sys
import time

from loguru import logger
import ctypes

from PyQt6.QtWidgets import (
    QApplication, QGridLayout, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QCheckBox, QLineEdit, QTextEdit,
    QPlainTextEdit, QComboBox, QFrame, QDialog, QMessageBox,
)
from PyQt6.QtCore import QTimer, Qt, QSize
from PyQt6.QtGui import QPixmap, QIcon, QFont, QPainter, QShortcut, QKeySequence
from PyQt6.QtSvg import QSvgRenderer

from src.lang import load_lang
from src.gui.commands import GUICommand, GUICommandType, GUIKeys, _format_binding
from src.gui.widgets import AnimatedTabWidget, ConsoleTextEdit, PyQtSink, HighlightOverlay
from src.gui.helpers import (
    resource_path, centered_label, copy_icon_btn, copy_callback, build_shared_svgs,
    init_recent_imports,
)
from src.gui.actions import ActionRegistry
from src.gui.theme import compute_styles
from src.gui.popups import show_ui_tree_popup, show_entity_list_popup
from src.gui.tab_scripts import build_scripts_tab
from src.gui.tab_workspace import build_workspace_tab
from src.gui.shell import StatusBar, Hud, GlobalHotkeys, PaletteDialog, game_window_rect
from src import design

from src.gui.tab_launcher import build_launcher_tab
from src.gui.tab_hotkeys import build_hotkeys_tab
from src.gui.tab_camera import build_camera_tab
from src.gui.tab_dev_utils import build_dev_utils_tab
from src.gui.tab_stats import build_stats_tab
from src.gui.tab_actions import build_flythrough_tab, build_bot_tab, build_combat_tab


class GUIContext:
    """Shared state passed to tab builders."""
    pass


def install_error_logging():
    """An exception in a Qt slot (e.g. a sidebar click) must always reach the logger with its full traceback;
    a windowed exe has no console, so the default hook would swallow it."""
    import sys, threading, traceback
    from PyQt6.QtCore import QtMsgType, qInstallMessageHandler

    def _hook(et, ev, tb):
        logger.opt(exception=(et, ev, tb)).error(f"unhandled exception: {et.__name__}: {ev}")
    sys.excepthook = _hook
    threading.excepthook = lambda a: _hook(a.exc_type, a.exc_value, a.exc_traceback)

    def _qt(kind, ctx, msg):
        if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            logger.error(f"qt: {msg}")
        elif kind == QtMsgType.QtWarningMsg and "propagateSizeHints" not in msg:
            logger.warning(f"qt: {msg}")
    qInstallMessageHandler(_qt)


def manage_gui(send_queue: queue.Queue, recv_queue: queue.Queue, theme_dict, tool_name, tool_version, gui_on_top, langcode, gui_font='Segoe UI', gui_font_size=9, tool_author='local', settings=None, smoke_test=None):
    install_error_logging()
    tl = load_lang(langcode)
    _cherax = (settings.get_setting('ui_shell') if settings else None) != 'legacy'
    if _cherax:
        from src.ui import theme as ui_theme
        ui_theme.set_accent((settings.get_setting('ui_accent') if settings else None) or ui_theme.DEFAULT_ACCENT)
        if settings is not None:                     # v1.1.2: Liquid Glass 3D (or classic), applied before the QSS
            ui_theme.set_theme(settings.get_setting('ui_theme'), settings.get_setting('glass_intensity'),
                               settings.get_setting('glass_tint'))
        theme_dict = ui_theme.legacy_theme_dict()

    # Set AppUserModelID so Windows uses our icon in taskbar/process list
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"erebus.{tool_name}")
    except Exception:
        pass

    app = QApplication(sys.argv)
    if _cherax:
        app.setStyle("Fusion")                     # no Win32 style artifacts under the QSS
    app.setFont(QFont(gui_font if gui_font else "Segoe UI", gui_font_size if gui_font_size else 9))

    _vp_height = 560

    # Compute styles from theme dict (includes font in stylesheet)
    styles = compute_styles(theme_dict, gui_font, gui_font_size)
    _bg_color = theme_dict['bg_color']
    _text_color = theme_dict['text_color']
    _stroke_color = theme_dict['stroke_color']

    _hex_bg = _bg_color.lstrip('#')
    _r, _g, _b = int(_hex_bg[0:2], 16), int(_hex_bg[2:4], 16), int(_hex_bg[4:6], 16)
    _theme = "dark" if (_r + _g + _b) < 384 else "light"

    btn_style = styles['btn_style']
    icon_btn_style = styles['icon_btn_style']

    app.setStyleSheet(styles['app_style'] + (ui_theme.build_qss() if _cherax else ''))

    window = QMainWindow()
    _overlay_mode = bool(settings.get_setting('overlay_mode')) if settings else True
    _window_flags = Qt.WindowType.FramelessWindowHint if (_overlay_mode and not _cherax) else Qt.WindowType.Window
    gui_on_top = bool(gui_on_top) or (_overlay_mode and not _cherax)  # legacy overlay is always on top; cherax follows the pin
    if gui_on_top:
        _window_flags |= Qt.WindowType.WindowStaysOnTopHint
    window.setWindowFlags(_window_flags)
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)

    # Enable Windows 11 rounded corners on frameless window
    try:
        import ctypes, ctypes.wintypes
        _hwnd = ctypes.wintypes.HWND(int(window.winId()))
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_ROUND = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            _hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(DWMWCP_ROUND), ctypes.sizeof(DWMWCP_ROUND)
        )
    except Exception:
        pass
    if _cherax:
        from src.ui.window import apply_dark_titlebar
        apply_dark_titlebar(window)                 # native title bar fused with the dark theme (DWM)
        from src.ui import dwm as _dwm
        _dwm.apply_theme_window(window)              # Liquid Glass 3D: Acrylic / Mica backdrop, silent fallback
    window.setStyleSheet(styles['groupbox_style'])
    if _cherax:
        window.resize(1080, 700)
        window.setMinimumSize(900, 560)
    else:
        window.setFixedHeight(_vp_height)
    window.setWindowTitle(f'{tool_name} v{tool_version}')

    _ico_path = resource_path(os.path.join("assets", "icon.ico"))
    if os.path.exists(_ico_path):
        window.setWindowIcon(QIcon(_ico_path))
        app.setWindowIcon(QIcon(_ico_path))

    central = QWidget()
    window.setCentralWidget(central)
    if _cherax:
        from src.ui.shell import Shell
        shell = Shell(window, central, f'{tool_name} v{tool_version}', bool(gui_on_top))
        main_layout = shell.right_layout
    else:
        shell = None
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

    # ==================== Custom Titlebar ====================
    _tc = _text_color
    _sc = _stroke_color
    _close_svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="{_sc}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>'
    _minimize_svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="{_sc}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/></svg>'
    _pin_svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="{_sc}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>'
    _unpin_svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="{_sc}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17v5"/><path d="M15 9.34V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H7.89"/><path d="m2 2 20 20"/><path d="M9 9v1.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h11"/></svg>'

    def _titlebar_svg_icon(svg_str, size=24):
        dpr = window.devicePixelRatioF()
        real_size = int(size * dpr)
        renderer = QSvgRenderer(svg_str.encode())
        pixmap = QPixmap(real_size, real_size)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        renderer.render(p)
        p.end()
        pixmap.setDevicePixelRatio(dpr)
        return QIcon(pixmap)

    titlebar = QWidget()
    titlebar.setFixedHeight(32)
    titlebar.setStyleSheet(styles['titlebar_style'])
    titlebar_layout = QHBoxLayout(titlebar)
    titlebar_layout.setContentsMargins(4, 0, 4, 0)
    titlebar_layout.setSpacing(0)
    titlebar_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

    _titlebar_btn_style = (
        "QPushButton {"
        "  background-color: transparent;"
        "  border: none;"
        "  padding: 4px;"
        "}"
        "QPushButton:hover {"
        "  background-color: rgba(255,255,255,30);"
        "  border-radius: 4px;"
        "}"
    )
    _close_btn_style = (
        "QPushButton {"
        "  background-color: transparent;"
        "  border: none;"
        "  padding: 4px;"
        "}"
        "QPushButton:hover {"
        "  background-color: rgba(232,17,35,200);"
        "  border-radius: 4px;"
        "}"
    )

    # Left side: pin button
    _is_pinned = [gui_on_top]
    _pin_icon = _titlebar_svg_icon(_pin_svg)
    _unpin_icon = _titlebar_svg_icon(_unpin_svg)

    pin_btn = QPushButton()
    pin_btn.setIcon(_pin_icon if _is_pinned[0] else _unpin_icon)
    pin_btn.setToolTip(tl('always_on_top') if _is_pinned[0] else tl('not_on_top'))
    pin_btn.setFixedSize(32, 24)
    pin_btn.setStyleSheet(_titlebar_btn_style)
    pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def _toggle_pin():
        _is_pinned[0] = not _is_pinned[0]
        if settings:
            settings.set_setting('on_top', _is_pinned[0])
        # Use ctx.pin_svgs for theme-aware icons (updated by apply_theme)
        if hasattr(ctx, 'pin_svgs'):
            _cur_pin, _cur_unpin = ctx.pin_svgs
            pin_btn.setIcon(_titlebar_svg_icon(_cur_pin if _is_pinned[0] else _cur_unpin))
        else:
            pin_btn.setIcon(_pin_icon if _is_pinned[0] else _unpin_icon)
        pin_btn.setToolTip(tl('always_on_top') if _is_pinned[0] else tl('not_on_top'))
        import ctypes.wintypes
        _SetWindowPos = ctypes.windll.user32.SetWindowPos
        _SetWindowPos.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        _SetWindowPos.restype = ctypes.wintypes.BOOL
        hwnd = ctypes.wintypes.HWND(int(window.winId()))
        HWND_TOPMOST = ctypes.wintypes.HWND(-1)
        HWND_NOTOPMOST = ctypes.wintypes.HWND(-2)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010
        insert_after = HWND_TOPMOST if _is_pinned[0] else HWND_NOTOPMOST
        _SetWindowPos(hwnd, insert_after, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    pin_btn.clicked.connect(_toggle_pin)
    titlebar_layout.addWidget(pin_btn)

    # Gear button (settings) — callback uses late-binding since ctx doesn't exist yet
    _gear_svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="{_sc}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/></svg>'
    gear_btn = QPushButton()
    gear_btn.setIcon(_titlebar_svg_icon(_gear_svg))
    gear_btn.setFixedSize(32, 24)
    gear_btn.setStyleSheet(_titlebar_btn_style)
    gear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    gear_btn.setToolTip(tl('settings') if tl('settings') != 'settings' else 'Settings')
    titlebar_layout.addWidget(gear_btn)

    # Center: title
    titlebar_layout.addStretch()

    title_label = QLabel(f'{tool_name} v{tool_version}')
    title_label.setStyleSheet(f"QLabel {{ color: {_tc}; font-weight: bold; background: transparent; }}")
    titlebar_layout.addWidget(title_label)

    titlebar_layout.addStretch()

    # Right side: minimize + close
    minimize_btn = QPushButton()
    minimize_btn.setIcon(_titlebar_svg_icon(_minimize_svg))
    minimize_btn.setFixedSize(32, 24)
    minimize_btn.setStyleSheet(_titlebar_btn_style)
    minimize_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    minimize_btn.setToolTip('Hide to HUD')
    minimize_btn.clicked.connect(lambda: ctx.hide_to_hud())
    titlebar_layout.addWidget(minimize_btn)

    close_btn = QPushButton()
    close_btn.setIcon(_titlebar_svg_icon(_close_svg))
    close_btn.setFixedSize(32, 24)
    close_btn.setStyleSheet(_close_btn_style)
    close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    close_btn.clicked.connect(window.close)
    titlebar_layout.addWidget(close_btn)

    # Drag support
    _drag_pos = [None]
    def _titlebar_mouse_press(event):
        if event.button() == Qt.MouseButton.LeftButton:
            _drag_pos[0] = event.globalPosition().toPoint() - window.frameGeometry().topLeft()
    def _titlebar_mouse_move(event):
        if _drag_pos[0] is not None and event.buttons() & Qt.MouseButton.LeftButton:
            window.move(event.globalPosition().toPoint() - _drag_pos[0])
    def _titlebar_mouse_release(event):
        _drag_pos[0] = None

    titlebar.mousePressEvent = _titlebar_mouse_press
    titlebar.mouseMoveEvent = _titlebar_mouse_move
    titlebar.mouseReleaseEvent = _titlebar_mouse_release

    if _cherax:
        titlebar.setVisible(False)       # legacy widgets stay alive for apply_theme(); the shell has its own
    else:
        titlebar.setVisible(_overlay_mode)
        main_layout.addWidget(titlebar)

    # ==================== Content Area ====================
    content_widget = QWidget()
    content_layout = QVBoxLayout(content_widget)
    content_layout.setContentsMargins(0, 0, 0, 6) if _cherax else content_layout.setContentsMargins(8, 8, 8, 8)
    content_layout.setSpacing(4)
    main_layout.addWidget(content_widget, 1)

    if _cherax:
        from src.ui.legacy_host import NavTabs
        tabs = NavTabs()
    else:
        tabs = AnimatedTabWidget(duration=200)
        tabs.setStyleSheet("QTabWidget::tab-bar { alignment: center; }")
    content_layout.addWidget(tabs, 1)

    # Widget tag registry for backend updates
    widget_tags = {}

    # Build shared SVGs and registry
    svgs = build_shared_svgs(_stroke_color)

    registry = ActionRegistry(settings, tl, send_queue, btn_style, icon_btn_style, _titlebar_svg_icon)

    # ==================== GUIContext ====================
    ctx = GUIContext()
    ctx.send_queue = send_queue
    ctx.widget_tags = widget_tags
    ctx.tl = tl
    ctx.settings = settings
    ctx.window = window
    ctx.app = app
    ctx.titlebar = titlebar
    ctx.stroke_color = _stroke_color
    ctx.text_color = _text_color
    ctx.bg_color = _bg_color
    ctx.theme = _theme
    ctx.btn_style = btn_style
    ctx.btn_color_hex = theme_dict['button_color']
    ctx.gui_font = gui_font
    ctx.gui_font_size = gui_font_size
    ctx.icon_btn_style = icon_btn_style
    ctx.tool_name = tool_name
    ctx.tool_version = tool_version
    ctx.tool_author = tool_author
    ctx.registry = registry
    ctx.exports = {}
    ctx.svgs = svgs
    ctx.titlebar_svg_icon = _titlebar_svg_icon
    ctx.repo_base = f"https://github.com/{tool_author}/{tool_name}-Wizard101"
    ctx.wiki_base = f"{ctx.repo_base}/wiki"
    ctx.tabs = tabs
    ctx.tracked_icon_buttons = []
    ctx.tracked_svg_labels = []
    ctx.tracked_toggle_btns = []
    ctx.toggle_switches = []
    ctx.titlebar_buttons = [
        (pin_btn, _pin_svg),
        (gear_btn, _gear_svg),
        (minimize_btn, _minimize_svg),
        (close_btn, _close_svg),
    ]
    ctx.pin_svgs = (_pin_svg, _unpin_svg)
    ctx.is_pinned = _is_pinned
    ctx.title_label = title_label

    init_recent_imports(settings)

    # Late-bind gear button now that ctx exists
    def _open_settings():
        from src.gui.settings_dialog import show_settings_dialog
        show_settings_dialog(ctx)
    gear_btn.clicked.connect(lambda: _open_settings())

    # ==================== Build Tabs ====================
    registry._ctx = ctx
    ctx.current_tab_name = ''

    ctx.current_tab_name = tl('launcher')
    launcher_tab = build_launcher_tab(ctx)
    ui_ctl = None
    if _cherax:
        from src.ui.controller import QueueController
        from src.ui.pages.launcher import LauncherPage
        ui_ctl = QueueController(send_queue, settings, registry, tl, wiki_base=ctx.wiki_base)
        ctx.exports['launcher']['right_container'].hide()      # native client cards replace it
        tabs.addTab(LauncherPage(ui_ctl, accounts_widget=launcher_tab), tl('launcher'), native=True)
    else:
        tabs.addTab(launcher_tab, tl('launcher'))

    ctx.current_tab_name = 'Scripts'
    if ui_ctl is not None:                       # native Cherax page, same exports contract
        from src.ui.pages.scripts import ScriptsPage
        scripts_page = ScriptsPage(ui_ctl)
        ctx.exports['scripts'] = {
            'set_scripts': ui_ctl.set_scripts, 'on_bot_event': ui_ctl.push_bot_event,
            'on_selftest': ui_ctl.push_selftest, 'scripts': ui_ctl.scripts(),
            'log': scripts_page.log, 'rescan': ui_ctl.rescan,
        }
        tabs.addTab(scripts_page, 'Scripts', native=True)
    else:
        scripts_tab = build_scripts_tab(ctx)
        tabs.addTab(scripts_tab, 'Scripts')

    ctx.current_tab_name = 'Workspace'
    if ui_ctl is not None:                       # native Cherax page, same exports contract
        from src.ui.pages.workspace import WorkspacePage
        workspace_tab = WorkspacePage(ui_ctl)
        ctx.exports['workspace'] = workspace_tab.exports()
        tabs.addTab(workspace_tab, 'Workspace', native=True)
    else:
        workspace_tab = build_workspace_tab(ctx)
        tabs.addTab(workspace_tab, 'Workspace')

    ctx.current_tab_name = tl('hotkeys')
    if ui_ctl is not None:
        from src.ui.pages.hotkeys import HotkeysPage
        hotkeys_page = HotkeysPage(ui_ctl, registry, widget_tags)
        ctx.exports['hotkeys'] = hotkeys_page.exports()
        tabs.addTab(hotkeys_page, tl('hotkeys'), native=True)
    else:
        hotkeys_tab = build_hotkeys_tab(ctx)
        tabs.addTab(hotkeys_tab, tl('hotkeys'))

    if ui_ctl is not None:                       # Teleports (sidebar key "teleports", right after Hotkeys)
        from src.ui.pages.teleports import TeleportsPage
        tabs.addTab(TeleportsPage(ui_ctl), 'Teleports', native=True)
        from src.ui.pages.radar import RadarPage     # sidebar key "radar", right after Teleports
        tabs.addTab(RadarPage(ui_ctl), 'Radar', native=True)
        from src.ui.pages.quests import QuestsPage   # v1.2.1: sidebar key "quests", right after Radar
        tabs.addTab(QuestsPage(ui_ctl), 'Quests', native=True)
        from src.ui.pages.deck import DeckPage       # v1.1.2: sidebar key "deck" (AUTOMATION, after Stats)
        tabs.addTab(DeckPage(ui_ctl), 'Deck', native=True)

    ctx.current_tab_name = tl('camera')
    if ui_ctl is not None:
        from src.ui.pages.camera import CameraPage
        camera_tab = CameraPage(ui_ctl, widget_tags)
        tabs.addTab(camera_tab, tl('camera'), native=True)
    else:
        camera_tab = build_camera_tab(ctx)
        tabs.addTab(camera_tab, tl('camera'))

    ctx.current_tab_name = tl('dev_utils')
    if ui_ctl is not None:
        from src.ui.pages.dev_utils import DevUtilsPage
        dev_tab = DevUtilsPage(ui_ctl, widget_tags)
        ctx.exports['dev_utils'] = dev_tab.exports()
        tabs.addTab(dev_tab, tl('dev_utils'), native=True)
    else:
        dev_tab = build_dev_utils_tab(ctx)
        tabs.addTab(dev_tab, tl('dev_utils'))

    if ui_ctl is not None:
        from src.ui.pages.re_studio import REStudioPage
        re_studio_page = REStudioPage(ui_ctl)
        ctx.exports['re_studio'] = re_studio_page.exports()
        tabs.addTab(re_studio_page, 'RE Studio', native=True)
    else:
        re_studio_page = None
        tabs.addTab(QWidget(), 'RE Studio')

    ctx.current_tab_name = tl('stats')
    if ui_ctl is not None:
        from src.ui.pages.stats import StatsPage
        stats_tab = StatsPage(ui_ctl, widget_tags)
        ctx.exports['stats'] = stats_tab.exports()
        tabs.addTab(stats_tab, tl('stats'), native=True)
    else:
        stats_tab = build_stats_tab(ctx)
        tabs.addTab(stats_tab, tl('stats'))

    ctx.current_tab_name = tl('flythrough')
    if ui_ctl is not None:
        from src.ui.pages.flythrough import FlythroughPage
        flythrough_tab = FlythroughPage(ui_ctl, widget_tags)
        ctx.exports['flythrough'] = flythrough_tab.exports()
        tabs.addTab(flythrough_tab, tl('flythrough'), native=True)
    else:
        flythrough_tab = build_flythrough_tab(ctx)
        tabs.addTab(flythrough_tab, tl('flythrough'))

    ctx.current_tab_name = tl('bot')
    if ui_ctl is not None:
        from src.ui.pages.bot import BotPage
        bot_tab = BotPage(ui_ctl, widget_tags)
        ctx.exports['bot'] = bot_tab.exports()
        tabs.addTab(bot_tab, tl('bot'), native=True)
    else:
        bot_tab = build_bot_tab(ctx)
        tabs.addTab(bot_tab, tl('bot'))

    ctx.current_tab_name = tl('combat')
    if ui_ctl is not None:
        from src.ui.pages.combat import CombatPage
        combat_tab = CombatPage(ui_ctl, widget_tags)
        tabs.addTab(combat_tab, tl('combat'), native=True)
    else:
        combat_tab = build_combat_tab(ctx)
        tabs.addTab(combat_tab, tl('combat'))

    ctx.current_tab_name = ''

    # ==================== Console Tab ====================
    if ui_ctl is not None:
        from src.ui.pages.console import ConsolePage
        console_page = ConsolePage(ui_ctl, widget_tags)
        console_psg = console_page.sink                    # same interface as PyQtSink (write/copy/toggle)
        ctx.exports['console'] = console_page.exports()
        tabs.addTab(console_page, tl('console'), native=True)
        ctx.current_tab_name = ''
        from src.ui.pages.settings import SettingsPage
        settings_page = SettingsPage(ui_ctl, widget_tags)
        ctx.exports['settings'] = settings_page.exports()
        tabs.addTab(settings_page, tl('settings'), native=True)
    else:
        console_tab = QWidget()
        console_layout = QVBoxLayout(console_tab)
        console_layout.setContentsMargins(4, 4, 4, 4)
        console_layout.addWidget(centered_label(tl('console_support')))

        console_text = ConsoleTextEdit()
        console_text.setReadOnly(True)
        console_text.setStyleSheet(
            "QScrollBar:vertical { width: 6px; background: transparent; }"
            "QScrollBar::handle:vertical { background: rgba(255,255,255,40); border-radius: 3px; min-height: 20px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )
        widget_tags['-CONSOLE-'] = console_text
        console_layout.addWidget(console_text, 1)

        _logs_expanded = [False]

        toggle_expand_btn = QPushButton()
        toggle_expand_btn.setIcon(_titlebar_svg_icon(svgs['expand'], 32))
        toggle_expand_btn.setFixedSize(40, 40)
        toggle_expand_btn.setStyleSheet(icon_btn_style)
        toggle_expand_btn.setToolTip(tl('collapse_expand_logs'))
        toggle_expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # Track with current SVG for restyle (expand is default state)
        ctx.tracked_icon_buttons.append((toggle_expand_btn, svgs['expand'], 32))

        console_psg = PyQtSink(console_text)

        def _toggle_expand_logs():
            _logs_expanded[0] = not _logs_expanded[0]
            _svg = ctx.svgs['collapse'] if _logs_expanded[0] else ctx.svgs['expand']
            toggle_expand_btn.setIcon(_titlebar_svg_icon(_svg, 32))
            console_psg.toggle_show_expanded_logs()

        toggle_expand_btn.clicked.connect(_toggle_expand_logs)

        console_btn_row = QHBoxLayout()
        console_btn_row.addStretch()
        console_btn_row.addWidget(toggle_expand_btn)
        console_btn_row.addWidget(registry.action_icon_btn(svgs['copy_logs'], tl('copy_logs'), copy_callback(send_queue, GUIKeys.copy_logs)))
        console_btn_row.addStretch()
        console_layout.addLayout(console_btn_row)
        tabs.addTab(console_tab, tl('console'))

    # ==================== Client Info Footer ====================
    if not _cherax:
        content_layout.addWidget(QFrame(frameShape=QFrame.Shape.HLine))

    footer_vbox = QGridLayout()                      # legacy: single column of rows
    footer_vbox.setContentsMargins(0, 0, 0, 0)
    footer_vbox.setHorizontalSpacing(12); footer_vbox.setVerticalSpacing(1)
    footer_vbox.setColumnStretch(0, 1); footer_vbox.setColumnStretch(1, 1)
    _footer_n = [0]
    telemetry = None
    if _cherax:                                      # v1.3.0: compact strip (1 row when it fits / on a low window)
        from src.ui.widgets.telemetry_strip import TelemetryStrip, CELL_MARGINS
        telemetry = TelemetryStrip()
        ctx.exports['telemetry_strip'] = telemetry

    def _footer_label(text):
        return telemetry.make_label(text) if telemetry is not None else QLabel(text)

    def _footer_add(widget, label=None):
        if telemetry is not None:
            telemetry.add_box(widget, label)
            return
        i = _footer_n[0]; _footer_n[0] += 1
        footer_vbox.addWidget(widget, i, 0, 1, 2)

    def _footer_row(label_widget, *buttons):
        """Label (left) ... [Copy] (right): one bounded micro-row per value, copy always after its label."""
        box = QFrame(); box.setObjectName("CopyRow" if _cherax else "")
        row = QHBoxLayout(box)
        row.setContentsMargins(*CELL_MARGINS) if _cherax else row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(label_widget, 1)
        for btn in buttons:
            row.addWidget(btn)
        return box

    client_label = _footer_label(tl('client') + ': ')
    widget_tags['Title'] = client_label

    _entity_svg = svgs['entity']
    entities_btn = QPushButton()
    entities_btn.setIcon(_titlebar_svg_icon(_entity_svg, 16))
    entities_btn.setFixedSize(20, 20)
    entities_btn.setStyleSheet(icon_btn_style)
    entities_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    entities_btn.setToolTip(tl('available_entities'))
    entities_btn.clicked.connect(copy_callback(send_queue, GUIKeys.copy_entity_list))
    ctx.tracked_icon_buttons.append((entities_btn, _entity_svg, 16))

    _window_svg = svgs['window']
    paths_btn = QPushButton()
    paths_btn.setIcon(_titlebar_svg_icon(_window_svg, 16))
    paths_btn.setFixedSize(20, 20)
    paths_btn.setStyleSheet(icon_btn_style)
    paths_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    paths_btn.setToolTip(tl('available_paths'))
    paths_btn.clicked.connect(copy_callback(send_queue, GUIKeys.copy_ui_tree))
    ctx.tracked_icon_buttons.append((paths_btn, _window_svg, 16))

    _footer_add(_footer_row(client_label, entities_btn, paths_btn), client_label)

    zone_label = _footer_label(tl('zone') + ': ')
    widget_tags['Zone'] = zone_label
    _footer_add(_footer_row(zone_label, copy_icon_btn(ctx, copy_callback(send_queue, GUIKeys.copy_zone))), zone_label)

    xyz_label = _footer_label(tl('position_xyz') + ' ')
    widget_tags['xyz'] = xyz_label
    _footer_add(_footer_row(xyz_label, copy_icon_btn(ctx, copy_callback(send_queue, GUIKeys.copy_position))), xyz_label)

    pry_label = _footer_label(tl('orientation_pry') + ' ')
    widget_tags['pry'] = pry_label
    _footer_add(_footer_row(pry_label, copy_icon_btn(ctx, copy_callback(send_queue, GUIKeys.copy_rotation))), pry_label)

    _mono_css = f"QLabel {{ font-family: {design.MONO_FONT}; color: {design.TEXT_MUTED}; }}"
    for _w in (client_label, zone_label, xyz_label, pry_label):
        _w.setStyleSheet(_mono_css)

    if telemetry is not None:
        content_layout.addWidget(telemetry)
    else:
        content_layout.addLayout(footer_vbox)

    status_bar = StatusBar()
    main_layout.addWidget(status_bar)

    # ==================== Console Sink ====================
    global console_sink
    console_sink = logger.add(console_psg, colorize=True)

    # ==================== Overlay / HUD / hotkeys / palette ====================
    hud = Hud()
    from src import overlay_prefs as _OP
    if settings is not None:
        hud.configure(offset=_OP.hud_offset_from_settings(settings.get_setting),
                      locked=settings.get_setting('hud_locked') is not False,
                      bg_opacity=settings.get_setting('hud_bg_opacity') or 0.0)
    if ui_ctl is not None:
        def _hud_dragged(off):                   # v1.2.1: a drag updates the Settings -> Overlays X / Y boxes too
            x, y = _OP.hud_offset_xy(off[0], off[1])
            ui_ctl.save_local_setting('hud_offset_x', x)
            ui_ctl.save_local_setting('hud_offset_y', y)
        hud.moved.connect(_hud_dragged)
        _hud_keys = {'hud_offset', 'hud_offset_x', 'hud_offset_y'}
        ui_ctl.settings_changed.connect(
            lambda ch: hud.configure(offset=_OP.hud_offset_from_settings(ui_ctl.setting) if _hud_keys & set(ch) else None,
                                     locked=ch.get('hud_locked'), bg_opacity=ch.get('hud_bg_opacity'))
            if (_hud_keys | {'hud_locked', 'hud_bg_opacity'}) & set(ch) else None)
    scripts_exports = ctx.exports.get('scripts', {})
    workspace_exports = ctx.exports.get('workspace', {})

    def _dock_to_game():
        r = game_window_rect()
        if r and _overlay_mode:
            window.move(r[0] + 20, r[1] + 40)

    def _show_overlay():
        hud.hide()
        window.show()
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
        window.raise_()
        window.activateWindow()

    def _hide_to_hud():
        window.hide()
        if settings is None or settings.get_setting('hud_enabled'):
            hud.anchor(game_window_rect())
            hud.show()

    def _toggle_overlay():
        if window.isVisible() and not window.isMinimized():
            _hide_to_hud()
        else:
            _show_overlay()

    def _toggle_hud():
        if hud.isVisible():
            hud.hide()
        else:
            hud.anchor(game_window_rect())
            hud.show()

    ctx.hide_to_hud = _hide_to_hud

    hotkeys_native = GlobalHotkeys()
    app.installNativeEventFilter(hotkeys_native)
    from src import overlay_hotkey as _ovhk
    _ovhk.apply(hotkeys_native, settings.get_setting('overlay_hotkey') if settings else None, _toggle_overlay, logger)
    if ui_ctl is not None:                       # live remap from Settings -> Keybinds
        ui_ctl.settings_changed.connect(
            lambda ch: _ovhk.apply(hotkeys_native, ch['overlay_hotkey'], _toggle_overlay, logger) if 'overlay_hotkey' in ch else None)
        # ---- Mini-Map 2D overlay (v1.1.1): off by default, Alt+M (remappable) toggles it even in game ----
        from src.ui.minimap import MinimapOverlay
        minimap = MinimapOverlay(ui_ctl, game_window_rect)
        ctx.exports['minimap'] = minimap

        def _toggle_minimap():
            ui_ctl.save_local_setting('minimap_enabled', not bool(ui_ctl.setting('minimap_enabled', False)))
        _ovhk.apply(hotkeys_native, ui_ctl.minimap_hotkey(), _toggle_minimap, logger,
                    slot=_ovhk.MINIMAP_SLOT, default=_ovhk.MINIMAP_DEFAULT)
        ui_ctl.settings_changed.connect(
            lambda ch: _ovhk.apply(hotkeys_native, ch['minimap_hotkey'], _toggle_minimap, logger,
                                   slot=_ovhk.MINIMAP_SLOT, default=_ovhk.MINIMAP_DEFAULT)
            if 'minimap_hotkey' in ch else None)
        # ---- v1.2.4 Boss Rules popup: AOT alert at the top centre of the game window (quest goal / duel enemies) ----
        from src.ui.widgets.boss_rules_popup import boss_rules_service

        def _boss_avoid():
            hr = (hud.x(), hud.y(), hud.width(), hud.height()) if hud.isVisible() else None
            mr = (minimap.x(), minimap.y(), minimap.width(), minimap.height()) if minimap.isVisible() else None
            return hr, mr
        _boss_svc = boss_rules_service(ui_ctl)
        _boss_svc.anchor_fn, _boss_svc.avoid_fn = game_window_rect, _boss_avoid
        ctx.exports['boss_rules'] = _boss_svc
    for _i, _name in enumerate(('Questing', 'Farming', 'Pet'), start=1):
        try:
            hotkeys_native.register(f'Ctrl+Alt+{_i}', lambda n=_name: workspace_exports['apply_profile'](n))
        except (ValueError, KeyError):
            pass

    def _palette_execute(a):
        if isinstance(a.kind, str):
            {'local:hud': _toggle_hud, 'local:overlay': _toggle_overlay}.get(a.kind, lambda: None)()
        else:
            send_queue.put(GUICommand(a.kind, a.data))

    palette_dlg = PaletteDialog(window, lambda: scripts_exports.get('scripts', []),
                                lambda: workspace_exports.get('waypoints', []), _palette_execute)
    _pal_sc = QShortcut(QKeySequence('Ctrl+K'), window)
    _pal_sc.setContext(Qt.ShortcutContext.ApplicationShortcut)
    _pal_sc.activated.connect(palette_dlg.open_palette)

    send_queue.put(GUICommand(GUICommandType.ScanScripts, False))
    _rescan_timer = QTimer()
    _rescan_timer.timeout.connect(lambda: scripts_exports.get('rescan', lambda: None)())
    _rescan_timer.start(20000)

    # ==================== Cherax shell wiring ====================
    if _cherax:
        def _shell_pin():
            _toggle_pin()                                  # SetWindowPos topmost + saves `on_top`
            shell.titlebar.set_pinned(_is_pinned[0]); shell.sidebar.set_pinned(_is_pinned[0])
        shell.titlebar.pin_clicked.connect(_shell_pin)
        shell.titlebar.minimize_clicked.connect(lambda: ctx.hide_to_hud())
        shell.sidebar.set_clients([])
        ui_ctl.accent_changed.connect(lambda _n: shell.sidebar.retint())
        ui_ctl.clients_changed.connect(shell.sidebar.set_clients)
        _last_page = ['launcher']

        def _on_nav(key):
            if _last_page[0] == 'restudio' and key != _last_page[0] and re_studio_page is not None:
                re_studio_page.on_hidden()      # stop Live Watch when leaving the tab
            _last_page[0] = key
            tabs.show_key(key)
        ui_ctl.navigate.connect(lambda k: (shell.sidebar.select(k), _on_nav(k)))
        shell.sidebar.page_selected.connect(_on_nav)
        shell.sidebar.select('launcher')
        tabs.show_key('launcher')

        # ---- auto-update (GitHub Releases): badge + dialog; swap goes through the normal 2-phase close ----
        ui_ctl.attach_ctx(ctx)
        shell.attach_controller(ui_ctl)
        shell.quest_badge.text_changed.connect(hud.set_extra)
        # v1.2.0: Dynamic Chameleon (world tint) + low-HP glass rim, and the Post-Duel Report popup
        from src.ui.chameleon_ctl import ChameleonController
        from src.ui.widgets.duel_report_card import attach_report_popup
        window._chameleon = ChameleonController(ui_ctl, window)
        window._report_popup = attach_report_popup(ui_ctl, window)
        ui_ctl.close_requested.connect(window.close)
        ui_ctl.update_checked.connect(lambda rel, _e, _m: shell.sidebar.set_update(rel.version if rel else None))
        shell.sidebar.update_clicked.connect(settings_page.show_update)
        gear_btn.clicked.disconnect()
        gear_btn.clicked.connect(lambda: (shell.sidebar.select('settings'), tabs.show_key('settings')))
        if smoke_test is None and (settings is None or settings.get_setting('update_check_on_start') is not False):
            QTimer.singleShot(4000, lambda: ui_ctl.check_updates(False))

    # ==================== Close Handling ====================
    from src.gui.closing import CloseCoordinator
    stop_targets = {}                                   # filled once the timers/overlays below exist

    def _stop_everything():
        for t in stop_targets.get('timers', ()):
            t.stop()
        page = stop_targets.get('re_studio')
        if page is not None:
            page.on_hidden()                            # RE Studio Live Watch
        for w in app.topLevelWidgets():                 # HUD, overlays, popups, dialogs
            if w is not window:
                try:
                    w.close()
                except Exception:
                    pass

    closer = CloseCoordinator(window, lambda: send_queue.put(GUICommand(GUICommandType.AttemptedClose)),
                              app.quit, _stop_everything, log=logger.warning)
    window.closeEvent = closer.handle_close_event

    # ==================== Event Loop Timer ====================
    entity_popup_ref = [None]
    stats = ctx.exports.get('stats', {})
    launcher = ctx.exports.get('launcher', {})
    hotkeys_exports = ctx.exports.get('hotkeys', {})
    dev_utils_exports = ctx.exports.get('dev_utils', {})
    flythrough_exports = ctx.exports.get('flythrough', {})
    bot_exports = ctx.exports.get('bot', {})

    # Load dynamic hotkey rows now that all buttons/actions have been registered
    static_ids = hotkeys_exports.get('static_ids', set())
    add_dynamic_hk_row = hotkeys_exports.get('add_dynamic_hk_row')
    if settings and add_dynamic_hk_row:
        for aid, binding in settings.get_hotkeys().items():
            if aid not in static_ids and binding is not None and aid in registry.meta:
                add_dynamic_hk_row(aid)

    highlight_overlay = [None]  # Lazy: created on first UpdateHighlightBox

    # Cache stats references
    duel_circle = stats.get('duel_circle')
    ctx.duel_circle = duel_circle
    _swapped = stats.get('swapped', [False])
    _last_stat_response = stats.get('last_stat_response', [{}])
    _update_damage_readout = stats.get('update_damage_readout', lambda: None)
    _pending_view_side = stats.get('pending_view_side', [None])
    _update_stat_popup_rows = stats.get('update_stat_popup_rows', lambda v: None)
    _last_calc_school = stats.get('last_calc_school', [''])

    # Cache launcher references
    _populate_account_list = launcher.get('populate_account_list', lambda v: None)
    _rebuild_hooked_clients_list = launcher.get('rebuild_hooked_clients_list', lambda: None)
    _refresh_account_eligibility = launcher.get('refresh_account_eligibility', lambda v: None)
    _hooking_handles = launcher.get('hooking_handles', set())
    _last_hooked_data = launcher.get('last_hooked_data', {})
    account_list = launcher.get('account_list')
    from src.ui.controller import UI_EVENTS
    _ui_events = frozenset(GUICommandType[n] for n in UI_EVENTS) - {GUICommandType.UpdateHookedClients}

    def poll_queue():
        try:
            while True:
                com = recv_queue.get_nowait()
                match com.com_type:
                    case GUICommandType.Close:
                        closer.backend_done()
                        return

                    case GUICommandType.CloseFromBackend:
                        send_queue.put(GUICommand(GUICommandType.AttemptedClose))

                    case GUICommandType.UpdateWindow:
                        tag = com.data[0]
                        value = com.data[1]
                        if tag == 'EnemyInput':
                            if _swapped[0]:
                                duel_circle.set_ally_name(str(value))
                            else:
                                duel_circle.set_enemy_name(str(value))
                        elif tag == 'AllyInput':
                            if _swapped[0]:
                                duel_circle.set_enemy_name(str(value))
                            else:
                                duel_circle.set_ally_name(str(value))
                        elif tag == 'calc_school':
                            _last_calc_school[0] = str(value)
                            _update_damage_readout()
                        elif tag == 'stat_viewer':
                            if _pending_view_side[0] is not None:
                                _update_stat_popup_rows(value)
                                _pending_view_side[0] = None
                            _last_stat_response[0] = value
                            _update_damage_readout()
                        elif tag == 'slot_info':
                            if _swapped[0]:
                                swapped_info = {}
                                for (side, idx), info in value.items():
                                    new_side = 'ally' if side == 'enemy' else 'enemy'
                                    new_info = dict(info)
                                    if 'is_friendly' in new_info:
                                        new_info['is_friendly'] = not new_info['is_friendly']
                                    swapped_info[(new_side, idx)] = new_info
                                duel_circle.set_slot_info(swapped_info)
                            else:
                                duel_circle.set_slot_info(value)
                        elif tag == 'FlythroughStatus':
                            flythrough_exports.get('set_running', lambda v: None)(value == 'Enabled')
                        elif tag == 'BotStatus':
                            bot_exports.get('set_running', lambda v: None)(value == 'Enabled')
                        else:
                            widget = widget_tags.get(tag)
                            if widget is not None:
                                if isinstance(widget, QCheckBox):
                                    widget.setChecked(value == 'Enabled')
                                elif isinstance(widget, QLabel) and hasattr(widget, 'setChecked'):
                                    widget.setChecked(value == 'Enabled')
                                elif isinstance(widget, QLabel):
                                    widget.setText(str(value))
                                elif isinstance(widget, QLineEdit):
                                    widget.setText(str(value))
                                elif isinstance(widget, QComboBox):
                                    widget.setCurrentText(str(value))
                                elif isinstance(widget, (QTextEdit, QPlainTextEdit)):
                                    if isinstance(widget, QPlainTextEdit):
                                        widget.setPlainText(str(value))
                                    else:
                                        widget.setPlainText(str(value))

                    case GUICommandType.UpdateWindowValues:
                        tag = com.data[0]
                        values = com.data[1]
                        if tag == 'EnemyInput':
                            if _swapped[0]:
                                duel_circle.set_ally_count(len(values))
                            else:
                                duel_circle.set_enemy_count(len(values))
                            if duel_circle._enemy_count == 0 and duel_circle._ally_count == 0:
                                _last_stat_response[0] = {}
                                _update_damage_readout()
                        elif tag == 'AllyInput':
                            if _swapped[0]:
                                duel_circle.set_enemy_count(len(values))
                            else:
                                duel_circle.set_ally_count(len(values))
                            if duel_circle._enemy_count == 0 and duel_circle._ally_count == 0:
                                _last_stat_response[0] = {}
                                _update_damage_readout()
                        else:
                            widget = widget_tags.get(tag)
                            if widget is not None and isinstance(widget, QComboBox):
                                widget.clear()
                                widget.addItems(values)

                    case GUICommandType.UpdateConsole:
                        console_psg.toggle_show_expanded_logs()

                    case GUICommandType.ShowUITreePopup:
                        tree_str, tree_texts = com.data
                        show_ui_tree_popup(window, send_queue, tree_str, tree_texts, lambda cb: copy_icon_btn(ctx, cb), tl=tl)

                    case GUICommandType.ShowEntityListPopup:
                        if entity_popup_ref[0] is not None:
                            try:
                                entity_popup_ref[0].close()
                            except Exception:
                                pass
                        entity_popup_ref[0] = show_entity_list_popup(window, send_queue, widget_tags, tabs, dev_tab, camera_tab, tl=tl)

                    case GUICommandType.BotSearchResults:
                        dlg = getattr(ctx, 'bot_search_dialog', None)
                        if dlg is not None:
                            try:
                                if dlg.isVisible():
                                    dlg.set_results(com.data or {})
                            except RuntimeError:
                                ctx.bot_search_dialog = None

                    case GUICommandType.BotPublishContext:
                        dlg = getattr(ctx, 'bot_publish_dialog', None)
                        if dlg is not None:
                            try:
                                if dlg.isVisible():
                                    dlg.set_context(com.data or {})
                            except RuntimeError:
                                ctx.bot_publish_dialog = None

                    case GUICommandType.UpdateEntityListData:
                        popup = entity_popup_ref[0]
                        if popup is not None and popup.isVisible():
                            popup.update_entities(com.data)
                        else:
                            entity_popup_ref[0] = None

                    case GUICommandType.UpdateHighlightBox:
                        if com.data is not None:
                            if highlight_overlay[0] is None:
                                highlight_overlay[0] = HighlightOverlay()
                            game_hwnd, x1, y1, x2, y2 = com.data
                            highlight_overlay[0].update_box(game_hwnd, x1, y1, x2, y2)
                        else:
                            if highlight_overlay[0] is not None:
                                highlight_overlay[0].clear_box()

                    case GUICommandType.CopyConsole:
                        console_psg.copy()

                    case GUICommandType.InvokeAction:
                        action_cb = registry.callbacks.get(com.data)
                        if action_cb:
                            action_cb()

                    case GUICommandType.UpdateAccountList:
                        if com.data is not None:
                            _populate_account_list(com.data)

                    case GUICommandType.UpdateHookedClients:
                        if ui_ctl is not None:
                            ui_ctl.on_backend(com)
                        if com.data:
                            managed_accounts = com.data.get('managed_accounts', [])
                            widget_tags['managed_accounts'] = set(managed_accounts)
                            _refresh_account_eligibility(managed_accounts)
                            _hooking_handles.intersection_update(set(com.data.get('unmanaged', [])))
                            _last_hooked_data.clear()
                            _last_hooked_data.update(com.data)
                        else:
                            _last_hooked_data.clear()
                            _hooking_handles.clear()
                        _rebuild_hooked_clients_list()
                        _update_mc = hotkeys_exports.get('update_multi_client_state')
                        hooked_count = len(_last_hooked_data.get('hooked', []))
                        if _update_mc:
                            _update_mc(hooked_count)
                        _update_dev_mass = dev_utils_exports.get('update_mass_state')
                        if _update_dev_mass:
                            _update_dev_mass(hooked_count)

                    case GUICommandType.ScriptList:
                        scripts_exports['set_scripts'](com.data)

                    case GUICommandType.BotEvent:
                        scripts_exports['on_bot_event'](com.data)

                    case GUICommandType.REResult:
                        if ui_ctl is not None:
                            ui_ctl.on_backend(com)

                    case GUICommandType.SelfTestResult:
                        scripts_exports['on_selftest'](com.data)

                    case ev if ev in _ui_events:     # every type QueueController.on_backend handles (single list)
                        if ui_ctl is not None:
                            ui_ctl.on_backend(com)

                    case GUICommandType.StatusSnapshot:
                        status_bar.update_snapshot(com.data)
                        hud.update_snapshot(com.data)
                        if shell is not None:
                            shell.update_snapshot(com.data)

                    case GUICommandType.WaypointList:
                        workspace_exports['set_waypoints'](com.data)

                    case GUICommandType.ClearLaunchCheckboxes:
                        if account_list and not (settings and settings.get_setting('remember_chosen_clients')):
                            for i in range(account_list.count()):
                                item = account_list.item(i)
                                w = account_list.itemWidget(item)
                                if w:
                                    cb = w.findChild(QCheckBox)
                                    if cb:
                                        cb.setChecked(False)

        except queue.Empty:
            pass

    timer = QTimer()
    timer.timeout.connect(poll_queue)
    timer.start(16)
    stop_targets['timers'] = [_rescan_timer]            # poll timer keeps running: it delivers the backend's answer
    stop_targets['re_studio'] = re_studio_page

    smoke_code = [None]
    if smoke_test is not None:
        def _smoke_finish():
            problems = []
            if not window.isVisible():
                problems.append('main window not visible')
            if _cherax and tabs.count() < 15:
                problems.append(f'only {tabs.count()} pages built (expected 15)')
            if _cherax:                            # real navigation: sidebar button -> page switch, no exception
                try:
                    from src.ui.pages.teleports import TeleportsPage
                    shell.sidebar._buttons['teleports'].click()
                    if not isinstance(tabs.currentWidget(), TeleportsPage):
                        problems.append(f'Teleports click opened {type(tabs.currentWidget()).__name__}')
                except Exception as e:
                    problems.append(f'Teleports navigation raised {type(e).__name__}: {e}')
                try:
                    from src.ui.pages.radar import RadarPage
                    shell.sidebar._buttons['radar'].click()
                    if not isinstance(tabs.currentWidget(), RadarPage):
                        problems.append(f'Radar click opened {type(tabs.currentWidget()).__name__}')
                    tabs.currentWidget().canvas.grab()
                    shell.sidebar._buttons['teleports'].click()
                except Exception as e:
                    problems.append(f'Radar navigation raised {type(e).__name__}: {e}')
            if _cherax and ui_ctl is None:
                problems.append('no UI controller')
            for p in problems:
                logger.error(f'smoke-test: {p}')
            logger.info(f'smoke-test: {"FAILED" if problems else "OK"} after {smoke_test:g}s')
            smoke_code[0] = 1 if problems else 0
            closer.accepted = True                 # skip the backend handshake: there is no backend
            app.quit()
        QTimer.singleShot(int(smoke_test * 1000), _smoke_finish)

    window.show()
    _dock_to_game()
    if not _cherax:
        # Lock width to the tab bar width + content margins (bounded so many tabs can't overflow the screen)
        tab_bar_width = tabs.tabBar().sizeHint().width()
        margins = content_layout.contentsMargins()
        window.setFixedWidth(min(tab_bar_width + margins.left() + margins.right() + 8, 980))
        tabs.tabBar().setUsesScrollButtons(True)
    app.exec()
    hotkeys_native.unregister_all()
    hud.hide()
    if smoke_test is not None:
        return smoke_code[0] if smoke_code[0] is not None else 1

    # After app exits, signal backend
    if not closer.accepted:
        send_queue.put(GUICommand(GUICommandType.AttemptedClose))
        timeout = 4
        start = time.time()
        while time.time() - start < timeout:
            try:
                com = recv_queue.get_nowait()
                if com.com_type == GUICommandType.Close:
                    break
            except queue.Empty:
                pass
            time.sleep(0.1)


console_sink = None
