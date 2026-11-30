"""选择器：在文本光标旁弹出，按一行直接输入。"""
from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QStyle,
                               QStyledItemDelegate, QVBoxLayout)

from . import theme, winapi as W
from .store import mask_text

# palette 不可用时的兜底配色（浅色·湖青）
_FALLBACK_PALETTE = {
    "primary": "#0D9488", "accent": "#0D9488", "surface": "#FFFFFF",
    "bg": "#F8FAFC", "text": "#0F172A", "muted_text": "#64748B", "border": "#E2E8F0",
}


def _palette(index: int) -> dict:
    try:
        fn = getattr(theme, "palette", None)
        if fn is not None:
            c = fn(index)
            if isinstance(c, dict) and "surface" in c and "border" in c:
                return c
    except Exception:
        pass
    return dict(_FALLBACK_PALETTE)


class _PickerDelegate(QStyledItemDelegate):
    """两行条目：主行「名称」+ 行尾快捷键，副行「正文预览」+ 分组标签。

    名称缺失时主行直接显示正文（替代原先把名称/分组/正文/快捷键拼成一行纯文本的做法）。
    """

    def __init__(self, parent, palette: dict):
        super().__init__(parent)
        self.c = palette

    def sizeHint(self, option, index):
        return index.data(Qt.SizeHintRole) or QSize(0, 46)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = option.rect.adjusted(2, 1, -2, -1)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected or hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(self.c["selected"] if selected else self.c["row_hover"]))
            painter.drawRoundedRect(rect, 8, 8)
        if selected:
            painter.setBrush(QColor(self.c["primary"]))
            painter.drawRoundedRect(QRect(rect.left(), rect.top() + 9, 3,
                                          rect.height() - 18), 2, 2)

        title = index.data(Qt.UserRole + 1) or ""
        preview = index.data(Qt.UserRole + 2) or ""
        hotkey = index.data(Qt.UserRole + 3) or ""
        group = index.data(Qt.UserRole + 4) or ""
        has_name = bool(index.data(Qt.UserRole + 5))

        left = rect.left() + 12
        right = rect.right() - 10
        # 行尾快捷键：小号等宽感徽标，不参与省略计算
        hk_w = 0
        if hotkey:
            f = QFont(option.font)
            f.setPixelSize(11)
            f.setBold(True)
            fm_hk = QFontMetrics(f)
            hk_w = fm_hk.horizontalAdvance(hotkey) + 16
            key_rect = QRect(right - hk_w + 4, rect.center().y() - 10, hk_w - 8, 20)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(self.c["keycap_bg"]))
            painter.drawRoundedRect(key_rect, 5, 5)
            painter.setPen(QColor(self.c["keycap_text"]))
            painter.setFont(f)
            painter.drawText(key_rect, Qt.AlignCenter, hotkey)

        avail = max(60, right - left - hk_w - 8)
        title_font = QFont(option.font)
        title_font.setPixelSize(13)
        title_font.setBold(has_name)
        fm = QFontMetrics(title_font)
        title_color = self.c["selected_text"] if selected else self.c["text"]
        if has_name:
            painter.setFont(title_font)
            painter.setPen(QColor(title_color))
            painter.drawText(QRect(left, rect.top() + 6, avail, 19), Qt.AlignLeft | Qt.AlignVCenter,
                             fm.elidedText(title, Qt.ElideRight, avail))
            sub_font = QFont(option.font)
            sub_font.setPixelSize(11)
            painter.setFont(sub_font)
            sub_color = self.c["selected_text"] if selected else self.c["muted_text"]
            x = left
            sub_w = avail
            if group:
                gfm = QFontMetrics(sub_font)
                g_w = min(avail // 2, gfm.horizontalAdvance(group) + 12)
                g_rect = QRect(left, rect.bottom() - 24, g_w, 16)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(self.c["tag_bg"]))
                painter.drawRoundedRect(g_rect, 4, 4)
                painter.setPen(QColor(self.c["tag_text"]))
                painter.drawText(g_rect.adjusted(5, 0, -4, 0), Qt.AlignLeft | Qt.AlignVCenter,
                                 gfm.elidedText(group, Qt.ElideRight, g_w - 9))
                x = left + g_w + 7
                sub_w = avail - g_w - 7
            if preview:
                painter.setPen(QColor(sub_color))
                painter.drawText(QRect(x, rect.bottom() - 24, max(20, sub_w), 16),
                                 Qt.AlignLeft | Qt.AlignVCenter,
                                 fm.elidedText(preview, Qt.ElideRight, max(20, sub_w)))
        else:
            painter.setFont(title_font)
            painter.setPen(QColor(title_color))
            painter.drawText(QRect(left, rect.top(), avail, rect.height()),
                             Qt.AlignLeft | Qt.AlignVCenter,
                             fm.elidedText(title, Qt.ElideRight, avail))
        painter.restore()


class PickerDialog(QDialog):
    picked = Signal(str)

    def __init__(self, store, theme_index=1, anchor=None, parent=None):
        super().__init__(parent)
        self.store = store
        self._theme_index = theme_index
        self.setObjectName("picker")
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        self.setWindowTitle("选择短语")
        # 先铺 dialog 通用样式，再用 picker 覆盖（QDialog#picker 需要透明背景才能露出圆角卡片）
        self.setStyleSheet(theme.build_stylesheet(theme_index, "dialog")
                           + theme.build_stylesheet(theme_index, "picker")
                           + theme.card_stylesheet(theme_index))
        self.resize(460, 440)
        self._build_ui()
        self._populate()
        self._anchor = anchor
        self._closing = False
        self._shown_once = False

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 圆角卡片容器（样式兜底，theme 有覆盖时以 theme 为准）
        self._card = QFrame()
        self._card.setObjectName("pickerCard")
        root.addWidget(self._card)
        c = _palette(self._theme_index)
        if "pickerCard" not in self.styleSheet():
            self._card.setStyleSheet(
                "QFrame#pickerCard { background: %s; border: 1px solid %s; border-radius: 12px; }"
                % (c.get("surface", "#FFFFFF"), c.get("border", "#E2E8F0")))

        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("插入短语")
        title.setObjectName("pickerTitle")
        head.addWidget(title)
        head.addStretch(1)
        hint = QLabel("Enter 插入 · Esc 关闭")
        hint.setObjectName("pickerHint")
        head.addWidget(hint)
        layout.addLayout(head)

        self.search = QLineEdit()
        self.search.setObjectName("pickerSearch")
        self.search.setPlaceholderText("搜索名称、缩写、拼音首字母或内容")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(38)
        self.search.textChanged.connect(self._populate)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setObjectName("pickerList")
        self.list.setIconSize(QSize(0, 0))
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(_PickerDelegate(self.list, _palette(self._theme_index)))
        self.list.itemActivated.connect(self._on_item)
        self.list.itemClicked.connect(self._on_item)
        layout.addWidget(self.list, 1)
        foot = QLabel("点击一行即可插入到当前光标位置")
        foot.setObjectName("hint")
        foot.setWordWrap(True)
        layout.addWidget(foot)

    def _populate(self):
        keyword = self.search.text()
        items = [p for p in self.store.search(keyword) if p["enabled"]]
        recent_first = bool(self.store.settings.get("pickerRecentFirst", True))
        if recent_first:
            items.sort(key=lambda p: -int(p.get("lastUsed") or 0))
        hide_text = bool(self.store.settings.get("hidePhraseText", True))
        self.list.clear()
        self._hide_text = hide_text
        for phrase in items:
            if hide_text:
                text = mask_text(phrase["text"])
            else:
                text = phrase["text"].replace("\r\n", " / ").replace("\n", " / ")
            item = QListWidgetItem()
            item.setData(Qt.UserRole, phrase["id"])
            # 自绘所需数据：主行名称、副行预览、行尾快捷键、分组标签
            item.setData(Qt.UserRole + 1, phrase["name"] or text)
            item.setData(Qt.UserRole + 2, text if phrase["name"] else "")
            item.setData(Qt.UserRole + 3, self.hotkey_text(phrase))
            item.setData(Qt.UserRole + 4, phrase.get("group") or "")
            item.setData(Qt.UserRole + 5, bool(phrase["name"]))
            item.setToolTip("内容已隐藏" if hide_text else phrase["text"])
            item.setSizeHint(QSize(0, 46 if phrase["name"] else 40))
            self.list.addItem(item)
        self.list.setCurrentRow(0) if self.list.count() else self.list.addItem(
            self._empty_item("没有匹配的短语"))
        self.list.setFocus()

    def _empty_item(self, text):
        item = QListWidgetItem(text)
        item.setFlags(Qt.NoItemFlags)
        item.setTextAlignment(Qt.AlignCenter)
        item.setSizeHint(QSize(0, 48))
        return item

    @staticmethod
    def hotkey_text(phrase):
        """把快捷键转换成可读文本，例如 Ctrl+Alt+A（行尾徽标）。"""
        return W.hotkey_text(int(phrase.get("hotkeyMods") or 0), int(phrase.get("hotkeyVk") or 0))

    def _on_item(self, item):
        if item is None:
            return
        phrase_id = item.data(Qt.UserRole)
        if not phrase_id:
            return
        for phrase in self.store.phrases:
            if phrase["id"] == phrase_id:
                self.picked.emit(phrase["text"])
                self.store.touch(phrase_id)
                self.close()
                return

    def showEvent(self, event):
        super().showEvent(event)
        if not self._shown_once:
            self._shown_once = True
            # 首次显示后控件才拿到真实宽度与样式字体，重新排版一次避免行尾被截断
            self._populate()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._on_item(self.list.currentItem())
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        # 列表为空时鼠标滚轮也能滚动
        self.list.setFocus()
        super().wheelEvent(event)

    def show_at(self):
        screen = QGuiApplication.primaryScreen()
        if self._anchor:
            x, y, valid = self._anchor
            # anchor 来自 Win32（caret_screen_rect），单位是物理像素：不能直接当
            # Qt 逻辑坐标用。先按各屏 devicePixelRatio 把 logicalGeometry 还原成
            # 物理几何做包含测试，命中后再把 anchor 除以该屏 devicePixelRatio 换算
            # 成逻辑坐标，最后 clamp 到该屏 availableGeometry（逻辑坐标）。
            for scr in QGuiApplication.screens():
                dpr = scr.devicePixelRatio()
                geo = scr.geometry()
                left, top = geo.x() * dpr, geo.y() * dpr
                if left <= x < left + geo.width() * dpr and top <= y < top + geo.height() * dpr:
                    screen = scr
                    x, y = x / dpr, y / dpr
                    break
        else:
            x, y, valid = 0, 0, False
        geo = screen.availableGeometry()
        x = max(geo.left() + 4, min(int(x), geo.right() - self.width() - 4))
        y = max(geo.top() + 4, min(int(y), geo.bottom() - self.height() - 4))
        self.move(int(x), int(y))
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus()
