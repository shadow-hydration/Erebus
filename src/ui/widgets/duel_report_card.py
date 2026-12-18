"""Post-Duel Report card (v1.2.0): QPainter card of a `src.duel_report` report, the same pixels on screen and in the
exported PNG (Discord ready). Classic and Liquid Glass 3D themes (glass: translucent gradient plate with a light rim).

* `DuelReportCard`   the painted card (MVP, record hit, rounds, duration, per-side dealt bars + unattributed share,
                     taken / healed / max hit per participant);
* `render_image()`   the card as a QImage at 2x for a crisp PNG;
* `DuelReportPanel`  card + Export PNG / Copy image / Copy text;
* `attach_report_popup()` opens the panel (without stealing focus) when a duel ends, if the window is visible."""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from src import duel_report as DR
from src.i18n import t
from src.ui import theme

CARD_W = 560
PAD = 18
ROW_H = 24
SIDE_COLORS = {"ally": "ACCENT", "enemy": "#F59E0B"}
RESULT_COLORS = {"win": "#3DD68C", "loss": "#F25F5C", "unknown": "#9CA3AF"}


def side_color(side: str) -> QColor:
    c = SIDE_COLORS.get(side, "ACCENT")
    return QColor(theme.ACCENT if c == "ACCENT" else c)


def tl(key: str) -> str:
    return str(t(key))


def _n(v) -> str:
    try:
        return f"{int(v):,}".replace(",", str(t("report.thousands_sep")) or ",")
    except (TypeError, ValueError):
        return "-"


def card_height(report: dict | None) -> int:
    if not report:
        return 120
    h = PAD + 52 + 2 * 22 + 8
    for side in DR.SIDES:
        h += 30 + len(DR.bars(report, side)) * ROW_H + 6
    return h + PAD


class DuelReportCard(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.report: dict | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(300)
        self.setFixedHeight(card_height(None))

    def set_report(self, rep: dict | None):
        self.report = dict(rep) if rep else None
        self.setFixedHeight(card_height(self.report))
        self.update()

    def sizeHint(self):
        return QSize(CARD_W, card_height(self.report))

    def paintEvent(self, _e):
        p = QPainter(self)
        paint_card(p, QRectF(self.rect()), self.report, self.font())
        p.end()


def _plate(p: QPainter, r: QRectF):
    if theme.is_glass():
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        top, bottom = QColor("#FFFFFF"), QColor("#FFFFFF")
        top.setAlpha(34); bottom.setAlpha(10)
        g.setColorAt(0, top); g.setColorAt(1, bottom)
        base = QColor(theme.mix("#0E1322", theme.glass_tint(), 0.12))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(base)
        p.drawRoundedRect(r, 12, 12)
        p.setBrush(QBrush(g))
        rim = QColor("#FFFFFF"); rim.setAlpha(90)
        p.setPen(QPen(rim, 1))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
    else:
        p.setPen(QPen(QColor(theme.CARD_BORDER), 1)); p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
    acc = QColor(theme.ACCENT)
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(acc)
    p.drawRoundedRect(QRectF(r.left(), r.top() + 14, 3, 30), 1.5, 1.5)


def paint_card(p: QPainter, r: QRectF, rep: dict | None, base_font: QFont):
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    _plate(p, r)
    text, muted = QColor(theme.TEXT), QColor(theme.TEXT_MUTED)
    f = QFont(base_font)
    x0, w = r.left() + PAD, r.width() - 2 * PAD
    if not rep:
        p.setPen(muted); p.setFont(f)
        p.drawText(r.adjusted(PAD, 0, -PAD, 0), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                   tl("report.empty"))
        return
    y = r.top() + PAD
    # header: title + result badge, then duration · rounds
    hf = QFont(f); hf.setPointSizeF(f.pointSizeF() + 3); hf.setBold(True)
    p.setFont(hf); p.setPen(text)
    p.drawText(QRectF(x0, y, w - 110, 26), int(Qt.AlignmentFlag.AlignVCenter), tl("report.title"))
    res = rep.get("result", "unknown")
    bf = QFont(f); bf.setBold(True); p.setFont(bf)
    label = tl(f"report.result.{res}")
    bw = p.fontMetrics().horizontalAdvance(label) + 18
    badge = QRectF(r.right() - PAD - bw, y + 2, bw, 22)
    bc = QColor(RESULT_COLORS.get(res, "#9CA3AF")); fill = QColor(bc); fill.setAlpha(46)
    p.setPen(QPen(bc, 1)); p.setBrush(fill); p.drawRoundedRect(badge, 11, 11)
    p.setPen(bc); p.drawText(badge, int(Qt.AlignmentFlag.AlignCenter), label)
    y += 28
    p.setFont(f); p.setPen(muted)
    sub = (f"{DR.fmt_duration(rep.get('duration_s'))}  ·  {rep.get('rounds') or '?'} {tl('report.rounds')}"
           + (f"  ·  {rep.get('zone', '').rsplit('/', 1)[-1]}" if rep.get("zone") else ""))
    p.drawText(QRectF(x0, y, w, 20), int(Qt.AlignmentFlag.AlignVCenter), p.fontMetrics().elidedText(
        sub, Qt.TextElideMode.ElideRight, int(w)))
    y += 24
    # MVP + record
    mvp, rec = rep.get("mvp"), rep.get("record")
    for icon, key, val in (("★", "report.mvp", f"{mvp['name']} · {_n(mvp['dealt'])}" if mvp else tl("report.none")),
                           ("⚡", "report.record", f"{rec['name']} · {_n(rec['value'])}" if rec else tl("report.none"))):
        p.setFont(bf); p.setPen(QColor(theme.ACCENT))
        p.drawText(QRectF(x0, y, 18, 20), int(Qt.AlignmentFlag.AlignVCenter), icon)
        lw = p.fontMetrics().horizontalAdvance(tl(key)) + 8
        p.setPen(text); p.drawText(QRectF(x0 + 20, y, lw, 20), int(Qt.AlignmentFlag.AlignVCenter), tl(key))
        p.setFont(f); p.setPen(text)
        p.drawText(QRectF(x0 + 20 + lw, y, w - lw - 20, 20), int(Qt.AlignmentFlag.AlignVCenter),
                   p.fontMetrics().elidedText(val, Qt.TextElideMode.ElideRight, int(w - lw - 20)))
        y += 22
    y += 8
    # per side: dealt bars
    sf = QFont(f); sf.setBold(True); sf.setPointSizeF(max(7.0, f.pointSizeF() - 0.5))
    rows_by_name = {}
    for row in rep.get("fighters", []):
        rows_by_name.setdefault((row["side"], row["name"]), row)
    name_w = min(170.0, w * 0.32)
    for side in DR.SIDES:
        col = side_color(side)
        p.setFont(sf); p.setPen(muted)
        head = f"{tl('report.side.' + side).upper()}  ·  {tl('report.dealt')} {_n(rep['team_dealt'][side])}"
        p.drawText(QRectF(x0, y, w, 22), int(Qt.AlignmentFlag.AlignVCenter), head)
        y += 26
        for name, val, share in DR.bars(rep, side):
            un = name == ""
            p.setFont(f); p.setPen(muted if un else text)
            label = tl("report.unattributed") if un else name
            row = rows_by_name.get((side, name)) if not un else None
            if row and row.get("ko"):
                label += "  ✖"
            p.drawText(QRectF(x0, y, name_w - 6, ROW_H - 4), int(Qt.AlignmentFlag.AlignVCenter),
                       p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(name_w - 6)))
            bx, bwid = x0 + name_w, w - name_w - 74
            track = QColor(theme.TEXT_MUTED); track.setAlpha(30)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(track)
            p.drawRoundedRect(QRectF(bx, y + 6, bwid, ROW_H - 14), 4, 4)
            if share > 0:
                c = QColor(col); c.setAlpha(110 if un else 230)
                if un:
                    p.setPen(QPen(col, 1, Qt.PenStyle.DashLine)); p.setBrush(c)
                else:
                    p.setPen(Qt.PenStyle.NoPen); p.setBrush(c)
                p.drawRoundedRect(QRectF(bx, y + 6, max(4.0, bwid * share), ROW_H - 14), 4, 4)
            p.setPen(text)
            p.drawText(QRectF(bx + bwid + 6, y, 68, ROW_H - 4),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), _n(val))
            y += ROW_H
        y += 6


def render_image(report: dict | None, width: int = CARD_W, scale: float = 2.0, font: QFont | None = None) -> QImage:
    """The card as an ARGB image (transparent corners) at `scale` x for a crisp PNG."""
    h = card_height(report)
    img = QImage(int(width * scale), int(h * scale), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(scale)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    paint_card(p, QRectF(0, 0, width, h), report, font or QApplication.font())
    p.end()
    return img


def default_png_name(report: dict | None) -> str:
    import time as _t
    ts = (report or {}).get("started") or _t.time()
    return "erebus_duel_" + _t.strftime("%Y%m%d_%H%M%S", _t.localtime(float(ts))) + ".png"


class DuelReportPanel(QWidget):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setObjectName("Bare")
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        self.card = DuelReportCard()
        lay.addWidget(self.card)
        from src.ui.widgets.common import FlowLayout, button
        row = QWidget(); row.setObjectName("Bare")
        flow = FlowLayout(row, hspacing=8, vspacing=8); flow.setContentsMargins(0, 0, 0, 0)
        self.export_btn = button(t("report.export_png"), "download")
        self.copy_img_btn = button(t("report.copy_image"), "copy")
        self.copy_txt_btn = button(t("report.copy_text"), "copy")
        self.note = QLabel(""); self.note.setObjectName("Muted"); self.note.setWordWrap(True)
        for b in (self.export_btn, self.copy_img_btn, self.copy_txt_btn):
            flow.addWidget(b)
        lay.addWidget(row)
        hint = QLabel(tl("report.hint")); hint.setObjectName("Hint"); hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addWidget(self.note)
        self.export_btn.clicked.connect(lambda _=False: self.export_png())
        self.copy_img_btn.clicked.connect(lambda _=False: self.copy_image())
        self.copy_txt_btn.clicked.connect(lambda _=False: self.copy_text())
        if hasattr(ctl, "duel_report"):
            ctl.duel_report.connect(self.set_report)
        self.set_report(ctl.last_duel_report() if hasattr(ctl, "last_duel_report") else None)

    def set_report(self, rep):
        self.card.set_report(rep)
        for b in (self.export_btn, self.copy_img_btn, self.copy_txt_btn):
            b.setEnabled(bool(rep))
        self.note.setText("")

    def image(self) -> QImage:
        return render_image(self.card.report, font=self.font())

    def save_png(self, path: str) -> bool:
        ok = bool(self.card.report) and self.image().save(path, "PNG")
        self.note.setText(str(t("report.saved", path=path)) if ok else tl("report.save_failed"))
        return ok

    def export_png(self, path: str | None = None) -> bool:
        if not self.card.report:
            return False
        if path is None:
            path, _f = QFileDialog.getSaveFileName(self, tl("report.export_png"), default_png_name(self.card.report),
                                                   "PNG (*.png)")
            if not path:
                return False
        return self.save_png(path)

    def copy_image(self) -> bool:
        if not self.card.report:
            return False
        QApplication.clipboard().setImage(self.image())
        self.note.setText(tl("report.copied_image"))
        return True

    def copy_text(self) -> bool:
        if not self.card.report:
            return False
        QApplication.clipboard().setText(DR.summary_text(self.card.report, tl))
        self.note.setText(tl("report.copied_text"))
        return True


class DuelReportDialog(QDialog):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tl("report.title"))
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setModal(False)
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 14, 14, 14)
        self.panel = DuelReportPanel(ctl, self)
        lay.addWidget(self.panel)
        self.resize(CARD_W + 28, 200)


class _Popup:
    def __init__(self, ctl, window):
        self.ctl, self.window, self.dialog = ctl, window, None
        ctl.duel_report.connect(self.on_report)

    def on_report(self, rep: dict):
        w = self.window
        if self.ctl.setting("duel_report_popup", True) is False or w is None or not w.isVisible() or w.isMinimized():
            return                                          # the Stats page keeps it anyway
        if self.dialog is None:
            self.dialog = DuelReportDialog(self.ctl, w)
        self.dialog.panel.set_report(rep)
        self.dialog.adjustSize()
        self.dialog.show()


def attach_report_popup(ctl, window) -> _Popup:
    return _Popup(ctl, window)
