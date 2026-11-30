"""测量 QuickText 各数据结构的真实内存占用（仅离线测量，不启动 GUI）。"""
import sys, os, time, tracemalloc

sys.path.insert(0, r"D:\软件开发\楼月")
from quicktext import pinyin
from quicktext.fileindex import new_file

def report(label, fn):
    tracemalloc.start()
    t0 = time.perf_counter()
    obj = fn()
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    dt = time.perf_counter() - t0
    print(f"{label:<38} {cur/1048576:8.1f} MB   (加载耗时 {dt:.2f}s)")
    return obj

# 1) 拼音数据模块
def load_pinyin():
    from quicktext import pinyin_data, pinyin_full_data
    return (pinyin_data.INITIALS, pinyin_full_data.FULL_PINYIN)

pymod = report("拼音数据 (INITIALS + FULL_PINYIN)", load_pinyin)

# 2) 生成 50 万条真实风格的文件条目（模拟 FileIndex.load + _prepare）
NAMES = [
    ("年度总结报告2025最终版.docx", "C:/users/zhang/documents/work/公司文件/2025年度"),
    ("QuickText v0.1.2 installer.exe", "D:/software/tools/download"),
    ("会议室纪要-第38周.md", "C:/users/zhang/documents/work/会议记录"),
    ("main.cpython-313.pyc", "D:/软件开发/楼月/quicktext/__pycache__"),
    ("投资组合分析表格_final.xlsx", "C:/users/zhang/documents/理财"),
    ("screenshot_2026-11-30_140922.png", "C:/users/zhang/pictures/screenshots"),
    ("客户名单导出-11月30日.csv", "C:/users/zhang/downloads/export"),
    ("设计稿-首页改版-高保真.psd", "D:/projects/website/design/交付版"),
]

def build_entries(n=500_000):
    entries = []
    for i in range(n):
        name, dirp = NAMES[i % len(NAMES)]
        path = f"{dirp}/{i:06d}_{name}"
        e = new_file(path, 12345, 1764000000.0)
        stem, _ext = os.path.splitext(e["name"])
        e["_name_l"] = e["name"].lower()
        e["_stem_l"] = stem.lower()
        e["_dir_l"] = e["dir"].lower()
        e["_alias_l"] = ""
        e["_kind"] = "file"
        e["_pinyin"] = pinyin.initials(stem)
        e["_pinyin_full"] = pinyin.full(stem)
        e["_alias_pinyin_full"] = ""
        e["_acronym"] = stem.lower()[:8]
        entries.append(e)
    by_key = {e["key"]: e for e in entries}
    return entries, by_key

entries = report("文件索引 50 万条 (files 列表+by_key)", build_entries)

# 3) 10 万条（折算比例参考）
report("文件索引 10 万条（折算参考）", lambda: build_entries(100_000))
