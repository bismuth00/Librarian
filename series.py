"""国立国会図書館サーチを使って、本のシリーズの全巻を調べる"""

import json
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import requests
import util

API_URL = "https://ndlsearch.ndl.go.jp/api/opensearch"
# 利用条件で、API を使っていることの表示が求められている: https://ndlsearch.ndl.go.jp/help/api
SOURCE_NOTE = "国立国会図書館サーチのAPIを利用しています"
SOURCE_URL = "https://ndlsearch.ndl.go.jp/"
OPENBD_URL = "https://api.openbd.jp/v1/get"
CACHE_FILE = "series_cache.json"
# 保存する内容を変えたら増やす。古い保存内容は使わずに調べ直す
CACHE_VERSION = 2
CACHE_SECONDS = 7 * 24 * 60 * 60
# 版の巻がこれより大きく離れていたら、続きとはみなさない
MAX_EDITION_GAP = 10
CACHE_LOCK = threading.Lock()
# エラーのとき、最初の問い合わせからこの秒数が過ぎていたら、もうやり直さない
RETRY_SECONDS = 90
DC = "{http://purl.org/dc/elements/1.1/}"
DCNDL = "{http://ndl.go.jp/dcndl/terms/}"
SEE_ALSO = "{http://www.w3.org/2000/01/rdf-schema#}seeAlso"
BOOK_PAGE = re.compile(r"books\.or\.jp/book-details/(97[89][0-9]{10})$")
KANJI_DIGITS = {c: i for i, c in enumerate("〇一二三四五六七八九")}
VOLUME_ORDER = {"上": 1, "前": 1, "中": 2, "下": 3, "後": 3}


def normalize(text):
    """表記の揺れ(全角半角、大文字小文字、空白、記号)をなくす"""
    text = unicodedata.normalize("NFKC", text).lower().replace("×", "x")
    return "".join(c for c in text if c.isalnum())


def split_title(title):
    """「One piece = ワンピース : 副題」を、題名(別名を含む)のリストと副題に分ける"""
    # 「刑事 (デカ)」のような読みがなは、付いている巻と付いていない巻がある
    title = re.sub(r"\s*[(（][ぁ-ゖァ-ヺー・]+[)）]\s*", "", title)
    # 「Re:ゼロ」のような題名を分けないよう、空白のあるコロンだけを区切りとみなす
    head, *subtitle = re.split(r"\s+[:：]\s+", title, maxsplit=1)
    names = [t for t in re.split(r"\s*[=＝]\s*", head) if normalize(t)]
    return names, normalize(subtitle[0]) if subtitle else ""


def split_volume(title):
    """「題名（６１）　巻の副題」や「題名　２」のように題名に入っている巻を取り出す"""
    m = re.match(r"(.+?)\s*[(（]([0-9０-９]{1,3})[)）](\s|$)", title) or re.match(
        r"(.+?)\s+第?([0-9０-９]{1,3})巻?$", title
    )
    return (m.group(1), m.group(2)) if m else (title, "")


def title_keys(title):
    return {normalize(t) for t in split_title(title)[0]}


def parse_volume(text):
    """巻の表記を並べ替えと比較に使える数値にする。巻が分からなければ None を返す"""
    text = re.sub(r"\(.*", "", unicodedata.normalize("NFKC", text)).strip()
    m = re.search(r"\d+(\.\d+)?", text)
    if m:
        return float(m.group())
    # 「山本五十六の命運」のような副題の中の漢数字は巻ではない
    m = re.match(
        r"(?:第|[巻其][のノ之]?)?\s*([〇一二三四五六七八九十百]+)(?=\S{0,2}$|\s|[のノ之]巻)",
        text,
    )
    if m:
        total = digit = 0
        for c in m.group(1):
            if c in "十百":
                total += (digit or 1) * (10 if c == "十" else 100)
                digit = 0
            else:
                digit = digit * 10 + KANJI_DIGITS[c]
        return float(total + digit)
    for key, order in VOLUME_ORDER.items():
        if key in text:
            return float(order)
    return None


def read_volume(volume, subtitle):
    """巻の表記を(副題, 数値)にする。「24億脱出編3」「博多編第3巻」のように編ごとに数える巻は、編を副題とみなす"""
    text = unicodedata.normalize("NFKC", volume)
    if m := re.match(r"(?!\d+\s)([^&()]*編)\s*第?(\d+)巻?$", text):
        return normalize(m.group(1)), float(m.group(2))
    number = parse_volume(volume)
    # 「題名 : 7」のように、題名のあとに付いた巻は副題ではない
    if re.fullmatch("[0-9]+", subtitle) and float(subtitle) == number:
        subtitle = ""
    return subtitle, number


def to_asin(isbn):
    """日本の本の ISBN を ASIN にする。それ以外は None を返す"""
    isbn = re.sub(r"[^0-9X]", "", isbn.upper())
    if re.match(r"^9784[0-9]{9}$", isbn):
        return util.isbn_to_asin(isbn)
    if re.match(r"^4[0-9]{8}[0-9X]$", isbn):
        return isbn
    return None


def request(params):
    """国会図書館サーチは一時的にエラーを返すことがあるので、少し待ってやり直す

    429 は、ほかの利用者も含めた同時アクセス数の制限で、混雑が収まれば通る。
    すぐに断られることも、断られるまでに1分ほどかかることもあるので、時間で打ち切る。
    """
    start = time.time()
    for wait in (10, 20, 30, None):
        response = requests.get(API_URL, params=params, timeout=120)
        if response.status_code != 429 and response.status_code < 500:
            break
        if wait is None or time.time() - start > RETRY_SECONDS:
            break
        time.sleep(wait if response.status_code == 429 else 3)
    if response.status_code == 429:
        raise RuntimeError(
            "国会図書館サーチが混み合っています。しばらく待ってからやり直してください"
        )
    response.raise_for_status()
    return response


def search(keep_unnumbered=False, **params):
    """keep_unnumbered が True なら、ISBN のない登録も、asin を空にして返す"""
    response = request(params)
    books = []
    for item in ET.fromstring(response.content).iter("item"):
        asins = [
            to_asin(e.text or "")
            for e in item.findall(DC + "identifier")
            if any("ISBN" in v for v in e.attrib.values())
        ]
        asin = next((a for a in asins if a), "")
        # asins があるのに asin がなければ、外国の本
        if not asin and (asins or not keep_unnumbered):
            continue
        title = (item.findtext(DC + "title") or "").strip()
        volume = (item.findtext(DCNDL + "volume") or "").strip()
        if not volume:
            title, volume = split_volume(title)
        subtitle, number = read_volume(volume, split_title(title)[1])
        books.append(
            {
                "asin": asin,
                "title": title,
                "reading": item.findtext(DCNDL + "titleTranscription") or "",
                "subtitle": subtitle,
                "volume": volume,
                "number": number,
                "creator": item.findtext(DC + "creator") or "",
                "publisher": normalize(item.findtext(DC + "publisher") or ""),
                # 「KCDX ; 4305」のような通し番号は巻ごとに違うので除く
                "label": normalize(
                    re.sub(
                        r"\s*[;；][^.]*", "", item.findtext(DCNDL + "seriesTitle") or ""
                    )
                ),
            }
        )
    return books


def creator_name(creator):
    """「遠藤, 達哉, 1980-」や「遠藤 達哉／著」を「遠藤達哉」にする"""
    creator = re.sub(
        r"[/／]\s*(著|作|画|絵|原作|原案|作画|漫画|まんが|マンガ)(?=[\s,，、]|$)", "", creator
    )
    return re.sub(r"[\s,，/／、]|\d{4}-(\d{4})?", "", creator)


def creator_names(book):
    """作者の集まりを返す。作者が複数いる本は creators に全員が入っている"""
    return {creator_name(c) for c in book.get("creators") or [book["creator"]]}


def select_edition(seed, books):
    """検索した本と同じ版の巻だけを選ぶ

    同じ題名でも文庫版などは別の版なので除く。ただし、出版社やレーベルの名前が
    途中の巻で変わることがあるので、巻が重ならないものは続きとみなす。
    副題が違うものは外伝などの別作品かもしれないので、出版社とレーベルが同じで、
    巻が重ならずに続いているときだけ、副題の表記の揺れとみなす。
    """

    def edition(book):
        return book["publisher"], book["label"]

    groups = {}
    others = {}
    for book in books:
        if book["subtitle"] != seed["subtitle"]:
            if edition(book) == edition(seed):
                others.setdefault(book["subtitle"], []).append(book)
        elif ("文庫" in book["label"]) == ("文庫" in seed["label"]):
            groups.setdefault(edition(book), []).append(book)
    # 別の出版社が1巻から出しているものは、原作が同じだけの別の漫画などなので除く
    # 途中の巻だけ副題のないことがあるので、副題の違う本も合わせて比べる
    volumes = {}
    for book in books:
        if ("文庫" in book["label"]) == ("文庫" in seed["label"]):
            volumes.setdefault(book["publisher"], set()).add(book["number"])
    own = volumes.get(seed["publisher"], set())
    for key in list(groups):
        found = volumes[key[0]]
        if key[0] != seed["publisher"] and len(found & own) * 2 >= min(
            len(found), len(own)
        ):
            del groups[key]
    selected = groups.pop(edition(seed), [])
    numbers = {b["number"] for b in selected}
    for group in sorted(groups.values(), key=len, reverse=True):
        found = {b["number"] for b in group}
        if len(found & numbers) * 2 > min(len(found), len(numbers)):
            continue
        # 巻が大きく離れているものは、廉価版などを通し番号で数えた別の版
        last = max((n or 0 for n in numbers), default=0)
        if all((n or 0) > last + MAX_EDITION_GAP for n in found - numbers):
            continue
        selected += [b for b in group if b["number"] not in numbers]
        numbers |= found
    for group in sorted(others.values(), key=len, reverse=True):
        found = {b["number"] for b in group}
        if found & numbers or not any({n - 1, n + 1} & numbers for n in found):
            continue
        selected += group
        numbers |= found
    return selected


def load_cache():
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            cache = json.load(f)
        limit = time.time() - CACHE_SECONDS
        return {
            k: v
            for k, v in cache.items()
            if v["time"] > limit and v.get("version") == CACHE_VERSION
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def save_cache(key, books):
    with CACHE_LOCK:
        cache = load_cache()
        cache[key] = {"time": time.time(), "version": CACHE_VERSION, "books": books}
        try:
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False)
        except OSError as e:
            print("シリーズ検索の結果を保存できませんでした:", e)


def search_title(title, creator, asin):
    """題名と作者で検索する。国会図書館サーチは遅いので、結果をしばらく使い回す"""
    key = "{}/{}".format(normalize(title), normalize(creator))
    cached = load_cache().get(key)
    # 検索した本が入っていなければ、保存したあとに出た巻かもしれないので調べ直す
    if cached and any(b["asin"] == asin for b in cached["books"]):
        return cached["books"]
    params = {"title": title, "mediatype": "books", "cnt": 500}
    if creator:
        params["creator"] = creator
    books = search(**params)
    if books:
        save_cache(key, books)
    return books


def volume_key(title, number):
    return "巻v2:{}/{}".format(normalize(title), number)


def is_volume_saved(title, number):
    """search_volume が、国会図書館サーチに問い合わせずに結果を返せるかどうかを返す"""
    return volume_key(title, number) in load_cache()


def search_volume(title, number):
    """題名と巻で検索する。関連本が多くて search_title の件数の上限に入らない巻も見つかる

    古い本には ISBN のない登録もあり、その asin は空になる。
    """
    key = volume_key(title, number)
    cached = load_cache().get(key)
    if cached:
        return cached["books"]
    books = search(
        keep_unnumbered=True,
        title="{} {}".format(title, number),
        mediatype="books",
        cnt=50,
    )
    books = [b for b in books if b["number"] == number]
    # 見つからない巻を毎回調べ直さないよう、空の結果も保存する
    save_cache(key, books)
    return books


def search_linked(title, creator):
    """ISBN のない登録のうち、books.or.jp の本のページにつながるものを、その本の ASIN で返す

    国立国会図書館は、同じ巻の通常版と特装版の片方しか登録していないことがある。
    出版社の登録した電子書籍には紙の本の ISBN がなく、もとの本のページへのリンクだけがある。
    """
    key = linked_key(title, creator)
    cached = load_cache().get(key)
    if cached:
        return cached["books"]
    params = {"title": title, "mediatype": "books", "cnt": 500}
    if creator:
        params["creator"] = creator
    books = []
    for item in ET.fromstring(request(params).content).iter("item"):
        if any("ISBN" in v for e in item.iter() for v in e.attrib.values()):
            continue
        links = [v for e in item.iter(SEE_ALSO) for v in e.attrib.values()]
        isbns = [m.group(1) for v in links if (m := BOOK_PAGE.search(v))]
        asin = next((a for a in map(to_asin, isbns) if a), None)
        full = (item.findtext(DC + "title") or "").strip()
        name, volume = split_volume(full)
        volume = volume or (item.findtext(DCNDL + "volume") or "").strip()
        number = parse_volume(volume)
        if asin and number is not None:
            # 「(5)特装版」のような題名もあるので、巻を除く前の題名も残す
            books.append(
                {"asin": asin, "title": name, "full_title": full, "number": number}
            )
    save_cache(key, books)
    return books


def linked_key(title, creator):
    return "本へのリンク:{}/{}".format(normalize(title), normalize(creator))


def is_linked_saved(title, creator):
    return linked_key(title, creator) in load_cache()


def to_katakana(text):
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in text)


def group_series(books):
    """いろいろな作品の混ざった検索結果を、シリーズごとの本のリストに分ける"""
    works = []
    for book in {b["asin"]: b for b in books}.values():
        keys, creators = title_keys(book["title"]), creator_names(book)
        for work in works:
            if work["keys"] & keys and work["creators"] & creators:
                work["keys"] |= keys
                work["creators"] |= creators
                work["books"].append(book)
                break
        else:
            works.append({"keys": keys, "creators": creators, "books": [book]})
    groups = []
    for work in works:
        rest = work["books"]
        # 巻の分からない本は、ほかに巻の分かる本があれば候補にしない
        rest = [b for b in rest if b["number"] is not None] or rest[:1]
        while rest:
            # 一番多い版から順に、find_series と同じ基準で同じ版の巻をまとめる
            editions = Counter(
                (b["subtitle"], b["publisher"], b["label"]) for b in rest
            )
            edition = editions.most_common(1)[0][0]
            seed = min(
                (
                    b
                    for b in rest
                    if (b["subtitle"], b["publisher"], b["label"]) == edition
                ),
                key=lambda b: (b["number"] or 0, b["asin"]),
            )
            selected = select_edition(seed, rest)
            groups.append([seed] + [b for b in selected if b is not seed])
            asins = {b["asin"] for b in selected}
            rest = [b for b in rest if b["asin"] not in asins]
    return groups


def find_candidates(name):
    """書名に合うシリーズの候補を、冊数の多い順に返す

    書名か読みがなが同じ作品があればそれだけを、なければ書名の一部が合う作品を返す。
    """
    key = normalize(name)
    reading = to_katakana(normalize(name.replace("×", "")))

    def names(book):
        return title_keys(book["title"]) | {
            to_katakana(k) for k in title_keys(book["reading"])
        }

    def is_same(book):
        return bool({key, reading} & names(book))

    def is_similar(book):
        return any(key in k or reading in k for k in names(book))

    cache_key = "書名:" + name
    cached = load_cache().get(cache_key)
    # 関係のない本で件数の上限が埋まらないよう、まず漫画の分類(726)だけを調べる
    for params in ({"ndc": "726"}, {}):
        if cached:
            books = cached["books"]
        else:
            books = search(title=name, mediatype="books", cnt=500, **params)
        found = [b for b in books if is_same(b)] or [b for b in books if is_similar(b)]
        if found:
            if not cached:
                save_cache(cache_key, found)
            return sorted(group_series(found), key=len, reverse=True)
    return []


def load_openbd(asin):
    """openBD の書誌データを返す。登録がなければ None を返す"""
    response = requests.get(OPENBD_URL, params={"isbn": asin}, timeout=10)
    response.raise_for_status()
    return response.json()[0]


def guess_title(asin):
    """openBD から題名と作者を調べる。分からなければ None を返す

    国会図書館サーチを ISBN で引くと数秒から数十秒かかるが、openBD はすぐに返る。
    """
    try:
        book = load_openbd(asin)
        if not book:
            return None
        contributors = book["onix"]["DescriptiveDetail"].get("Contributor") or []
        creator = contributors[0]["PersonName"]["content"] if contributors else ""
        names = split_openbd_title(book)
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return None
    return (names[0], creator_name(creator)) if names else None


def split_openbd_title(book):
    """openBD の題名から巻を除き、別名を含む題名のリストにする"""
    title = unicodedata.normalize("NFKC", book["summary"]["title"])
    title = re.sub(
        r"[\s.]+(第|巻|vol(ume)?\.?)?\s*([0-9]{1,3}|[一二三四五六七八九十百]+|[上中下前後])"
        r"\s*巻?(\s*\(.*)?$",
        "",
        title,
        flags=re.IGNORECASE,
    )
    return split_title(split_volume(title)[0])[0]


def prefer_owned(selected, books, owned):
    """持っていない巻に、持っている巻と同じ版の本がほかにあれば入れ替える

    同じ版でも、巻によって副題が登録されていたりいなかったりする。検索した本の副題に
    そろえると、特装版などの別の版が選ばれることがあるため。
    owned は、本棚にある同じシリーズの本の ASIN。selected は books から選んだ本。
    """

    def edition(book):
        return book["publisher"], book["subtitle"], book["label"]

    editions = {edition(b) for b in books if b["asin"] in owned}
    # ISBN は出版社がまとめて割り当てるので、同じ版の巻は番号が近く、特装版などは離れている
    # 1冊だけ近いのは偶然かもしれないので、2冊以上あるときだけ同じ版とみなす
    ranges = Counter(asin[:n] for asin in owned for n in (5, 7))
    ranges = Counter({k: count for k, count in ranges.items() if count > 1})

    def score(book):
        return ranges[book["asin"][:5]], ranges[book["asin"][:7]]

    best = {}
    for book in sorted(books, key=lambda b: b["asin"]):
        number = book["number"]
        # 全集や外伝など、持っている巻にないレーベルや副題の本には替えない
        if edition(book) in editions and (
            number not in best or score(book) > score(best[number])
        ):
            best[number] = book
    result = {}
    for book in selected:
        other = best.get(book["number"], book)
        if book["asin"] not in owned and score(other) > score(book):
            book = other
        result[book["asin"]] = book
    return list(result.values())


def find_series(asin, owned=()):
    """ASIN の本と同じシリーズの本を巻の順に返す。本が見つからなければ空のリストを返す

    owned は、本棚にある同じシリーズの本の ASIN。
    """
    guess = guess_title(asin)
    found = search_title(*guess, asin) if guess else []
    seeds = [b for b in found if b["asin"] == asin]
    if not seeds:
        # 題名で見つからなければ、時間はかかるが ISBN で調べる
        guess = None
        seeds = [b for b in search(isbn=asin, cnt=20) if b["asin"] == asin]
    if not seeds:
        return []
    # 同じ本が複数の図書館から登録されていることがあるので、情報の多いものを使う
    seed = max(seeds, key=lambda b: (b["number"] is not None, b["label"] != ""))
    if seed["number"] is None:
        return [seed]

    keys = set().union(*(title_keys(b["title"]) for b in seeds))
    creators = Counter(creator_name(b["creator"]) for b in seeds if b["creator"])
    creator = creators.most_common(1)[0][0] if creators else ""
    titles = {normalize(t): t for b in seeds for t in split_title(b["title"])[0]}
    if guess:
        titles.pop(normalize(guess[0]), None)
        keys.add(normalize(guess[0]))
    else:
        found = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for books in pool.map(
            lambda title: search_title(title, creator, asin), titles.values()
        ):
            found = found + books

    books = {asin: seed}
    for book in found:
        if book["number"] is None or not title_keys(book["title"]) & keys:
            continue
        known = books.setdefault(book["asin"], book)
        if known is not seed and not known["label"] and book["label"]:
            books[book["asin"]] = book
    found = list(books.values())
    return sorted(
        prefer_owned(select_edition(seed, found), found, owned),
        key=lambda b: (b["number"], b["asin"]),
    )
