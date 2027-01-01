"""ブクログの本棚にある本を、書名からシリーズごとにまとめる"""

import os
import re
import unicodedata
from collections import Counter, defaultdict

import author
import book_volumes
import series

NUMBER = r"(?:\d{1,3}|(?:19|20)\d\d|[一二三四五六七八九十壱弐参]+)"
# 「(3)」「(第3巻)」「(vol.3)」「(上)」のような、かっこの中の巻
IN_PARENS = re.compile(
    r"(.+?)\s*\(\s*(?:(?:第|vol(?:ume)?\.?)?\s*({})\s*[巻集]?|([上中下前後])巻?)\s*\)".format(
        NUMBER
    ),
    re.IGNORECASE,
)
# 「題名 3 副題」「題名3 副題」
BEFORE_SUBTITLE = re.compile(r"(.*[^\d第])\s*第?(\d{1,3})[巻集]?\s+\D")
# かっこのない巻。上から順に試す。どれも 1 つ目の組が題名、2 つ目の組が巻
PATTERNS = [
    re.compile(p)
    for p in (
        # 題名3巻 別の表記3巻
        r"(.+?)\s*第?(\d{1,3})巻\s",
        # 題名 3、題名3、題名 第3巻
        r"(.*[^\d第])\s*第?(\d{1,3})\s*[巻集]?\.?$",
        # 題名 2026、題名 三
        r"(.+?)\s+({})巻?$".format(NUMBER),
        BEFORE_SUBTITLE.pattern,
        # 題名 上、題名上巻、題名 前編
        r"(.+?)(?:\s+(?=.[巻編]?$)|(?=.巻$))([上中下前後])[巻編]?$",
        # 題名 上 シリーズ名
        r"(.+?)\s+([上中下])\s+\S",
        # 題名 II。英字の題名の一部と区別できるよう、英字の直後は除く
        r"(.*[^A-Za-z\s])\s*(I{1,3}|IV|VI{0,3})$",
    )
]
# 書名の末尾の「(ビッグ コミックス)」のようなレーベル。中にもう一組のかっこがあることもある
LABEL = re.compile(r"\s*\((?:[^()]|\([^()]*\))*\)$")
# 書名の先頭に「トクマコミックス 」のようなレーベルが付いている巻もある
LABEL_PREFIX = re.compile(r"^\S+コミックス\s+(?=\S)")
# 「刑事(デカ)」のような読みがな。付いている巻と付いていない巻がある
READING = re.compile(r"\s*\([ぁ-ゖァ-ヺー・]+\)")

# 平仮名を片仮名にする表。「きんぐだむ」と打っても「キングダム」が見つかるようにする
KATAKANA = {code: code + 0x60 for code in range(ord("ぁ"), ord("ゖ") + 1)}


def split_title(title):
    """書名をシリーズ名と巻に分ける。レーベルと、巻より後ろの副題は除く

    巻は数値で返す。書名に巻がないときや、巻の分からないときは None になる。
    """
    name, volume = split_volume(title)
    return name, series.parse_volume(volume)


def split_volume(title):
    """書名をシリーズ名と、「3」「上」のような巻の表記に分ける。巻がなければ空文字にする"""
    title = unicodedata.normalize("NFKC", title).strip()
    title = LABEL_PREFIX.sub("", title)
    title = re.sub(r"\s*<完>|(?<=\))\s*完(?=\s|$)", "", title).strip()
    # レーベルを除くと「(3)」のような巻も消えてしまうので、先に巻を探す
    if m := IN_PARENS.match(title):
        name, number, part = m.groups()
        if number:
            # 「題名 7 (7巻)」のように、巻が 2 回書かれていることがある
            name = re.sub(r"\s+0*{}$".format(number), "", name)
            return name, number
        # 「題名 7 副題(上)」の上下は、副題の中での順番
        if m := BEFORE_SUBTITLE.match(name):
            name, part = m.groups()
        return name.strip(), part
    while (m := LABEL.search(title)) and m.start():
        title = title[: m.start()]
    for pattern in PATTERNS:
        if (m := pattern.match(title)) and series.normalize(m.group(1)):
            return m.group(1).strip(), m.group(2)
    return title, ""


def name_key(name):
    """表記の揺れをなくして、同じシリーズかどうかを比べられるようにする"""
    key = series.normalize(READING.sub("", name)).translate(author.VARIANTS)
    return key or name


def search_key(name):
    """name_key から、さらに平仮名と片仮名の違いをなくす"""
    return name_key(name).translate(KATAKANA)


def title_order(title):
    """書名と巻の順に並べるための値を返す。巻のない本は、同じ書名の先頭に置く"""
    name, number = split_title(title)
    return search_key(name), -1 if number is None else number, title


def strip_label(title):
    """書名の末尾のレーベルを除く。「(3)」のような、かっこの中の巻は残す"""
    title = unicodedata.normalize("NFKC", title).strip()
    while (m := LABEL.search(title)) and m.start() and not IN_PARENS.fullmatch(title):
        title = title[: m.start()]
    return title


def find_books_by_title(query, books):
    """書名に query を含む本を、書名と巻の順に返す

    レーベルだけに含まれる本は除く。「ジャンプ」で、ジャンプコミックスの本がすべて
    見つかってしまうため。レーベルまで含めて書いた書名では見つかる。
    """
    key = search_key(unicodedata.normalize("NFKC", query).strip())
    # 「キングダム 6」で、60巻台の本が見つからないようにする
    pattern = re.compile(re.escape(key) + (r"(?!\d)" if key[-1:].isdigit() else ""))

    def contains(title):
        m = pattern.search(search_key(unicodedata.normalize("NFKC", title)))
        return m and m.start() < len(search_key(strip_label(title)))

    found = [b for b in books if contains(b["title"])] if key else []
    name, number = split_title(query)
    if not found and number is not None:
        # 「キングダム 第6巻」のように、巻の書き方が本棚の書名と違うとき
        for book in books:
            book_name, book_number = split_title(book["title"])
            if book_number == number and search_key(name) in search_key(book_name):
                found.append(book)
    return sorted(found, key=lambda b: (*title_order(b["title"]), b["asin"]))


def to_entry(book, known):
    """本棚の本に、シリーズ名と巻を付ける。書名で巻が分からなければ、PCのデータの巻を使う"""
    name, volume = split_volume(book["title"])
    number = series.parse_volume(volume)
    if number is None and known:
        volume, number = known["volume"], known["number"]
    return {"book": book, "name": name, "volume": volume, "number": number}


def is_first_volume(entry, numbers, known):
    """「題名」と「題名 2」のように、1巻だけ書名に巻がない本かどうかを返す"""
    if entry["number"] is not None or not numbers or None in numbers:
        return False
    return min(numbers) > 1 and name_key(entry["name"]) in {
        name_key(t) for t in series.split_title(known["title"])[0]
    }


def can_merge(group, other, known):
    """名前の違う2つのまとまりが、同じシリーズの別々の巻かどうかを返す

    公開データの題名は、編や版が違っても同じことがある。同じ巻が両方にあれば、
    「本編」と「外伝」のような別のシリーズとみなす。
    """
    numbers = [e["number"] for e in group]
    others = [e["number"] for e in other]
    for entries, rest in ((group, others), (other, numbers)):
        if None in [e["number"] for e in entries]:
            if len(entries) > 1:
                return False
            data = known[entries[0]["book"]["asin"]]
            if not is_first_volume(entries[0], rest, data):
                return False
    if set(numbers) & set(others):
        return False
    # 出版社を移って出し直された別の版をまとめないよう、公開データで同じシリーズか、
    # 同じ出版社の本があるときだけまとめる
    data, rest = (
        [known[e["book"]["asin"]] for e in entries if e["book"]["asin"] in known]
        for entries in (group, other)
    )
    return any(
        {d[key] for d in data if d[key]} & {d[key] for d in rest if d[key]}
        for key in ("series", "publisher")
    )


def merge_groups(groups, known):
    """書名の表記が巻によって違うシリーズを、PCのデータの題名と作者を使って1つにまとめる"""
    links = defaultdict(set)
    for key, group in groups.items():
        for entry in group:
            data = known.get(entry["book"]["asin"])
            if not data:
                continue
            names = series.creator_names(data) | set(entry["book"]["authors"])
            for title in series.title_keys(data["title"]):
                for name in names:
                    links[title, author.author_key(name)].add(key)
    parents = {key: key for key in groups}

    def find(key):
        while parents[key] != key:
            key = parents[key]
        return key

    for _, keys in sorted(links.items()):
        # 冊数の多いまとまりに、ほかのまとまりを加えていく
        keys = {find(key) for key in keys}
        first, *rest = sorted(keys, key=lambda k: (-len(groups[k]), k))
        for key in rest:
            if can_merge(groups[first], groups[key], known):
                for entry in groups[first] + groups[key]:
                    # 巻のない本をまとめるのは、それが1巻のときだけ
                    if entry["number"] is None:
                        entry.update(volume="1", number=1.0)
                groups[first] = groups[first] + groups.pop(key)
                parents[key] = first
    return groups


def group_shelf(shelf, known):
    """本棚の本をシリーズごとにまとめ、巻の順に並べたリストを返す。1 冊だけのものも含む

    known は manga_db.find_known で調べた、PCのデータにある本。
    """
    groups = defaultdict(list)
    for book in shelf:
        entry = to_entry(book, known.get(book["asin"]))
        groups[name_key(entry["name"])].append(entry)
    groups = merge_groups(dict(groups), known)
    for group in groups.values():
        book_volumes.fill(group)
        unknown = [e for e in group if e["number"] is None]
        numbers = {e["number"] for e in group}
        # 巻のない本が1冊だけで、2巻があって1巻がなければ、その本が1巻
        if len(unknown) == 1 and 2 in numbers and 1 not in numbers:
            unknown[0].update(volume="1", number=1.0)
        group.sort(
            key=lambda e: (
                float("inf") if e["number"] is None else e["number"],
                e["book"]["asin"],
            )
        )
    return list(groups.values())


def choose_title(names):
    """巻によって違うシリーズ名のうち、いちばん多いものを返す"""
    (title, count), *_ = Counter(names).most_common(1)
    # 「編集王 夢の砦」のように、どの巻にも違う副題が付いていれば、共通の部分を使う
    prefix = os.path.commonprefix(names).strip()
    if count == 1 and len(series.normalize(prefix)) > 1:
        return prefix
    return title


def group_books(groups):
    """group_shelf のまとまりを、シリーズの一覧の形にして、冊数の多い順に返す"""
    result = [
        {
            "title": choose_title([e["name"] for e in group]),
            "count": len(group),
            # 冊数の多いカテゴリから順に (カテゴリ, 冊数) を並べる
            "categories": Counter(e["book"]["category"] for e in group).most_common(),
            "asins": [e["book"]["asin"] for e in group],
            "group": group,
        }
        for group in groups
    ]
    return sorted(result, key=lambda s: (-s["count"], name_key(s["title"])))


def match_keys(name, keys):
    """search_key で作った keys のそれぞれに、name が含まれるかどうかを返す"""
    matches = [search_key(name) in key for key in keys]
    # 「きんg」のような、ローマ字で入力している途中の文字は除いて探す
    typing = re.fullmatch(r"(.*[ぁ-ゖァ-ヺー])[a-zA-Z]{1,3}", name)
    if typing and not any(matches):
        return match_keys(typing[1], keys)
    return matches


def find_group(asin, books, groups):
    """検索したシリーズの本棚でのまとまりを返す。asin は検索に使った本、books は検索結果"""
    for group in groups:
        if any(e["book"]["asin"] == asin for e in group):
            return group
    titles = {name_key(t) for b in books for t in series.split_title(b["title"])[0]}
    creators = {author.author_key(c) for b in books for c in series.creator_names(b)}
    asins = {b["asin"] for b in books}

    def is_same_series(group):
        # 検索結果に別のシリーズの本が少しだけ混ざることがあるので、半分以上を条件にする
        if 2 * sum(e["book"]["asin"] in asins for e in group) >= len(group):
            return True
        return any(
            name_key(e["name"]) in titles
            and creators & {author.author_key(a) for a in e["book"]["authors"]}
            for e in group
        )

    return max(filter(is_same_series, groups), key=len, default=[])


def find_owned(asin, groups):
    """ASIN の本が本棚にあれば、同じシリーズの本棚の本の ASIN を巻の順に返す。なければ空にする"""
    for group in groups:
        asins = [e["book"]["asin"] for e in group]
        if asin in asins:
            return asins
    return []


def add_shelf_candidates(name, candidates, groups, choose):
    """書名に合うシリーズの候補に、本棚のシリーズを加えて返す

    「完全版」や副題のように、ブクログの書名だけにある言葉でも探せるようにするため。
    choose は、同じシリーズの ASIN のリストから検索に使う本を選ぶ関数。
    """
    key = name_key(name)
    matched = []
    for group in sorted(groups, key=len, reverse=True):
        title = choose_title([e["name"] for e in group])
        names = {name_key(title)} | {name_key(e["name"]) for e in group}
        matched.append((group, title, names))
    if not any(key in names for _, _, names in matched):
        # 「題名 3」と入力されたときは、巻を除いた書名で比べる
        key = name_key(split_title(name)[0])
    positions = defaultdict(set)
    for i, books in enumerate(candidates):
        for book in books:
            positions[book["asin"]].add(i)
    exact, partial, moved = [], [], set()
    for group, title, names in matched:
        if not any(key in n for n in names):
            continue
        asins = [e["book"]["asin"] for e in group]
        same = [
            i
            for i in sorted({i for a in asins for i in positions[a]} - moved)
            if names
            & {
                name_key(t)
                for b in candidates[i]
                for t in series.split_title(b["title"])[0]
            }
        ]
        if same and key not in names:
            continue
        asin = choose(asins)
        if same:
            # 同じ題名の別の版ではなく、持っている版を検索する
            moved.add(same[0])
            found = sorted(
                candidates[same[0]],
                key=lambda b: (b["asin"] != asin, b["asin"] not in asins),
            )
        else:
            found = [
                {
                    "asin": e["book"]["asin"],
                    "title": title,
                    "creator": " ".join(e["book"]["authors"][:1]),
                    "publisher": "",
                    "label": "本棚のシリーズ",
                }
                for e in sorted(group, key=lambda e: e["book"]["asin"] != asin)
            ]
        (exact if key in names else partial).append(found)
    rest = [c for i, c in enumerate(candidates) if i not in moved]
    return exact + partial + rest


def add_owned(asin, books, groups, shelf_asins):
    """検索結果に入る本棚の本を、シリーズ一覧のまとめ方にそろえて返す

    同じシリーズの本のうち入っていないものを加え、別のシリーズの本は除く。
    """
    group = find_group(asin, books, groups)
    if not group:
        return books
    volumes = {e["book"]["asin"]: (e["volume"], e["number"]) for e in group}
    # 公開データの題名は、編や版が違っても同じことがあるので、混ざることがある
    books = [
        b for b in books if b["asin"] in volumes or b["asin"] not in shelf_asins
    ]
    # 1巻だけ書名に巻がないときなど、検索結果で巻の分からない本は、本棚のほうの巻を使う
    for book in books:
        if book["number"] is None and book["asin"] in volumes:
            book["volume"], book["number"] = volumes[book["asin"]]
    shown = {b["asin"] for b in books}
    added = [
        {
            "asin": e["book"]["asin"],
            "title": e["book"]["title"],
            "subtitle": "",
            "volume": e["volume"],
            "number": e["number"],
            "creator": "",
            "creators": e["book"]["authors"],
            "publisher": "",
            "label": "",
        }
        for e in group
        if e["book"]["asin"] not in shown
    ]
    # 持っている本と同じ巻の別の版は除く。ISBN の先頭は出版社ごとに決まっている
    owned = {
        (e["number"], e["book"]["asin"][:3]) for e in group if e["number"] is not None
    }
    books = [
        b
        for b in books
        if b["asin"] in shelf_asins or (b["number"], b["asin"][:3]) not in owned
    ]
    return sorted(books + added, key=lambda b: (b["number"] or 0, b["asin"]))


def find_other_editions(books, shelf):
    """本棚に登録のない本のうち、同じ巻の別の版が本棚にあるものを {ASIN: 本棚の本} で返す

    通常版と特装版のように、同じ巻でも版によって ASIN が違うため。books は series の
    検索結果の形で渡す。文庫版などは巻の区切りが違うので、同じ巻とはみなさない。
    """
    volumes = defaultdict(list)
    for book in shelf:
        name, number = split_title(book["title"])
        if number is not None:
            volumes[name_key(name), number].append(book)

    def is_same_volume(book, owned):
        creators = {author.author_key(c) for c in series.creator_names(book)}
        return (
            ("文庫" in book["label"]) == ("文庫" in owned["title"])
            # ISBN の先頭は出版社ごとに決まっている
            and book["asin"][:3] == owned["asin"][:3]
            and creators & {author.author_key(a) for a in owned["authors"]}
        )

    result = {}
    for book in books:
        names = series.split_title(book["title"])[0]
        for name in names:
            # 副題のある本は、副題のない本とは別の作品かもしれない
            key = name_key(name) + book["subtitle"], book["number"]
            for owned in volumes.get(key, []):
                if is_same_volume(book, owned):
                    result[book["asin"]] = owned
    return result


def describe_series(books, group):
    """シリーズの題名のリストと、作者の集まりを返す。題名は、本棚の書名のものを先にする

    books は series の検索結果の形の本、group は group_shelf の 1 つのまとまり(なければ空)。
    """
    titles = [choose_title([e["name"] for e in group])] if group else []
    names = Counter(t for b in books for t in series.split_title(b["title"])[0])
    # 別名が多いと問い合わせが増えるので、よく使われているものだけにする
    titles += [t for t, _ in names.most_common(2)]
    creators = {c for b in books for c in series.creator_names(b)}
    creators |= {a for e in group for a in e["book"]["authors"]}
    return titles, {c for c in creators if c}


def list_authors(books, group):
    """表示する作者名を、多くの巻に付いているものから順に返す。引数は describe_series と同じ

    本棚にあるシリーズでは、ほかのタブと同じブクログの表記を使う。
    """
    volumes = [e["book"]["authors"] for e in group]
    if not any(volumes):
        volumes = [
            [series.creator_name(c) for c in b.get("creators") or [b["creator"]]]
            for b in books
        ]
    # 巻によって字体や空白が違う作者は、1人にまとめる
    spellings = defaultdict(Counter)
    for names in volumes:
        for name in names:
            if key := author.author_key(name):
                spellings[key][name] += 1
    counts = sorted(spellings.values(), key=lambda c: -c.total())
    return [c.most_common(1)[0][0] for c in counts]
