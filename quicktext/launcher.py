"""速搜：Spotlight 式统一搜索栏，一次输入同时检索本机应用与文件。"""
import os
import re
import time
from html import escape

from PySide6.QtCore import (QEvent, QFileInfo, QPoint, QPointF, QProcess, QRectF,
                            QSize, Qt, QThread, QTimer, Signal)
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication,
                           QIcon, QPainter, QPixmap, QTextDocument, QTextOption)
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileIconProvider,
                               QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QStyledItemDelegate, QStyle,
                               QVBoxLayout, QApplication)

from . import fuzzy, inputsim, pinyin, query as Q, theme

_ROW_HEIGHT = 52
_LIMIT = 20                 # 应用与文件各取前 20 条，避免一类结果挤掉另一类
_SPLIT = re.compile(r"[\s\-_·（）()\[\]/\\,，.。:：]+")


def _highlight(name, alias, keyword, color):
    """把命中的文字片段标色；拼音命中时高亮整段名称，便于看出匹配原因。"""
    label = escape(name)
    if not keyword:
        return label
    tokens = [t for t in keyword.lower().split() if t]
    if not tokens:
        return label

    # 直接命中名称/别名：仅给命中的片段着色
    positions = set()
    low = name.lower()
    for token in tokens:
        start = 0
        while True:
            idx = low.find(token, start)
            if idx < 0:
                break
            positions.update(range(idx, idx + len(token)))
            start = idx + 1
    if positions:
        out, i = [], 0
        while i < len(name):
            if i in positions:
                j = i
                while j < len(name) and j in positions:
                    j += 1
                out.append('<span style="color:%s">%s</span>'
                           % (color, escape(name[i:j])))
                i = j
            else:
                out.append(escape(name[i]))
                i += 1
        return "".join(out)

    # 别名命中：无直观的字符区间（别名在行尾单独展示），整段名称着色提示“因别名命中”
    if alias:
        low_alias = alias.lower()
        if any(token in low_alias for token in tokens):
            return '<span style="color:%s">%s</span>' % (color, escape(name))

    # 拼音/全拼命中：无直观的字符区间，整段名称着色提示“因拼音命中”
    stem = os.path.splitext(name)[0]
    initials = pinyin.initials(stem)
    full = pinyin.full(stem)
    if any(t in initials or t in full for t in tokens):
        return '<span style="color:%s">%s</span>' % (color, escape(name))
    if any(fuzzy.fuzzy_hit(t, (name.lower(), alias.lower(), initials, full))
           for t in tokens):
        return '<span style="color:%s">%s</span>' % (color, escape(name))
    return label


def _fallback_icon(text, palette):
    """图标取不到时用首字占位，保证每行视觉对齐。"""
    pix = QPixmap(24, 24)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setBrush(QColor(palette.get("primary", "#0D9488")))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(0, 0, 24, 24, 6, 6)
    painter.setPen(QColor(palette.get("on_primary", "#FFFFFF")))
    font = QFont()
    font.setPixelSize(13)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignCenter, (text or "?")[:1].upper())
    painter.end()
    return QIcon(pix)


class _SearchHistory:
    """速搜历史：关键词与打开过的条目，随主数据加密保存；无 store 时仅内存保存。"""

    MAX = 60

    def __init__(self, store):
        self._store = store
        raw = store.settings.get("launcherHistory") if store is not None else None
        self._records = [r for r in raw if isinstance(r, dict)] \
            if isinstance(raw, list) else []

    def records(self):
        return list(self._records)

    def queries(self, limit=15):
        out = []
        for record in self._records:
            text = str(record.get("q") or "").strip()
            if text and text not in out:
                out.append(text)
            if len(out) >= limit:
                break
        return out

    def items(self, limit=8):
        out = []
        seen = set()
        for record in self._records:
            kind = record.get("kind")
            key = record.get("key")
            if kind not in ("app", "file") or not key or (kind, key) in seen:
                continue
            seen.add((kind, key))
            out.append({"kind": kind, "key": key,
                        "name": str(record.get("name") or ""),
                        "path": str(record.get("path") or ""),
                        "q": str(record.get("q") or "")})
            if len(out) >= limit:
                break
        return out

    def record(self, query, kind, key, name, path):
        entry = {"q": str(query or "").strip(), "kind": kind, "key": key,
                 "name": name, "path": path, "ts": int(time.time())}
        self._records = [r for r in self._records
                         if not (r.get("kind") == kind and r.get("key") == key)]
        self._records.insert(0, entry)
        del self._records[self.MAX:]
        self._save()

    def clear(self):
        self._records = []
        self._save()

    def _save(self):
        if self._store is not None:
            self._store.settings["launcherHistory"] = self._records
            self._store.schedule_save()


_orphan_workers = []   # 关窗时仍在跑的搜索线程临时收容，跑完自动清理


def _adopt_orphan(worker):
    """QThread 析构时若线程仍在运行会触发 qFatal 直接终止整个进程。

    关窗后线程若还没结束，把它从对话框（父对象）摘出来挂到模块级列表，
    由 finished 信号负责回收，绝不带着运行中的线程被销毁。
    """
    worker.setParent(None)
    _orphan_workers.append(worker)

    def _cleanup():
        if worker in _orphan_workers:
            _orphan_workers.remove(worker)
        worker.deleteLater()

    worker.finished.connect(_cleanup)


class _SearchWorker(QThread):
    """在后台线程执行搜索，避免大索引时按键卡顿。"""

    done = Signal(int, str, object, int, int)   # generation, keyword, rows, app_count, file_count

    def __init__(self, owner, generation, keyword, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.generation = generation
        self.keyword = keyword

    def run(self):
        rows, app_count, file_count = [], 0, 0
        try:
            rows, app_count, file_count = self.owner._rows(self.keyword)
        except Exception:
            rows, app_count, file_count = [], 0, 0
        # emit 放在 try/except 之后：run() 主体已结束，回调里清理线程对象才安全
        self.done.emit(self.generation, self.keyword, rows, app_count, file_count)


class _ResultDelegate(QStyledItemDelegate):
    """绘制两行结果并给命中片段着色（列表项默认不支持富文本局部着色）。"""

    def __init__(self, palette, parent=None):
        super().__init__(parent)
        self._palette = palette
        self._accent = palette.get("primary", "#0E8C82")

    def sizeHint(self, option, index):
        return QSize(0, _ROW_HEIGHT)

    def paint(self, painter, option, index):
        rect = option.rect
        if index.data(Qt.UserRole + 1) == "section":
            painter.save()
            painter.fillRect(rect, QColor(self._palette.get("header_bg", "#F7FBFB")))
            painter.setPen(QColor(self._palette.get("header_text", "#4A6266")))
            font = painter.font()
            font.setPointSize(9)
            painter.setFont(font)
            painter.drawText(rect.adjusted(10, 0, -6, 0), Qt.AlignLeft | Qt.AlignVCenter,
                             index.data(Qt.DisplayRole) or "")
            painter.restore()
            return
        if not (index.flags() & Qt.ItemIsEnabled):
            super().paint(painter, option, index)
            return
        palette = self._palette
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        bg = palette.get("selected") if selected else (
            palette.get("row_hover") if hovered else palette.get("surface"))
        painter.save()
        painter.fillRect(rect, QColor(bg))
        icon = index.data(Qt.DecorationRole)
        if icon is not None and not icon.isNull():
            icon.paint(painter, rect.adjusted(10, 8, -10, -8),
                       Qt.AlignLeft | Qt.AlignVCenter)
        text_left = rect.left() + 48
        avail = max(80, rect.width() - 58)
        name_html = index.data(Qt.UserRole + 2) or ""
        sub = index.data(Qt.UserRole + 3) or ""
        name_color = palette.get("selected_text") if selected else palette.get("text")
        # 名称行：QTextDocument 默认会自动换行，长文件名/置顶/别名后缀折出第二行时
        # 会叠画到副标题区造成遮挡。这里禁用换行并裁剪到名称带（13px 实测高 17）。
        # 注意：drawContents(painter, rect) 的 rect 是“文档坐标系”的裁剪区，内容始终
        # 画在 painter 当前原点处；必须先 translate 到目标位置再无参 drawContents，
        # 否则第二行起（rect.top()>0）裁剪区与文档内容交集为空，名称整行不可见。
        font13 = painter.font()
        font13.setPixelSize(13)
        fm13 = QFontMetrics(font13)
        plain = re.sub(r"<[^>]+>", "", name_html)
        painter.save()
        if fm13.horizontalAdvance(plain) > avail:
            # 超长名：富文本无法直接省略号，降级为同字号纯文本 ElideRight，
            # 牺牲命中着色换取可读性（完整名称在 toolTip 中）。
            painter.setFont(font13)
            painter.setPen(QColor(name_color))
            painter.drawText(QRectF(text_left, rect.top() + 4, avail, 26),
                             fm13.elidedText(plain, Qt.ElideRight, avail),
                             QTextOption(Qt.AlignLeft | Qt.AlignVCenter))
        else:
            doc = QTextDocument()
            doc.setDocumentMargin(0)
            doc.setDefaultFont(QApplication.font())
            doc.setHtml('<div style="font-size:13px;color:%s;">%s</div>'
                        % (name_color, name_html))
            option_doc = QTextOption()
            option_doc.setWrapMode(QTextOption.NoWrap)
            doc.setDefaultTextOption(option_doc)
            doc.setTextWidth(avail)
            painter.translate(text_left, rect.top() + 4)
            painter.setClipRect(QRectF(0, 0, avail, 26))
            doc.drawContents(painter)
        painter.restore()
        # 副标题：路径过长时用省略号截断，避免横着溢出压到行右侧
        painter.setPen(QColor(palette.get("muted_text")))
        font = painter.font()
        font.setPointSize(9)
        painter.setFont(font)
        fm = QFontMetrics(font)
        sub_shown = fm.elidedText(sub, Qt.ElideMiddle, avail)
        # PySide6 没有 drawText(x, y, w, h, QTextOption, str) 这个重载，
        # 必须传 QRectF + text + QTextOption，否则每画一行都会抛 TypeError。
        option_text = QTextOption(Qt.AlignLeft | Qt.AlignVCenter)
        option_text.setWrapMode(QTextOption.NoWrap)
        painter.drawText(QRectF(text_left, rect.top() + 31, avail, 18),
                         sub_shown, option_text)
        if selected:
            painter.fillRect(rect.adjusted(0, 0, 0, -rect.height() + 2),
                             QColor(self._accent))
        painter.restore()


class LauncherDialog(QDialog):
    """统一搜索栏：应用与文件混合展示，回车或单击按类型打开。"""

    launched = Signal(tuple)        # ("app" | "file", key)

    def __init__(self, app_index, file_index, theme_index=1, parent=None, store=None):
        super().__init__(parent)
        self.app_index = app_index
        self.file_index = file_index
        self._store = store
        self.launched_item = False
        self.restore_focus = True
        self._theme_index = theme_index
        self._icons = {}
        self._suppress_close = 0
        self._closing = False
        self._provider = QFileIconProvider()
        self._palette = theme.palette(theme_index)
        self._generation = 0
        self._worker = None
        self._worker_running = False
        self._reload_pending = False
        self._history = _SearchHistory(store)
        self._history_pos = -1
        self._history_mode = False
        self._history_text = None
        saved_filter = store.settings.get("launcherFilter") if store is not None else None
        self._filter = saved_filter if saved_filter in ("all", "app", "file") else "all"
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(90)
        self._debounce.timeout.connect(self.reload)
        self.setObjectName("launcher")
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("速搜")
        self.setStyleSheet(theme.build_stylesheet(theme_index, "launcher"))
        self.resize(680, 500)
        self._build_ui()
        # 扫描分批推进时自动刷新，用户无需重开窗口
        try:
            self.file_index.scan_progress.connect(self._on_scan_progress)
        except (AttributeError, TypeError):
            pass
        self.reload()

    def _on_scan_progress(self, _label, _done, _total):
        if not self._closing and self.isVisible():
            self.reload()

    # ---------------------------------------------------------------- ui
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._card = QFrame()
        self._card.setObjectName("launcherCard")
        root.addWidget(self._card)
        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        self.search = QLineEdit()
        self.search.setObjectName("launcherSearch")
        self.search.setPlaceholderText("搜索应用与文件：名称、拼音、通配符 * ?、布尔与字段过滤")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(46)
        self.search.textChanged.connect(self._on_text_changed)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self._filter_buttons = {}
        for label, key in (("全部", "all"), ("应用", "app"), ("文件", "file")):
            btn = QPushButton(label)
            btn.setObjectName("launcherFilter")
            btn.setCheckable(True)
            btn.setChecked(key == self._filter)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setAutoDefault(False)
            btn.setProperty("kind", "chip" if key == "all" else "ghost")
            btn.clicked.connect(lambda _checked=False, k=key: self._set_filter(k))
            filter_row.addWidget(btn)
            self._filter_buttons[key] = btn
        filter_row.addStretch(1)
        hint_tokens = QLabel("空格与  | 或  ! 非  ext:  dir:  size:  dm:  regex:")
        hint_tokens.setObjectName("hint")
        hint_tokens.setToolTip(
            "空格=AND · |=OR · !=NOT · () 分组 · \"短语\" 精确 · * ? 通配符\n"
            "app:/file: 类型 · ext:pdf;docx 扩展名 · dir:/path: 目录 · name:/stem:/alias:\n"
            "size:>10mb / size:1mb..3mb 大小 · dm:today / dm:7days / dm:2026-11-30 修改日期 · regex:正则")
        filter_row.addWidget(hint_tokens)
        layout.addLayout(filter_row)

        self.list = QListWidget()
        self.list.setObjectName("launcherList")
        self.list.setIconSize(QSize(28, 28))
        self.list.setUniformItemSizes(False)
        self.list.setItemDelegate(_ResultDelegate(self._palette, self.list))
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.itemClicked.connect(self._on_click)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_menu)
        layout.addWidget(self.list, 1)

        self.error = QLabel("")
        self.error.setObjectName("launcherError")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.hint = QLabel("")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        bottom.addWidget(self.hint, 1)
        self.btn_hidden = QPushButton("")
        self.btn_hidden.setObjectName("launcherHidden")
        self.btn_hidden.setCursor(Qt.PointingHandCursor)
        self.btn_hidden.setFlat(True)
        self.btn_hidden.setAutoDefault(False)
        self.btn_hidden.clicked.connect(self._open_hidden)
        bottom.addWidget(self.btn_hidden)
        layout.addLayout(bottom)

    def _set_filter(self, kind):
        self._filter = kind
        for key, btn in self._filter_buttons.items():
            btn.setChecked(key == kind)
        if self._store is not None:
            self._store.settings["launcherFilter"] = kind
            self._store.schedule_save()
        self.reload()

    # ------------------------------------------------------------ content
    def _rows(self, keyword):
        expr = Q.parse(keyword)
        self._expr = expr
        apps = []
        files = []
        if self._filter in ("all", "app"):
            apps = self.app_index.search(keyword, limit=_LIMIT)
        if self._filter in ("all", "file"):
            files = self.file_index.search(keyword, limit=_LIMIT)
        rows = []
        if not keyword.strip() and self._filter == "all":
            recent = []
            for item in self._history.items():
                index = self.app_index if item["kind"] == "app" else self.file_index
                entry = index.get(item["key"])
                if entry is None or not os.path.exists(entry["path"]):
                    continue
                recent.append({
                    "kind": item["kind"], "key": item["key"], "entry": entry,
                    "name": entry["name"], "path": entry["path"],
                    "sub": ("应用" if item["kind"] == "app" else "文件")
                           + "  ·  最近打开" + ("  ·  " + item["q"] if item["q"] else ""),
                })
            if recent:
                seen = {(r["kind"], r["key"]) for r in recent}
                apps = [a for a in apps if ("app", a["key"]) not in seen]
                files = [f for f in files if ("file", f["key"]) not in seen]
                rows.append({"section": "recent", "label": "最近打开 · %d" % len(recent)})
                rows.extend(recent)
        if apps:
            rows.append({"section": "app", "label": "应用 · %d" % len(apps)})
            for app in apps:
                rows.append({
                    "kind": "app", "key": app["key"], "entry": app,
                    "name": app["name"], "path": app["path"],
                    "sub": "应用  ·  " + (app["alias"] or app["path"]),
                })
        if files:
            rows.append({"section": "file", "label": "文件 · %d" % len(files)})
            for entry in files:
                rows.append({
                    "kind": "file", "key": entry["key"], "entry": entry,
                    "name": entry["name"], "path": entry["path"],
                    "sub": "文件  ·  " + (entry["alias"] or entry["dir"]),
                })
        return rows, len(apps), len(files)

    def _icon_for(self, row):
        cache_key = row["kind"] + ":" + row["key"]
        icon = self._icons.get(cache_key)
        if icon is not None:
            return icon
        try:
            icon = self._provider.icon(QFileInfo(row["path"]))
        except Exception:
            icon = QIcon()
        if icon.isNull():
            icon = _fallback_icon(row["name"], self._palette)
        self._icons[cache_key] = icon
        return icon

    def _label_for(self, row):
        """返回 (名称 HTML, 副标题) 交给委托绘制。"""
        entry = row["entry"]
        name = _highlight(row["name"], entry.get("alias") or "",
                          getattr(self, "_render_keyword", ""),
                          self._palette.get("primary", "#0E8C82"))
        if entry.get("alias"):
            name = '%s <span style="color:%s">[%s]</span>' % (
                name, self._palette.get("muted_text"), escape(entry["alias"]))
        if entry.get("pinned"):
            name = '<span style="color:%s">置顶</span> %s' % (
                self._palette.get("accent", "#E1673D"), name)
        return name, row["sub"]

    def _on_text_changed(self, _text=None):
        if self._history_mode and self.search.text() != self._history_text:
            self._history_mode = False
            self._history_pos = -1
        self._debounce.start()

    def _search_done(self, generation, keyword, rows, app_count, file_count):
        if generation != self._generation:
            return
        # 高亮只用普通文本词：字段、操作符与否定词不应被着色
        self._render_keyword = " ".join(Q.parse(keyword).text_terms())
        self._render(rows, app_count, file_count)

    def reload(self):
        """发起一次搜索：递增代次，旧线程结果会被忽略。

        同一时刻只允许一个搜索线程：上一轮未结束时只记挂起标记，
        线程结束后自动用最新输入补一轮，避免快速输入时线程堆积。
        """
        self._debounce.stop()
        if self._worker_running:
            self._reload_pending = True
            return
        self._generation += 1
        keyword = self.search.text()
        worker = _SearchWorker(self, self._generation, keyword, self)
        self._worker = worker
        self._worker_running = True
        worker.done.connect(self._search_done)
        worker.finished.connect(self._on_worker_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_worker_finished(self):
        self._worker_running = False
        if self._reload_pending and not self._closing:
            self._reload_pending = False
            self.reload()

    def _render(self, rows, app_count, file_count):
        self.list.clear()
        for row in rows:
            if row.get("section"):
                item = QListWidgetItem(row["label"])
                item.setFlags(Qt.NoItemFlags)
                item.setData(Qt.UserRole + 1, "section")
                item.setSizeHint(QSize(0, 24))
                self.list.addItem(item)
                continue
            name_html, sub = self._label_for(row)
            item = QListWidgetItem(self._icon_for(row), "")
            item.setData(Qt.UserRole, (row["kind"], row["key"]))
            item.setData(Qt.UserRole + 2, name_html)
            item.setData(Qt.UserRole + 3, sub)
            item.setToolTip(row["path"])
            item.setSizeHint(QSize(0, _ROW_HEIGHT))
            self.list.addItem(item)
        if self.list.count():
            first = 0
            while first < self.list.count() and not self.list.item(first).data(Qt.UserRole):
                first += 1
            if first < self.list.count():
                self.list.setCurrentRow(first)
        else:
            if self.file_index.loading:
                text = "正在后台加载文件索引缓存…"
            elif self.file_index.scanning:
                text = "正在后台建立文件索引，完成后会自动刷新…"
            else:
                text = "没有匹配的应用或文件 · 可在设置里添加搜索目录"
            item = QListWidgetItem(text)
            item.setFlags(Qt.NoItemFlags)
            item.setTextAlignment(Qt.AlignCenter)
            item.setSizeHint(QSize(0, _ROW_HEIGHT))
            self.list.addItem(item)
        hidden = len(self.app_index.hidden_apps()) + self.file_index.hidden_count()
        self.btn_hidden.setText("已隐藏 %d 项" % hidden if hidden else "")
        self.btn_hidden.setVisible(hidden > 0)
        status = ""
        if self.file_index.loading:
            status = "文件索引加载中… · "
        elif self.file_index.scanning:
            total = getattr(self.file_index, "progress_total", 0)
            done = getattr(self.file_index, "progress_done", 0)
            label = getattr(self.file_index, "progress_label", "")
            status = ("文件索引 %d/%d（%s）…" % (done, total, label)) if total \
                else "文件索引建立中…"
            status += " · "
        self.hint.setText(
            "%s应用 %d · 文件 %d · ↑↓ 选择（空输入 ↑ 历史）· 回车打开 · Shift+回车 打开所在文件夹 · "
            "Ctrl+C 复制路径 · Ctrl+P 置顶 · Ctrl+D 隐藏 · Tab 切换类型 · Esc 关闭"
            % (status, app_count, file_count))

    # ------------------------------------------------------------ opening
    def _current(self):
        item = self.list.currentItem()
        if item is None:
            return None
        return item.data(Qt.UserRole)

    def _current_entry(self):
        value = self._current()
        if not value:
            return None
        kind, key = value
        index = self.app_index if kind == "app" else self.file_index
        entry = index.get(key)
        if entry is None:
            return None
        return kind, key, entry

    def _copy_current_path(self):
        current = self._current_entry()
        if current is not None:
            self._copy_path(current[2]["path"])

    def _open_current_folder(self):
        current = self._current_entry()
        if current is not None:
            self._open_folder(current[2]["path"])

    def _toggle_current_pinned(self):
        current = self._current_entry()
        if current is None:
            return
        kind, key, entry = current
        self._set_pinned(kind, key, not entry["pinned"])

    def _hide_current(self):
        value = self._current()
        if value:
            self._set_hidden(value[0], value[1], True)

    def _set_history_text(self, text):
        self._history_text = text
        self.search.setText(text)
        self.search.setCursorPosition(len(text))

    def _cycle_history(self, key):
        """空输入时 ↑ 逐条回溯历史关键词，↓ 回退；返回 True 表示已处理。"""
        queries = self._history.queries()
        if not queries:
            return False
        if self._history_mode:
            if key == Qt.Key_Up:
                self._history_pos = min(self._history_pos + 1, len(queries) - 1)
            else:
                self._history_pos -= 1
                if self._history_pos < 0:
                    self._history_mode = False
                    self._set_history_text("")
                    return True
            self._set_history_text(queries[self._history_pos])
            return True
        if key == Qt.Key_Up and not self.search.text().strip():
            self._history_mode = True
            self._history_pos = 0
            self._set_history_text(queries[0])
            return True
        return False

    def _on_click(self, item):
        value = item.data(Qt.UserRole) if item is not None else None
        if value:
            self._open(*value)

    def _open_current(self):
        value = self._current()
        if value:
            self._open(*value)

    def _open(self, kind, key):
        index = self.app_index if kind == "app" else self.file_index
        entry = index.get(key)
        if entry is None:
            return
        name = entry["name"]
        if not os.path.exists(entry["path"]):
            self._show_error("文件已不存在：%s" % name)
            return
        # 打开瞬间新窗口可能抢走焦点，先抑制“失焦即关”，避免误判
        self._suppress_close += 1
        try:
            os.startfile(entry["path"])
        except OSError as exc:
            self._show_error("无法打开 %s：%s" % (name, exc))
            return
        finally:
            self._suppress_close -= 1
        index.record_use(key)
        self._history.record(self.search.text().strip(), kind, key, name, entry["path"])
        self.launched_item = True
        self.launched.emit((kind, key))
        self.close()

    def _show_error(self, message):
        self.error.setText(message)
        self.error.show()

    # --------------------------------------------------------- navigation
    def _selectable_rows(self):
        return [i for i in range(self.list.count())
                if self.list.item(i).data(Qt.UserRole)]

    def _move(self, delta):
        rows = self._selectable_rows()
        if not rows:
            return
        current = self.list.currentRow()
        if current in rows:
            idx = rows.index(current)
        else:
            idx = 0 if delta > 0 else len(rows) - 1
        target = rows[(idx + delta) % len(rows)]
        self.list.setCurrentRow(target)
        self.list.scrollToItem(self.list.item(target))

    def _page(self, pages):
        rows = self._selectable_rows()
        if not rows:
            return
        current = self.list.currentRow()
        idx = rows.index(current) if current in rows else 0
        idx = max(0, min(idx + pages * 6, len(rows) - 1))
        self.list.setCurrentRow(rows[idx])
        self.list.scrollToItem(self.list.item(rows[idx]))

    def _jump_group(self, direction):
        """Tab / Shift+Tab 在应用组与文件组之间跳转。"""
        rows = self._selectable_rows()
        if not rows:
            return
        current = self.list.currentRow()
        current_kind = None
        item = self.list.item(current) if current >= 0 else None
        if item is not None and item.data(Qt.UserRole):
            current_kind = item.data(Qt.UserRole)[0]
        if current_kind is None:
            target = rows[0]
        else:
            target = None
            for row in rows:
                kind = self.list.item(row).data(Qt.UserRole)[0]
                if direction > 0 and kind != current_kind:
                    target = row
                    break
                if direction < 0:
                    if kind == current_kind:
                        break
                    target = row
            if target is None:
                target = rows[-1] if direction > 0 else rows[0]
        self.list.setCurrentRow(target)
        self.list.scrollToItem(self.list.item(target))

    def _handle_key(self, key, modifiers):
        """返回 True 表示已处理。"""
        ctrl = bool(modifiers & Qt.ControlModifier)
        shift = bool(modifiers & Qt.ShiftModifier)
        if ctrl:
            mapping = {Qt.Key_1: "all", Qt.Key_2: "app", Qt.Key_3: "file"}
            if key in mapping:
                self._set_filter(mapping[key])
                return True
            if key == Qt.Key_C:
                self._copy_current_path()
                return True
            if key == Qt.Key_P:
                self._toggle_current_pinned()
                return True
            if key == Qt.Key_D:
                self._hide_current()
                return True
        if key in (Qt.Key_Up, Qt.Key_Down) and not ctrl and self._cycle_history(key):
            return True
        if key == Qt.Key_Tab:
            self._jump_group(-1 if shift else 1)
            return True
        if key == Qt.Key_Down:
            self._move(1)
            return True
        if key == Qt.Key_Up:
            self._move(-1)
            return True
        if key in (Qt.Key_PageDown, Qt.Key_PageUp):
            self._page(1 if key == Qt.Key_PageDown else -1)
            return True
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if shift:
                self._open_current_folder()
            else:
                self._open_current()
            return True
        if key == Qt.Key_Escape:
            if self._history_mode:
                self._history_mode = False
                self._history_pos = -1
                self._set_history_text("")
                return True
            self.close()
            return True
        return False

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.KeyPress:
            if self._handle_key(event.key(), event.modifiers()):
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if self._handle_key(event.key(), event.modifiers()):
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        self.list.setFocus()
        super().wheelEvent(event)

    def event(self, ev):
        if ev.type() == QEvent.WindowDeactivate and not self._closing \
                and self._suppress_close == 0:
            self.restore_focus = False
            self.close()
        return super().event(ev)

    def closeEvent(self, event):
        self._closing = True
        self._debounce.stop()
        self._reload_pending = False
        self._generation += 1   # 丢弃尚未返回的搜索结果
        # 搜索线程还在跑时必须先脱离父子关系：
        # 否则对话框 deleteLater 会析构运行中的 QThread → qFatal 直接杀掉整个进程
        # （表现为反复召唤/关闭速搜后软件无声退出、托盘图标消失）
        worker = self._worker
        if worker is not None and self._worker_running:
            _adopt_orphan(worker)
            self._worker = None
        if self._store is not None:
            geom = self.geometry()
            self._store.settings["launcherGeometry"] = [
                geom.x(), geom.y(), geom.width(), geom.height()]
            self._store.settings["launcherFilter"] = self._filter
            self._store.schedule_save()
        super().closeEvent(event)

    # ----------------------------------------------------- context menu
    def _show_menu(self, pos):
        item = self.list.itemAt(pos)
        value = item.data(Qt.UserRole) if item is not None else None
        if not value:
            return
        kind, key = value
        index = self.app_index if kind == "app" else self.file_index
        entry = index.get(key)
        if entry is None:
            return
        menu = QMenu(self)
        if kind == "file":
            menu.addAction("打开文件").triggered.connect(lambda: self._open(kind, key))
            menu.addAction("打开所在文件夹").triggered.connect(
                lambda: self._open_folder(entry["path"]))
            menu.addAction("复制完整路径").triggered.connect(
                lambda: self._copy_path(entry["path"]))
            menu.addSeparator()
        menu.addAction("取消置顶" if entry["pinned"] else "置顶").triggered.connect(
            lambda: self._set_pinned(kind, key, not entry["pinned"]))
        menu.addAction("设置别名…").triggered.connect(lambda: self._edit_alias(kind, entry))
        menu.addSeparator()
        menu.addAction("从列表隐藏").triggered.connect(lambda: self._set_hidden(kind, key, True))
        self._suppress_close += 1
        try:
            menu.exec(self.list.viewport().mapToGlobal(pos))
        finally:
            self._suppress_close -= 1

    @staticmethod
    def _open_folder(path):
        parent = os.path.dirname(path)
        if not os.path.isdir(parent):
            return
        try:
            if not QProcess.startDetached("explorer", ["/select,", path]):
                os.startfile(parent)
        except OSError:
            os.startfile(parent)

    @staticmethod
    def _copy_path(path):
        from PySide6.QtWidgets import QToolTip
        QGuiApplication.clipboard().setText(path)
        QToolTip.showText(QCursor.pos(), "已复制完整路径", None)

    def _set_pinned(self, kind, key, pinned):
        index = self.app_index if kind == "app" else self.file_index
        index.set_pinned(key, pinned)
        self.reload()

    def _set_hidden(self, kind, key, hidden):
        index = self.app_index if kind == "app" else self.file_index
        index.set_hidden(key, hidden)
        self.reload()

    def _edit_alias(self, kind, entry):
        index = self.app_index if kind == "app" else self.file_index
        self._suppress_close += 1
        try:
            text, ok = QInputDialog.getText(self, "设置别名",
                                            "搜索别名（留空表示取消）：",
                                            QLineEdit.Normal, entry["alias"])
        finally:
            self._suppress_close -= 1
        if ok:
            index.set_alias(entry["key"], text)
            self.reload()

    def _open_hidden(self):
        self._suppress_close += 1
        try:
            HiddenItemsDialog(self.app_index, self.file_index,
                              self._theme_index, self).exec()
        finally:
            self._suppress_close -= 1
        self.reload()

    # ------------------------------------------------------------ show
    def _restore_geometry(self):
        geom = self._store.settings.get("launcherGeometry") if self._store is not None else None
        if not isinstance(geom, list) or len(geom) != 4:
            return False
        try:
            x, y, w, h = (int(v) for v in geom)
        except (TypeError, ValueError):
            return False
        if w < 400 or h < 300:
            return False
        center = QPoint(x + w // 2, y + h // 2)
        if not any(s.availableGeometry().contains(center)
                   for s in QGuiApplication.screens()):
            return False
        self.resize(w, h)
        self.move(x, y)
        return True

    def show_launcher(self):
        self.error.hide()
        self._history_mode = False
        self._history_pos = -1
        self._history_text = None
        self.search.clear()
        self.reload()
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if not self._restore_geometry() and screen is not None:
            area = screen.availableGeometry()
            x = area.x() + (area.width() - self.width()) // 2
            y = area.y() + max(40, int((area.height() - self.height()) * 0.28))
            self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        # 全局热键唤起时本进程处于后台，Windows 前台锁定会让窗口拿不到焦点
        inputsim.restore_window(int(self.winId()))
        self.search.setFocus()
        QTimer.singleShot(0, self.search.setFocus)


class HiddenItemsDialog(QDialog):
    """已隐藏应用与文件的统一恢复入口。"""

    def __init__(self, app_index, file_index, theme_index=1, parent=None):
        super().__init__(parent)
        self.indexes = {"app": app_index, "file": file_index}
        self.setWindowTitle("已隐藏的项目")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setStyleSheet(theme.build_stylesheet(theme_index, "launcher"))
        self.resize(520, 480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(8)
        title = QLabel("勾选需要恢复的项目")
        title.setObjectName("hiddenTitle")
        layout.addWidget(title)

        self.lists = {}
        for kind, label in (("app", "应用"), ("file", "文件")):
            section = QLabel(label)
            section.setObjectName("sectionLabel")
            layout.addWidget(section)
            widget = QListWidget()
            widget.setObjectName("hiddenList")
            widget.setFixedHeight(170)
            index = self.indexes[kind]
            entries = index.hidden_files() if kind == "file" else index.hidden_apps()
            for entry in entries:
                item = QListWidgetItem(entry["name"])
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                item.setData(Qt.UserRole, (kind, entry["key"]))
                item.setToolTip(entry["path"])
                item.setSizeHint(QSize(0, 32))
                widget.addItem(item)
            if not widget.count():
                item = QListWidgetItem("没有已隐藏的%s" % label)
                item.setFlags(Qt.NoItemFlags)
                item.setTextAlignment(Qt.AlignCenter)
                widget.addItem(item)
            widget.itemClicked.connect(self._toggle_item)
            self.lists[kind] = widget
            layout.addWidget(widget)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(btn_cancel)
        self.btn_restore = QPushButton("恢复所选")
        self.btn_restore.setDefault(True)
        self.btn_restore.clicked.connect(self._restore)
        buttons.addWidget(self.btn_restore)
        layout.addLayout(buttons)

    def _toggle_item(self, item):
        if item.flags() & Qt.ItemIsUserCheckable:
            state = Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked
            item.setCheckState(state)

    def _restore(self):
        for kind, widget in self.lists.items():
            for i in range(widget.count()):
                item = widget.item(i)
                value = item.data(Qt.UserRole)
                if value and item.checkState() == Qt.Checked:
                    self.indexes[kind].set_hidden(value[1], False)
        self.accept()
