"""添加 / 修改短语对话框。

版式（v2）：
    标题 + 一句话说明
    卡片一 · 基本信息：名称 / 缩写 / 分组 / 快捷键（标签在左，控件在右，行间有引导线）
    卡片二 · 正文：内容编辑区占满剩余高度，动态字段与宏的提示收在下方
    底部 · 启用开关 + 错误提示（就近显示）+ 取消 / 保存
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from . import theme
from .hotkeyedit import HotkeyEdit
from .store import new_phrase

MAX_TEXT = 100000

# 全局命令热键（存于 store.settings），与短语热键互斥
_GLOBAL_HOTKEYS = (("pickerMods", "pickerVk", "打开选择器"),
                   ("showMods", "showVk", "显示/隐藏主窗口"),
                   ("launcherMods", "launcherVk", "打开速搜"))

# palette 不可用时的兜底配色（浅色·湖青）
_FALLBACK_PALETTE = {
    "text": "#10232A", "muted_text": "#5B7175", "danger": "#B42318",
    "primary": "#0E8C82",
}


def _palette(index: int) -> dict:
    try:
        fn = getattr(theme, "palette", None)
        if fn is not None:
            c = fn(index)
            if isinstance(c, dict) and "text" in c and "danger" in c:
                return c
    except Exception:
        pass
    return dict(_FALLBACK_PALETTE)


class PhraseDialog(QDialog):
    def __init__(self, store, phrase=None, parent=None, theme_index=1):
        super().__init__(parent)
        self.store = store
        self.editing = phrase
        self.setWindowTitle("修改短语" if phrase else "添加短语")
        self.setStyleSheet(theme.build_stylesheet(theme_index, "dialog"))
        self.setMinimumWidth(600)
        self.setMinimumHeight(620)
        self.resize(660, 780)
        c = _palette(theme_index)
        self._c = c

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(14)

        head = QVBoxLayout()
        head.setSpacing(4)
        self.lbl_title = QLabel("修改短语" if phrase else "新建短语")
        self.lbl_title.setObjectName("dialogTitle")
        subtitle = QLabel("填好名称与正文即可使用；设置快捷键后可在任意窗口一键输入。")
        subtitle.setObjectName("dialogSubtitle")
        subtitle.setWordWrap(True)
        head.addWidget(self.lbl_title)
        head.addWidget(subtitle)
        layout.addLayout(head)

        # ---- 基本信息卡片 ----
        card = QFrame()
        card.setObjectName("formCard")
        grid = QGridLayout(card)
        grid.setContentsMargins(18, 6, 18, 6)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(0)
        grid.setColumnMinimumWidth(0, 64)
        grid.setColumnStretch(1, 1)

        self.ed_name = QLineEdit(phrase["name"] if phrase else "")
        self.ed_name.setPlaceholderText("例如：客户回访开场")
        self.ed_name.setFixedHeight(34)

        self.ed_alias = QLineEdit(phrase.get("alias") or "" if phrase else "")
        self.ed_alias.setPlaceholderText("可选，例如 wx；在选择器里输入即可命中")
        self.ed_alias.setFixedHeight(34)

        self.ed_group = QComboBox()
        self.ed_group.setEditable(True)
        self.ed_group.setFixedHeight(34)
        self.ed_group.addItem("未分组", "")
        for group in self.store.groups():
            self.ed_group.addItem(group)
        group = (phrase.get("group") or "") if phrase else ""
        if group:
            self.ed_group.setCurrentText(group)
        else:
            self.ed_group.setCurrentIndex(0)
        if self.ed_group.lineEdit() is not None:
            self.ed_group.lineEdit().setPlaceholderText("可选，例如 工作 / 客服")

        self.ed_key = HotkeyEdit(phrase["hotkeyMods"] if phrase else 0,
                                 phrase["hotkeyVk"] if phrase else 0)

        rows = (("名称", self.ed_name), ("缩写", self.ed_alias),
                ("分组", self.ed_group), ("快捷键", self.ed_key))
        for i, (label, widget) in enumerate(rows):
            row = QWidget()
            row.setObjectName("fieldRow")
            row.setFixedHeight(48)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 6, 0, 6)
            rl.setSpacing(10)
            lbl = QLabel(label)
            lbl.setObjectName("fieldLabel")
            lbl.setFixedWidth(60)
            lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            rl.addWidget(lbl, 0)
            rl.addWidget(widget, 1)
            if i == len(rows) - 1:
                row.setStyleSheet("QWidget#fieldRow { border-bottom: none; }")
            grid.addWidget(row, i, 0, 1, 2)
        layout.addWidget(card)

        hint = QLabel("按下一个字母、数字或功能键即可快速输入该短语，可加 Ctrl、Alt 或 Shift；留空则只用选择器。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addSpacing(2)

        # ---- 正文卡片 ----
        lbl_text = QLabel("正文")
        lbl_text.setObjectName("sectionLabel")
        layout.addWidget(lbl_text)
        self.ed_text = QPlainTextEdit(phrase["text"] if phrase else "")
        self.ed_text.setObjectName("phraseTextEdit")
        self.ed_text.setPlaceholderText("输入要自动输入的文字。可以是一行，也可以是多行；回车换行，空行会被保留。")
        self.ed_text.setTabChangesFocus(False)
        self.ed_text.setMinimumHeight(180)
        layout.addWidget(self.ed_text, 1)

        tip = QLabel("动态内容 {date} {time} {datetime} {clipboard} {uuid}"
                     " · 宏 {wait:500} {key:Tab} {ctrl+enter}"
                     " · 需要原样花括号时写 {{ 或 }}")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        # ---- 底部 ----
        self.chk_enabled = QCheckBox("启用此短语")
        self.chk_enabled.setChecked(phrase["enabled"] if phrase else True)

        self.lbl_error = QLabel("")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setStyleSheet(
            "QLabel { color: %s; background: transparent; font-size: 12px; }"
            % c.get("danger", "#B42318"))
        self.lbl_error.setVisible(False)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addWidget(self.chk_enabled)
        foot.addStretch(1)
        foot.addWidget(self.lbl_error)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setMinimumHeight(34)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("保存" if phrase else "添加")
        self.btn_ok.setObjectName("primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.setMinimumSize(96, 34)
        self.btn_ok.clicked.connect(self._on_accept)
        foot.addWidget(self.btn_cancel)
        foot.addWidget(self.btn_ok)
        layout.addLayout(foot)

        self.ed_name.textChanged.connect(self._hide_error)
        self.ed_text.textChanged.connect(self._hide_error)
        self.ed_group.currentTextChanged.connect(self._hide_error)
        self.ed_key.hotkeyChanged.connect(self._hide_error)

        if phrase is None:
            self.ed_name.setFocus()

    def _hide_error(self, *_args):
        self.lbl_error.setVisible(False)

    def _group_value(self):
        """首项「未分组」对应的值是空串，其余取当前文本。"""
        if self.ed_group.currentIndex() == 0:
            return str(self.ed_group.itemData(0) or "")
        return self.ed_group.currentText().strip()

    def _conflicting_global_hotkey(self, mods, vk):
        settings = self.store.settings or {}
        for mods_key, vk_key, label in _GLOBAL_HOTKEYS:
            if int(settings.get(vk_key) or 0) != vk:
                continue
            if int(settings.get(mods_key) or 0) & 0x0F == mods & 0x0F:
                return label
        return None

    def _set_error(self, message, focus=None):
        self.lbl_error.setText("⚠ " + message)
        self.lbl_error.setVisible(True)
        if focus is not None:
            focus.setFocus()

    def _on_accept(self):
        self.lbl_error.setVisible(False)
        text = self.ed_text.toPlainText()
        if not text.strip():
            self._set_error("请输入要输入的文字。", self.ed_text)
            return
        if len(text) > MAX_TEXT:
            self._set_error("文字太长，请保持在 100,000 个字符以内。")
            return
        mods, vk = self.ed_key.hotkey()
        exclude = self.editing["id"] if self.editing else None
        if vk:
            owner = self.store.hotkey_owner(mods, vk, exclude_id=exclude)
            if owner is not None:
                self._set_error("该快捷键已被其他短语使用。", self.ed_key)
                return
            label = self._conflicting_global_hotkey(mods, vk)
            if label:
                self._set_error("该快捷键与全局「%s」热键冲突，请换一个。" % label, self.ed_key)
                return
        existing = self.store.find_by_text(text)
        if existing is not None and (not self.editing or existing["id"] != self.editing["id"]):
            self._set_error("列表中已有相同内容的短语，不允许重复。", self.ed_text)
            return
        self.accept()

    def result_phrase(self):
        mods, vk = self.ed_key.hotkey()
        base = self.editing or new_phrase()
        phrase = dict(base)
        phrase["name"] = self.ed_name.text().strip()
        phrase["alias"] = self.ed_alias.text().strip()
        phrase["group"] = self._group_value()
        phrase["hotkeyMods"] = mods
        phrase["hotkeyVk"] = vk
        phrase["text"] = self.ed_text.toPlainText()
        phrase["enabled"] = self.chk_enabled.isChecked()
        return phrase
