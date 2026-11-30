"""查询表达式：类 Everything 的布尔语法、字段过滤与按代价短路求值。

支持：空格 AND、``|`` OR、``!`` NOT、``()`` 分组、引号短语、
通配符 ``* ?``、``regex:``，以及 ``app: file: ext: dir: path:
size: dm:`` 等字段。节点按代价从低到高求值，昂贵匹配只在必要时执行。
"""
import os
import re
import time
from datetime import datetime, timedelta

# 字段别名：写进表达式时可带连字符，统一去掉后匹配
_FIELDS = {
    "app": "kind_app", "file": "kind_file",
    "ext": "ext", "exts": "ext", "extension": "ext",
    "dir": "dir", "folder": "dir", "path": "path",
    "size": "size",
    "dm": "dm", "datemodified": "dm", "date": "dm", "modified": "dm",
    "regex": "regex", "re": "regex",
    "name": "name", "stem": "stem", "alias": "alias",
}

# 求值代价：AND / OR 内按此升序执行，尽早短路
_COST = {
    "all": 0, "none": 0,
    "kind_app": 0, "kind_file": 0,
    "ext": 1, "size": 1.5, "dm": 2,
    "dir": 3, "path": 3, "name": 4, "stem": 4, "alias": 4,
    "text": 5, "glob": 8, "regex": 10,
}

_SIZE_UNITS = {"b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3, "tb": 1024 ** 4}
_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(b|kb|mb|gb|tb)?$", re.I)
_CMP_RE = re.compile(r"^(>=|<=|!=|>|<|=)?(.*)$", re.S)
_GLOB_RE = re.compile(r"[*?]+")


class QueryError(ValueError):
    """表达式语法错误。"""


class Node:
    """AST 节点。children / compiled 均为惰性字段，避免重复编译正则。"""

    __slots__ = ("op", "value", "children", "cost", "compiled", "extra")

    def __init__(self, op, value="", children=None, extra=None):
        self.op = op
        self.value = value
        self.children = children or []
        self.extra = extra
        base = _COST.get(op, 5)
        if op in ("and", "or"):
            base = max((c.cost for c in self.children), default=base)
        elif op == "not" and self.children:
            base = self.children[0].cost + 0.1
        self.cost = base
        self.compiled = None

    def text_terms(self, include_negated=True):
        """取用于高亮的普通文本词，跳过字段与通配符。"""
        out = []
        if self.op == "text":
            out.append(self.value)
        for child in self.children:
            if child.op == "not":
                if include_negated:
                    out.extend(child.children[0].text_terms(False))
                continue
            out.extend(child.text_terms(include_negated))
        return out

    def required_text_terms(self):
        """取「必然要命中」的文本词，用于搜索前预筛候选集。

        只沿 AND 链收集 text 节点；遇到 OR / NOT / 字段条件就跳过该分支，
        保证返回的词都是必要条件（不匹配则整条表达式必为假）。
        """
        out = []
        if self.op == "text":
            out.append(self.value.lower())
        elif self.op == "and":
            for child in self.children:
                out.extend(child.required_text_terms())
        # or / not / 字段节点都不是必要条件，不收集
        return out

    def is_all(self):
        return self.op == "all"


def _read_quoted(text, i):
    """读取双引号内容，返回 (值, 结束下标)。"""
    out = []
    i += 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            out.append(text[i + 1])
            i += 2
            continue
        if ch == '"':
            return "".join(out), i + 1
        out.append(ch)
        i += 1
    return "".join(out), i


def tokenize(text):
    """切词。括号、竖线、叹号单独成词；字段值中的叹号保持字面量。"""
    tokens = []
    i, n = 0, len(text or "")
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "(":
            tokens.append(("LP", ""))
            i += 1
        elif ch == ")":
            tokens.append(("RP", ""))
            i += 1
        elif ch == "|":
            tokens.append(("OR", ""))
            i += 1
        elif ch == "!":
            tokens.append(("NOT", ""))
            i += 1
        elif ch == '"':
            value, i = _read_quoted(text, i)
            tokens.append(("WORD", value))
        else:
            buf = []
            while i < n and not text[i].isspace() and text[i] not in "()|":
                if text[i] == '"':
                    value, i = _read_quoted(text, i)
                    buf.append(value)
                    continue
                buf.append(text[i])
                i += 1
            tokens.append(("WORD", "".join(buf)))
    return tokens


def _size_number(text):
    match = _SIZE_RE.match((text or "").strip())
    if not match:
        return None
    try:
        return float(match.group(1)) * _SIZE_UNITS.get((match.group(2) or "b").lower(), 1)
    except (TypeError, ValueError):
        return None


def parse_size(spec):
    """解析大小条件，返回 (比较符, 数值) 或 (比较符, 下界, 上界)。"""
    text = (spec or "").strip().lower().replace(" ", "")
    if ".." in text:
        left, right = text.split("..", 1)
        low, high = _size_number(left), _size_number(right)
        return ("range", low, high) if low is not None and high is not None else None
    match = _CMP_RE.match(text)
    op = match.group(1) or "="
    value = _size_number(match.group(2))
    return (op, value) if value is not None else None


def _day_start(dt):
    return datetime(dt.year, dt.month, dt.day).timestamp()


def parse_dm(spec):
    """解析修改日期条件，返回 (比较符, 时间戳) / (比较符, 起, 止)。"""
    text = (spec or "").strip().lower().replace(" ", "")
    if not text:
        return None
    now = time.time()
    today = datetime.now()
    midnight = _day_start(today)
    if text == "today":
        return ("range", midnight, now + 1)
    if text == "yesterday":
        return ("range", midnight - 86400, midnight - 0.001)

    match = _CMP_RE.match(text)
    op, value = match.group(1) or "=", match.group(2)

    unit = {"d": 86400, "day": 86400, "days": 86400,
            "w": 604800, "week": 604800, "weeks": 604800,
            "m": 2592000, "month": 2592000, "months": 2592000,
            "y": 31536000, "year": 31536000, "years": 31536000}
    rel = re.match(r"^(\d+)(d|days?|w|weeks?|m|months?|y|years?)$", value)
    if rel:
        seconds = int(rel.group(1)) * unit[rel.group(2)]
        if op in ("=", ""):
            return ("range", now - seconds, now + 1)
        if op == ">":
            return ("lt", now - seconds)
        if op == "<" or op == ">=":
            return ("gte", now - seconds)
        if op == "<=" or op == "!=":
            # <= 与 != 同义：N 个时间单位之前（不含最近 N 单位）
            return ("lte", now - seconds)

    def iso(stamp):
        try:
            parts = [int(p) for p in stamp.split("-")]
            if len(parts) == 3:
                return _day_start(datetime(parts[0], parts[1], parts[2]))
            if len(parts) == 2:
                return _day_start(datetime(parts[0], parts[1], 1))
            if len(parts) == 1:
                return _day_start(datetime(parts[0], 1, 1))
        except (ValueError, TypeError):
            return None
        return None

    if ".." in value:
        left, right = value.split("..", 1)
        low, high = iso(left), iso(right)
        if low is not None and high is not None:
            return ("range", low, high + 86399.999)
        return None
    stamp = iso(value)
    if stamp is None:
        return None
    if op in ("=", ""):
        return ("range", stamp, stamp + 86399.999)
    return ({"<": "lt", "<=": "lte", ">": "gt", ">=": "gte", "!=": "ne"}.get(op, "range"),
            stamp)


class Parser:
    """递归下降解析器：or := and ('|' and)*，and := unary+。"""

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self):
        token = self.peek()
        self.pos += 1
        return token

    def parse(self):
        node = self.parse_or()
        if self.peek() is not None:
            raise QueryError("表达式中存在多余的括号或符号")
        return node

    def parse_or(self):
        nodes = [self.parse_and()]
        while self.peek() and self.peek()[0] == "OR":
            self.take()
            nodes.append(self.parse_and())
        return _combine("or", nodes)

    def parse_and(self):
        nodes = []
        while True:
            token = self.peek()
            if token is None or token[0] in ("RP", "OR"):
                break
            nodes.append(self.parse_unary())
        return _combine("and", nodes)

    def parse_unary(self):
        token = self.take()
        if token is None:
            raise QueryError("表达式不完整")
        if token[0] == "NOT":
            return Node("not", children=[self.parse_unary()])
        if token[0] == "LP":
            node = self.parse_or()
            nxt = self.peek()
            if nxt is None or nxt[0] != "RP":
                raise QueryError("缺少右括号")
            self.take()
            return node
        if token[0] != "WORD":
            raise QueryError("表达式不完整")
        return self.parse_word(token[1])

    def parse_word(self, word):
        if ":" in word and not word.startswith(":"):
            key, value = word.split(":", 1)
            field = _FIELDS.get(key.strip("-").lower())
            if field:
                return self.parse_field(field, value)
        if _GLOB_RE.search(word):
            return Node("glob", word)
        return Node("text", word)

    @staticmethod
    def parse_field(field, value):
        if field in ("kind_app", "kind_file"):
            return Node(field)
        low = value.strip().lower().lstrip(".")
        if field == "ext":
            parts = [p.strip().lstrip(".") for p in re.split(r"[;,]", low) if p.strip()]
            if not parts:
                return Node("none")
            nodes = [Node("ext", p) for p in parts]
            return _combine("or", nodes) if len(nodes) > 1 else nodes[0]
        if field == "size":
            spec = parse_size(value)
            return Node("size", extra=spec) if spec else Node("none")
        if field == "dm":
            spec = parse_dm(value)
            return Node("dm", extra=spec) if spec else Node("none")
        if field == "regex":
            if not value:
                return Node("none")
            return Node("regex", value)
        if field in ("dir", "path", "name", "stem", "alias"):
            if not low:
                return Node("none")
            return Node(field, low)
        return Node("none")


def _combine(op, nodes):
    if not nodes:
        return Node("all")
    nodes = sorted(nodes, key=lambda n: n.cost)
    return nodes[0] if len(nodes) == 1 else Node(op, children=nodes)


def parse(text):
    """把输入解析为 AST；空输入返回全匹配节点。"""
    try:
        return Parser(tokenize(text)).parse()
    except QueryError:
        # 语法不完整时退化为普通文本搜索，避免输入中途闪现错误结果
        words = [w for t, w in tokenize(text) if t == "WORD" and w]
        return _combine("and", [Node("text", w) for w in words])


def all_of(*nodes):
    """把多个条件用 AND 连接，供界面筛选按钮叠加类型条件。"""
    return _combine("and", [n for n in nodes if n is not None])


def _compile_pattern(node, anchored):
    if node.compiled is not None:
        return node.compiled
    pattern = node.value
    if node.op == "glob":
        parts = []
        for chunk in re.split(r"([*?]+)", pattern):
            if not chunk:
                continue
            if _GLOB_RE.fullmatch(chunk):
                parts.append(".*" if "*" in chunk else ".")
            else:
                parts.append(re.escape(chunk))
        pattern = "".join(parts)
    flags = re.I | re.S
    try:
        node.compiled = re.compile(("^" + pattern + "$") if anchored else pattern, flags)
    except re.error:
        node.compiled = None
    return node.compiled


def _compare_size(spec, size):
    # 仅在缺失元数据时排除；0 字节文件是合法值，必须能命中 size:<1kb、size=0 等条件
    if size is None:
        return False
    op = spec[0]
    if op == "range":
        return spec[1] <= size <= spec[2]
    target = spec[1]
    return {
        ">": size > target, ">=": size >= target, "<": size < target,
        "<=": size <= target, "=": size == target, "!=": size != target,
    }.get(op, False)


def _compare_dm(spec, mtime):
    if mtime is None:
        return False
    op = spec[0]
    if op == "range":
        return spec[1] <= mtime <= spec[2]
    target = spec[1]
    return {
        "gt": mtime > target, "gte": mtime >= target, "lt": mtime < target,
        "lte": mtime <= target, "ne": mtime != target, "range": mtime >= target,
    }.get(op, False)


def _field_match(node, entry):
    op, value = node.op, node.value
    if op == "kind_app":
        return entry.get("_kind") == "app"
    if op == "kind_file":
        return entry.get("_kind") == "file"
    if op == "ext":
        return (entry.get("ext") or os.path.splitext(entry.get("name", ""))[1]).lower().lstrip(".") == value
    if op == "dir":
        return value in (entry.get("_dir_l") or os.path.dirname(entry.get("path", "")).lower())
    if op == "path":
        return value in entry.get("path", "").lower()
    if op == "name":
        return value in entry.get("_name_l", "")
    if op == "stem":
        return value in (entry.get("_stem_l") or os.path.splitext(entry.get("name", ""))[0].lower())
    if op == "alias":
        return value in (entry.get("_alias_l") or (entry.get("alias") or "").lower())
    if op == "size":
        return _compare_size(node.extra, entry.get("size"))
    if op == "dm":
        return _compare_dm(node.extra, entry.get("mtime"))
    if op in ("regex", "glob"):
        pattern = _compile_pattern(node, anchored=False)
        if pattern is None:
            return False
        name = entry.get("name", "")
        return bool(pattern.search(name) or pattern.search(entry.get("alias") or ""))
    return False


def evaluate(node, entry, text_scorer):
    """求值，返回 (是否命中, 得分)。text_scorer(entry, token) -> int。"""
    op = node.op
    if op == "all":
        return True, 0
    if op == "none":
        return False, 0
    if op == "and":
        total = 0
        for child in node.children:
            ok, score = evaluate(child, entry, text_scorer)
            if not ok:
                return False, 0
            total += score
        return True, total
    if op == "or":
        for child in node.children:
            ok, score = evaluate(child, entry, text_scorer)
            if ok:
                return True, score
        return False, 0
    if op == "not":
        ok, _ = evaluate(node.children[0], entry, text_scorer)
        return (not ok), 0
    if op == "text":
        score = text_scorer(entry, node.value)
        return score > 0, score
    return _field_match(node, entry), 0
