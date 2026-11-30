"""设置 / 选项对话框。

版式（v2）：
    左侧分类导航（常规 / 快捷键 / 速搜 / 数据与隐私）
    右侧当前分类的设置项：每项一行，标签 + 控件 + 一句说明，行间用引导线分隔
    底部固定操作栏（确定 / 取消），不随内容滚动
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QStackedWidget, QVBoxLayout,
                               QWidget)

from . import theme, winapi as W
from .hotkeyedit import HotkeyEdit
from .version import __version__

_NAV_KEYS = ("general", "hotkeys", "launcher", "data")


class SettingsDialog(QDialog):
    def __init__(self, store, theme_index=1, parent=None, app_index=None, file_index=None):
        super().__init__(parent)
        self.store = store
        self.settings = dict(store.settings)
        self.app_index = app_index
        self.file_index = file_index
        self._theme_index = theme_index
        self.setWindowTitle("设置")
        self.setStyleSheet(theme.build_stylesheet(theme_index, "dialog")
                           + theme.build_stylesheet(theme_index, "picker"))
        self.setMinimumWidth(720)
        self.setMinimumHeight(560)
        self.resize(820, 680)
        self._build_ui()

    # ------------------------------------------------------------------ ui
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_nav())
        body.addWidget(self._build_pages(), 1)
        root.addLayout(body, 1)
        root.addWidget(self._build_footer())

    def _build_nav(self):
        nav = QWidget()
        nav.setObjectName("settingsNav")
        nav.setFixedWidth(196)
        lay = QVBoxLayout(nav)
        lay.setContentsMargins(14, 18, 14, 16)
        lay.setSpacing(4)

        title = QLabel("设置")
        title.setObjectName("dialogTitle")
        lay.addWidget(title)
        sub = QLabel("改动在点击「保存」后生效")
        sub.setObjectName("dialogSubtitle")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        lay.addSpacing(14)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._pages_index = {}
        entries = (("general", "常规"), ("hotkeys", "快捷键"),
                   ("launcher", "速搜"), ("data", "数据与隐私"))
        for i, (key, text) in enumerate(entries):
            btn = QPushButton(text)
            btn.setObjectName("settingsNavItem")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(36)
            btn.setProperty("navKey", key)
            btn.clicked.connect(lambda _checked=False, idx=i: self._show_page(idx))
            if i == 0:
                btn.setChecked(True)
            self._nav_group.addButton(btn)
            self._pages_index[key] = i
            lay.addWidget(btn)
        lay.addStretch(1)

        v = QLabel("v%s · 数据仅保存在本机" % __version__)
        v.setObjectName("hint")
        v.setWordWrap(True)
        lay.addWidget(v)
        self._nav = nav
        return nav

    def _build_pages(self):
        host = QWidget()
        host.setObjectName("settingsHost")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.stack = QStackedWidget()
        self.stack.setObjectName("settingsStack")
        self.stack.addWidget(self._page_general())
        self.stack.addWidget(self._page_hotkeys())
        self.stack.addWidget(self._page_launcher())
        self.stack.addWidget(self._page_data())
        lay.addWidget(self.stack, 1)
        return host

    def _page(self, title, desc):
        page = QWidget()
        page.setObjectName("settingsPage")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QWidget()
        head.setObjectName("settingsHead")
        hl = QVBoxLayout(head)
        hl.setContentsMargins(24, 16, 24, 14)
        hl.setSpacing(3)
        t = QLabel(title)
        t.setObjectName("pageHeading")
        d = QLabel(desc)
        d.setObjectName("hint")
        d.setWordWrap(True)
        hl.addWidget(t)
        hl.addWidget(d)
        outer.addWidget(head)

        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("settingsBody")
        box = QVBoxLayout(inner)
        box.setContentsMargins(24, 18, 24, 18)
        box.setSpacing(0)
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)
        page.box = box
        return page

    def _divider(self):
        line = QFrame()
        line.setObjectName("hairline")
        line.setFrameShape(QFrame.HLine)
        line.setFixedHeight(1)
        return line

    def _group(self, box, text):
        if text:
            lbl = QLabel(text)
            lbl.setObjectName("sectionLabel")
            box.addWidget(lbl)
            box.addSpacing(6)

    def _row(self, box, label, widget, hint=None, last=False):
        row = QWidget()
        row.setObjectName("settingRow")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 10, 0, 10)
        rl.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(2)
        name = QLabel(label)
        name.setObjectName("settingName")
        left.addWidget(name)
        if hint:
            h = QLabel(hint)
            h.setObjectName("hint")
            h.setWordWrap(True)
            h.setMaximumWidth(300)
            left.addWidget(h)
        rl.addLayout(left, 0)
        rl.addStretch(1)
        if widget is not None:
            rl.addWidget(widget, 0, Qt.AlignTop)
        if last:
            row.setStyleSheet("QWidget#settingRow { border-bottom: none; }")
        box.addWidget(row)
        return row

    def _page_general(self):
        page = self._page("常规", "启动方式、外观与自动输入的实现方式。")
        box = page.box
        self.chk_startup = QCheckBox("")
        self.chk_startup.setChecked(bool(self.settings.get("startWithWindows", False)))
        self._row(box, "开机自动启动", self.chk_startup,
                  "登录 Windows 后自动在托盘运行。")
        self.chk_tray = QCheckBox("")
        self.chk_tray.setChecked(bool(self.settings.get("startMinimized", False)))
        self._row(box, "启动时最小化到托盘", self.chk_tray,
                  "不弹出主窗口，从托盘图标或热键打开。")

        box.addSpacing(14)
        self._group(box, "外 观")
        self.cmb_theme = QComboBox()
        self.cmb_theme.addItems(["暖纸 · 浅色", "湖青 · 浅色", "深色"])
        self.cmb_theme.setFixedWidth(200)
        ui_theme = int(self.settings.get("uiTheme", 1))
        self.cmb_theme.setCurrentIndex(min(2, max(0, ui_theme)))
        self._row(box, "主题", self.cmb_theme, "三套主题只换配色与文字，结构一致。")

        self.chk_groups = QCheckBox("")
        self.chk_groups.setChecked(bool(self.settings.get("groupSidebar", False)))
        self._row(box, "显示分组侧栏", self.chk_groups,
                  "默认收起：主窗口左侧不再常驻分组列表。"
                  "点导航条「分组」、按 Ctrl+G 或使用「查看 → 分组侧栏」可随时展开。",
                  last=True)
        box.addSpacing(18)
        box.addWidget(self._divider())
        box.addSpacing(14)
        self._group(box, "输 入")

        self.cmb_input = QComboBox()
        self.cmb_input.addItems(["逐字输入", "剪贴板粘贴", "自动（长文本用粘贴）"])
        self.cmb_input.setFixedWidth(200)
        self.cmb_input.setCurrentIndex(min(2, max(0, int(self.settings.get("inputMode", 2)))))
        self._row(box, "输入方式", self.cmb_input,
                  "粘贴更快，输入完成后会自动还原剪贴板原内容；自动模式只在文本较长时粘贴。",
                  last=True)
        box.addStretch(1)
        return page

    def _page_hotkeys(self):
        page = self._page("快捷键", "全局快捷键在任何窗口都可用；短语自身的快捷键在「短语库」里设置。")
        box = page.box
        self.ed_picker_key = HotkeyEdit(int(self.settings.get("pickerMods", 0)),
                                        int(self.settings.get("pickerVk", 0)),
                                        allow_empty=False)
        self._row(box, "打开选择器", self.ed_picker_key,
                  "选择器出现在文本光标旁，回车插入，Esc 关闭。")
        self.ed_show_key = HotkeyEdit(int(self.settings.get("showMods", 0)),
                                      int(self.settings.get("showVk", 0)))
        self._row(box, "显示/隐藏主窗口", self.ed_show_key,
                  "留空则只能从托盘图标打开主窗口。")
        self.ed_launcher_key = HotkeyEdit(int(self.settings.get("launcherMods", 0)),
                                          int(self.settings.get("launcherVk", 0)))
        self._row(box, "打开速搜", self.ed_launcher_key,
                  "一个搜索框同时找应用与文件，回车用系统默认方式打开。", last=True)

        box.addSpacing(14)
        self._group(box, "选 择 器")
        self.chk_recent = QCheckBox("")
        self.chk_recent.setChecked(bool(self.settings.get("pickerRecentFirst", True)))
        self._row(box, "最近使用的排在前面", self.chk_recent,
                  "关闭后按短语库中的顺序排列。", last=True)
        box.addStretch(1)
        return page

    def _page_launcher(self):
        page = self._page("速搜", "索引只读取文件名与元数据，不读取文件内容，也不联网。")
        box = page.box
        self.chk_noise = QCheckBox("")
        self.chk_noise.setChecked(bool(self.settings.get("launcherIncludeNoise", False)))
        self._row(box, "应用索引包含卸载、帮助等系统项", self.chk_noise,
                  "默认只索引常用应用，避免结果里混入系统组件。")
        self.chk_network = QCheckBox("")
        self.chk_network.setChecked(bool(self.settings.get("fileSearchNetwork", False)))
        self._row(box, "索引包含网络盘", self.chk_network,
                  "映射的网络共享也能搜到，但扫描与更新会明显变慢。", last=True)

        box.addSpacing(14)
        self._group(box, "搜 索 目 录")
        roots_card = QFrame()
        roots_card.setObjectName("formCard")
        rc = QVBoxLayout(roots_card)
        rc.setContentsMargins(14, 12, 14, 12)
        rc.setSpacing(8)
        self.ed_search_roots = QLineEdit(
            ";".join(str(p) for p in (self.settings.get("fileSearchRoots") or [])))
        self.ed_search_roots.setPlaceholderText("留空：扫描全部本地固定盘（C:、D: 等）")
        self.ed_search_roots.setFixedHeight(34)
        rc.addWidget(self.ed_search_roots)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_add_root = QPushButton("添加目录…")
        self.btn_add_root.setAutoDefault(False)
        self.btn_add_root.clicked.connect(self._add_root)
        self.btn_rebuild_files = QPushButton("重建文件索引")
        self.btn_rebuild_files.setAutoDefault(False)
        self.btn_rebuild_files.clicked.connect(self._rebuild_file_index)
        row.addWidget(self.btn_add_root)
        row.addWidget(self.btn_rebuild_files)
        row.addStretch(1)
        rc.addLayout(row)
        tip = QLabel("留空时先索引常用目录，其余磁盘在后台分批补全；系统缓存、AppData、"
                     "node_modules 等目录会自动跳过。多个目录用英文分号分隔。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        rc.addWidget(tip)
        box.addWidget(roots_card)

        box.addSpacing(14)
        self._group(box, "索 引 维 护")
        tools_row = QHBoxLayout()
        tools_row.setSpacing(8)
        self.btn_rebuild = QPushButton("重建应用索引")
        self.btn_rebuild.setAutoDefault(False)
        self.btn_rebuild.clicked.connect(self._rebuild_index)
        self.btn_hidden = QPushButton("管理隐藏项")
        self.btn_hidden.setAutoDefault(False)
        self.btn_hidden.clicked.connect(self._manage_hidden)
        self.btn_clear_history = QPushButton("清除搜索历史")
        self.btn_clear_history.setAutoDefault(False)
        self.btn_clear_history.clicked.connect(self._clear_history)
        for b in (self.btn_rebuild, self.btn_hidden, self.btn_clear_history):
            tools_row.addWidget(b)
        tools_row.addStretch(1)
        count = len(self.store.settings.get("launcherHistory") or [])
        self.lbl_history_count = QLabel("历史 %d 条" % count if count else "暂无历史记录")
        self.lbl_history_count.setObjectName("hint")
        tools_row.addWidget(self.lbl_history_count)
        box.addLayout(tools_row)
        box.addStretch(1)
        return page

    def _page_data(self):
        page = self._page("数据与隐私", "短语只保存在本机，并按当前 Windows 账户加密。")
        box = page.box
        rows = (
            ("数据文件位置", "短语、设置与索引都存放在程序目录，随安装目录一起备份或迁移。"),
            ("加密方式", "使用当前 Windows 账户凭据加密；换账户后无法解密，"
                        "程序会原样保留旧文件并以空列表启动。"),
            ("导出的备份", "「导出」生成的 JSON 是明文，可能包含个人信息，请存放在只有你能访问的位置。"),
            ("不联网", "程序不会上传任何短语、索引或使用记录。"),
        )
        for i, (name, desc) in enumerate(rows):
            row = QWidget()
            row.setObjectName("settingRow")
            rl = QVBoxLayout(row)
            rl.setContentsMargins(0, 10, 0, 10)
            rl.setSpacing(2)
            n = QLabel(name)
            n.setObjectName("settingName")
            d = QLabel(desc)
            d.setObjectName("hint")
            d.setWordWrap(True)
            rl.addWidget(n)
            rl.addWidget(d)
            if i == len(rows) - 1:
                row.setStyleSheet("QWidget#settingRow { border-bottom: none; }")
            box.addWidget(row)
        box.addStretch(1)
        return page

    def _build_footer(self):
        footer = QWidget()
        footer.setObjectName("settingsFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(24, 12, 24, 14)
        fl.setSpacing(10)
        note = QLabel("快捷键冲突会在保存时提示。")
        note.setObjectName("hint")
        fl.addWidget(note)
        fl.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("保存")
        self.btn_ok.setObjectName("primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self._accept)
        fl.addWidget(self.btn_cancel)
        fl.addWidget(self.btn_ok)
        return footer

    def _show_page(self, index):
        index = max(0, min(len(_NAV_KEYS) - 1, index))
        self.stack.setCurrentIndex(index)
        for btn in self._nav_group.buttons():
            btn.setChecked(btn.property("navKey") == _NAV_KEYS[index])

    # --------------------------------------------------------------- 动作
    def _clear_history(self):
        count = len(self.store.settings.get("launcherHistory") or [])
        if not count:
            QMessageBox.information(self, "速搜", "目前没有搜索历史。")
            return
        answer = QMessageBox.question(
            self, "清除搜索历史",
            "确定清除全部 %d 条搜索历史吗？\n下次打开速搜后生效。" % count,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self.settings["launcherHistory"] = []
        self.store.settings["launcherHistory"] = []
        self.store.schedule_save()
        self.lbl_history_count.setText("暂无历史记录")

    def _rebuild_index(self):
        if self.app_index is None:
            QMessageBox.information(self, "速搜", "应用索引暂不可用。")
            return
        self.app_index.start_scan(self.chk_noise.isChecked())
        QMessageBox.information(self, "速搜", "已在后台重建应用索引，完成后重新打开速搜即可看到结果。")

    def _manage_hidden(self):
        if self.app_index is None or self.file_index is None:
            QMessageBox.information(self, "速搜", "索引暂不可用。")
            return
        from .launcher import HiddenItemsDialog
        HiddenItemsDialog(self.app_index, self.file_index, self._theme_index, self).exec()

    def _roots_from_editor(self):
        roots = []
        for part in self.ed_search_roots.text().split(";"):
            path = os.path.normpath(os.path.expanduser(part.strip())) if part.strip() else ""
            if path and os.path.isdir(path) and path not in roots:
                roots.append(path)
        return roots

    def _add_root(self):
        path = QFileDialog.getExistingDirectory(self, "添加搜索目录")
        if not path:
            return
        roots = self._roots_from_editor()
        if path not in roots:
            roots.append(path)
        self.ed_search_roots.setText(";".join(roots))

    def _rebuild_file_index(self):
        if self.file_index is None:
            QMessageBox.information(self, "速搜", "文件索引暂不可用。")
            return
        self.file_index.set_roots(self._roots_from_editor(),
                                  include_network=self.chk_network.isChecked())
        self.file_index.rebuild()
        QMessageBox.information(self, "速搜",
                                "已在后台重建文件索引，完成后重新打开速搜即可看到结果。")

    def _accept(self):
        pm, pv = self.ed_picker_key.hotkey()
        sm, sv = self.ed_show_key.hotkey()
        lm, lv = self.ed_launcher_key.hotkey()
        if not pv:
            self._show_page(self._pages_index["hotkeys"])
            QMessageBox.warning(self, "设置", "请为「打开选择器」设置快捷键。")
            self.ed_picker_key.setFocus()
            return
        pairs = [(pm, pv, "打开选择器", self.ed_picker_key),
                 (sm, sv, "显示/隐藏主窗口", self.ed_show_key),
                 (lm, lv, "打开速搜", self.ed_launcher_key)]
        for i in range(len(pairs)):
            for j in range(i + 1, len(pairs)):
                if pairs[i][1] and pairs[j][1] and pairs[i][0] == pairs[j][0] \
                        and pairs[i][1] == pairs[j][1]:
                    self._show_page(self._pages_index["hotkeys"])
                    pairs[j][3].setFocus()
                    QMessageBox.warning(self, "设置", "各命令的快捷键不能相同。")
                    return
        self.settings["pickerMods"] = pm
        self.settings["pickerVk"] = pv
        self.settings["showMods"] = sm
        self.settings["showVk"] = sv
        self.settings["launcherMods"] = lm
        self.settings["launcherVk"] = lv
        self.settings["launcherIncludeNoise"] = self.chk_noise.isChecked()
        self.settings["fileSearchRoots"] = self._roots_from_editor()
        self.settings["fileSearchNetwork"] = self.chk_network.isChecked()
        self.settings["pickerRecentFirst"] = self.chk_recent.isChecked()
        self.settings["startWithWindows"] = self.chk_startup.isChecked()
        self.settings["startMinimized"] = self.chk_tray.isChecked()
        self.settings["uiTheme"] = self.cmb_theme.currentIndex()
        self.settings["groupSidebar"] = self.chk_groups.isChecked()
        self.settings["inputMode"] = self.cmb_input.currentIndex()
        self.accept()
