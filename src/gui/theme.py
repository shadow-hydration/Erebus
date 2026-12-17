from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QColor

from src import design
from src.gui.helpers import build_shared_svgs


def compute_styles(theme: dict, font: str = None, font_size: int = None) -> dict:
    """Pure function: from a 6-color theme dict, compute all stylesheet strings."""

    bg = theme["bg_color"]
    alt = theme["alt_bg"]
    tc = theme["text_color"]
    sc = theme["stroke_color"]
    bc = theme["button_color"]
    tb = theme["titlebar_bg"]

    def _rgba(color_value, alpha: int, fallback: str = "#ffffff") -> str:
        qcolor = QColor(str(color_value))

        if not qcolor.isValid():
            qcolor = QColor(fallback)

        return f"rgba({qcolor.red()},{qcolor.green()},{qcolor.blue()},{alpha})"

    tc_rgba_25 = _rgba(tc, 25)
    tc_rgba_40 = _rgba(tc, 40)

    font_css = (f" font-family: '{font}';" if font else "") + (
        f" font-size: {font_size}pt;" if font_size else ""
    )

    border, elevated, muted = design.BORDER, design.ELEVATED, design.TEXT_MUTED
    accent = bc if isinstance(bc, str) and QColor(bc).isValid() else design.ACCENT
    mono = design.MONO_FALLBACK

    app_style = (
        f"QWidget {{ background-color: {bg}; color: {tc};{font_css} }}"
        "QLabel { background: transparent; }"
        f"QToolTip {{ background-color: {alt}; color: {tc}; border: 1px solid {border}; padding: 2px 4px; }}"
        f"QComboBox {{ background-color: {alt}; color: {tc}; border: 1px solid {border}; padding: 2px 6px; }}"
        f"QComboBox:focus {{ border: 1px solid {accent}; }}"
        f"QComboBox QAbstractItemView {{ background-color: {alt}; color: {tc}; border: 1px solid {border};"
        f"  selection-background-color: {elevated}; selection-color: {tc}; }}"
        f"QLineEdit, QSpinBox, QDoubleSpinBox {{ background-color: {alt}; color: {tc}; border: 1px solid {border}; padding: 2px 4px; }}"
        f"QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {accent}; }}"
        f"QTextEdit, QPlainTextEdit {{ background-color: {alt}; color: {tc}; border: 1px solid {border}; font-family: {mono}; }}"
        f"QListWidget, QTreeWidget, QTableWidget {{ background-color: {alt}; color: {tc}; border: 1px solid {border};"
        f"  alternate-background-color: {alt}; gridline-color: {border}; }}"
        f"QListWidget::item:selected, QTreeWidget::item:selected "
        f"{{ background-color: {elevated}; color: {tc}; border-left: 2px solid {accent}; }}"
        f"QTableWidget::item:selected {{ background-color: {elevated}; color: {tc}; }}"
        f"QFrame[frameShape=\"4\"] {{ color: {border}; }}"
        f"QHeaderView::section {{ background-color: {bg}; color: {muted}; border: none; border-bottom: 1px solid {border}; padding: 2px 6px; }}"
        f"QCheckBox::indicator {{ width: 12px; height: 12px; border: 1px solid {border}; background: {alt}; }}"
        f"QCheckBox::indicator:checked {{ background: {accent}; border: 1px solid {accent}; }}"
        f"QScrollBar:vertical {{ width: 8px; background: transparent; }}"
        f"QScrollBar::handle:vertical {{ background: {border}; min-height: 20px; }}"
        f"QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}"
        f"QTabWidget::pane {{ border: none; border-top: 1px solid {border}; background-color: {bg}; }}"
        f"QTabBar {{ background-color: {bg}; color: {muted}; }}"
        f"QTabBar::tab {{ background-color: transparent; color: {muted}; border: none;"
        f"  border-bottom: 2px solid transparent; padding: 5px 10px; margin: 0; }}"
        f"QTabBar::tab:hover {{ background-color: {elevated}; color: {tc}; }}"
        f"QTabBar::tab:selected {{ color: {tc}; border-bottom: 2px solid {accent}; }}"
        f"QStatusBar, QStatusBar QLabel {{ background-color: {bg}; color: {muted}; font-family: {mono}; }}"
        f"QStatusBar {{ border-top: 1px solid {border}; }}"
    )

    groupbox_style = (
        f"QGroupBox {{ border: 1px solid {border}; margin-top: 8px; padding-top: 6px; background: {alt}; }}"
        "QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; padding: 0 4px; }"
    )

    btn_style = (
        f"QPushButton {{ background-color: {alt}; color: {tc}; border: 1px solid {border}; padding: 3px 10px; }}"
        f"QPushButton:hover {{ background-color: {elevated}; }}"
        f"QPushButton:focus {{ border: 1px solid {accent}; }}"
        f"QPushButton:pressed {{ background-color: {bg}; }}"
        f"QPushButton:disabled {{ color: {muted}; }}"
        f"QPushButton[active=\"true\"] {{ border: 1px solid {accent}; color: {accent}; }}"
    )

    icon_btn_style = (
        "QPushButton { background-color: transparent; border: none; padding: 2px; }"
        f"QPushButton:hover {{ background-color: {elevated}; }}"
    )

    titlebar_style = f"QWidget {{ background-color: {tb}; border-bottom: 1px solid {border}; }}"

    return {
        "app_style": app_style,
        "groupbox_style": groupbox_style,
        "btn_style": btn_style,
        "icon_btn_style": icon_btn_style,
        "titlebar_style": titlebar_style,
    }


def apply_theme(ctx, theme: dict):
    """Apply a theme dict to the running GUI at runtime."""

    styles = compute_styles(theme, ctx.gui_font, ctx.gui_font_size)

    bg = theme["bg_color"]
    tc = theme["text_color"]
    sc = theme["stroke_color"]
    bc = theme["button_color"]

    # Determine light/dark
    _hex = bg.lstrip("#")
    r, g, b = int(_hex[0:2], 16), int(_hex[2:4], 16), int(_hex[4:6], 16)
    is_dark = (r + g + b) < 384

    old_stroke = ctx.stroke_color

    # Update ctx properties
    ctx.bg_color = bg
    ctx.text_color = tc
    ctx.stroke_color = sc
    ctx.btn_color_hex = bc
    ctx.theme = "dark" if is_dark else "light"
    ctx.btn_style = styles["btn_style"]
    ctx.icon_btn_style = styles["icon_btn_style"]

    # Apply stylesheets
    app = QApplication.instance()

    if app:
        app.setStyleSheet(styles["app_style"])

    ctx.window.setStyleSheet(styles["groupbox_style"])
    ctx.titlebar.setStyleSheet(styles["titlebar_style"])

    # Update title label color
    ctx.title_label.setStyleSheet(
        f"QLabel {{ color: {tc}; font-weight: bold; background: transparent; }}"
    )

    # Rebuild shared SVGs
    ctx.svgs = build_shared_svgs(sc)

    # Re-style tracked buttons via registry
    ctx.registry.restyle_all(
        styles["btn_style"],
        styles["icon_btn_style"],
        ctx.titlebar_svg_icon,
        old_stroke,
        sc,
    )

    # Re-style helper-created tracked icon buttons
    from src.gui.helpers import restyle_tracked_buttons

    restyle_tracked_buttons(
        ctx,
        styles["icon_btn_style"],
        ctx.titlebar_svg_icon,
        old_stroke,
        sc,
    )

    # Re-render titlebar SVG buttons
    for btn, svg_str in ctx.titlebar_buttons:
        new_svg = svg_str.replace(old_stroke, sc)
        btn.setIcon(ctx.titlebar_svg_icon(new_svg))

    # Update pin SVGs
    old_pin, old_unpin = ctx.pin_svgs
    new_pin = old_pin.replace(old_stroke, sc)
    new_unpin = old_unpin.replace(old_stroke, sc)
    ctx.pin_svgs = (new_pin, new_unpin)

    # Update pin button icon to match current state
    pin_btn = ctx.titlebar_buttons[0][0]
    pin_btn.setIcon(ctx.titlebar_svg_icon(new_pin if ctx.is_pinned[0] else new_unpin))

    # Update stored SVG strings for titlebar buttons
    ctx.titlebar_buttons = [
        (ctx.titlebar_buttons[0][0], new_pin),
        (
            ctx.titlebar_buttons[1][0],
            ctx.titlebar_buttons[1][1].replace(old_stroke, sc),
        ),
        (
            ctx.titlebar_buttons[2][0],
            ctx.titlebar_buttons[2][1].replace(old_stroke, sc),
        ),
        (
            ctx.titlebar_buttons[3][0],
            ctx.titlebar_buttons[3][1].replace(old_stroke, sc),
        ),
    ]

    # Re-render tracked SVG labels
    updated_labels = []

    for entry in ctx.tracked_svg_labels:
        widget, svg_str, size, mode = entry

        try:
            new_svg = svg_str.replace(old_stroke, sc)
            rendered = ctx.titlebar_svg_icon(new_svg, size)

            if mode == "pixmap":
                widget.setPixmap(rendered.pixmap(size, size))
            else:
                widget.setIcon(rendered)

            updated_labels.append([widget, new_svg, size, mode])
        except RuntimeError:
            pass

    ctx.tracked_svg_labels = updated_labels

    # Re-render play/kill toggle buttons
    for btn, running_ref, size in ctx.tracked_toggle_btns:
        try:
            svg = ctx.svgs["kill"] if running_ref[0] else ctx.svgs["play"]
            btn.setIcon(ctx.titlebar_svg_icon(svg, size))
        except RuntimeError:
            pass

    # Re-theme tab exports
    for export_key in ("dev_utils", "hotkeys", "launcher"):
        retheme = ctx.exports.get(export_key, {}).get("retheme")

        if retheme:
            retheme()

    # Update DuelCircleWidget colors
    duel_circle = ctx.duel_circle

    if duel_circle:
        duel_circle.set_theme_colors(sc, tc, bg, bc)

    # Update ToggleSwitch button colors
    btn_qcolor = QColor(bc)

    for ts in ctx.toggle_switches:
        ts.set_button_color(btn_qcolor)
