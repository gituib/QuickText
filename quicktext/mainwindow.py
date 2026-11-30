"""主窗口。

信息架构（v2）：
    最左 · 图标导航条（rail）：短语库 / 速搜 / 悬浮面板 —— 全局入口，图标+文字竖排
    左侧 · 分组侧栏（sidebar）：当前视图内的分组筛选，仅短语库需要
    顶部 · 命令栏（topbar）：页面标题与计数 · 搜索 · 显示内容开关 · 更多 · 新建
    主体 · 卡片列表：一屏完成浏览、选择、拖拽排序
    底部 · 状态栏：单行操作反馈与统计（不再重复顶部的计数）

所有对外信号与公开方法保持与 v1 一致，app.py 的接线无需改动。
"""
import re

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QPushButton,
                               QSizePolicy, QTableWidget, QTableWidgetItem, QToolButton,
                               QVBoxLayout, QWidget)

from . import theme, winapi as W
from .store import mask_text
from .version import __version__


def _action(parent, text, slot=None, shortcut=None, checkable=False, checked=False):
    act = QAction(text, parent)
    act.setCheckable(checkable)
    if checkable:
        act.setChecked(checked)
    if shortcut:
        act.setShortcut(QKeySequence(shortcut))
    if slot:
        act.triggered.connect(slot)
    return act


def _icon_button(name, color, size=18, obj="iconBtn", tip="", side=30):
    """统一的图标按钮：线性 svg 图标，正方形，悬停有底色。"""
    btn = QToolButton()
    btn.setObjectName(obj)
    btn.setIcon(QIcon(theme.icon(name, color, size)))
    btn.setIconSize(QSize(size, size))
    btn.setFixedSize(side, side)
    btn.setCursor(Qt.PointingHandCursor)
    if tip:
        btn.setToolTip(tip)
    btn.setAutoRaise(True)
    return btn


class PhraseTable(QTableWidget):
    """支持拖拽调整顺序的短语表格。"""

    orderChanged = Signal(list)

    def __init__(self, rows, cols, parent=None):
        super().__init__(rows, cols, parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDragDropOverwriteMode(False)
        self.setDefaultDropAction(Qt.MoveAction)

    def dropEvent(self, event):
        if not self.dragEnabled():
            event.ignore()
            return
        source = self.currentRow()
        index = self.indexAt(event.position().toPoint())
        target = index.row() if index.isValid() else self.rowCount() - 1
        if source < 0 or target < 0 or source == target:
            event.ignore()
            return
        ids = [self.item(row, 0).data(Qt.UserRole) for row in range(self.rowCount())]
        if source >= len(ids):
            event.ignore()
            return
        moved = ids.pop(source)
        ids.insert(min(target, len(ids)), moved)
        event.accept()
        # 拖放过程中重建表格不安全，等 drop 结束后再刷新
        QTimer.singleShot(0, lambda: self.orderChanged.emit(ids))


class GroupList(QListWidget):
    """侧栏分组列表：真实分组可拖拽排序，「全部短语 / 未分组」等固定项不参与。"""

    orderChanged = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)

    def dropEvent(self, event):
        if not self.dragEnabled():
            event.ignore()
            return
        row = self.currentRow()
        item = self.item(row)
        if item is None or not item.data(Qt.UserRole):
            # 拖的是固定项，交给基线处理会打乱顺序，直接取消
            event.ignore()
            return
        super().dropEvent(event)
        names = self.group_order()
        QTimer.singleShot(0, lambda: self.orderChanged.emit(names))

    def group_order(self):
        """按当前视觉顺序返回真实分组名，固定项（全部短语 / 未分组）不参与。"""
        names = []
        for i in range(self.count()):
            value = self.item(i).data(Qt.UserRole)
            if value:
                names.append(str(value))
        return names


class MainWindow(QMainWindow):
    addRequested = Signal()
    editRequested = Signal()
    deleteRequested = Signal()
    importRequested = Signal()
    exportRequested = Signal()
    settingsRequested = Signal()
    optionsRequested = Signal()
    launcherRequested = Signal()
    pauseRequested = Signal()
    floatingPanelRequested = Signal(bool)
    quitRequested = Signal()
    enableRequested = Signal(bool)
    copyRequested = Signal(str)
    reorderRequested = Signal(list)
    groupAddRequested = Signal()
    groupRenameRequested = Signal(str)
    groupDeleteRequested = Signal(str)
    groupOrderRequested = Signal(list)
    phrasesMoveRequested = Signal(list, str)
    privacyChanged = Signal(bool)

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.paused = False
        self._theme_index = int(store.settings.get("uiTheme", 1))
        self.setWindowTitle(W.APP_TITLE)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        icon = W.app_icon_path()
        if icon:
            self.setWindowIcon(QIcon(icon))
        self.resize(1180, 760)
        self.setMinimumSize(900, 560)
        # 搜索/分组输入做短延迟合并，避免每个按键都重建整张表格
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(120)
        self._refresh_timer.timeout.connect(self.refresh)
        self._build_ui()
        self.apply_theme(refresh=False)
        self.refresh()

    # ------------------------------------------------------------------ ui
    def _build_ui(self):
        central = QWidget(self)
        central.setObjectName("central")
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_rail())
        root.addWidget(self._build_sidebar())

        content = QWidget()
        content.setObjectName("content")
        outer = QVBoxLayout(content)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_topbar())
        outer.addWidget(self._build_body(), 1)
        root.addWidget(content, 1)

        self.setCentralWidget(central)
        self.status = self.statusBar()
        self.status.showMessage("就绪")
        self.lbl_stats = QLabel("")
        self.status.addPermanentWidget(self.lbl_stats)
        self._build_menus()
        # 侧栏默认隐藏（设置项 groupSidebar）：状态在菜单建好后再同步一次
        self.set_groups_visible(bool(self.store.settings.get("groupSidebar", False)),
                                persist=False)

    # ------------------------------------------------------------ 图标导航条
    def _build_rail(self):
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(theme.metrics()["rail_w"])
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(0, 14, 0, 14)
        lay.setSpacing(4)
        lay.setAlignment(Qt.AlignHCenter)

        mark = QLabel("速")
        mark.setObjectName("railMark")
        mark.setFixedSize(34, 34)
        mark.setAlignment(Qt.AlignCenter)
        mark.setToolTip(W.APP_TITLE)
        lay.addWidget(mark, 0, Qt.AlignHCenter)
        lay.addSpacing(14)

        p = theme.palette(self._theme_index)
        self.rail_group = QButtonGroup(self)
        self.rail_group.setExclusive(True)

        self.nav_library = self._rail_item("library", "短语库", p["rail_text"], checkable=True)
        self.nav_library.setChecked(True)
        self.nav_library.clicked.connect(self._on_nav_library)
        lay.addWidget(self.nav_library, 0, Qt.AlignHCenter)

        self.nav_launcher = self._rail_item("search", "速搜", p["rail_text"])
        self.nav_launcher.setToolTip("一个搜索框同时找应用与文件")
        self.nav_launcher.clicked.connect(lambda: self.launcherRequested.emit())
        lay.addWidget(self.nav_launcher, 0, Qt.AlignHCenter)

        self.nav_panel = self._rail_item("panel", "悬浮面板", p["rail_text"], checkable=True)
        self.nav_panel.setToolTip("把常用短语钉在屏幕边上")
        self.nav_panel.setChecked(bool(self.store.settings.get("showFloatingPanel", False)))
        self.nav_panel.clicked.connect(
            lambda checked=False: self.floatingPanelRequested.emit(bool(checked)))
        lay.addWidget(self.nav_panel, 0, Qt.AlignHCenter)

        lay.addStretch(1)

        # 分组侧栏的开关：收起时不占宽度，需要时才从导航条展开。
        # 不能做成可勾选按钮：rail_group 是互斥按钮组，勾选状态下再次点击不会取消勾选
        # （Qt 只允许取消 autoExclusive 组内唯一选中项），收起动作会因此永远拿不到 False。
        self.nav_groups = self._rail_item("panel_left", "分组", p["rail_text"])
        self._group_visible = bool(self.store.settings.get("groupSidebar", False))
        self.nav_groups.clicked.connect(
            lambda: self.set_groups_visible(not self.groups_visible()))
        lay.addWidget(self.nav_groups, 0, Qt.AlignHCenter)

        line = QFrame()
        line.setObjectName("railSep")
        line.setFixedSize(28, 1)
        lay.addWidget(line, 0, Qt.AlignHCenter)
        lay.addSpacing(6)

        self.nav_pause = self._rail_item("pause", "暂停", p["rail_text"], checkable=True)
        self.nav_pause.setToolTip("暂停全部快捷键（快捷键输入不会被触发）")
        self.nav_pause.clicked.connect(lambda: self.pauseRequested.emit())
        lay.addWidget(self.nav_pause, 0, Qt.AlignHCenter)

        self.nav_settings = self._rail_item("settings", "设置", p["rail_text"])
        self.nav_settings.setToolTip("快捷键、输入方式与外观")
        self.nav_settings.clicked.connect(lambda: self.settingsRequested.emit())
        lay.addWidget(self.nav_settings, 0, Qt.AlignHCenter)
        return rail
    def _rail_item(self, icon_name, text, color, checkable=False):
        btn = QToolButton()
        btn.setObjectName("railItem")
        btn.setCheckable(checkable)
        btn.setCursor(Qt.PointingHandCursor)
        # 60px 宽：12px 四字（“悬浮面板”48px）两侧各留 6px，避免贴边换行
        btn.setFixedSize(60, 52)
        btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        btn.setIcon(QIcon(theme.icon(icon_name, color, 20)))
        btn.setIconSize(QSize(20, 20))
        btn.setText(text)
        btn.setProperty("railIcon", icon_name)
        self.rail_group.addButton(btn)
        return btn

    def _restyle_rail(self):
        p = theme.palette(self._theme_index)
        for btn in (self.nav_library, self.nav_launcher, self.nav_panel,
                    self.nav_groups, self.nav_pause, self.nav_settings):
            if btn is None:
                continue
            name = btn.property("railIcon")
            active = self._rail_active(btn)
            color = p["rail_active_text"] if active else p["rail_text"]
            btn.setIcon(QIcon(theme.icon(name, color, 20)))

    @staticmethod
    def _rail_active(btn):
        """导航项是否处于高亮态：开关型（分组）看自定义状态，其余看 checked。"""
        if btn.property("toggle") == "true":
            return bool(btn.property("switchedOn"))
        return btn.isChecked()

    # ------------------------------------------------------------ 分组侧栏
    def groups_visible(self):
        return bool(getattr(self, "_group_visible", False))

    def _sync_groups_button(self):
        """分组按钮的高亮由侧栏状态驱动，样式表请自行下发一次。"""
        btn = getattr(self, "nav_groups", None)
        if btn is None:
            return
        btn.setProperty("switchedOn", self.groups_visible())
        btn.setProperty("toggle", "true")
        btn.setToolTip("收起分组侧栏" if self.groups_visible()
                       else "展开分组侧栏，按分组筛选短语")
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        btn.update()
        # _build_rail 阶段后面的导航项还没创建，_restyle_rail 内部已跳过 None
        self._restyle_rail()

    def set_groups_visible(self, visible, persist=True):
        """展开/收起分组侧栏。收起后侧栏宽度归零，列表区域整体左移。"""
        visible = bool(visible)
        if hasattr(self, "sidebar"):
            self.sidebar.setVisible(visible)
        self._group_visible = visible
        if hasattr(self, "nav_groups"):
            self._sync_groups_button()
        if persist and hasattr(self, "store"):
            self.store.settings["groupSidebar"] = visible
            try:
                self.store.save()
            except Exception:
                pass
        if not visible:
            # 收起时不能残留分组筛选，否则列表被看不到的条件过滤
            if self._current_group() is not None and hasattr(self, "group_list"):
                self.group_list.blockSignals(True)
                if self.group_list.count():
                    self.group_list.setCurrentRow(0)
                self.group_list.blockSignals(False)
            self.refresh()
        act = getattr(self, "act_groups", None)
        if act is not None:
            act.blockSignals(True)
            act.setChecked(visible)
            act.blockSignals(False)

    def _build_sidebar(self):
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(theme.metrics()["sidebar_w"])
        self.sidebar = side
        lay = QVBoxLayout(side)
        lay.setContentsMargins(12, 16, 12, 12)
        lay.setSpacing(4)

        head = QHBoxLayout()
        head.setContentsMargins(8, 0, 0, 0)
        head.setSpacing(4)
        label = QLabel("分组")
        label.setObjectName("sidebarTitle")
        head.addWidget(label)
        head.addStretch(1)
        self.btn_group_add = QToolButton()
        self.btn_group_add.setObjectName("sidebarAction")
        self.btn_group_add.setIcon(QIcon(theme.icon("plus", theme.palette(
            self._theme_index)["muted_text"], 15)))
        self.btn_group_add.setIconSize(QSize(15, 15))
        self.btn_group_add.setFixedSize(24, 24)
        self.btn_group_add.setCursor(Qt.PointingHandCursor)
        self.btn_group_add.setToolTip("新建分组")
        self.btn_group_add.clicked.connect(lambda: self.groupAddRequested.emit())
        head.addWidget(self.btn_group_add)
        self.sidebar_head = head
        lay.addLayout(head)
        lay.addSpacing(4)

        self.group_list = GroupList()
        self.group_list.setObjectName("groupList")
        self.group_list.setFrameShape(QFrame.NoFrame)
        self.group_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.group_list.setToolTip("点击按分组筛选；拖动分组名可调整顺序；右键可新建、重命名或删除分组")
        self.group_list.itemSelectionChanged.connect(self.schedule_refresh)
        self.group_list.orderChanged.connect(self.groupOrderRequested.emit)
        self.group_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.group_list.customContextMenuRequested.connect(self._show_group_menu)
        lay.addWidget(self.group_list, 1)

        line = QFrame()
        line.setObjectName("hairline")
        line.setFrameShape(QFrame.HLine)
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addSpacing(2)
        version = QLabel("v%s · 本地存储" % __version__)
        version.setObjectName("versionLabel")
        version.setStyleSheet("color: %s; font-size: 10px;" % theme.palette(
            self._theme_index)["nav_section"])
        lay.addWidget(version)
        return side

    # ------------------------------------------------------------ 顶部命令栏
    def _build_topbar(self):
        bar = QWidget()
        bar.setObjectName("topbar")
        bar.setFixedHeight(theme.metrics()["topbar_h"])
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(22, 0, 20, 0)
        lay.setSpacing(10)

        titles = QVBoxLayout()
        titles.setSpacing(1)
        titles.setContentsMargins(0, 0, 0, 0)
        self.lbl_page_title = QLabel("短语库")
        self.lbl_page_title.setObjectName("pageTitle")
        self.lbl_page_sub = QLabel("共 0 条短语 · 0 条已启用")
        self.lbl_page_sub.setObjectName("pageSubtitle")
        for lbl in (self.lbl_page_title, self.lbl_page_sub):
            lbl.setFixedHeight(17 if lbl is self.lbl_page_title else 15)
        # 副标题含计数，长度会变化，按常见最宽形态预留，避免被搜索框挤成省略
        self.lbl_page_sub.setMinimumWidth(200)
        titles.addStretch(1)
        titles.addWidget(self.lbl_page_title)
        titles.addWidget(self.lbl_page_sub)
        titles.addStretch(1)
        # 标题区固定为文字宽，剩余空间全部给搜索框，避免搜索框被挤窄
        title_host = QWidget()
        title_host.setLayout(titles)
        title_host.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        lay.addWidget(title_host)

        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("搜索名称、缩写、拼音首字母或内容")
        self.search.setClearButtonEnabled(True)
        # 可伸缩：宽窗口 300px，窄窗口收到 160px，避免把右侧按钮挤出边界
        self.search.setMinimumWidth(160)
        self.search.setMaximumWidth(320)
        self.search.setFixedHeight(34)
        self.search.textChanged.connect(self.schedule_refresh)
        lay.addWidget(self.search, 1)

        self.btn_privacy = QPushButton()
        self.btn_privacy.setProperty("kind", "ghost")
        self.btn_privacy.setCursor(Qt.PointingHandCursor)
        self.btn_privacy.setFixedHeight(34)
        self.btn_privacy.setIconSize(QSize(16, 16))
        self.btn_privacy.clicked.connect(self.toggle_text_visibility)
        lay.addWidget(self.btn_privacy)
        self._sync_privacy_button()

        self.btn_more = _icon_button("more", theme.palette(
            self._theme_index)["text_soft"], 18, tip="更多操作", side=34)
        self.btn_more.setPopupMode(QToolButton.InstantPopup)
        self.btn_more.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0; }")
        lay.addWidget(self.btn_more)

        self.btn_add = self._kind_button("新建短语", "primary", self.addRequested, 34)
        self.btn_add.setIcon(QIcon(theme.icon(
            "plus", theme.palette(self._theme_index)["on_primary"], 15, 2.0)))
        self.btn_add.setIconSize(QSize(15, 15))
        self.btn_add.setMinimumWidth(108)
        lay.addWidget(self.btn_add)
        self.topbar = bar
        # 顶部命令栏是白色表面，按钮用中等字重（700 在 12px 中文下偏粗）
        bar.setStyleSheet("QPushButton[kind=\"primary\"] { font-weight: 600; }")
        return bar

    def _build_body(self):
        body = QWidget()
        body.setObjectName("content")
        outer = QVBoxLayout(body)
        outer.setContentsMargins(22, 14, 22, 12)
        outer.setSpacing(10)

        # 筛选行：数量 + 状态分段 + 拖拽提示
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.setContentsMargins(0, 0, 0, 0)
        self.segment = QWidget()
        self.segment.setObjectName("segmentBar")
        seg_lay = QHBoxLayout(self.segment)
        seg_lay.setContentsMargins(3, 3, 3, 3)
        seg_lay.setSpacing(2)
        self.seg_all = self._segment_button("全部", True)
        self.seg_on = self._segment_button("已启用", False)
        self.seg_off = self._segment_button("已停用", False)
        for btn in (self.seg_all, self.seg_on, self.seg_off):
            seg_lay.addWidget(btn)
        self.seg_all.clicked.connect(lambda: self._set_filter(None))
        self.seg_on.clicked.connect(lambda: self._set_filter(True))
        self.seg_off.clicked.connect(lambda: self._set_filter(False))
        filter_row.addWidget(self.segment)
        filter_row.addStretch(1)
        self.tip_drag = QLabel("拖动行可调整顺序")
        self.tip_drag.setObjectName("footNote")
        filter_row.addWidget(self.tip_drag)
        outer.addLayout(filter_row)

        # 卡片式列表
        card = QWidget()
        card.setObjectName("listCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(1, 1, 1, 1)
        card_lay.setSpacing(0)

        self.table = PhraseTable(0, 4)
        self.table.setObjectName("phrases")
        self.table.setHorizontalHeaderLabels(["名称", "分组", "快捷键", "内容"])
        for col in range(4):
            item = self.table.horizontalHeaderItem(col)
            if item is not None:
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setFrameShape(QFrame.NoFrame)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.doubleClicked.connect(lambda _idx: self.editRequested.emit())
        self.table.orderChanged.connect(self.reorderRequested.emit)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.Interactive)
        header_view.setSectionResizeMode(1, QHeaderView.Interactive)
        header_view.setSectionResizeMode(2, QHeaderView.Interactive)
        header_view.setSectionResizeMode(3, QHeaderView.Stretch)
        header_view.setStretchLastSection(True)
        header_view.setFixedHeight(34)
        header_view.setHighlightSections(False)
        self.table.setColumnWidth(0, 200)
        self.table.setColumnWidth(1, 86)
        self.table.setColumnWidth(2, 104)
        header_view.sectionResized.connect(self._on_section_resized)
        self.table.verticalHeader().setDefaultSectionSize(theme.metrics()["row_h"])

        self.empty_title = QLabel("还没有短语", self.table.viewport())
        self.empty_title.setObjectName("emptyTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.empty_body = QLabel("点击右上角「新建短语」开始记录", self.table.viewport())
        self.empty_body.setObjectName("emptyBody")
        self.empty_body.setAlignment(Qt.AlignCenter)
        self.empty_body.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.empty_glyph = QLabel("", self.table.viewport())
        self.empty_glyph.setObjectName("emptyGlyph")
        self.empty_glyph.setFixedSize(44, 44)
        self.empty_glyph.setAlignment(Qt.AlignCenter)
        self.empty_glyph.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        for w in (self.empty_title, self.empty_body, self.empty_glyph):
            w.hide()

        card_lay.addWidget(self.table, 1)
        outer.addWidget(card, 1)

        # 底部操作行：低频操作靠左、删除靠右，与列表同宽对齐
        foot = QHBoxLayout()
        foot.setSpacing(6)
        foot.setContentsMargins(0, 0, 0, 0)
        self.btn_edit = self._kind_button("修改", "quiet", self.editRequested, 30)
        self.btn_delete = self._kind_button("删除", "danger", self.deleteRequested, 30)
        self.btn_import = self._kind_button("导入", "quiet", self.importRequested, 30)
        self.btn_export = self._kind_button("导出", "quiet", self.exportRequested, 30)
        foot.addWidget(self.btn_edit)
        foot.addWidget(self.btn_delete)
        foot.addStretch(1)
        foot.addWidget(self.btn_import)
        foot.addWidget(self.btn_export)
        outer.addLayout(foot)
        return body

    def _segment_button(self, text, checked):
        btn = QPushButton(text)
        btn.setObjectName("segmentBtn")
        btn.setCheckable(True)
        btn.setChecked(checked)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(26)
        return btn

    def _set_filter(self, enabled):
        self._enabled_filter = enabled
        buckets = ((self.seg_all, None), (self.seg_on, True), (self.seg_off, False))
        for btn, value in buckets:
            btn.blockSignals(True)
            btn.setChecked(value is enabled)
            btn.blockSignals(False)
        self.refresh()

    def _nav_section(self, text):
        label = QLabel(text)
        label.setObjectName("navSection")
        return label

    def _nav_button(self, text, checkable=False, checked=False):
        btn = QPushButton(text)
        btn.setObjectName("navItem")
        btn.setCheckable(checkable)
        btn.setChecked(checked)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumHeight(34)
        return btn

    def _on_nav_library(self):
        # 可切换按钮二次点击会取消勾选，这里强制保持选中以保留高亮
        self.nav_library.setChecked(True)
        self.search.setFocus()

    def _kind_button(self, text, kind, signal, height=32):
        btn = QPushButton(text)
        btn.setProperty("kind", kind)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(height)
        btn.clicked.connect(signal.emit)
        return btn

    # --------------------------------------------------------------- 隐私
    def text_hidden(self):
        return bool(self.store.settings.get("hidePhraseText", True))

    def toggle_text_visibility(self):
        self.store.settings["hidePhraseText"] = not self.text_hidden()
        self._sync_privacy_button()
        self.refresh()
        self.privacyChanged.emit(self.text_hidden())
        try:
            self.store.save()
        except Exception:
            pass

    def _sync_privacy_button(self):
        hidden = self.text_hidden()
        p = theme.palette(self._theme_index)
        self.btn_privacy.setText("已遮挡" if hidden else "内容可见")
        self.btn_privacy.setIcon(QIcon(theme.icon(
            "eye_off" if hidden else "eye", p["text_soft"], 16)))
        self.btn_privacy.setToolTip(
            "「内容」列已遮挡，点击恢复显示" if hidden
            else "遮挡「内容」列，避免旁人看到短语正文")
        self.btn_privacy.setProperty("hiddenText", hidden)

    def _build_menus(self):
        bar = self.menuBar()
        bar.setVisible(False)

        m_file = bar.addMenu("文件(&F)")
        m_file.addAction(_action(self, "添加(&A)…", self.addRequested.emit, "Ctrl+N"))
        self.act_edit = _action(self, "修改(&E)…", self.editRequested.emit, "Ctrl+E")
        # 焦点在搜索框时 Ctrl+E 不应弹出编辑对话框，快捷键只在表格区域内生效
        self.act_edit.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        m_file.addAction(self.act_edit)
        self.table.addAction(self.act_edit)
        self.act_delete = _action(self, "删除(&D)", self.deleteRequested.emit, "Del")
        m_file.addAction(self.act_delete)
        m_file.addSeparator()
        self.act_enable = _action(self, "启用所选", lambda: self.enableRequested.emit(True))
        self.act_disable = _action(self, "停用所选", lambda: self.enableRequested.emit(False))
        m_file.addAction(self.act_enable)
        m_file.addAction(self.act_disable)
        m_file.addSeparator()
        m_file.addAction(_action(self, "导入(&I)…", self.importRequested.emit, "Ctrl+I"))
        m_file.addAction(_action(self, "导出(&O)…", self.exportRequested.emit, "Ctrl+Shift+S"))
        m_file.addSeparator()
        m_file.addAction(_action(self, "退出(&X)", self.quitRequested.emit, "Alt+F4"))

        m_set = bar.addMenu("设置(&S)")
        m_set.addAction(_action(self, "选项(&O)…", self.optionsRequested.emit, "Ctrl+O"))
        m_set.addSeparator()
        self.act_pause = _action(self, "暂停快捷键", self.pauseRequested.emit, "Ctrl+Alt+P",
                                 checkable=True)
        m_set.addAction(self.act_pause)

        m_view = bar.addMenu("查看(&V)")
        # QAction.triggered 只带一个 bool，直接连接 Signal(bool).emit 会因缺少实参而报错
        self.act_panel = _action(
            self, "悬浮面板(&F)",
            lambda checked=False: self.floatingPanelRequested.emit(bool(checked)),
            checkable=True,
            checked=bool(self.store.settings.get("showFloatingPanel", False)))
        m_view.addAction(self.act_panel)
        self.act_groups = _action(
            self, "分组侧栏(&G)",
            lambda checked=False: self.set_groups_visible(bool(checked)),
            checkable=True,
            checked=bool(self.store.settings.get("groupSidebar", False)))
        self.act_groups.setShortcut(QKeySequence("Ctrl+G"))
        m_view.addAction(self.act_groups)
        m_view.addAction(_action(self, "速搜（应用与文件）",
                                 lambda: self.launcherRequested.emit()))
        m_view.addAction(_action(self, "聚焦搜索", lambda: self.search.setFocus(), "Ctrl+F"))

        # 顶部「更多」菜单复用同一组动作；菜单是独立弹窗，样式需自己下发
        self.more_menu = QMenu(self)
        self.more_menu.addActions(m_file.actions())
        self.more_menu.addSeparator()
        self.more_menu.addActions(m_set.actions())
        self.more_menu.addSeparator()
        self.more_menu.addActions(m_view.actions())
        for act in self.more_menu.actions():
            # 助记符「(&A)」在弹出菜单里会显示成下划线字母，对鼠标用户是噪声
            act.setText(re.sub(r"\(&\w\)", "", act.text()).strip())
        # 含可勾选项时 Qt 会预留勾选列与子菜单箭头列，菜单因此偏宽（Qt 固有行为）
        self.btn_more.setMenu(self.more_menu)
        self.more_menu.setStyleSheet(theme.build_stylesheet(self._theme_index, "dialog"))

    # --------------------------------------------------------------- theme
    def apply_theme(self, refresh=True):
        idx = int(self.store.settings.get("uiTheme", 1))
        self._theme_index = idx
        self.setStyleSheet(theme.build_stylesheet(idx, "main"))
        p = theme.palette(idx)
        self.disabled_color = p["disabled"]
        self.muted_color = p["muted_text"]
        self.primary_color = p["primary"]
        self._restyle_rail()
        self._restyle_chrome()
        self.table.verticalHeader().setDefaultSectionSize(theme.metrics()["row_h"])
        self.table.horizontalHeader().setFixedHeight(34)
        icon = W.app_icon_path()
        if icon:
            self.setWindowIcon(QIcon(icon))
        if refresh:
            self.refresh()
        self.update()

    def _restyle_chrome(self):
        """主题切换时给 Python 生成的图标换色（QSS 只能管颜色，管不到 svg 路径）。"""
        p = theme.palette(self._theme_index)
        self.btn_more.setIcon(QIcon(theme.icon("more", p["text_soft"], 18)))
        self.btn_group_add.setIcon(QIcon(theme.icon("plus", p["muted_text"], 15)))
        self.btn_add.setIcon(QIcon(theme.icon("plus", p["on_primary"], 15, 2.0)))
        self.more_menu.setStyleSheet(theme.build_stylesheet(self._theme_index, "dialog"))
        self._sync_privacy_button()

    def schedule_refresh(self, *_args):
        self._refresh_timer.start()

    # ----------------------------------------------------------------- data
    def refresh(self):
        keyword = self.search.text() if hasattr(self, "search") else ""
        self._sync_group_filter()
        # 侧栏收起时忽略残留的分组选择，始终显示全部短语
        group = self._current_group() if self.groups_visible() else None
        items = self.store.search(keyword, group)
        enabled_filter = getattr(self, "_enabled_filter", None)
        if enabled_filter is not None:
            items = [p for p in items if bool(p["enabled"]) == enabled_filter]
        selected_ids = {p["id"] for p in self.selected_phrases()}
        current = self.selected_phrase()
        current_id = current["id"] if current else None
        disabled_color = getattr(self, "disabled_color", theme.palette(0)["disabled"])
        hide_text = self.text_hidden()
        muted_color = getattr(self, "muted_color", theme.palette(0)["muted_text"])
        p = theme.palette(getattr(self, "_theme_index", 1))
        self.table.setUpdatesEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(len(items))
        for row, phrase in enumerate(items):
            name_item = QTableWidgetItem(phrase["name"] or "（未命名）")
            name_item.setData(Qt.UserRole, phrase["id"])
            name_font = QFont(name_item.font())
            name_font.setBold(True)
            name_item.setFont(name_font)
            if not phrase["name"]:
                name_item.setForeground(QBrush(QColor(muted_color)))
            group_item = QTableWidgetItem(phrase.get("group") or "未分组")
            hk_item = QTableWidgetItem(W.hotkey_text(phrase["hotkeyMods"], phrase["hotkeyVk"]))
            text = phrase["text"].replace("\r\n", " / ").replace("\n", " / ")
            if hide_text:
                text_item = QTableWidgetItem(mask_text(phrase["text"]))
                text_item.setToolTip("内容已隐藏")
                text_item.setForeground(QBrush(QColor(muted_color)))
            else:
                text_item = QTableWidgetItem(text)
                text_item.setToolTip(phrase["text"])
            if not phrase["enabled"]:
                for it in (name_item, group_item, hk_item, text_item):
                    it.setForeground(QBrush(QColor(disabled_color)))
            if phrase.get("group"):
                group_item.setForeground(QBrush(QColor(p["text_soft"])))
            else:
                group_item.setForeground(QBrush(QColor(muted_color)))
            if not phrase["enabled"]:
                group_item.setForeground(QBrush(QColor(disabled_color)))
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, group_item)
            self.table.setItem(row, 2, hk_item)
            self.table.setItem(row, 3, text_item)
        # 视图处于筛选状态（关键词或分组）时顺序只对子集有意义，关闭拖拽排序
        filtered = bool(keyword.strip()) or group is not None or enabled_filter is not None
        self.table.setDragEnabled(not filtered and len(items) > 1)
        self.tip_drag.setVisible(not filtered and len(items) > 1)
        self.table.setUpdatesEnabled(True)
        self._restore_selection(selected_ids, current_id)
        self._update_buttons()
        # 空状态
        if not items and group is not None and not keyword.strip():
            if group:
                self.empty_title.setText("分组「%s」还是空的" % group)
                self.empty_body.setText("在列表中选中短语后，右键「移动到分组」即可放进来")
            else:
                self.empty_title.setText("所有短语都已分组")
                self.empty_body.setText("选择左侧某个分组查看内容")
        elif keyword.strip():
            self.empty_title.setText("没有匹配的短语")
            self.empty_body.setText("换个关键词，或清空搜索查看全部")
        elif enabled_filter is not None:
            self.empty_title.setText("这个状态下没有短语")
            self.empty_body.setText("切回「全部」查看所有记录")
        else:
            self.empty_title.setText("还没有短语")
            self.empty_body.setText("点击右上角「新建短语」开始记录")
        self._sync_empty_hint()
        total = len(self.store.phrases)
        enabled = sum(1 for ph in self.store.phrases if ph["enabled"])
        if group is not None:
            self.lbl_page_sub.setText("分组「%s」· 共 %d 条短语" % (group or "未分组", len(items)))
        else:
            self.lbl_page_sub.setText("共 %d 条短语 · %d 条已启用" % (total, enabled))
        disabled = total - enabled
        self.lbl_stats.setText("共 %d · 启用 %d · 停用 %d" % (total, enabled, disabled))

    def _restore_selection(self, selected_ids, current_id):
        if not selected_ids:
            return
        model = self.table.model()
        self.table.blockSignals(True)
        try:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is None:
                    continue
                phrase_id = item.data(Qt.UserRole)
                if phrase_id in selected_ids:
                    self.table.selectionModel().select(
                        model.index(row, 0),
                        QItemSelectionModel.Select | QItemSelectionModel.Rows)
                if phrase_id == current_id:
                    self.table.setCurrentCell(row, 0)
        finally:
            self.table.blockSignals(False)

    def _sync_empty_hint(self):
        show = self.table.rowCount() == 0
        if show:
            vp = self.table.viewport()
            # 整组（图标 44 + 间距 12 + 标题 22 + 间距 4 + 说明 20 = 102）按视觉中心居中
            block = 102
            top = max(20, (vp.height() - block) // 2)
            self.empty_glyph.setGeometry((vp.width() - 44) // 2, top, 44, 44)
            self.empty_glyph.setPixmap(QIcon(theme.icon(
                "library", theme.palette(getattr(self, "_theme_index", 1))["primary"], 22
            )).pixmap(22, 22))
            self.empty_title.setGeometry(0, top + 56, vp.width(), 22)
            self.empty_body.setGeometry(0, top + 82, vp.width(), 20)
        for w in (self.empty_glyph, self.empty_title, self.empty_body):
            w.setVisible(show)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "empty_title"):
            self._sync_empty_hint()

    def _update_buttons(self):
        phrases = self.selected_phrases()
        has_selection = bool(phrases)
        single = len(phrases) == 1
        self.btn_edit.setEnabled(single)
        self.btn_delete.setEnabled(has_selection)
        self.act_edit.setEnabled(single)
        self.act_delete.setEnabled(has_selection)
        self.act_enable.setEnabled(has_selection)
        self.act_disable.setEnabled(has_selection)

    def _on_section_resized(self, index, old, new):
        if index in (0, 1, 2):
            widths = self._column_widths()
            widths[index] = int(new)
            self.store.settings["columnWidths"] = widths
            QTimer.singleShot(600, self._persist_widths)

    def _column_widths(self):
        """读取列宽；兼容旧版本只保存两列（名称、快捷键）的格式。"""
        widths = list(self.store.settings.get("columnWidths") or [150, 110, 110])
        if len(widths) == 2:
            widths = [widths[0], 110, widths[1]]
        while len(widths) < 3:
            widths.append(110)
        return widths

    def _persist_widths(self):
        try:
            self.store.save()
        except Exception:
            pass

    def restore_column_widths(self):
        widths = self._column_widths()
        # 恢复列宽会触发 sectionResized，阻断信号避免启动即写盘
        blocker = QSignalBlocker(self.table.horizontalHeader())
        try:
            self.table.setColumnWidth(0, int(widths[0]))
            self.table.setColumnWidth(1, int(widths[1]))
            self.table.setColumnWidth(2, int(widths[2]))
        except (IndexError, TypeError, ValueError):
            pass
        finally:
            blocker.unblock()

    def _current_group(self):
        """None = 全部短语；"" = 只看未分组；其余为具体分组名。"""
        if not hasattr(self, "group_list"):
            return None
        item = self.group_list.currentItem()
        if item is None:
            return None
        value = item.data(Qt.UserRole)
        return None if value is None else str(value)

    def _sync_group_filter(self):
        """侧栏分组列表随数据变化刷新，同时保留当前选择。"""
        if not hasattr(self, "group_list"):
            return
        current = self._current_group()
        groups = self.store.groups()
        counts = self.store.group_counts()
        selectable = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        self.group_list.blockSignals(True)
        try:
            self.group_list.clear()
            all_item = QListWidgetItem("全部短语")
            all_item.setData(Qt.UserRole, None)
            all_item.setData(Qt.UserRole + 1, len(self.store.phrases))
            all_item.setFlags(selectable)
            self.group_list.addItem(all_item)
            for group in groups:
                item = QListWidgetItem(group)
                item.setData(Qt.UserRole, group)
                item.setData(Qt.UserRole + 1, counts.get(group, 0))
                self.group_list.addItem(item)
            if counts.get(""):
                item = QListWidgetItem("未分组")
                item.setData(Qt.UserRole, "")
                item.setData(Qt.UserRole + 1, counts[""])
                item.setFlags(selectable)
                self.group_list.addItem(item)
            match = None
            for row in range(self.group_list.count()):
                candidate = self.group_list.item(row)
                value = candidate.data(Qt.UserRole)
                if (None if value is None else str(value)) == current:
                    match = candidate
                    break
            self.group_list.setCurrentItem(match if match is not None
                                           else self.group_list.item(0))
        finally:
            self.group_list.blockSignals(False)

    def select_group(self, group):
        """把侧栏选中项切到指定分组，供新建/重命名后定位使用。"""
        for row in range(self.group_list.count()):
            value = self.group_list.item(row).data(Qt.UserRole)
            if value is not None and str(value) == group:
                self.group_list.setCurrentRow(row)
                return True
        return False

    def _show_group_menu(self, pos):
        item = self.group_list.itemAt(pos)
        value = item.data(Qt.UserRole) if item is not None else None
        group = str(value) if value else ""
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose, True)
        if group:
            menu.addAction("重命名分组…").triggered.connect(
                lambda: self.groupRenameRequested.emit(group))
            menu.addAction("删除分组").triggered.connect(
                lambda: self.groupDeleteRequested.emit(group))
            menu.addSeparator()
        menu.addAction("新建分组…").triggered.connect(lambda: self.groupAddRequested.emit())
        if not group:
            menu.addAction("显示全部短语").triggered.connect(lambda: self.group_list.setCurrentRow(0))
        menu.exec(self.group_list.viewport().mapToGlobal(pos))

    def selected_phrase(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        phrase_id = item.data(Qt.UserRole)
        for phrase in self.store.phrases:
            if phrase["id"] == phrase_id:
                return phrase
        return None

    def selected_phrases(self):
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        result = []
        for row in rows:
            item = self.table.item(row, 0)
            if item is None:
                continue
            phrase_id = item.data(Qt.UserRole)
            phrase = next((p for p in self.store.phrases if p["id"] == phrase_id), None)
            if phrase is not None:
                result.append(phrase)
        return result

    def _show_context_menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        self.table.setCurrentCell(row, 0)
        phrases = self.selected_phrases()
        if not phrases:
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose, True)
        act_edit = menu.addAction("修改…")
        act_edit.setEnabled(len(phrases) == 1)
        act_edit.triggered.connect(self.editRequested.emit)
        act_copy = menu.addAction("复制内容")
        act_copy.setEnabled(len(phrases) == 1)
        act_copy.triggered.connect(lambda: self.copyRequested.emit(phrases[0]["id"]))
        menu.addSeparator()
        menu.addAction("启用所选").triggered.connect(lambda: self.enableRequested.emit(True))
        menu.addAction("停用所选").triggered.connect(lambda: self.enableRequested.emit(False))
        menu.addSeparator()
        ids = [ph["id"] for ph in phrases]
        move_menu = menu.addMenu("移动到分组")
        act_none = move_menu.addAction("未分组")
        act_none.triggered.connect(lambda: self.phrasesMoveRequested.emit(ids, ""))
        groups = self.store.groups()
        if groups:
            move_menu.addSeparator()
            for group in groups:
                act = move_menu.addAction(group)
                act.triggered.connect(
                    lambda _checked=False, g=group: self.phrasesMoveRequested.emit(ids, g))
        menu.addSeparator()
        menu.addAction("删除所选").triggered.connect(self.deleteRequested.emit)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def toggle_paused(self, paused):
        self.paused = paused
        self.act_pause.setChecked(paused)
        if hasattr(self, "nav_pause"):
            self.nav_pause.blockSignals(True)
            self.nav_pause.setChecked(paused)
            self.nav_pause.blockSignals(False)
            self._restyle_rail()
            self.nav_pause.setToolTip("快捷键已暂停，点击恢复"
                                     if paused else "暂停全部快捷键（快捷键输入不会被触发）")
        self.status.showMessage("快捷键已暂停" if paused else "快捷键已恢复")

    def set_panel_checked(self, checked):
        self.act_panel.blockSignals(True)
        self.act_panel.setChecked(checked)
        self.act_panel.blockSignals(False)
        if hasattr(self, "nav_panel"):
            self.nav_panel.blockSignals(True)
            self.nav_panel.setChecked(checked)
            self.nav_panel.blockSignals(False)
            self._restyle_rail()

    def closeEvent(self, event):
        # 与 3.2 行为一致：关闭主窗口只隐藏，程序继续在托盘运行
        event.ignore()
        self.hide()
