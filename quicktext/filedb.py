"""文件索引的 SQLite 存储层（B 方案核心）。

设计要点：
- 每线程一连接（Qt 线程亲和 + SQLite 官方建议），threading.local 管理；
- WAL 模式：搜索读不阻塞增量写，busy_timeout 兜底并发写冲突；
- 拼音/首字母/小写字段写入时算好存列；hay 列聚合全部可检索文本，
  由 FTS5 trigram 索引承担 ≥3 字符子串检索（实测 49 万行 O(1) 级）；
  <3 字符短词回退单列覆盖索引 LIKE，中文 1-2 字词回退 name_l LIKE 扫描；
- 元数据（别名/置顶/隐藏/使用次数）单行 UPDATE，不触碰索引主体；
- 返回的条目 dict 与旧 JSON 实现字段完全同构，launcher/query 层零改动。

表结构：files 一行为一个文件；fts_hay 为外部内容 FTS5 索引（触发器维护）；
meta 表存 scannedAt / roots 等标量。
"""
import os
import re
import sqlite3
import threading
import time

from . import fuzzy
from . import pinyin as PY
from . import query as Q
from . import ranking

# 检索护栏：预筛候选上限。宁多筛不漏筛，精排在 Python 完成。
PREFILTER_LIMIT = 3000
# 无必要文本词的整表回扫（纯字段/正则/OR 查询）每 N 行让出一次 GIL，
# 保证 UI 线程（同进程另一线程）不被饿死。
GIL_YIELD_ROWS = 5000
# trigram 分词器要求模式串 >= 3 字符（按 unicode 码位计）
TRIGRAM_MIN = 3

_SPLIT = re.compile(r"[\s\-_·（）()\[\]/\\,，.。:：]+")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id          INTEGER PRIMARY KEY,
    key         TEXT NOT NULL UNIQUE,      -- 小写绝对路径（与旧实现一致）
    path        TEXT NOT NULL,
    name        TEXT NOT NULL,
    dir         TEXT NOT NULL,
    ext         TEXT NOT NULL DEFAULT '',
    size        INTEGER NOT NULL DEFAULT 0,
    mtime       REAL NOT NULL DEFAULT 0,
    alias       TEXT NOT NULL DEFAULT '',
    pinned      INTEGER NOT NULL DEFAULT 0,
    hidden      INTEGER NOT NULL DEFAULT 0,
    use_count   INTEGER NOT NULL DEFAULT 0,
    last_used   INTEGER NOT NULL DEFAULT 0,
    name_l      TEXT NOT NULL DEFAULT '',
    stem_l      TEXT NOT NULL DEFAULT '',
    dir_l       TEXT NOT NULL DEFAULT '',
    alias_l     TEXT NOT NULL DEFAULT '',
    py          TEXT NOT NULL DEFAULT '',  -- 词首字母串（stem）
    pyfull      TEXT NOT NULL DEFAULT '',  -- 全拼串（stem）
    appyfull    TEXT NOT NULL DEFAULT '',  -- 别名全拼
    acr         TEXT NOT NULL DEFAULT '',  -- 分词首字母缩写（年度报告→ndbg2025）
    hay         TEXT NOT NULL DEFAULT ''   -- 可检索字段拼接，FTS 与 LIKE 共用
);
CREATE INDEX IF NOT EXISTS idx_browse ON files(hidden, pinned DESC, use_count DESC);
CREATE INDEX IF NOT EXISTS idx_recent ON files(hidden, pinned DESC, last_used DESC);
CREATE INDEX IF NOT EXISTS idx_name   ON files(hidden, name_l);
-- 短词（<3 字符）LIKE 与 fuzzy 长度带兜底列
CREATE INDEX IF NOT EXISTS ix_py    ON files(py);
CREATE INDEX IF NOT EXISTS ix_acr   ON files(acr);
CREATE INDEX IF NOT EXISTS ix_ext   ON files(ext);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS fts_hay USING fts5(
    hay, content='files', content_rowid='id', tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS files_ai AFTER INSERT ON files BEGIN
    INSERT INTO fts_hay(rowid, hay) VALUES (new.id, new.hay);
END;
CREATE TRIGGER IF NOT EXISTS files_ad AFTER DELETE ON files BEGIN
    INSERT INTO fts_hay(fts_hay, rowid, hay) VALUES('delete', old.id, old.hay);
END;
CREATE TRIGGER IF NOT EXISTS files_au AFTER UPDATE OF alias ON files BEGIN
    UPDATE files SET hay = 1 WHERE id = new.id;  -- 占位，见下方注释
END;
"""
# 注意：SQLite 触发器不能修改触发它自身的表（"cannot UPDATE ... from trigger"
# 实际允许，但 hay 需按新 alias 重算，触发器内无法调用 Python 函数）。
# 因此别名更新由 set_alias() 显式重算 hay，此触发器删除重建为仅同步 FTS：
_SCHEMA = _SCHEMA.replace(
    """CREATE TRIGGER IF NOT EXISTS files_au AFTER UPDATE OF alias ON files BEGIN
    UPDATE files SET hay = 1 WHERE id = new.id;  -- 占位，见下方注释
END;""",
    """CREATE TRIGGER IF NOT EXISTS files_au AFTER UPDATE OF hay ON files BEGIN
    INSERT INTO fts_hay(fts_hay, rowid, hay) VALUES('delete', old.id, old.hay);
    INSERT INTO fts_hay(rowid, hay) VALUES (new.id, new.hay);
END;""")

# 行→dict 的列顺序
_COLS = ("id", "key", "path", "name", "dir", "ext", "size", "mtime", "alias",
         "pinned", "hidden", "use_count", "last_used",
         "name_l", "stem_l", "dir_l", "alias_l", "py", "pyfull", "appyfull", "acr")
_SELECT = "SELECT " + ", ".join(_COLS) + " FROM files"


def _esc_like(text):
    """转义 LIKE 模式中的 % _ \\，配合 ESCAPE '\\' 使用。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def acronym(name):
    """与旧实现一致的分词首字母缩写。"""
    out = []
    for token in _SPLIT.split(name):
        if not token:
            continue
        letters = PY.initials(token)
        if letters:
            if token[0].isascii() and not token.isdigit():
                out.append(letters[0])
            else:
                out.append(letters)
    return "".join(out).lower()


def hay_of(name, alias, dir_l, ext, py, pyfull, appyfull, acr):
    """拼接可检索字段。Python 精排是最终裁判，FTS/LIKE 只负责超集召回。"""
    return " ".join((name, alias, dir_l, ext, py, pyfull, appyfull, acr))


def compute_fields(name, alias=""):
    """由文件名与别名算出派生列（扫描/新增时调用一次）。"""
    stem = os.path.splitext(name)[0]
    return {
        "name_l": name.lower(),
        "stem_l": stem.lower(),
        "alias_l": (alias or "").lower(),
        "py": PY.initials(stem),
        "pyfull": PY.full(stem),
        "appyfull": PY.full(alias) if alias else "",
        "acr": acronym(stem),
    }


class FileDB:
    """线程安全的文件索引存储。所有公开方法可跨线程调用。"""

    def __init__(self, path):
        self.path = path
        self._local = threading.local()
        self._write_lock = threading.Lock()
        conn = self._conn()
        conn.executescript(_SCHEMA)
        conn.commit()

    # ------------------------------------------------------------ 连接
    def _conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=5.0, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=3000")
            # mmap 降低上限：RSS 计入的是实际访问页，小 mmap 足够热点页；
            # 避免风暴期统计口径上 RSS 虚高
            conn.execute("PRAGMA mmap_size=67108864")
            conn.executescript(_SCHEMA)
            conn.commit()
            self._local.conn = conn
        return conn

    def close(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.commit()
                conn.close()
            except sqlite3.Error:
                pass
            self._local.conn = None

    # ------------------------------------------------------------ 行↔dict
    @staticmethod
    def _row_to_entry(row):
        (i, key, path, name, dir_, ext, size, mtime, alias,
         pinned, hidden, use_count, last_used,
         name_l, stem_l, dir_l, alias_l, py, pyfull, appyfull, acr) = row
        return {
            "key": key, "path": path, "name": name, "dir": dir_, "ext": ext,
            "size": size, "mtime": mtime, "alias": alias,
            "pinned": bool(pinned), "hidden": bool(hidden),
            "useCount": use_count, "lastUsed": last_used,
            "_kind": "file",
            "_name_l": name_l, "_stem_l": stem_l, "_dir_l": dir_l,
            "_alias_l": alias_l, "_pinyin": py, "_pinyin_full": pyfull,
            "_alias_pinyin_full": appyfull, "_acronym": acr,
        }

    # ------------------------------------------------------------ meta
    def get_meta(self, key, default=None):
        row = self._conn().execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self._write_lock:
            conn = self._conn()
            conn.execute("INSERT INTO meta(k,v) VALUES(?,?) "
                         "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(value)))
            conn.commit()

    def count(self, hidden=False):
        sql = "SELECT COUNT(*) FROM files" + (" WHERE hidden=1" if hidden else "")
        return self._conn().execute(sql).fetchone()[0]

    def size_bytes(self):
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0

    # ------------------------------------------------------------ 写入
    def upsert_many(self, entries):
        """entries: 已含派生字段 dict 列表。单事务批量写入，
        冲突时保留用户元数据（别名/置顶/隐藏/使用次数）——只补基础字段。"""
        if not entries:
            return 0
        rows = []
        for e in entries:
            rows.append((
                e["key"], e["path"], e["name"], e["dir"], e.get("ext", ""),
                int(e.get("size") or 0), float(e.get("mtime") or 0),
                e.get("alias", ""), int(bool(e.get("pinned"))), int(bool(e.get("hidden"))),
                int(e.get("useCount") or 0), int(e.get("lastUsed") or 0),
                e["_name_l"], e["_stem_l"], e["_dir_l"], e["_alias_l"],
                e["_pinyin"], e["_pinyin_full"], e["_alias_pinyin_full"], e["_acronym"],
                hay_of(e["name"], e.get("alias", ""), e["_dir_l"], e.get("ext", ""),
                       e["_pinyin"], e["_pinyin_full"], e["_alias_pinyin_full"],
                       e["_acronym"]),
            ))
        sql = ("INSERT INTO files (key, path, name, dir, ext, size, mtime, alias, "
               "pinned, hidden, use_count, last_used, name_l, stem_l, dir_l, alias_l, "
               "py, pyfull, appyfull, acr, hay) VALUES (" + ",".join("?" * 21) +
               ") ON CONFLICT(key) DO NOTHING")
        with self._write_lock:
            conn = self._conn()
            conn.executemany(sql, rows)
            conn.commit()
        return len(rows)

    def delete_keys(self, keys):
        if not keys:
            return
        with self._write_lock:
            conn = self._conn()
            conn.executemany("DELETE FROM files WHERE key=?", [(k,) for k in keys])
            conn.commit()

    def delete_missing(self, keep_keys):
        """删除不在 keep_keys 集合中的条目（重扫收尾清理）。
        keep_keys 可能很大（50 万），先灌入临时表再 JOIN 删除。
        不在 keep 中的条目仅当磁盘上确实不存在时才删除——扫描期间
        dirwatch 新增的文件不在扫描快照里，不能误删（与旧实现兜底一致）。"""
        with self._write_lock:
            conn = self._conn()
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS _keep (key TEXT PRIMARY KEY)")
            conn.execute("DELETE FROM _keep")
            conn.executemany("INSERT OR IGNORE INTO _keep(key) VALUES (?)",
                             [(k,) for k in keep_keys])
            stale = conn.execute(
                "SELECT key, path FROM files WHERE key NOT IN (SELECT key FROM _keep)"
            ).fetchall()
            victims = [k for k, p in stale if not os.path.isfile(p)]
            if victims:
                conn.executemany("DELETE FROM files WHERE key=?",
                                 [(k,) for k in victims])
            conn.execute("DROP TABLE _keep")
            conn.commit()
            return len(victims)

    def clear(self):
        with self._write_lock:
            conn = self._conn()
            conn.execute("DELETE FROM files")
            conn.commit()

    # ------------------------------------------------------------ 元数据更新
    def record_use(self, key):
        with self._write_lock:
            conn = self._conn()
            conn.execute("UPDATE files SET use_count=use_count+1, last_used=? WHERE key=?",
                         (int(time.time()), key.lower()))
            conn.commit()

    def exists(self, key):
        row = self._conn().execute("SELECT 1 FROM files WHERE key=? LIMIT 1",
                                   (key.lower(),)).fetchone()
        return row is not None

    def update_size_mtime(self, key, size, mtime):
        """modified 事件：只刷新大小与时间，保留别名/置顶/使用次数。"""
        with self._write_lock:
            conn = self._conn()
            conn.execute("UPDATE files SET size=?, mtime=? WHERE key=?",
                         (int(size), float(mtime), key.lower()))
            conn.commit()

    def set_alias(self, key, alias):
        """别名变更需重算 alias_l/appyfull/hay（hay 由触发器同步 FTS）。"""
        with self._write_lock:
            conn = self._conn()
            row = conn.execute("SELECT name, dir, ext, py, pyfull, acr FROM files "
                               "WHERE key=?", (key.lower(),)).fetchone()
            if row is None:
                return
            name, dir_, ext, py, pyfull, acr = row
            conn.execute(
                "UPDATE files SET alias=?, alias_l=?, appyfull=?, hay=? WHERE key=?",
                (alias, alias.lower(), PY.full(alias) if alias else "",
                 hay_of(name, alias, dir_.lower(), ext, py, pyfull,
                        PY.full(alias) if alias else "", acr),
                 key.lower()))
            conn.commit()

    def set_flag(self, key, column, value):
        assert column in ("pinned", "hidden")
        with self._write_lock:
            conn = self._conn()
            conn.execute("UPDATE files SET %s=? WHERE key=?" % column,
                         (int(bool(value)), key.lower()))
            conn.commit()

    # ------------------------------------------------------------ 查询
    def _fetch(self, sql, params=()):
        rows = self._conn().execute(sql, params).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def get(self, key):
        rows = self._fetch(_SELECT + " WHERE key=?", (key.lower(),))
        return rows[0] if rows else None

    def visible_entries(self, limit=5000):
        return self._fetch(_SELECT + " WHERE hidden=0 ORDER BY pinned DESC, "
                           "use_count DESC, name LIMIT ?", (limit,))

    def hidden_entries(self, limit=1000):
        return self._fetch(_SELECT + " WHERE hidden=1 ORDER BY name LIMIT ?", (limit,))

    # ---- 预筛：≥3 字符走 FTS trigram；短 ASCII 词走列索引 LIKE；其余 name_l 扫描 ----
    @staticmethod
    def _fts_query(tokens):
        """构造 trigram MATCH 串：每个必要词是一个带引号的短语，AND 组合。
        词内的引号转义为两个引号。"""
        parts = []
        for t in tokens:
            parts.append('"%s"' % t.replace('"', '""'))
        return " AND ".join(parts)

    def _prefilter(self, expr):
        """预筛策略（返回 (主查询SQL, 参数, fuzzy并集SQL, fuzzy参数)；SQL=None 需整表回扫）。

        - ≥3 字符必要词 → FTS trigram MATCH（hay 含 name/alias/dir/ext/py/pyfull/acr，
          是旧 _quick_hit 字段集的超集，假阳性由精排剔除）；
        - <3 字符必要词 → 列索引 LIKE 包含匹配（1-2 词无法走 trigram）；
        - 3-12 字符必要词附加 fuzzy 并集通道：编辑距离≤1 的词 FTS 召不回，
          用 LENGTH(name_l/stem_l/alias_l) ∈ len±1 放宽召回，交给精排裁定。
        """
        required = [t.lower() for t in expr.required_text_terms() if t]
        if not required:
            return None, None, None, None
        long_terms = [t for t in required if len(t) >= TRIGRAM_MIN]
        short_terms = [t for t in required if len(t) < TRIGRAM_MIN]
        if long_terms:
            sql = (_SELECT + " WHERE hidden=0 AND files.rowid IN "
                   "(SELECT rowid FROM fts_hay WHERE fts_hay MATCH ?)")
            params = [self._fts_query(long_terms)]
            for token in short_terms:
                sql += " AND (files.hay LIKE ? ESCAPE '\\')"
                params.append("%" + _esc_like(token) + "%")
        else:
            # 1-2 字符短词：trigram 索引不适用，LIKE '%x%' 也走不了 B 树索引，
            # 直接 hay 全表扫描（~250ms）。要点：SQLite 执行期释放 GIL，
            # 且搜索运行在 _SearchWorker 线程，UI 线程不受影响。
            conds, params = [], []
            for token in short_terms:
                conds.append("hay LIKE ? ESCAPE '\\'")
                params.append("%" + _esc_like(token) + "%")
            sql = _SELECT + " WHERE hidden=0 AND " + " AND ".join(conds)
        fuzzy_sql = fuzzy_params = None
        fuzzy_terms = [t for t in required if fuzzy.MIN_LEN <= len(t) <= fuzzy.MAX_LEN]
        if fuzzy_terms:
            # 长度带扫描是全表 SQL（C 级，百 ms），仅在精排后命中不足时才执行，
            # 见 search()。字段集与 fuzzy_hit 一致（6 个候选字段）。
            or_conds, fp = [], []
            for token in fuzzy_terms:
                lo, hi = len(token) - 1, len(token) + 1
                or_conds.append("(LENGTH(name_l) BETWEEN ? AND ? OR "
                                "LENGTH(stem_l) BETWEEN ? AND ? OR "
                                "LENGTH(alias_l) BETWEEN ? AND ? OR "
                                "LENGTH(py) BETWEEN ? AND ? OR "
                                "LENGTH(pyfull) BETWEEN ? AND ? OR "
                                "LENGTH(acr) BETWEEN ? AND ?)")
                fp.extend([lo, hi] * 6)
            fuzzy_sql = _SELECT + " WHERE hidden=0 AND (" + " OR ".join(or_conds) + ")"
            fuzzy_params = fp
        return sql, params, fuzzy_sql, fuzzy_params

    def search(self, keyword, limit=60, scorer=None):
        """搜索。scorer(entry, token)->int 由调用方注入（默认本模块评分函数）。

        流程与旧实现一致：预筛候选 → Python 按 query AST 完整求值评分。
        """
        expr = Q.parse(keyword)
        scorer = scorer or FileScorer(self)
        if expr.is_all():
            return self._browse(limit)
        main_sql, params, fuzzy_sql, fuzzy_params = self._prefilter(expr)
        if main_sql is None:
            candidates = self._scan_all(expr, scorer)
        else:
            candidates = self._fetch(main_sql + " LIMIT ?", params + [PREFILTER_LIMIT])

        def _rank(entries):
            scored = []
            for entry in entries:
                matched, total = Q.evaluate(expr, entry, scorer.score)
                if matched:
                    scored.append((total, entry))
            scored.sort(key=lambda p: (-p[0], len(p[1]["name"]), p[1]["name"].lower()))
            return [e for _s, e in scored[:limit]]

        result = _rank(candidates)
        # fuzzy 通道是长度带全表扫描（SQL 级 ~百 ms），仅在常规通道命中不足时补跑，
        # 正确性无损（编辑距离容错本就排在最后一名），typo 查询也能命中
        if fuzzy_sql and len(result) < limit:
            have = {e["key"] for e in result}
            extra = [e for e in self._fetch(fuzzy_sql + " LIMIT ?",
                                            fuzzy_params + [PREFILTER_LIMIT])
                     if e["key"] not in have]
            if extra:
                merged = _rank(result + extra)
                if len(merged) >= len(result):
                    result = merged
        return result

    def _browse(self, limit):
        """空关键词浏览：三路头部（高频/最新/名称）合并精排。
        smart_weight 的新鲜度半衰期使纯 use_count 排序不够，需要 last_used 头补。"""
        conn = self._conn()
        merged = {}

        def _add(order, extra=""):
            sql = _SELECT + " WHERE hidden=0%s ORDER BY %s LIMIT 500" % (extra, order)
            for r in conn.execute(sql).fetchall():
                e = self._row_to_entry(r)
                merged[e["key"]] = e

        _add("pinned DESC, use_count DESC")
        _add("pinned DESC, last_used DESC")
        _add("name_l", " AND use_count=0 AND last_used=0")
        rows = list(merged.values())
        rows.sort(key=lambda e: (not e["pinned"], -ranking.smart_weight(e),
                                 e["name"].lower()))
        return rows[:limit]

    def _scan_all(self, expr, scorer):
        """纯字段/正则/OR 查询的整表游标扫描。每 GIL_YIELD_ROWS 行 sleep(0) 让出 GIL。"""
        conn = self._conn()
        cur = conn.execute(_SELECT + " WHERE hidden=0")
        out = []
        for i, row in enumerate(cur):
            if i and i % GIL_YIELD_ROWS == 0:
                time.sleep(0)
            entry = self._row_to_entry(row)
            if Q.evaluate(expr, entry, scorer.score)[0]:
                out.append(entry)
                if len(out) >= PREFILTER_LIMIT:
                    break
        return out

    # ------------------------------------------------------------ 维护
    def integrity(self):
        """FTS 与主表一致性检查（迁移后调用一次即可）。返回问题列表。"""
        conn = self._conn()
        problems = []
        try:
            row = conn.execute("INSERT INTO fts_hay(fts_hay) VALUES('integrity-check')").fetchone()
        except sqlite3.DatabaseError as exc:
            problems.append(str(exc))
        n_files = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        n_fts = conn.execute("SELECT COUNT(*) FROM fts_hay").fetchone()[0]
        if n_files != n_fts:
            problems.append("row mismatch files=%d fts=%d" % (n_files, n_fts))
        return problems

    def rebuild_fts(self):
        with self._write_lock:
            conn = self._conn()
            conn.execute("INSERT INTO fts_hay(fts_hay) VALUES('rebuild')")
            conn.commit()

    def stats(self):
        conn = self._conn()
        n = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        pins = conn.execute("SELECT COUNT(*) FROM files WHERE pinned=1").fetchone()[0]
        hid = conn.execute("SELECT COUNT(*) FROM files WHERE hidden=1").fetchone()[0]
        al = conn.execute("SELECT COUNT(*) FROM files WHERE alias<>''").fetchone()[0]
        return {"entries": n, "pinned": pins, "hidden": hid, "aliased": al}


class FileScorer:
    """评分入口（保持与旧 _score_token 一致；预留 db 便于未来 SQL 化）。"""

    def __init__(self, db):
        self.db = db

    @staticmethod
    def score(entry, token):
        return score_token(entry, token)


def score_token(entry, token):
    """与旧 fileindex._score_token 完全一致的评分函数。"""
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


def make_entry(path, name=None, dir_=None, size=None, mtime=None, ext=None,
               alias="", pinned=False, hidden=False, use_count=0, last_used=0):
    """由磁盘路径构建完整条目 dict（含派生列），供扫描线程与迁移使用。"""
    name = name if name is not None else os.path.basename(path)
    dir_ = dir_ if dir_ is not None else os.path.dirname(path)
    stem, _dot_ext = os.path.splitext(name)
    ext = ext if ext is not None else _dot_ext.lower()
    f = compute_fields(name, alias)
    return {
        "key": path.lower(), "path": path, "name": name, "dir": dir_, "ext": ext,
        "size": int(size or 0), "mtime": float(mtime or 0), "alias": alias,
        "pinned": bool(pinned), "hidden": bool(hidden),
        "useCount": int(use_count or 0), "lastUsed": int(last_used or 0),
        "_kind": "file",
        "_name_l": f["name_l"], "_stem_l": f["stem_l"],
        "_dir_l": (dir_ or "").lower(), "_alias_l": f["alias_l"],
        "_pinyin": f["py"], "_pinyin_full": f["pyfull"],
        "_alias_pinyin_full": f["appyfull"], "_acronym": f["acr"],
    }
