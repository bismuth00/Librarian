"""メディア芸術データベースの公開データをPCに保存して、シリーズの全巻を調べる

https://github.com/mediaarts-db/dataset で毎月公開されているマンガ単行本のデータを使う。
データに本がないときや、途中の巻が抜けているときだけ、国会図書館サーチで補う。
"""

import io
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
import zipfile
from collections import Counter
from contextlib import closing

import requests
import series
import util

FILE_NAME = "metadata101_json.zip"
LATEST_URL = (
    "https://github.com/mediaarts-db/dataset/releases/latest/download/" + FILE_NAME
)
DB_FILE = "manga.db"
DB_TEMP = DB_FILE + ".tmp"
ZIP_TEMP = DB_FILE + ".zip.tmp"
CHECK_SECONDS = 24 * 60 * 60
# これより少なければ、データの形式が変わったなどで正しく読めていないとみなす
MIN_BOOKS = 100000
# 1巻の検索に10秒以上かかり、混雑で断られることもあるので、1冊ずつ調べる巻の数を抑える
MAX_VOLUME_SEARCHES = 5
# 前の巻からこれより大きく飛んだ番号は、年やデータの誤りとみなし、抜けを数えない
MAX_VOLUME_JUMP = 50
# 公開データのシリーズの番号がこれより大きければ、あとから出たシリーズとみなす
MIN_SERIES_GAP = 1000
# 特装版は、レーベルか題名で見分ける。「さいとうたかをプレミアム」のような廉価版は含めない
SPECIAL_LABEL = re.compile(
    r"プレミアムkc|premiumkc|講談社キャラクターズ(a|ライツ)|特装版|限定版"
)
SPECIAL_TITLE = re.compile(r"特装版|限定版|特別版|豪華版|同梱|付き?版")
UPDATE_LOCK = threading.Lock()
COLUMNS = [
    "asin",
    "title",
    "reading",
    "subtitle",
    "volume",
    "number",
    "creator",
    "creators",
    "publisher",
    "label",
    "series",
]


# データの取り込み


def texts(value):
    """文字列、読みがな付きの値、それらのリストのどれでも、(表記のリスト, 読みのリスト)にする"""
    names, readings = [], []
    for v in value if isinstance(value, list) else [value]:
        if isinstance(v, dict):
            if v.get("@language") == "ja-hrkt":
                readings.append(str(v.get("@value") or ""))
        elif v:
            names.append(str(v))
    return names, readings


def to_book(item):
    """公開データの1冊分を、series.search の返す本と同じ形にする。使えない本は None を返す"""
    isbns = texts(item.get("schema:isbn"))[0]
    asins = [series.to_asin(i) for t in isbns for i in re.split(r"[^0-9Xx-]+", t)]
    asin = next((a for a in asins if a), None)
    names, readings = texts(item.get("schema:name"))
    if not asin or not names:
        return None
    title = names[0].strip()
    volume = (texts(item.get("schema:volumeNumber"))[0] or [""])[0].strip()
    if not volume:
        title, volume = series.split_volume(title)
    if not volume:
        volume = re.sub(
            r"\.0$", "", (texts(item.get("schema:position"))[0] or [""])[0].strip()
        )
    # 「[著]尾田栄一郎」の役割を除く。編者は巻によって付いたり付かなかったりする
    creators = [
        re.sub(r"\[.*?\]", "", c).strip()
        for c in texts(item.get("schema:creator"))[0]
        if not re.match(r"\[(編|訳|装丁)", c)
    ]
    # 「集英社　∥　シュウエイシャ」の読みを除く
    publishers = texts(item.get("schema:publisher"))[0] or [""]
    # 「SHONEN CHAMPION COMICS」のような英語の表記は、付いている巻と付いていない巻がある
    labels = texts(item.get("schema:brand"))[0]
    labels = [t for t in labels if re.search(r"[ぁ-ヿ一-鿿]", t)] or labels or [""]
    part = item.get("schema:isPartOf")
    part = part[0] if isinstance(part, list) and part else part
    part = part.get("@id", "") if isinstance(part, dict) else part or ""
    return {
        "asin": asin,
        "title": title,
        "reading": readings[0] if readings else "",
        "subtitle": series.split_title(title)[1],
        "volume": volume,
        "number": series.parse_volume(volume),
        "creator": creators[0] if creators else "",
        "creators": creators,
        "publisher": series.normalize(publishers[0].split("∥")[0]),
        "label": series.normalize(re.split(r"[／;；]", labels[0])[0]),
        "series": part.rsplit("/", 1)[-1],
    }


def read_items(stream):
    """大きな JSON の "@graph" の中身を、全体をメモリーに載せずに1件ずつ返す"""
    decoder = json.JSONDecoder()
    text = ""
    while '"@graph"' not in text:
        chunk = stream.read(1 << 16)
        if not chunk:
            raise ValueError("データの形式が変わっています")
        text += chunk
    pos = text.index("[", text.index('"@graph"')) + 1
    while True:
        while pos < len(text) and text[pos] in " \r\n\t,":
            pos += 1
        if text[pos : pos + 1] == "]":
            return
        try:
            item, pos = decoder.raw_decode(text, pos)
        except ValueError:
            # 1件の途中で切れているので、続きを読む
            chunk = stream.read(1 << 20)
            if not chunk:
                raise
            text = text[pos:] + chunk
            pos = 0
            continue
        yield item


def book_keys(book):
    keys = series.title_keys(book["title"])
    return keys | {series.to_katakana(k) for k in series.title_keys(book["reading"])}


def build(zip_path, version):
    """公開データから検索用のデータベースを作る"""
    if os.path.exists(DB_TEMP):
        os.remove(DB_TEMP)
    with closing(sqlite3.connect(DB_TEMP)) as db:
        db.execute("PRAGMA journal_mode = OFF")
        db.execute("PRAGMA synchronous = OFF")
        db.execute("CREATE TABLE book ({})".format(", ".join(COLUMNS)))
        db.execute("CREATE TABLE title (key, book)")
        db.execute("CREATE TABLE meta (version, checked)")
        count = 0
        with zipfile.ZipFile(zip_path) as archive:
            name = next(n for n in archive.namelist() if n.endswith(".json"))
            with archive.open(name) as raw:
                for item in read_items(io.TextIOWrapper(raw, encoding="utf-8")):
                    book = to_book(item)
                    if not book:
                        continue
                    count += 1
                    row = dict(book, creators=json.dumps(book["creators"]))
                    db.execute(
                        "INSERT INTO book (rowid, {}) VALUES ({})".format(
                            ", ".join(COLUMNS), ", ".join("?" * (len(COLUMNS) + 1))
                        ),
                        [count] + [row[c] for c in COLUMNS],
                    )
                    db.executemany(
                        "INSERT INTO title VALUES (?, ?)",
                        [(k, count) for k in book_keys(book)],
                    )
        if count < MIN_BOOKS:
            raise ValueError("データの形式が変わっています({}冊)".format(count))
        db.execute("CREATE INDEX book_asin ON book (asin)")
        db.execute("CREATE INDEX book_series ON book (series)")
        db.execute("CREATE INDEX title_key ON title (key, book)")
        db.execute("INSERT INTO meta VALUES (?, ?)", (version, time.time()))
        db.commit()
    os.replace(DB_TEMP, DB_FILE)


def download(url, status):
    with requests.get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with open(ZIP_TEMP, "wb") as f:
            for chunk in response.iter_content(1 << 20):
                f.write(chunk)
                done += len(chunk)
                status(
                    "漫画のデータをダウンロード中({} / {} MB)".format(
                        done >> 20, total >> 20
                    )
                )


def connect():
    db = sqlite3.connect(DB_FILE)
    db.row_factory = sqlite3.Row
    return closing(db)


def read_meta():
    """(データの版, 最後に更新を確認した時刻)を返す。データがまだなければ None を返す"""
    if not os.path.exists(DB_FILE):
        return None
    try:
        with connect() as db:
            return tuple(db.execute("SELECT version, checked FROM meta").fetchone())
    except (sqlite3.Error, TypeError):
        return None


def update(status=lambda message: None):
    """新しいデータが公開されていれば取り込む"""
    with UPDATE_LOCK:
        meta = read_meta()
        if meta and time.time() - meta[1] < CHECK_SECONDS:
            return
        # 最新版のアドレスへの転送先に版の番号が入っている
        response = requests.head(LATEST_URL, allow_redirects=False, timeout=30)
        response.raise_for_status()
        url = response.headers["Location"]
        version = url.split("/")[-2]
        if meta and meta[0] == version:
            with connect() as db:
                db.execute("UPDATE meta SET checked = ?", (time.time(),))
                db.commit()
            return
        try:
            download(url, status)
            status("漫画のデータを取り込み中(初回と更新のときだけ、1分ほどかかります)")
            build(ZIP_TEMP, version)
        finally:
            for path in (ZIP_TEMP, DB_TEMP):
                if os.path.exists(path):
                    os.remove(path)


def update_quietly():
    try:
        update()
    except Exception as e:
        print("漫画のデータを更新できませんでした:", type(e).__name__, e)


def prepare(status):
    """データを使えるようにする。使えなければ False を返す"""
    meta = read_meta()
    if meta:
        # 今のデータで検索できるので、更新は待たずに裏で行う
        if time.time() - meta[1] >= CHECK_SECONDS:
            threading.Thread(target=update_quietly, daemon=True).start()
        return True
    try:
        update(status)
        return True
    except Exception as e:
        print("漫画のデータを用意できませんでした:", type(e).__name__, e)
        return False


# 検索


def select(db, where, *params):
    rows = db.execute("SELECT * FROM book WHERE " + where, params)
    books = [dict(r, creators=json.loads(r["creators"])) for r in rows]
    for book in books:
        book["subtitle"], book["number"] = series.read_volume(
            book["volume"], book["subtitle"]
        )
    return books


def unify_editions(books):
    """公開データで同じシリーズとされている本の、レーベルと副題と作者の表記の揺れをそろえる

    シリーズの情報があるのは2021年ごろまでの本だけなので、それより新しい本は
    そろえたあとのレーベルと副題を使って series.select_edition でまとめる。
    """
    counts = {}
    creators = {}
    for book in books:
        book["printed"] = book["label"]
        if book["series"]:
            creators.setdefault(book["series"], set()).update(book["creators"])
            counts.setdefault(book["series"], Counter())[
                book["label"], book["subtitle"]
            ] += 1
    for book in books:
        if book["series"]:
            common = counts[book["series"]].most_common(1)[0][0]
            book["label"], book["subtitle"] = common
            book["creators"] = sorted(creators[book["series"]])
    return books


def is_special(book):
    """グッズの付いた特装版などかどうかを返す"""
    if book.get("special"):
        return True
    # unify_editions でそろえる前のレーベルで調べる
    label = book.get("printed") or book["label"]
    return bool(SPECIAL_LABEL.search(label) or SPECIAL_TITLE.search(book["title"]))


def drop_variants(seed, books):
    """同じ巻に通常版と限定版などがあるときは、検索した本と同じか、一番多いレーベルの本を残す"""
    counts = Counter(b["printed"] for b in books)

    def rank(book):
        return (
            not is_special(book),
            book["printed"] == seed["printed"],
            counts[book["printed"]],
        )

    best = {}
    for book in books:
        best[book["number"]] = max(best.get(book["number"], rank(book)), rank(book))
    books = [b for b in books if b is seed or rank(b) == best[b["number"]]]
    # レーベルも同じなら、ISBN の番号帯がシリーズに多い本を残す。特装版は違うことが多い
    ranges = Counter(b["asin"][:5] for b in books)
    single = {}
    for book in sorted(
        books, key=lambda b: (b is not seed, -ranges[b["asin"][:5]], b["asin"])
    ):
        key = book["number"], series.normalize(book["volume"])
        if single.setdefault(key, book) is not book:
            # 題名もレーベルも同じ限定版があるので、あとで mark_special で選び直せるようにする
            single[key].setdefault("others", []).append(book)
    return list(single.values())


def drop_reissues(seed, books):
    """公開データで検索した本とは別のシリーズとされ、巻が重なる本を除く

    完全版と通常版のように、題名もレーベルも同じ別の版があるため。
    """
    numbers = {}
    for book in books:
        numbers.setdefault(book["series"], set()).add(book["number"])
    own = numbers[seed["series"]]
    others = {
        key
        for key, found in numbers.items()
        if key
        and seed["series"]
        and key != seed["series"]
        and len(found & own) * 2 >= min(len(found), len(own))
    }
    return [b for b in books if b["series"] not in others]


def is_later(seed, books):
    """公開データのシリーズの番号から、books が検索した本と同じか、新しいシリーズかを返す

    古い本は出版の順に関係なくまとめて番号が付いているので、近い番号は新しいとみなさない。
    """
    if not seed["series"]:
        return False
    own = int(seed["series"][1:])
    ids = {int(b["series"][1:]) for b in books if b["series"]}
    return own in ids or any(i > own + MIN_SERIES_GAP for i in ids)


def is_yearly(books):
    """「2026」のように、年を巻の番号にしているシリーズかどうかを返す"""
    return bool(books) and all((b["number"] or 0) >= 1900 for b in books)


def find_continuation(seed, selected, books):
    """出版社や副題の表記が途中で変わったために外れた、続きの巻と抜けている巻を返す"""
    if any(series.parse_volume(b["volume"]) and not has_digit(b) for b in selected):
        # 「上」「下」の巻には続きがない
        return []
    creators = series.creator_names(seed)
    groups = {}
    for book in books:
        names = series.creator_names(book)
        if (
            ("文庫" in book["label"]) == ("文庫" in seed["label"])
            and has_digit(book)
            # 原作だけが同じ別の漫画を除く
            and (names <= creators or creators <= names)
        ):
            key = book["publisher"], book["label"], book["subtitle"]
            groups.setdefault(key, {}).setdefault(book["number"], book)
    numbers = {b["number"] for b in selected}
    added = []
    for (publisher, *_, subtitle), group in sorted(
        groups.items(), key=lambda g: (-len(g[1]), g[0])
    ):
        if publisher == seed["publisher"]:
            # 同じ出版社で巻が重なるものは、新装版などの別の版
            if numbers & group.keys():
                continue
            # 副題の違う本が1冊だけあるときは、傑作選などかもしれない
            if subtitle != seed["subtitle"] and len(group) == 1:
                continue
        wanted = set()
        if min(group) > 1:
            wanted.update(missing_volumes(selected + added))
        elif not is_later(seed, group.values()):
            # 1巻から出ているものは、あとから別の出版社が引き継いだものだけを続きとみなす
            continue
        last = max(numbers) + 1
        while last in group:
            wanted.add(last)
            last += 1
        found = [group[n] for n in sorted(wanted & group.keys())]
        added += found
        numbers |= {b["number"] for b in found}
    return added


def choose_known(asins, status):
    """同じシリーズの本のうち、PCのデータにある最初の本を返す。なければ先頭の本を返す

    データにない本から検索すると、時間のかかる国会図書館サーチに頼ることになるため。
    """
    if prepare(status):
        with connect() as db:
            for asin in asins:
                if any(b["number"] is not None for b in select(db, "asin = ?", asin)):
                    return asin
    return asins[0]


def choose_linked(asin, owned, status):
    """ASIN の本からPCのデータで同じシリーズの本が見つからなければ、見つかる本を owned から選ぶ

    新しい巻は、データになかったり、あってもシリーズに結び付いていなかったりするため。
    owned は、本棚にある同じシリーズの本の ASIN。替わりがなければ asin をそのまま返す。
    """
    if len(owned) > 1 and prepare(status):
        for candidate in [asin, *owned]:
            if len(find_local(candidate, owned)) > 1:
                return candidate
    return asin


def find_linked(owned):
    """本棚にある同じシリーズの本のどれかを使って、PCのデータから同じシリーズの本を探す

    choose_linked と違って、データの更新は始めない。データがまだなければ空にする。
    """
    found = []
    if read_meta():
        for asin in owned:
            books = find_local(asin, owned)
            if len(books) > 1:
                return books
            found = found or books
    return found


def find_known(asins):
    """PCのデータにある本を {ASIN: 本} で返す。データがまだなければ空にする"""
    if not read_meta():
        return {}
    known = {}
    with connect() as db:
        for i in range(0, len(asins), 500):
            chunk = asins[i : i + 500]
            where = "asin IN ({})".format(", ".join("?" * len(chunk)))
            for book in select(db, where, *chunk):
                # 同じ本が2回登録されていることがあるので、巻の分かるものを使う
                if book["asin"] not in known or book["number"] is not None:
                    known[book["asin"]] = book
    return known


def find_local(asin, owned=()):
    """PCのデータから、ASIN の本と同じシリーズの本を巻の順に返す

    owned は、本棚にある同じシリーズの本の ASIN。
    """
    with connect() as db:
        seeds = select(db, "asin = ?", asin)
        if not seeds:
            return []
        # 同じ本が2回登録されていることがあるので、情報の多いものを使う
        seed = max(seeds, key=lambda b: (b["number"] is not None, b["label"] != ""))
        if seed["number"] is None:
            return [seed]
        found = []
        for key in series.title_keys(seed["title"]):
            found += select(
                db, "rowid IN (SELECT book FROM title WHERE key = ?)", key
            )
        if seed["series"]:
            found += select(db, "series = ?", seed["series"])
    creators = series.creator_names(seed)
    found = unify_editions([seed] + [b for b in found if b["asin"] != asin])
    books = {asin: seed}
    for book in found:
        if book["number"] is None:
            continue
        # 題名が同じだけの別の作品を除く
        if (
            book["publisher"] != seed["publisher"]
            and not series.creator_names(book) & creators
        ):
            continue
        known = books.setdefault(book["asin"], book)
        if known is not seed and not known["label"] and book["label"]:
            books[book["asin"]] = book
    selected = series.select_edition(seed, list(books.values()))
    selected = drop_variants(seed, drop_reissues(seed, selected))
    selected += find_continuation(seed, selected, list(books.values()))
    selected = series.prefer_owned(selected, list(books.values()), owned)
    return sorted(selected, key=lambda b: (b["number"], b["asin"]))


def has_digit(book):
    """巻が「上」「下」などではなく、番号で書かれているかどうかを返す"""
    return book["number"] is not None and bool(
        re.search(
            r"[0-9〇一二三四五六七八九十百]",
            unicodedata.normalize("NFKC", book["volume"]),
        )
    )


def missing_volumes(books):
    """1巻から最後の巻までの間で、抜けている巻を返す"""
    # 「上」「下」のような巻には番号がないので、抜けているかどうか分からない
    if is_yearly(books):
        return []
    numbers = {b["number"] for b in books if has_digit(b)}
    last = 0
    for number in sorted(numbers):
        if number > last + MAX_VOLUME_JUMP:
            break
        last = number
    return [n for n in range(1, int(last) + 1) if n not in numbers]


def drop_wave_subtitle(title):
    """「アサギロ～浅葱狼～」の副題は、付いている巻と付いていない巻があるので除く"""
    m = re.match(r"(.+?)\s*[~～〜](.+)[~～〜]$", title)
    # 「～外伝～」のようなものは別の作品なので残す
    if m and not re.search(r"外伝|番外|編|スピンオフ", m.group(2)):
        return m.group(1)
    return title


def choose_volume(seed, books, found):
    """1つの巻の検索結果から、シリーズの巻として足す本を選ぶ。なければ None を返す

    巻によって副題や出版社の書き方が違うことがあるので、seed と合う本がなければ、
    books にある同じ題名のほかの巻とも比べる。
    """
    keys = series.title_keys(drop_wave_subtitle(seed["title"]))

    def has_same_title(book):
        return bool(series.title_keys(drop_wave_subtitle(book["title"])) & keys)

    def is_same_edition(book, known):
        return (
            book["subtitle"] == known["subtitle"]
            and ("文庫" in book["label"]) == ("文庫" in known["label"])
            and book["publisher"] == known["publisher"]
            # 「原作, 作画」のように、複数の作者が1つにまとまっていることもある
            and any(
                c and c in s
                for c in series.creator_names(book)
                for s in series.creator_names(known)
            )
        )

    found = [b for b in found if has_same_title(b)]
    # 本棚や手で加えた本は、出版社が分からないので比べられない
    others = [b for b in books if b["publisher"] and has_same_title(b)]
    matched = [b for b in found if is_same_edition(b, seed)] or [
        b for b in found if any(is_same_edition(b, known) for known in others)
    ]
    # 特装版は通常版と ISBN の番号帯が違うことが多いので、シリーズに多い番号帯の本を選ぶ
    ranges = Counter(b["asin"][:5] for b in books)
    return max(
        matched,
        key=lambda b: (
            not is_special(b),
            ranges[b["asin"][:5]],
            b["label"] == seed["label"],
        ),
        default=None,
    )


def guess_asins(number, books):
    """前後の巻の ISBN が続き番号になっているとき、その間や隣の番号を number の巻の候補として返す"""
    # ISBN の最後の 1 桁は、ほかの桁から計算したもの
    known = {b["number"]: int(b["asin"][:9]) for b in books if has_digit(b)}
    found = set()
    for first, second in ((-1, 1), (1, 2), (-1, -2)):
        a, b = known.get(number + first), known.get(number + second)
        if a and b and b - a == second - first:
            found.add(series.to_asin(util.isbn_to_asin("978{:09}0".format(a - first))))
    return sorted(found)


def is_registered_as(asin, seed):
    """openBD に、ASIN の本が seed と同じ題名と出版社で登録されているかどうかを返す"""
    book = series.load_openbd(asin)
    if not book:
        return False
    names = series.split_openbd_title(book)
    keys = {series.normalize(drop_wave_subtitle(t)) for t in names}
    return (
        bool(keys & series.title_keys(drop_wave_subtitle(seed["title"])))
        and series.normalize(book["summary"]["publisher"]) == seed["publisher"]
    )


def number_books(seed, books, unnumbered):
    """国会図書館サーチに ISBN のない登録しかない巻の ISBN を、前後の巻から推定する

    番号が続いているとは限らないので、openBD で同じ題名と出版社の本だと確かめられたものだけを返す。
    """
    added = []
    checked = set()
    rest = list(unnumbered)
    while rest:
        for book in rest:
            for asin in guess_asins(book["number"], books + added):
                if asin in checked:
                    continue
                checked.add(asin)
                # データにある本は、別の巻や別の作品
                with connect() as db:
                    if select(db, "asin = ?", asin):
                        continue
                if is_registered_as(asin, seed):
                    added.append({**book, "asin": asin})
                    break
            else:
                continue
            # 見つかった巻から、その隣の巻も推定できるようになる
            rest = [b for b in rest if b is not book]
            break
        else:
            break
    return added


def search_following(asin, books, status):
    """データにまだない新刊を、最後の次の巻から順に調べる。戻り値は(本のリスト, 失敗したか)"""
    seed = next((b for b in books if b["asin"] == asin), None)
    # 途中で出版社が変わることがあるので、最後の巻の出版社でも調べる
    latest = max(
        (b for b in books if has_digit(b) and b["publisher"]),
        key=lambda b: b["number"],
        default=None,
    )
    if not seed or not latest:
        return [], False
    title = series.split_title(seed["title"])[0][0]
    keys = series.title_keys(seed["title"])
    number = int(max(b["number"] for b in books if has_digit(b)))
    added = []
    while len(added) < MAX_VOLUME_SEARCHES:
        number += 1
        if not series.is_volume_saved(title, number):
            status("国会図書館サーチで続きの{}巻を検索中".format(number))
        try:
            found = series.search_volume(title, number)
        except Exception as e:
            print("{}巻を検索できませんでした:".format(number), type(e).__name__, e)
            return added, True
        found = [b for b in found if b["asin"]]
        # 同じ題名でデータにある本は、別の版などと判断して除いたもの
        with connect() as db:
            found = [
                b
                for b in found
                if not any(
                    keys & series.title_keys(known["title"])
                    for known in select(db, "asin = ?", b["asin"])
                )
            ]
        book = choose_volume(seed, books, found) or choose_volume(latest, books, found)
        if not book:
            break
        added.append(book)
    return added, False


def search_missing(asin, books, status):
    """抜けている巻を、国会図書館サーチで1巻ずつ調べる。戻り値は(本のリスト, 失敗したか)"""
    seed = next((b for b in books if b["asin"] == asin), None)
    if not seed:
        return [], False
    title = series.split_title(seed["title"])[0][0]
    added = []
    unnumbered = []
    # 抜けが多いときは、データへの登録が遅れていることの多い新しい巻を優先する
    for number in missing_volumes(books)[-MAX_VOLUME_SEARCHES:]:
        if not series.is_volume_saved(title, number):
            status("国会図書館サーチで{}巻を検索中".format(number))
        try:
            found = series.search_volume(title, number)
        except Exception as e:
            print("{}巻を検索できませんでした:".format(number), type(e).__name__, e)
            return added, True
        book = choose_volume(seed, books, [b for b in found if b["asin"]])
        if book:
            added.append(book)
            continue
        # 題名の同じ別の版と間違えないよう、レーベルも同じものに限る
        book = choose_volume(
            seed,
            books,
            [b for b in found if not b["asin"] and b["label"] == seed["label"]],
        )
        if book:
            unnumbered.append(book)
    try:
        added += number_books(seed, books + added, unnumbered)
    except Exception as e:
        print("ISBNのない巻を確かめられませんでした:", type(e).__name__, e)
        return added, True
    return added, False


def mark_special(books, titles, keep):
    """ブクログの書名で特装版と分かった本に印を付けて、その本のリストを返す

    データの題名とレーベルでは、特装版と通常版を見分けられないことがあるため。
    titles は {ASIN: 書名}。keep の ASIN の本は、特装版でもそのまま使うので印を付けない。
    """
    marked = []
    for book in books:
        title = titles.get(book["asin"]) or ""
        if book["asin"] not in keep and SPECIAL_TITLE.search(title):
            book["special"] = True
            marked.append(book)
    return marked


def replace_special(asin, books, status, owned=()):
    """データに特装版しかない巻を、国会図書館サーチで見つかった通常版に替える

    status が None なら、保存してある検索結果だけを使い、問い合わせない。
    検索した本と、本棚にある本(owned)は替えない。
    """
    seed = next((b for b in books if b["asin"] == asin), None)
    if not seed:
        return books
    title = series.split_title(seed["title"])[0][0]
    keep = {asin, *owned}
    replaced = {}
    rest = []
    searches = 0
    # 問い合わせる回数を抑えるため、新しい巻から順に調べ、残りは次の検索で調べる
    for book in reversed(books):
        if book["asin"] in keep or not has_digit(book) or not is_special(book):
            continue
        number = int(book["number"])
        if number != book["number"]:
            continue
        if not series.is_volume_saved(title, number):
            if not status or searches >= MAX_VOLUME_SEARCHES:
                continue
            searches += 1
            status("国会図書館サーチで{}巻の通常版を検索中".format(number))
        try:
            found = series.search_volume(title, number)
        except Exception as e:
            # 特装版のまま表示できるので、続けて問い合わせずにやめる
            print("{}巻の通常版を検索できませんでした:".format(number), type(e).__name__, e)
            break
        other = choose_volume(
            seed,
            books,
            [
                b
                for b in found
                if b["asin"] and b["asin"] != book["asin"] and not is_special(b)
            ],
        )
        if other:
            replaced[book["asin"]] = other
        else:
            rest.append(book)
    replaced |= find_linked_regular(seed, title, books, rest, status)
    return [replaced.get(b["asin"], b) for b in books]


def find_linked_regular(seed, title, books, specials, status):
    """国立国会図書館に登録のない通常版を、電子書籍の登録から探す

    戻り値は {特装版の ASIN: 通常版の本}。status は replace_special と同じ。
    """
    if not specials:
        return {}
    # 巻によって作者がローマ字のこともあるので、いちばん多い書き方を使う
    creators = Counter(series.creator_name(b["creator"]) for b in books if b["creator"])
    creator = creators.most_common(1)[0][0] if creators else ""
    if not series.is_linked_saved(title, creator):
        if not status:
            return {}
        status("国会図書館サーチで通常版を検索中")
    try:
        found = series.search_linked(title, creator)
    except Exception as e:
        # 特装版のまま表示できる
        print("通常版を検索できませんでした:", type(e).__name__, e)
        return {}
    asins = {b["asin"] for b in books}
    regular = {}
    for book in specials:
        for other in found:
            if (
                other["number"] == book["number"]
                and other["asin"] not in asins
                # 別の出版社の版と間違えない
                and other["asin"][:3] == book["asin"][:3]
                and series.title_keys(other["title"]) & series.title_keys(title)
                and not SPECIAL_TITLE.search(other["full_title"])
            ):
                # 登録には出版社やレーベルがないので、検索した本と同じとみなす
                regular[book["asin"]] = {
                    **{k: v for k, v in seed.items() if k not in ("special", "others")},
                    "asin": other["asin"],
                    "volume": str(int(other["number"])),
                    "number": other["number"],
                }
                break
    return regular


def add_following(asin, books, status, last=0):
    """抜けのないシリーズに、データにまだない続きの巻を加える。戻り値は add_missing と同じ

    last は、終わったシリーズの最後の巻。そこまであれば続きは出ないので、問い合わせない。
    """
    if last and max(b["number"] or 0 for b in books) >= last:
        return sorted(books, key=lambda b: (b["number"] or 0, b["asin"])), None
    added, failed = search_following(asin, books, status)
    books = sorted(books + added, key=lambda b: (b["number"] or 0, b["asin"]))
    if failed:
        return books, (
            "続きの巻が出ているかは、国会図書館サーチが混み合っているなどの理由で"
            "調べられませんでした"
        )
    return books, None


def found_key(asin, owned):
    """国会図書館サーチで見つけた巻を保存する名前。シリーズのどの本から検索しても同じになる"""
    return "見つけた巻:" + min(owned or [asin])


def load_found(asin, owned):
    return series.load_cache().get(found_key(asin, owned), {"books": []})["books"]


def save_found(asin, owned, books, found):
    """found のうち、books にない国会図書館サーチの本を保存する"""
    known = {b["asin"] for b in books}
    # 本棚や手で加えた本には、出版社がない
    added = [b for b in found if b["asin"] not in known and b["publisher"]]
    if added:
        saved = {b["asin"]: b for b in load_found(asin, owned) + added}
        series.save_cache(found_key(asin, owned), list(saved.values()))


def find_local_series(asin, status, add_owned, owned=()):
    """PCのデータと本棚と保存した結果だけで、同じシリーズの本を探す

    戻り値は(本のリスト, 抜けている巻)。前に complete_series で見つけた巻も入れるので、
    画面では、その巻もブクログの書名と登録状況を調べてから表示できる。

    add_owned は、検索結果に本棚の同じシリーズの本を加えて返す関数。
    owned は、本棚にある同じシリーズの本の ASIN。
    """
    if not prepare(status):
        return [], []
    status("PCのデータでシリーズを検索中")
    books = find_local(asin, owned)
    numbers = {b["number"] for b in books}
    books += [b for b in load_found(asin, owned) if b["number"] not in numbers]
    books.sort(key=lambda b: (b["number"] or 0, b["asin"]))
    if not books:
        return [], []
    missing = missing_volumes(books)
    return replace_special(asin, add_owned(books), None, owned), missing


def complete_series(asin, books, missing, status, add_owned, owned=(), last=0):
    """find_local_series の結果に、足りない巻と、特装版しかない巻の通常版を加える

    引数と戻り値は add_missing と同じ。
    """
    found, note = add_missing(asin, books, missing, status, add_owned, owned, last)
    # 国会図書館サーチに断られた直後は、続けて問い合わせない
    if note and "調べられませんでした" in note:
        status = None
    found = replace_special(asin, found, status, owned)
    save_found(asin, owned, books, found)
    return found, note


def add_missing(asin, books, missing, status, add_owned, owned=(), last=0):
    """find_local_series の結果に、足りない巻を国会図書館サーチで調べて加える

    時間がかかるので、画面では裏で呼ぶ。戻り値は(本のリスト, 注意の文か None)。
    owned は、本棚にある同じシリーズの本の ASIN。last は add_following と同じ。
    問い合わせのたびに、その前に status を呼ぶ。保存した結果で足りれば呼ばない。status で例外を起こすと中断できる。
    """
    books = list(books)
    # 年ごとに出る本は、抜けがあるか分からないので、必ずシリーズ全体を検索する
    yearly = is_yearly(books)
    if books and not yearly and not missing and not missing_volumes(books):
        return add_following(asin, books, status, last)
    # 抜けが1巻だけなら、時間がかかって断られやすいシリーズ全体の検索より先に、その巻だけを調べる
    # 2巻以上なら、まとめて調べたほうが問い合わせの回数が少なく、断られにくい
    # 本棚の本で抜けが埋まっても、データが遅れているなら新しい巻もないことが多いので調べる
    failed = False
    single = (
        bool(books)
        and not yearly
        and max(len(missing), len(missing_volumes(books))) <= 1
    )
    if single:
        added, failed = search_missing(asin, books, status)
        books += added
        if not missing_volumes(books):
            return add_following(asin, books, status, last)
    found = []
    # 断られた直後は、続けて問い合わせない
    if not failed:
        status("国会図書館サーチでシリーズを検索中")
        try:
            found = series.find_series(asin, owned)
        except Exception as e:
            if not books:
                raise
            # 抜けている巻を補えないだけなので、PCのデータの結果は表示する
            print("国会図書館サーチで補えませんでした:", type(e).__name__, e)
            failed = True
    # PCのデータにない巻だけを足す
    numbers = {b["number"] for b in books}
    asins = {b["asin"] for b in books}
    books += [
        b for b in found if b["asin"] not in asins and b["number"] not in numbers
    ]
    if not failed and not single:
        added, failed = search_missing(asin, books, status)
        books += added
    books = add_owned(books)
    books.sort(key=lambda b: (b["number"] or 0, b["asin"]))
    missing = missing_volumes(books)
    if not missing:
        return books, None
    shown = "、".join(str(n) for n in missing[:10]) + "巻"
    if len(missing) > 10:
        shown += "など{}冊".format(len(missing))
    if failed:
        return books, (
            "{}は、国会図書館サーチが混み合っているなどの理由で調べられませんでした。"
            "しばらく待ってから、もう一度検索してください".format(shown)
        )
    return books, "{}は見つかりませんでした".format(shown)


def find_candidates(name, status):
    """PCのデータから、書名に合うシリーズの候補を、冊数の多い順に返す"""
    if prepare(status):
        status("PCのデータで書名を検索中")
        key = series.normalize(name)
        reading = series.to_katakana(series.normalize(name.replace("×", "")))
        sql = "rowid IN (SELECT book FROM title WHERE {})"
        with connect() as db:
            books = select(db, sql.format("key IN (?, ?)"), key, reading)
            # 読みがなのない巻もあるので、見つかった本の題名でも探す
            for title in {k for b in books for k in series.title_keys(b["title"])}:
                books += select(db, sql.format("key = ?"), title)
            if not books:
                books = select(
                    db, sql.format("instr(key, ?) OR instr(key, ?)"), key, reading
                )
        if books:
            groups = series.group_series(unify_editions(books))
            groups = [drop_variants(g[0], g) for g in groups]
            return sorted(groups, key=len, reverse=True)
    return []
