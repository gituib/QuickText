"""filedb.py 自测：建库、写入、三类查询路径、元数据更新、跨线程连接，
以及与「旧算法参考实现」（纯 Python 全表扫描，与 JSON 版逻辑一致）的
搜索保真度对比（结果 key 序列必须一致）。

运行：python tools/test_filedb.py
"""
import os
import random
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QCoreApplication  # noqa: E402

app = QCoreApplication.instance() or QCoreApplication([])

from quicktext import filedb as FD          # noqa: E402
from quicktext import query as Q            # noqa: E402

CN_WORDS = ["年度报告", "会议纪要", "项目计划", "合同模板", "发票", "简历",
            "备忘录", "数据备份", "配置说明", "设计方案"]
EN_WORDS = ["report", "meeting", "plan", "draft", "final", "notes", "data",
            "backup", "index", "tmp"]
EXTS = [".docx", ".pdf", ".xlsx", ".txt", ".md", ".zip", ".png"]

FAILED = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (status, name, detail if not cond else ""))
    if not cond:
        FAILED.append(name)


def make_corpus(n=800, base_dir=None):
    """生成含中文名/英文名的条目集合（不落盘，纯 dict，供新旧两实现共用）。"""
    random.seed(42)
    entries = []
    for i in range(n):
        if i % 3 == 0:
            stem = random.choice(CN_WORDS) + random.choice(CN_WORDS) + str(i)
        else:
            stem = random.choice(EN_WORDS) + "_" + random.choice(EN_WORDS) + str(i)
        ext = random.choice(EXTS)
        name = stem + ext
        path = os.path.join(base_dir or "C:/fake/root", "dir%d" % (i % 17), name)
        e = FD.make_entry(path, size=i * 1024, mtime=time.time() - i * 3600)
        if i % 97 == 0:
            e["pinned"] = True
        if i % 89 == 0:
            e["hidden"] = True
        if i % 53 == 0:
            e["alias"] = "别名%d" % i
            f = FD.compute_fields(e["name"], e["alias"])
            e["_alias_l"] = f["alias_l"]
            e["_alias_pinyin_full"] = f["appyfull"]
        if i % 31 == 0:
            e["useCount"] = random.randint(1, 40)
            e["lastUsed"] = int(time.time() - random.randint(0, 30) * 86400)
        entries.append(e)
    return entries


def reference_search(entries, keyword, limit=60):
    """旧 JSON 版 search() 的逐行等价实现（全表 Python 扫描），作为保真基准。"""
    from quicktext import ranking
    expr = Q.parse(keyword)
    vis = [e for e in entries if not e["hidden"]]
    if expr.is_all():
        vis.sort(key=lambda e: (not e["pinned"], -ranking.smart_weight(e),
                                e["name"].lower()))
        return vis[:limit]

    def _score(entry, token):
        return FD.score_token(entry, token)

    scored = []
    for entry in vis:
        matched, total = Q.evaluate(expr, entry, _score)
        if matched:
            scored.append((total, entry))
    scored.sort(key=lambda p: (-p[0], len(p[1]["name"]), p[1]["name"].lower()))
    return [e for _s, e in scored[:limit]]


QUERIES = [
    "",                                   # 空词（all）
    "报告",                                # 中文直接命中 name
    "report",                             # 英文包含
    "年度",                                # 中文词
    "nd",                                 # 拼音首字母前缀
    "ndbg",                               # 缩写
    "nihuiyi",                            # 全拼前缀
    "meeting_draft",                      # 下划线词
    ".pdf",                               # 扩展名点词
    "dir3",                               # 目录命中
    "别名7",                              # 别名命中
    "repot",                              # fuzzy（report 距离1）
    "reprot",                             # fuzzy 换位? 距离2 → 应无结果
    "report !final",                      # AND + NOT
    "报告 | 发票",                          # OR
    "ext:docx 年度",                       # 字段 + 文本
    "size:>100kb",                        # 纯字段
    "dm:today",                           # 日期字段
    "regex:^设计",                         # 正则
    "*计划*",                              # 通配符
    "app:",                               # 仅应用（文件库应全不命中）
    "(报告 | 发票) !pdf",                  # 分组布尔
    "合同 模板 !发票",                      # 多词 AND + NOT
]


def test_storage():
    tmp = tempfile.mkdtemp(prefix="filedb_test_")
    db_path = os.path.join(tmp, "files.db")
    db = FD.FileDB(db_path)
    entries = make_corpus()

    t0 = time.perf_counter()
    db.upsert_many(entries)
    dt = time.perf_counter() - t0
    check("写入 800 条 < 1s", dt < 1.0, "took %.3fs" % dt)
    check("count 正确", db.count() == len(entries), str(db.count()))
    check("hidden 计数", db.count(hidden=True) == sum(1 for e in entries if e["hidden"]))

    g = db.get(entries[0]["key"])
    check("get 字段同构", g is not None and g["name"] == entries[0]["name"]
          and g["pinned"] == entries[0]["pinned"] and g["useCount"] == entries[0]["useCount"])

    # 元数据更新
    k = entries[1]["key"]
    db.record_use(k)
    db.set_alias(k, "测试别名")
    db.set_flag(k, "pinned", True)
    g2 = db.get(k)
    check("record_use", g2["useCount"] == entries[1]["useCount"] + 1, str(g2["useCount"]))
    check("set_alias", g2["alias"] == "测试别名" and g2["_alias_l"] == "测试别名")
    check("set_flag pinned", g2["pinned"] is True)

    # 删除
    victim = entries[2]["key"]
    db.delete_keys([victim])
    check("delete_keys", db.get(victim) is None and db.count() == len(entries) - 1)

    # delete_missing 清理
    keep = [e["key"] for e in entries[3:53]]
    removed = db.delete_missing(keep)
    check("delete_missing", db.count() == 50, str(db.count()))

    # 跨线程连接
    errs = []

    def worker():
        try:
            n = FD.FileDB(db_path).count()
            if n != 50:
                errs.append("thread count=%d" % n)
        except Exception as exc:            # noqa: BLE001
            errs.append(repr(exc))

    th = threading.Thread(target=worker)
    th.start()
    th.join()
    check("跨线程独立连接", not errs, "; ".join(errs))

    # meta
    db.set_meta("scannedAt", "12345")
    check("meta roundtrip", db.get_meta("scannedAt") == "12345")

    db.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return entries


def test_fidelity(entries):
    """同一语料分别灌入参考实现（旧算法）与新 SQLite 实现，逐查询比对 key 序列。"""
    tmp = tempfile.mkdtemp(prefix="filedb_fid_")
    db_path = os.path.join(tmp, "f.db")
    db = FD.FileDB(db_path)
    db.upsert_many(entries)

    mismatch = 0
    for kw in QUERIES:
        want = [e["key"] for e in reference_search(entries, kw, limit=60)]
        got = [e["key"] for e in db.search(kw, limit=60)]
        if want != got:
            mismatch += 1
            print("  查询 %-22r 参考 %d 条 / 新 %d 条" % (kw, len(want), len(got)))
            head_w = [w.split("/")[-1] for w in want[:5]]
            head_g = [g.split("/")[-1] for g in got[:5]]
            print("    参考前5:", head_w)
            print("    新实现前5:", head_g)
    check("搜索保真 %d/%d 查询一致" % (len(QUERIES) - mismatch, len(QUERIES)),
          mismatch == 0)
    db.close()
    shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("== filedb 存储层自测 ==")
    entries = test_storage()
    print("== 与旧实现搜索保真度对比 ==")
    test_fidelity(entries)
    print()
    if FAILED:
        print("失败项:", FAILED)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
