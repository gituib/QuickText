"""短查询的编辑距离容错，仅在常规匹配全部失败时启用。

只接受 3–12 字符的查询与候选全值距离 ≤ 1（插入/删除/替换），
长度差 > 1 时 O(1) 排除，避免大索引下逐条计算编辑距离。
"""
MIN_LEN = 3
MAX_LEN = 12
FUZZY_SCORE = 350


def within_one(a, b):
    """判断 a、b 的 Levenshtein 距离是否 ≤ 1；O(n) 时间、O(1) 空间。"""
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diff = 0
        for x, y in zip(a, b):
            if x != y:
                diff += 1
                if diff > 1:
                    return False
        return True
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    i = j = 0
    skipped = False
    while i < la and j < lb:
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            if skipped:
                return False
            skipped = True
            j += 1
    return True


def fuzzy_hit(token, fields):
    """token 与任一候选字段全值距离 ≤ 1 时返回低分，否则 0。"""
    if not token or not (MIN_LEN <= len(token) <= MAX_LEN):
        return 0
    low = token.lower()
    for field in fields:
        if field and within_one(low, field):
            return FUZZY_SCORE
    return 0
