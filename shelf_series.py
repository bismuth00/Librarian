"""ブクログの本棚にある本を、書名からシリーズごとにまとめる"""

import re
import unicodedata
from collections import Counter, defaultdict

import author
import series

NUMBER = r"(?:\d{1,3}|(?:19|20)\d\d|[一二三四五六七八九十壱弐参]+)"
# 「(3)」「(第3巻)」「(vol.3)」「(上)」のような、かっこの中の巻
IN_PARENS = re.compile(
    r"(.+?)\s*\(\s*(?:(?:第|vol(?:ume)?\.?)?\s*({})\s*[巻集]?|[上中下前後]巻?)\s*\)".format(
        NUMBER
    ),
    re.IGNORECASE,
)
# 「題名 3 副題」「題名3 副題」
BEFORE_SUBTITLE = re.compile(r"(.*[^\d第])\s*第?\d{1,3}[巻集]?\s+\D")
# かっこのない巻。上から順に試す
PATTERNS = [
    re.compile(p)
    for p in (
        # 題名3巻 別の表記3巻
        r"(.+?)\s*第?\d{1,3}巻\s",
        # 題名 3、題名3、題名 第3巻
        r"(.*[^\d第])\s*第?\d{1,3}\s*[巻集]?\.?$",
        # 題名 2026、題名 三
        r"(.+?)\s+{}巻?$".format(NUMBER),
        BEFORE_SUBTITLE.pattern,
        # 題名 上、題名上巻
        r"(.+?)(?:\s+[上中下前後]巻?|[上中下前後]巻)$",
        # 題名 II。英字の題名の一部と区別できるよう、英字の直後は除く
        r"(.*[^A-Za-z\s])\s*(?:I{1,3}|IV|VI{0,3})$",
    )
]
# 書名の末尾の「(ビッグ コミックス)」のようなレーベル。中にもう一組のかっこがあることもある
LABEL = re.compile(r"\s*\((?:[^()]|\([^()]*\))*\)$")
# 書名の先頭に「トクマコミックス 」のようなレーベルが付いている巻もある
LABEL_PREFIX = re.compile(r"^\S+コミックス\s+(?=\S)")
# 「刑事(デカ)」のような読みがな。付いている巻と付いていない巻がある
READING = re.compile(r"\s*\([ぁ-ゖァ-ヺー・]+\)")


def split_name(title):
    """書名から巻やレーベルを除いて、シリーズ名にする。巻より後ろの副題も除く"""
    title = unicodedata.normalize("NFKC", title).strip()
    title = LABEL_PREFIX.sub("", title)
    title = re.sub(r"\s*<完>|(?<=\))\s*完(?=\s|$)", "", title).strip()
    # レーベルを除くと「(3)」のような巻も消えてしまうので、先に巻を探す
    if m := IN_PARENS.match(title):
        name, number = m.groups()
        if number:
            # 「題名 7 (7巻)」のように、巻が 2 回書かれていることがある
            return re.sub(r"\s+0*{}$".format(number), "", name)
        # 「題名 7 副題(上)」の上下は、副題の中での順番
        m = BEFORE_SUBTITLE.match(name)
        return m.group(1).strip() if m else name
    while (m := LABEL.search(title)) and m.start():
        title = title[: m.start()]
    for pattern in PATTERNS:
        if (m := pattern.match(title)) and series.normalize(m.group(1)):
            return m.group(1).strip()
    return title


def name_key(name):
    """表記の揺れをなくして、同じシリーズかどうかを比べられるようにする"""
    key = series.normalize(READING.sub("", name)).translate(author.VARIANTS)
    return key or name


def group_books(shelf):
    """2 冊以上あるシリーズを、冊数の多い順に返す"""
    groups = defaultdict(list)
    for book in shelf:
        name = split_name(book["title"])
        groups[name_key(name)].append((name, book))
    result = [
        {
            # 表記が巻によって違うときは、いちばん多いものを使う
            "title": Counter(name for name, _ in group).most_common(1)[0][0],
            "count": len(group),
            # 冊数の多いカテゴリから順に (カテゴリ, 冊数) を並べる
            "categories": Counter(b["category"] for _, b in group).most_common(),
            "asins": {b["asin"] for _, b in group},
        }
        for group in groups.values()
        if len(group) > 1
    ]
    return sorted(result, key=lambda s: (-s["count"], name_key(s["title"])))
