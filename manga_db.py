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
    return [dict(r, creators=json.loads(r["creators"])) for r in rows]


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


def drop_variants(seed, books):
    """同じ巻に通常版と限定版などがあるときは、検索した本と同じか、一番多いレーベルの本を残す"""
    counts = Counter(b["printed"] for b in books)

    def rank(book):
        return book["printed"] == seed["printed"], counts[book["printed"]]

    best = {}
    for book in books:
        best[book["number"]] = max(best.get(book["number"], (False, 0)), rank(book))
    return [b for b in books if b is seed or rank(b) == best[b["number"]]]


def choose_known(asins, status):
    """同じシリーズの本のうち、PCのデータにある最初の本を返す。なければ先頭の本を返す

    データにない本から検索すると、時間のかかる国会図書館サーチに頼ることになるため。
    """
    if prepare(status):
        with connect() as db:
            for asin in asins:
                if select(db, "asin = ? AND number IS NOT NULL", asin):
                    return asin
    return asins[0]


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


def find_local(asin):
    """PCのデータから、ASIN の本と同じシリーズの本を巻の順に返す"""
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
    return sorted(
        drop_variants(seed, series.select_edition(seed, list(books.values()))),
        key=lambda b: (b["number"], b["asin"]),
    )


def missing_volumes(books):
    """1巻から最後の巻までの間で、抜けている巻を返す"""
    # 「上」「下」のような巻には番号がないので、抜けているかどうか分からない
    numbers = {
        b["number"]
        for b in books
        if b["number"] is not None
        and re.search(
            r"[0-9〇一二三四五六七八九十百]",
            unicodedata.normalize("NFKC", b["volume"]),
        )
    }
    if not numbers:
        return []
    return [n for n in range(1, int(max(numbers)) + 1) if n not in numbers]


def drop_wave_subtitle(title):
    """「アサギロ～浅葱狼～」の副題は、付いている巻と付いていない巻があるので除く"""
    m = re.match(r"(.+?)\s*[~～〜](.+)[~～〜]$", title)
    # 「～外伝～」のようなものは別の作品なので残す
    if m and not re.search(r"外伝|番外|編|スピンオフ", m.group(2)):
        return m.group(1)
    return title


def choose_volume(seed, books, found):
    """1つの巻の検索結果から、シリーズの巻として足す本を選ぶ。なければ None を返す"""
    keys = series.title_keys(drop_wave_subtitle(seed["title"]))
    creators = series.creator_names(seed)
    found = [
        b
        for b in found
        if series.title_keys(drop_wave_subtitle(b["title"])) & keys
        and b["subtitle"] == seed["subtitle"]
        and ("文庫" in b["label"]) == ("文庫" in seed["label"])
        and b["publisher"] == seed["publisher"]
        # 「原作, 作画」のように、複数の作者が1つにまとまっていることもある
        and any(c and c in s for c in series.creator_names(b) for s in creators)
    ]
    # 特装版は通常版と ISBN の番号帯が違うことが多いので、シリーズに多い番号帯の本を選ぶ
    ranges = Counter(b["asin"][:5] for b in books)
    return max(
        found,
        key=lambda b: (ranges[b["asin"][:5]], b["label"] == seed["label"]),
        default=None,
    )


def search_missing(asin, books, status, following=False):
    """抜けている巻を、国会図書館サーチで1巻ずつ調べる。戻り値は(本のリスト, 失敗したか)

    following が True なら、データにまだない新刊かもしれない、最後の次の巻も調べる。
    """
    seed = next((b for b in books if b["asin"] == asin), None)
    if not seed:
        return [], False
    title = series.split_title(seed["title"])[0][0]
    added = []
    # 抜けが多いときは、データへの登録が遅れていることの多い新しい巻を優先する
    missing = missing_volumes(books)[-MAX_VOLUME_SEARCHES:]
    numbers = list(missing)
    if following:
        numbers.append(int(max(b["number"] or 0 for b in books)) + 1)
    for number in numbers:
        status("国会図書館サーチで{}巻を検索中".format(number))
        try:
            # 次の巻は出ていないことも多いので、断られたら待たずに諦める
            found = series.search_volume(title, number, number in missing)
        except Exception as e:
            print("{}巻を検索できませんでした:".format(number), type(e).__name__, e)
            return added, number in missing
        book = choose_volume(seed, books, found)
        if book:
            added.append(book)
    return added, False


def find_series(asin, status, add_owned=lambda books: books):
    """同じシリーズの本を巻の順に返す。戻り値は(本のリスト, 注意の文か None)

    add_owned は、検索結果に本棚の同じシリーズの本を加えて返す関数。
    """
    books = []
    missing = []
    if prepare(status):
        status("PCのデータでシリーズを検索中")
        books = find_local(asin)
        if books:
            missing = missing_volumes(books)
            books = add_owned(books)
            if not missing and not missing_volumes(books):
                return books, None
    # 抜けが1巻だけなら、時間がかかって断られやすいシリーズ全体の検索より先に、その巻だけを調べる
    # 2巻以上なら、まとめて調べたほうが問い合わせの回数が少なく、断られにくい
    # 本棚の本で抜けが埋まっても、データが遅れているなら新しい巻もないことが多いので調べる
    failed = False
    single = bool(books) and max(len(missing), len(missing_volumes(books))) <= 1
    if single:
        added, failed = search_missing(asin, books, status, following=True)
        books += added
        books.sort(key=lambda b: (b["number"] or 0, b["asin"]))
        if not missing_volumes(books):
            return books, None
    found = []
    # 断られた直後は、続けて問い合わせない
    if not failed:
        status("国会図書館サーチでシリーズを検索中")
        try:
            found = series.find_series(asin)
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
    """書名に合うシリーズの候補を、冊数の多い順に返す"""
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
    status("国会図書館サーチで書名を検索中")
    return series.find_candidates(name)
