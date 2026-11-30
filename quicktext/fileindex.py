"""文件索引：后台扫描指定目录并缓存清单，支持按文件名、拼音、扩展名与目录搜索。

索引只保存路径等本地元数据，不读取文件内容；缓存写在配置目录的 files.json。
"""
import json
import os
import re
import time

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from . import dirwatch, fuzzy, pinyin, query as Q, ranking, winapi as W

INDEX_FILE = "files.json"
SAVE_DELAY = 700
RESCAN_AFTER = 3600         # 秒：全盘索引较大，超过 1 小时再打开搜索时后台重扫
MAX_RESULTS = 60
MAX_FILES = 500000          # 全盘索引上限，防止极端情况下占用过多内存

# 这些目录几乎不会放用户想找的文件，跳过它们可显著缩短全盘扫描时间
SKIP_DIRS = {
    "appdata", "windows", "programdata", "$recycle.bin", "system volume information",
    "node_modules", "__pycache__", "venv", "env", "temp", "tmp",
    "onedrivetemp", ".git", ".svn", ".hg", ".idea", ".vscode", ".cache",
}
SKIP_FILE_PREFIXES = ("~$", "desktop.ini", "thumbs.db", ".ds_store")
_SPLIT = re.compile(r"[\s\-_·（）()\[\]/\\,，.。:：]+")


def index_file() -> str:
    return os.path.join(W.config_dir(), INDEX_FILE)


def quick_roots():
    """常用目录：第一批扫描，优先让高频文件可用，也是目录监听的范围。"""
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, "Desktop"), os.path.join(home, "桌面"),
        os.path.join(home, "Documents"), os.path.join(home, "文档"),
        os.path.join(home, "Downloads"), os.path.join(home, "下载"),
        os.path.join(home, "Pictures"), os.path.join(home, "图片"),
        os.path.join(home, "Music"), os.path.join(home, "音乐"),
        os.path.join(home, "Videos"), os.path.join(home, "视频"),
        os.path.join(home, "OneDrive"),
    ]
    roots = []
    for path in candidates:
        norm = os.path.normpath(path)
        if norm not in roots and os.path.isdir(norm):
            roots.append(norm)
    return roots or [home]


def default_roots(include_network=False):
    """默认扫描本机所有固定盘根目录，与 Everything 的默认范围一致。

    网络盘（映射的网络共享）默认不纳入，避免扫描时占用带宽；可在设置里开启。
    非 Windows 环境没有盘符概念，退回用户主目录。
    """
    drives = W.local_drives(include_network=include_network)
    return drives or [os.path.expanduser("~")]


def effective_roots(roots=None, include_network=False):
    """已配置的目录优先；未配置或全部失效时退回默认目录。"""
    configured = []
    for path in roots or []:
        path = os.path.normpath(os.path.expanduser(str(path)))
        if os.path.isdir(path) and path not in configured:
            configured.append(path)
    return configured or default_roots(include_network=include_network)


def _skip_dir(name, fullpath):
    low = name.lower()
    if low in SKIP_DIRS or low.startswith("."):
        return True
    try:
        return os.path.islink(fullpath)
    except OSError:
        return True


def collect_files(roots, seen=None, limit=None):
    """在后台线程执行：遍历搜索目录，返回去重后的文件路径列表。

    seen 可跨批次共享以去重；limit 是全局条目上限（不是单批上限）。
    """
    found = []
    seen = set() if seen is None else seen
    limit = MAX_FILES if limit is None else limit
    for base in roots:
        if not base or not os.path.isdir(base):
            continue
        try:
            walker = os.walk(base, topdown=True, followlinks=False)
            for root, dirs, files in walker:
                dirs[:] = [d for d in dirs if not _skip_dir(d, os.path.join(root, d))]
                for fname in files:
                    low = fname.lower()
                    if low.startswith(SKIP_FILE_PREFIXES):
                        continue
                    path = os.path.join(root, fname)
                    key = path.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append(path)
                    if len(seen) >= limit:
                        return found
        except OSError:
            # 全盘扫描会碰到无权访问的目录，跳过即可，不放弃整个批次
            continue
    return found


def acronym(name: str) -> str:
    """按分隔符拆词后取首字母：年度报告 2025.pdf→ndbg2025。

    英文词只取首字母（Visual Studio Code→vsc）；中文段与纯数字词
    （如年份 2025）保留完整，否则年份数字会被截成一位而搜不到。
    """
    out = []
    for token in _SPLIT.split(name):
        if not token:
            continue
        letters = pinyin.initials(token)
        if letters:
            if token[0].isascii() and not token.isdigit():
                out.append(letters[0])
            else:
                out.append(letters)
    return "".join(out).lower()


def new_file(path: str, size=None, mtime=None) -> dict:
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    if size is None or mtime is None:
        try:
            stat = os.stat(path)
            size = int(stat.st_size) if size is None else size
            mtime = float(stat.st_mtime) if mtime is None else mtime
        except OSError:
            size, mtime = size or 0, mtime or 0
    return {
        "key": path.lower(),
        "name": name,
        "path": path,
        "dir": os.path.dirname(path),
        "ext": ext.lower(),
        "size": size,
        "mtime": mtime,
        "alias": "",
        "pinned": False,
        "hidden": False,
        "useCount": 0,
        "lastUsed": 0,
    }


class _ScanThread(QThread):
    """分批扫描：每完成一批立即发信号，界面可边扫边用。"""

    batch_done = Signal(object, str, int, int)   # 路径列表, 批次名, 已完成批次数, 总批次数

    def __init__(self, batches, parent=None):
        super().__init__(parent)
        self.batches = batches      # [(批次名, [目录...]), ...]
        self.ok = False
        self._seen = set()

    def run(self):
        try:
            total = len(self.batches)
            for index, (label, roots) in enumerate(self.batches, 1):
                found = collect_files(roots, self._seen)
                self.batch_done.emit(found, label, index, total)
                if len(self._seen) >= MAX_FILES:
                    break
            self.ok = True
        except Exception:
            self.ok = False


class _SaveThread(QThread):
    """后台序列化写盘：50 万条约 5 秒，不能卡住界面。"""

    def __init__(self, path, payload, parent=None):
        super().__init__(parent)
        self.path = path
        self.payload = payload
        self.ok = False

    def run(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.path)
            self.ok = True
        except OSError:
            self.ok = False


class _LoadThread(QThread):
    """后台加载 files.json：50 万条解析加预计算要几十秒，不能卡住界面。"""

    load_done = Signal(object)   # (files, by_key, scannedAt, roots_saved)

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self.ok = False

    def run(self):
        try:
            with open(self.path, "r", encoding="utf-8-sig") as fh:
                data = json.load(fh)
            files, by_key = FileIndex._parse_entries(data if isinstance(data, dict) else {})
            scannedAt = int(data.get("scannedAt") or 0) if isinstance(data, dict) else 0
            roots_saved = [str(r) for r in (data.get("roots") or [])]
            self.load_done.emit((files, by_key, scannedAt, roots_saved))
            self.ok = True
        except Exception:
            # 解析失败也要解除主线程的"加载中"状态，空结果会让 needs_scan
            # 判定为真并自动触发重扫，相当于放弃旧缓存
            self.load_done.emit(([], {}, 0, []))
            self.ok = False


class FileIndex(QObject):
    """文件清单的加载、扫描合并、评分搜索与元数据写盘。"""

    scan_finished = Signal(int, int, int)   # 新增、移除、总数
    scanning_changed = Signal(bool)
    scan_progress = Signal(str, int, int)   # 批次名, 已完成批次数, 总批次数

    def __init__(self, path=None, roots=None, include_network=False):
        super().__init__()
        self.path = path or index_file()
        self._configured_roots = [str(r) for r in (roots or [])]
        self.include_network = bool(include_network)
        self.roots = effective_roots(self._configured_roots, self.include_network)
        self.files = []
        self._by_key = {}           # key -> entry，避免 50 万条线性查找
        self.scannedAt = 0
        self._roots_saved = []
        self._scanning = False
        self._thread = None
        self._watcher = None
        self._save_thread = None
        self._save_pending = False
        self.progress_label = ""
        self.progress_done = 0
        self.progress_total = 0
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY)
        self._save_timer.timeout.connect(self._flush)
        # 内存优化：启动时不加载 files.json。50 万条索引在内存里约占 700MB，
        # 而多数会话只输入短语、不用速搜；改为首次用到时后台加载。
        self._loaded = False
        self._loading = False
        self._stopped = False
        self._pending_scan = False
        self._load_thread = None

    # ---------------------------------------------------------------- io
    @staticmethod
    def _parse_entries(data):
        """把 JSON 清单解析成条目列表；供同步 load 与后台加载线程共用。"""
        files, by_key = [], {}
        for item in data.get("files") or []:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            path = str(item["path"])
            # 不逐条 os.path.isfile：50 万次系统调用要 7+ 秒，改用扫描结束后统一清理
            entry = new_file(path, item.get("size"), item.get("mtime"))
            entry["key"] = str(item.get("key") or entry["key"])
            entry["alias"] = str(item.get("alias") or "")
            entry["pinned"] = bool(item.get("pinned", False))
            entry["hidden"] = bool(item.get("hidden", False))
            entry["useCount"] = int(item.get("useCount") or 0)
            entry["lastUsed"] = int(item.get("lastUsed") or 0)
            FileIndex._prepare(entry)
            files.append(entry)
            by_key[entry["key"]] = entry
        return files, by_key

    def load(self):
        data = {}
        try:
            with open(self.path, "r", encoding="utf-8-sig") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        self.scannedAt = int(data.get("scannedAt") or 0)
        self._roots_saved = [str(r) for r in (data.get("roots") or [])]
        self.files, self._by_key = self._parse_entries(data)
        self._loaded = True

    def ensure_loaded(self):
        """首次用到文件索引时才加载缓存；加载完成后按需触发重扫。

        没有缓存文件时直接进入扫描流程；有缓存则后台线程加载，
        完成后若索引过期（needs_scan）自动开始重扫。
        """
        if self._stopped:
            return
        if self._loaded:
            return
        if self._loading:
            return
        if not os.path.isfile(self.path):
            self._loaded = True
            if self.needs_scan():
                self.start_scan()
            return
        self._loading = True
        self._load_thread = _LoadThread(self.path, self)
        self._load_thread.load_done.connect(self._on_load_done)
        self._load_thread.start()

    def _on_load_done(self, payload):
        files, by_key, scannedAt, roots_saved = payload
        self.files = files
        self._by_key = by_key
        self.scannedAt = scannedAt
        self._roots_saved = roots_saved
        self._loaded = True
        self._loading = False
        thread = self._load_thread
        self._load_thread = None
        if thread is not None:
            thread.deleteLater()
        if self._stopped:
            return
        # 通知界面缓存已就绪（速搜窗口开着时会自动刷新一次结果）
        self.scan_finished.emit(0, 0, len(self.files))
        if self._pending_scan or self.needs_scan():
            self._pending_scan = False
            self.start_scan()

    @property
    def loading(self):
        return self._loading

    @property
    def loaded(self):
        return self._loaded

    @staticmethod
    def _prepare(entry):
        """预计算匹配字段，避免每次按键都重复算拼音。"""
        stem, _ext = os.path.splitext(entry["name"])
        entry["_name_l"] = entry["name"].lower()
        entry["_stem_l"] = stem.lower()
        entry["_dir_l"] = entry["dir"].lower()
        entry["_alias_l"] = entry["alias"].lower()
        entry["_kind"] = "file"
        entry["_pinyin"] = pinyin.initials(stem)
        entry["_pinyin_full"] = pinyin.full(stem)
        entry["_alias_pinyin_full"] = pinyin.full(entry["alias"]) if entry["alias"] else ""
        entry["_acronym"] = acronym(stem)

    def _payload(self):
        return {
            "version": 1,
            "scannedAt": int(self.scannedAt),
            "roots": list(self.roots),
            "files": [{k: v for k, v in entry.items() if not k.startswith("_")}
                      for entry in self.files],
        }

    def _write_sync(self, payload):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                # 紧凑格式：50 万条从 300MB 降到约 130MB，写盘时间减半
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def save(self):
        """后台写盘：序列化 50 万条要 5 秒，不能阻塞界面。"""
        if not self._loaded and not self.files:
            return      # 缓存未加载且无扫描数据，不能拿空列表覆盖旧缓存
        payload = self._payload()
        thread = self._save_thread
        if thread is not None and thread.isRunning():
            self._save_pending = True
            return
        self._start_save(payload)

    def _start_save(self, payload):
        thread = _SaveThread(self.path, payload, self)
        thread.finished.connect(self._on_save_done)
        self._save_thread = thread
        thread.start()

    def _on_save_done(self):
        thread = self._save_thread
        if thread is not None:
            thread.deleteLater()
            self._save_thread = None
        if self._save_pending:
            self._save_pending = False
            self.save()

    def schedule_save(self):
        self._save_timer.start()

    def _flush(self):
        try:
            self.save()
        except Exception:
            pass

    def flush(self):
        """同步落盘：退出前调用，保证最终快照一定写完整。"""
        if self._save_timer.isActive():
            self._save_timer.stop()
        if not self._loaded and not self.files:
            return      # 缓存未加载且无扫描数据，不能拿空列表覆盖旧缓存
        thread = self._save_thread
        if thread is not None and thread.isRunning():
            thread.wait(20000)
        self._save_pending = False
        self._write_sync(self._payload())

    def stop(self):
        """退出前先等后台加载/扫描收尾，再落盘，避免丢失最后一批结果。"""
        self._stopped = True
        watcher = self._watcher
        if watcher is not None:
            watcher.stop()
            watcher.wait(1500)
            self._watcher = None
        thread = self._load_thread
        if thread is not None and thread.isRunning():
            thread.wait(20000)
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait(3000)
        self.flush()

    def watch_roots(self):
        """只监听常用目录：全盘递归监听句柄开销过大，其余靠定时重扫。"""
        if self._configured_roots:
            return list(self.roots)
        return [r for r in quick_roots() if os.path.isdir(r)]

    def start_watch(self):
        """启动目录变更监听；目录变更时自动重启。"""
        roots = self.watch_roots()
        if not roots:
            return
        if self._watcher is not None and self._watcher.isRunning():
            if list(self._watcher.roots) == roots:
                return
            self._watcher.stop()
            self._watcher.wait(1500)
        self._watcher = dirwatch.DirWatchThread(roots, self)
        self._watcher.changes.connect(self._on_dir_changes)
        self._watcher.overflow.connect(self.rebuild)
        self._watcher.start()

    def _on_dir_changes(self, changes):
        if not self._loaded:
            # 缓存尚未加载：此时改动会在下次全量扫描时自然纳入，
            # 往空列表里增量添加再落盘会覆盖掉完整缓存
            return
        by_key = self._by_key
        dirty = False
        for action, path in changes:
            key = path.lower()
            if action in ("added", "renamed_new", "modified"):
                if not os.path.isfile(path):
                    continue
                if key in by_key:
                    if action == "modified":
                        fresh = new_file(path)
                        by_key[key]["size"] = fresh["size"]
                        by_key[key]["mtime"] = fresh["mtime"]
                        dirty = True
                    continue
                entry = new_file(path)
                self._prepare(entry)
                self.files.append(entry)
                by_key[key] = entry
                dirty = True
            else:
                entry = by_key.get(key)
                if entry is None:
                    continue
                # 重绑定新列表而非原地 remove，理由同上：避免与搜索线程的遍历竞态
                self.files = [e for e in self.files if e is not entry]
                del by_key[key]
                dirty = True
        if dirty:
            self.scannedAt = int(time.time())
            self.schedule_save()
            self.scan_finished.emit(0, 0, len(self.files))

    # -------------------------------------------------------------- scan
    def set_roots(self, roots, include_network=None):
        self._configured_roots = [str(r) for r in (roots or [])]
        if include_network is not None:
            self.include_network = bool(include_network)
        self.roots = effective_roots(self._configured_roots, self.include_network)

    def needs_scan(self) -> bool:
        if not self._loaded:
            return True
        if not self.files or not self.scannedAt:
            return True
        if self._roots_saved != list(self.roots):
            return True
        return (time.time() - self.scannedAt) > RESCAN_AFTER

    def _scan_batches(self):
        """第一批常用目录，其后每个盘根各一批，保证高频文件先可用。"""
        if self._configured_roots:
            return [("搜索目录", list(self.roots))]
        batches = []
        quick = [r for r in quick_roots() if os.path.isdir(r)]
        if quick:
            batches.append(("常用目录", quick))
        for drive in self.roots:
            norm = os.path.normcase(os.path.normpath(drive))
            if any(os.path.normcase(os.path.normpath(r)) == norm for r in quick):
                continue
            batches.append((drive, [drive]))
        return batches or [("用户目录", [os.path.expanduser("~")])]

    def start_scan(self, roots=None):
        if self._stopped:
            return False
        if self._loading:
            # 缓存还在后台加载：等加载完成后再扫，避免丢掉旧缓存里的
            # 置顶、别名与使用次数等用户元数据
            self._pending_scan = True
            return False
        if self._scanning:
            return False
        if roots is not None:
            self.set_roots(roots)
        batches = self._scan_batches()
        self._scanning = True
        self.progress_label = batches[0][0] if batches else ""
        self.progress_done, self.progress_total = 0, len(batches)
        self.scanning_changed.emit(True)
        self.scan_progress.emit(self.progress_label, 0, len(batches))
        self._thread = _ScanThread(batches, self)
        self._thread.batch_done.connect(self._on_batch_done)
        self._thread.finished.connect(self._on_scan_done)
        self._thread.start()
        return True

    @property
    def scanning(self):
        return self._scanning

    def _on_batch_done(self, found, label, done, total):
        """每批扫完立即并入索引并落盘，后续批次继续后台扫描。"""
        self.progress_label, self.progress_done, self.progress_total = label, done, total
        self.scan_progress.emit(label, done, total)
        if not found:
            return
        by_key = self._by_key
        added = 0
        for path in found:
            key = path.lower()
            if key in by_key:
                continue
            entry = new_file(path)
            self._prepare(entry)
            self.files.append(entry)
            by_key[key] = entry
            added += 1
        if added:
            # 用 sorted 重绑定新列表而非原地 sort：搜索线程可能正持有旧列表
            # 引用遍历，原地排序会造成竞态；重绑定对读方无感
            self.files = sorted(self.files,
                                key=lambda e: (not e["pinned"], e["name"].lower()))
            self.scannedAt = int(time.time())
            self._roots_saved = list(self.roots)
            # 渐进期间不逐批写盘（50 万条每批写一次会浪费几十秒），最后统一保存
            self.scan_finished.emit(added, 0, len(self.files))

    def _on_scan_done(self):
        thread = self._thread
        self._scanning = False
        self._thread = None
        self.scanning_changed.emit(False)
        if thread is None:
            return
        ok = thread.ok
        thread.deleteLater()
        if not ok:
            return
        # 清理已不在扫描结果中的条目。用 seen 集合做 O(1) 判断，
        # 只对少量"不在结果中"的条目补做 isfile（兼容扫描期间 dirwatch 新增），
        # 避免对 50 万条逐条 os.path.isfile（实测 40 万次要 7.6 秒）。
        seen = getattr(thread, "_seen", None)
        if seen is None:
            kept = self.files
        else:
            kept = [entry for entry in self.files
                    if entry["key"] in seen or os.path.isfile(entry["path"])]
        removed = len(self.files) - len(kept)
        if removed:
            self.files = kept
            self._by_key = {entry["key"]: entry for entry in kept}
        self.scannedAt = int(time.time())
        self._roots_saved = list(self.roots)
        self.save()
        if removed:
            self.scan_finished.emit(0, removed, len(self.files))

    def rebuild(self):
        return self.start_scan()

    # ------------------------------------------------------------ query
    def get(self, key):
        return self._by_key.get(key)

    @staticmethod
    def _score_token(entry, token):
        # 用户输入保留原样传进来，必须先小写化再与小写字段比较
        token = token.lower()
        name, alias = entry["_name_l"], entry["_alias_l"]
        if token == name or (alias and token == alias):
            score = 1000
        elif name.startswith(token) or (alias and alias.startswith(token)):
            score = 900
        elif entry["_acronym"].startswith(token):
            score = 850
        elif entry["_pinyin"].startswith(token):
            score = 800
        elif entry["_pinyin_full"].startswith(token) or entry["_alias_pinyin_full"].startswith(token):
            score = 780
        elif token in name or (alias and token in alias):
            score = 700
        elif token in entry["_pinyin"]:
            score = 600
        elif token in entry["_pinyin_full"] or token in entry["_alias_pinyin_full"]:
            score = 580
        elif token in entry["_acronym"]:
            score = 550
        elif token.startswith(".") and token[1:] and entry["ext"] == token:
            score = 500
        elif token in entry["_dir_l"]:
            score = 400
        else:
            score = fuzzy.fuzzy_hit(token, (entry["_name_l"], entry["_alias_l"],
                                            entry["_pinyin_full"], entry["_alias_pinyin_full"],
                                            entry["_pinyin"], entry["_acronym"]))
            if not score:
                return 0
        if entry["pinned"]:
            score += 300
        return score + ranking.smart_weight(entry)

    def visible_files(self):
        self.ensure_loaded()
        return [entry for entry in self.files if not entry["hidden"]]

    @staticmethod
    def _quick_hit(entry, token):
        """廉价预筛：token 是否可能命中该条目的任一常规匹配字段。

        字段集合与 _score_token 的常规命中路径一致；宁可多筛不可漏。
        单个 `in` 是 C 级操作，比完整的十多个分支评分快数倍。
        """
        return (token in entry["_name_l"] or token in entry["_alias_l"] or
                token in entry["_acronym"] or token in entry["_pinyin"] or
                token in entry["_pinyin_full"] or token in entry["_alias_pinyin_full"] or
                token in entry["ext"] or token in entry["_dir_l"])

    def search(self, keyword, limit=MAX_RESULTS):
        """搜索文件。keyword 支持布尔语法与字段过滤，评分沿用原有加权。"""
        expr = Q.parse(keyword)
        entries = self.visible_files()
        if expr.is_all():
            entries.sort(key=lambda e: (not e["pinned"], -ranking.smart_weight(e),
                                        e["name"].lower()))
            return entries[:limit]
        # 两段式：先用「必要条件」文本词廉价筛候选，再完整评分。
        # required_text_terms 只取 AND 链上的 text 词，保证不漏结果。
        # 3–12 字符的词可能触发 fuzzy 编辑距离容错（in 判断筛不出来），跳过预筛。
        required = expr.required_text_terms()
        if required and not any(fuzzy.MIN_LEN <= len(t) <= fuzzy.MAX_LEN for t in required):
            entries = [e for e in entries
                       if all(self._quick_hit(e, token) for token in required)]
        scored = []
        for entry in entries:
            matched, total = Q.evaluate(expr, entry, self._score_token)
            if matched:
                scored.append((total, entry))
        scored.sort(key=lambda pair: (-pair[0], len(pair[1]["name"]),
                                      pair[1]["name"].lower()))
        return [entry for _score, entry in scored[:limit]]

    def hidden_files(self):
        self.ensure_loaded()
        return [entry for entry in self.files if entry["hidden"]]

    # ----------------------------------------------------------- mutate
    def record_use(self, key):
        entry = self.get(key)
        if entry is None:
            return
        entry["useCount"] = int(entry["useCount"] or 0) + 1
        entry["lastUsed"] = int(time.time())
        self.schedule_save()

    def set_alias(self, key, alias):
        entry = self.get(key)
        if entry is None:
            return False
        entry["alias"] = str(alias or "").strip()
        self._prepare(entry)
        self.save()
        return True

    def set_pinned(self, key, pinned):
        entry = self.get(key)
        if entry is None:
            return False
        entry["pinned"] = bool(pinned)
        self.save()
        return True

    def set_hidden(self, key, hidden):
        entry = self.get(key)
        if entry is None:
            return False
        entry["hidden"] = bool(hidden)
        self.save()
        return True
