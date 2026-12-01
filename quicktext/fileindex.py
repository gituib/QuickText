"""文件索引：SQLite 存储（filedb）之上的 Qt 门面。

B 方案（SQLite 化）后的结构：
- 存储全部在 files.db（WAL + FTS5 trigram），内存中不再驻留条目列表；
- 磁盘扫描、JSON 迁移、差量清理全部在后台线程完成，主线程只收进度信号；
- dirwatch 变更进入缓冲队列，3 秒聚批一次性增量写库（毫秒级/批），
  彻底告别旧实现"每次变更全量重写 235MB JSON"的循环；
- search/get 返回与旧实现字段同构的 dict，launcher/query 层零改动。

对外信号保持不变：scan_finished(added, removed, total)、
scanning_changed(bool)、scan_progress(label, done, total)。
"""
import json
import os
import time

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from . import filedb
from . import winapi as W
from .dirwatch import DirWatchThread
from .filedb import FileDB

INDEX_FILE = "files.json"          # 旧缓存（仅作一次性迁移来源）
DB_FILE = "files.db"               # 新存储
MAX_RESULTS = 60
MAX_FILES = 500000                 # 全盘索引上限，防极端情况占用过多
RESCAN_AFTER = 3600                # 秒：超过 1 小时再打开搜索时后台重扫
CHUNK = 20000                      # 后台线程每处理 N 条让出一次 GIL
FLUSH_INTERVAL = 3000              # dirwatch 聚批写库间隔（毫秒）

# 所有 QThread 的强引用，保持到 C++ 对象真正销毁为止。
# 仅靠父对象或临时变量持有是不够的：Python GC 可能在 run() 还没返回时
# 析构 QThread 包装对象，触发 qFatal("QThread: Destroyed while thread is still running")。
_live_threads = set()

# stop() 超时后仍在运行的线程临时收容，由 finished 信号负责回收。
_orphan_threads = []


def _track_thread(thread):
    """登记线程强引用；Qt 对象销毁时自动解除，避免运行中 GC。"""
    _live_threads.add(thread)

    def _drop(*_):
        _live_threads.discard(thread)

    thread.destroyed.connect(_drop)
    return thread


def _adopt_orphan_thread(thread):
    """把运行中的线程从父对象摘出来挂到模块级列表，等它跑完再 deleteLater。"""
    thread.setParent(None)
    _orphan_threads.append(thread)

    def _cleanup():
        if thread in _orphan_threads:
            _orphan_threads.remove(thread)
        thread.deleteLater()

    if thread.isRunning():
        thread.finished.connect(_cleanup)
    else:
        _cleanup()

# 这些目录几乎不会放用户想找的文件，跳过它们可显著缩短全盘扫描时间
SKIP_DIRS = {
    "appdata", "windows", "programdata", "$recycle.bin", "system volume information",
    "node_modules", "__pycache__", "venv", "env", "temp", "tmp",
    "onedrivetemp", ".git", ".svn", ".hg", ".idea", ".vscode", ".cache",
}
SKIP_FILE_PREFIXES = ("~$", "desktop.ini", "thumbs.db", ".ds_store")


def db_file() -> str:
    return os.path.join(W.config_dir(), DB_FILE)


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

    网络盘（映射的网络共享）默认不纳入，避免扫描时占用带宽；可在设置里开启；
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
    """遍历搜索目录，返回 (路径, 大小, 修改时间) 三元组列表（仅在后台线程调用）。

    用 os.scandir 而非 os.walk：Windows 上 DirEntry 自带目录枚举缓存，
    entry.stat(follow_symlinks=False) 不再发第二次系统调用，
    50 万文件的元数据采集耗时大幅低于逐条 os.stat 的旧实现。
    seen 可跨批次共享以去重；limit 是全局条目上限（不是单批上限）。
    """
    found = []
    seen = set() if seen is None else seen
    limit = MAX_FILES if limit is None else limit
    for base in roots:
        if not base or not os.path.isdir(base):
            continue
        stack = [base]
        while stack:
            current = stack.pop()
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if not _skip_dir(entry.name, entry.path):
                                    stack.append(entry.path)
                                continue
                            if entry.name.lower().startswith(SKIP_FILE_PREFIXES):
                                continue
                            key = entry.path.lower()
                            if key in seen:
                                continue
                            seen.add(key)
                            try:
                                st = entry.stat(follow_symlinks=False)
                                found.append((entry.path, st.st_size, st.st_mtime))
                            except OSError:
                                found.append((entry.path, 0, 0))
                            if len(seen) >= limit:
                                return found
                        except OSError:
                            # 单个条目的权限/失效问题跳过，不影响整批
                            continue
            except OSError:
                # 全盘扫描会碰到无权访问的目录，跳过即可，不放弃整个批次
                continue
    return found


def new_file(path, size=None, mtime=None) -> dict:
    """构建含全部派生列的条目（filedb.make_entry 的兼容别名）。"""
    return filedb.make_entry(path, size=size, mtime=mtime)


# ---------------------------------------------------------------- 后台线程

class _ScanThread(QThread):
    """磁盘遍历 + 条目构建 + 直接写库，全程不占主线程也不饿死 UI。

    每批（常用目录 / 每个盘根）完成后发信号；收尾在库内做差量清理。
    """

    batch_progress = Signal(str, int, int)        # 批次名, 已完成批次数, 总批次数
    batch_count = Signal(int, int)                # 本批新增, 库内总数
    finished_scan = Signal(bool, int)             # ok, 最终总数

    def __init__(self, batches, db_path, parent=None):
        super().__init__(parent)
        self.batches = batches                    # [(批次名, [目录...]), ...]
        self.db_path = db_path
        self.seen = set()
        self._stop = False

    def stop_soon(self):
        self._stop = True

    def run(self):
        db = FileDB(self.db_path)
        ok = False
        total = 0
        try:
            n = len(self.batches)
            for index, (label, roots) in enumerate(self.batches, 1):
                if self._stop or self.isInterruptionRequested():
                    return
                triples = collect_files(roots, self.seen)
                added = 0
                for i in range(0, len(triples), CHUNK):
                    if self._stop or self.isInterruptionRequested():
                        return
                    entries = [new_file(p, size, mt) for p, size, mt in triples[i:i + CHUNK]]
                    db.upsert_many(entries)
                    added += len(entries)
                    total = db.count()
                    time.sleep(0)                 # 让出 GIL，UI 不受影响
                if added:
                    self.batch_count.emit(added, total)
                self.batch_progress.emit(label, index, n)
            # 差量清理：删除不在本轮扫描结果里的条目；数量记入 meta 供收尾汇报
            removed = db.delete_missing(self.seen)
            db.set_meta("removed_last", removed)
            total = db.count()
            ok = True
        except Exception:
            ok = False
        finally:
            db.close()
        # 自定义信号只交付数据；回调不做线程回收（Qt finished 才做）
        self.finished_scan.emit(ok, total)


class _MigrateThread(QThread):
    """旧 files.json 一次性迁移进 files.db；完成后由主线程改名保留原件。"""

    migrated = Signal(int, int)                   # 条目数, scannedAt
    failed = Signal()

    def __init__(self, json_path, db_path, parent=None):
        super().__init__(parent)
        self.json_path = json_path
        self.db_path = db_path

    def run(self):
        result = None                # (count, scanned_at) 成功 / None 失败
        try:
            with open(self.json_path, "r", encoding="utf-8-sig") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                data = {}
            items = data.get("files") or []
            db = FileDB(self.db_path)
            for i in range(0, len(items), CHUNK):
                entries = []
                for item in items[i:i + CHUNK]:
                    if not isinstance(item, dict) or not item.get("path"):
                        continue
                    path = str(item["path"])
                    e = new_file(path, item.get("size"), item.get("mtime"))
                    e["key"] = str(item.get("key") or e["key"])
                    e["alias"] = str(item.get("alias") or "")
                    e["pinned"] = bool(item.get("pinned", False))
                    e["hidden"] = bool(item.get("hidden", False))
                    e["useCount"] = int(item.get("useCount") or 0)
                    e["lastUsed"] = int(item.get("lastUsed") or 0)
                    if e["alias"]:
                        f = filedb.compute_fields(e["name"], e["alias"])
                        e["_alias_l"] = f["alias_l"]
                        e["_alias_pinyin_full"] = f["appyfull"]
                    entries.append(e)
                db.upsert_many(entries)
                time.sleep(0)
            scanned_at = int(data.get("scannedAt") or 0)
            roots_saved = [str(r) for r in (data.get("roots") or [])]
            db.set_meta("scannedAt", scanned_at)
            db.set_meta("roots", json.dumps(roots_saved))
            count = db.count()
            db.close()
            result = (count, scanned_at)
        except Exception:
            result = None
        # 自定义信号只交付数据；回调不做线程回收（Qt finished 才做）
        if result is not None:
            self.migrated.emit(result[0], result[1])
        else:
            self.failed.emit()


class _FlushThread(QThread):
    """dirwatch 聚批落库：isfile/stat/拼音/写库全部离开主线程。

    一批一次事务，毫秒级；跑完后由主线程收 scan_finished。
    done 信号只交付数据；线程对象的回收统一挂在 Qt 内建 finished 上，
    因为 done 是在 run() 内部发射的，回调里 deleteLater 存在运行中被析构的竞态。
    """

    done = Signal(int, int, int)                  # 新增, 删除, 总数

    def __init__(self, changes, db_path, parent=None):
        super().__init__(parent)
        self.changes = changes
        self.db_path = db_path
        self._result = (0, 0, 0)              # 先算好，run 返回前再 emit

    def run(self):
        added, removed, total = 0, 0, 0
        db = FileDB(self.db_path)
        try:
            add_entries, del_keys, mods = [], set(), []
            for action, path in self.changes:
                key = path.lower()
                if key in del_keys:
                    continue
                if action in ("added", "renamed_new", "modified"):
                    if not os.path.isfile(path):
                        continue
                    if db.exists(key):
                        if action == "modified":
                            try:
                                st = os.stat(path)
                                mods.append((st.st_size, st.st_mtime, key))
                            except OSError:
                                pass
                        continue
                    try:
                        st = os.stat(path)
                        add_entries.append(new_file(path, st.st_size, st.st_mtime))
                    except OSError:
                        continue
                else:
                    del_keys.add(key)
            if del_keys:
                db.delete_keys(list(del_keys))
            for size, mtime, key in mods:
                db.update_size_mtime(key, size, mtime)   # 保留别名/置顶/使用次数
            if add_entries:
                db.upsert_many(add_entries)              # 冲突时保留用户元数据
            if del_keys or mods or add_entries:
                db.set_meta("scannedAt", int(time.time()))
            added, removed, total = len(add_entries), len(del_keys), db.count()
        except Exception:
            pass
        finally:
            db.close()
        # 自定义信号只交付数据；回调不做线程回收（Qt finished 才做）
        self._result = (added, removed, total)
        self.done.emit(added, removed, total)


# ---------------------------------------------------------------- 门面

class FileIndex(QObject):
    """SQLite 索引的 QObject 门面：懒建库、后台扫描/迁移、dirwatch 聚批增量。"""

    scan_finished = Signal(int, int, int)         # 新增、移除、总数
    scanning_changed = Signal(bool)
    scan_progress = Signal(str, int, int)         # 批次名, 已完成批次数, 总批次数

    def __init__(self, path=None, roots=None, include_network=False):
        super().__init__()
        # path 兼容旧调用：传 files.json 时映射到同目录 files.db 并做迁移
        if path and str(path).endswith(".json"):
            self.legacy_json = str(path)
            self.db_path = self.legacy_json[:-5] + ".db"
        elif path:
            self.legacy_json = ""
            self.db_path = str(path)
        else:
            self.db_path = db_file()
            self.legacy_json = index_file()
        self.roots = effective_roots(roots, include_network)
        self._configured_roots = [str(r) for r in (roots or [])]
        self.include_network = bool(include_network)
        self.progress_label = ""
        self.progress_done = 0
        self.progress_total = 0
        self._roots_saved = []

        self._db = None                 # 延迟创建：不碰速搜的会话完全不建库
        self._ready = False             # 库已可用（打开或迁移完成）
        self._loading = False           # 迁移进行中（保持旧 loading 语义）
        self._scanning = False
        self._scan_thread = None
        self._migrate_thread = None
        self._flush_thread = None
        self._watcher = None
        self._stopped = False
        self._pending_scan = False

        # dirwatch 变更缓冲 + 聚批定时器
        self._pending_changes = []
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(FLUSH_INTERVAL)
        self._flush_timer.timeout.connect(self._flush_changes)

    # ------------------------------------------------------------ 库访问
    def _database(self):
        if self._db is None:
            self._db = FileDB(self.db_path)
        return self._db

    @property
    def loading(self):
        return self._loading

    @property
    def scanning(self):
        return self._scanning

    @property
    def loaded(self):
        return self._ready

    def count(self, hidden=False):
        if not self._ready:
            return 0
        return self._database().count(hidden=hidden)

    # ------------------------------------------------------------ 加载/迁移
    def ensure_loaded(self):
        """首次用到文件索引时才建库：迁移旧 JSON 或按过期状态触发后台重扫。

        只要旧 files.json 还在就必须走迁移（迁移成功的标志是它被改名为
        .imported；中途退出留下半成品 db 时重迁移是幂等的）。
        """
        if self._stopped or self._ready or self._loading:
            return
        if not os.path.isfile(self.legacy_json):
            self._open_db()
            return
        self._loading = True
        thread = _track_thread(_MigrateThread(self.legacy_json, self.db_path, self))
        self._migrate_thread = thread
        thread.migrated.connect(self._on_migrated)
        thread.failed.connect(self._on_migrate_failed)

        def _finished(worker=thread):
            if self._migrate_thread is worker:
                self._migrate_thread = None
            worker.deleteLater()

        # 回收必须挂在 Qt 内建 finished 上：自定义信号在 run() 内部发射，
        # 此时线程尚未退出，回调里 deleteLater 有概率在线程结束前析构对象。
        thread.finished.connect(_finished)
        thread.start()

    def _open_db(self):
        db = self._database()
        self._ready = True
        try:
            self._roots_saved = json.loads(db.get_meta("roots") or "[]")
        except ValueError:
            self._roots_saved = []
        # 通知界面缓存已就绪（速搜窗口开着时会自动刷新一次结果）
        self.scan_finished.emit(0, 0, db.count())
        if self.needs_scan():
            self.start_scan()

    def _on_migrated(self, count, _scanned_at):
        self._loading = False
        try:
            if count and os.path.isfile(self.legacy_json):
                os.replace(self.legacy_json, self.legacy_json + ".imported")
        except OSError:
            pass
        if self._stopped:
            return
        self._open_db()

    def _on_migrate_failed(self):
        self._loading = False
        if not self._stopped:
            self._open_db()       # 迁移失败：空库启动 + 自动重扫，不阻塞使用

    def needs_scan(self) -> bool:
        if not self._ready:
            return True
        db = self._database()
        if db.count() == 0:
            return True
        if self._roots_saved != list(self.roots):
            return True
        scanned_at = int(db.get_meta("scannedAt") or 0)
        if not scanned_at:
            return True
        return (time.time() - scanned_at) > RESCAN_AFTER

    # ------------------------------------------------------------ 扫描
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
            # 迁移还在进行：等完成后再扫，避免丢掉缓存里的置顶/别名/使用次数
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
        thread = _track_thread(_ScanThread(batches, self.db_path, self))
        self._scan_thread = thread
        thread.batch_progress.connect(self._on_batch_progress)
        thread.batch_count.connect(self._on_batch_count)
        thread.finished_scan.connect(self._on_scan_done)

        def _finished(worker=thread):
            if self._scan_thread is not worker:
                return
            self._scan_thread = None
            self._scanning = False
            self.scanning_changed.emit(False)
            worker.deleteLater()
            if self._pending_scan and not self._stopped:
                self._pending_scan = False
                self.start_scan()

        # 同上：自定义 finished_scan 只用于交付数据，线程对象在 Qt finished 里回收
        thread.finished.connect(_finished)
        thread.start()
        return True

    def _on_batch_progress(self, label, done, total):
        self.progress_label, self.progress_done, self.progress_total = label, done, total
        self.scan_progress.emit(label, done, total)

    def _on_batch_count(self, added, _total):
        if added:
            self.scan_finished.emit(added, 0, self.count())

    def _on_scan_done(self, ok, total):
        # 只处理扫描结果；状态复位与线程回收统一放到 Qt finished 回调中，
        # 避免 run() 尚未返回时自定义信号回调先把线程删掉。
        if not ok or self._stopped:
            return
        db = self._database()
        removed = int(db.get_meta("removed_last") or 0)
        db.set_meta("removed_last", 0)
        db.set_meta("scannedAt", int(time.time()))
        db.set_meta("roots", json.dumps(list(self.roots)))
        self._roots_saved = list(self.roots)
        self.scan_finished.emit(0, removed, total)

    def rebuild(self):
        return self.start_scan()

    def set_roots(self, roots, include_network=None):
        self._configured_roots = [str(r) for r in (roots or [])]
        if include_network is not None:
            self.include_network = bool(include_network)
        self.roots = effective_roots(self._configured_roots, self.include_network)

    # ------------------------------------------------------------ dirwatch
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
        if self._watcher is not None:
            if list(self._watcher.roots) == roots and self._watcher.isRunning():
                return
            old = self._watcher
            old.stop()
            old.wait(1500)
            if old.isRunning():
                # 超时未退出：必须转交模块级收容，不能等着被 GC 析构
                _adopt_orphan_thread(old)
            self._watcher = None
        thread = _track_thread(DirWatchThread(roots, self))
        self._watcher = thread
        thread.changes.connect(self._on_dir_changes)
        thread.overflow.connect(self.rebuild)   # 缓冲溢出：全量重扫兜底
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _on_dir_changes(self, changes):
        """主线程只做入队；写库交给聚批定时器，避免风暴期逐条落库。"""
        if not self._ready:
            return                  # 未建库：改动会在下次重扫自然纳入
        self._pending_changes.extend(changes)
        self._flush_timer.start()

    def _flush_changes(self):
        """主线程只取出缓冲并派发后台线程；写库完成后若又攒了一批则续跑。"""
        changes, self._pending_changes = self._pending_changes, []
        if not changes or self._stopped or not self._ready:
            return
        if self._flush_thread is not None and self._flush_thread.isRunning():
            # 上一批还在写：新改动并入缓冲，等它的收尾回调再派发，避免并发写序错乱
            self._pending_changes = changes + self._pending_changes
            self._flush_timer.start(FLUSH_INTERVAL)
            return
        thread = _track_thread(_FlushThread(changes, self.db_path, self))
        self._flush_thread = thread
        thread.done.connect(self._on_flush_done)

        def _finished(worker=thread):
            if self._flush_thread is not worker:
                return
            self._flush_thread = None
            worker.deleteLater()
            if not self._stopped and self._pending_changes:
                self._flush_timer.start(0)

        # done 在 run() 内部发射，绝不能在那里回收线程对象
        thread.finished.connect(_finished)
        thread.start()

    def _on_flush_done(self, added, removed, _total):
        if self._stopped:
            return
        if added or removed:
            self.scan_finished.emit(added, removed, self.count())

    # ------------------------------------------------------------ 查询
    def search(self, keyword, limit=MAX_RESULTS):
        if not self._ready:
            self.ensure_loaded()
            return []
        return self._database().search(keyword, limit=limit)

    def get(self, key):
        if not self._ready:
            return None
        return self._database().get(key)

    def visible_files(self):
        if not self._ready:
            self.ensure_loaded()
            return []
        return self._database().visible_entries()

    def hidden_files(self):
        if not self._ready:
            self.ensure_loaded()
            return []
        return self._database().hidden_entries()

    def hidden_count(self):
        """隐藏条目总数（列表 UI 用 hidden_files 限量取，计数要精确）。"""
        if not self._ready:
            return 0
        return self._database().count(hidden=True)

    # ------------------------------------------------------------ 元数据
    def record_use(self, key):
        if not self._ready:
            return
        self._database().record_use(key)

    def set_alias(self, key, alias):
        if not self._ready:
            return False
        self._database().set_alias(key, alias)
        return True

    def set_pinned(self, key, pinned):
        if not self._ready:
            return False
        self._database().set_flag(key, "pinned", pinned)
        return True

    def set_hidden(self, key, hidden):
        if not self._ready:
            return False
        self._database().set_flag(key, "hidden", hidden)
        return True

    # ------------------------------------------------------------ 退出
    def flush(self):
        """收尾：停定时器并把缓冲派发落库（非阻塞）。"""
        if self._flush_timer.isActive():
            self._flush_timer.stop()
        self._flush_changes()

    def stop(self):
        self._stopped = True
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher.wait(1500)
            if self._watcher.isRunning():
                _adopt_orphan_thread(self._watcher)
            self._watcher = None
        thread = self._migrate_thread
        if thread is not None:
            if thread.isRunning():
                thread.wait(20000)
            if thread.isRunning():
                _adopt_orphan_thread(thread)
            else:
                thread.deleteLater()
            self._migrate_thread = None
        thread = self._scan_thread
        if thread is not None:
            thread.stop_soon()
            if thread.isRunning():
                thread.wait(5000)
            if thread.isRunning():
                _adopt_orphan_thread(thread)
            else:
                thread.deleteLater()
            self._scan_thread = None
        self.flush()
        thread = self._flush_thread
        if thread is not None:
            if thread.isRunning():
                thread.wait(5000)
            if thread.isRunning():
                _adopt_orphan_thread(thread)
            else:
                thread.deleteLater()
            self._flush_thread = None
        if self._db is not None:
            self._db.close()
            self._db = None
