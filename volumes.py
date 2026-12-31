"""シリーズの、出版されている巻数を調べる

PCに保存した漫画のデータと、持っている本の巻から数えるので、問い合わせはしない。
新しい巻はデータに入るまでに時間がかかるので、シリーズ検索で見つかった巻数も保存しておいて使う。
状態と一緒に保存した MangaUpdates の巻数は、足りない巻を補うのと、確かめるのに使う。
"""

import json
import re
import threading

import manga_db
import manga_status
import series_edits
import shelf_series

CACHE_FILE = "volumes_cache.json"
# MangaUpdates の巻数がこれより多ければ、別の版などの巻数とみなす
MAX_GAP = 3
EDITION = re.compile(r"文庫|版|bunko", re.IGNORECASE)
cache_lock = threading.Lock()


def count(books, group):
    """同じシリーズの本から、出版されている巻数を数える。数えられなければ None を返す

    books は series の検索結果の形の本、group は group_shelf の 1 つのまとまり(なければ空)。
    """
    if manga_db.is_yearly(books):
        # 年を巻の番号にしている本は、抜けているかどうか分からない
        return None
    numbers = {b["number"] for b in books if manga_db.has_digit(b)}
    if group and not any(manga_db.has_digit(e) for e in group):
        # 「上」「下」と数えるシリーズに、同じ題名の別の作品の 2 巻などが混ざることがある
        numbers = set()
    if not numbers:
        # 「上」は 1、「下」は 3 になっているので、最後の番号ではなく種類を数える
        parts = {b["number"] for b in books if b["number"] and not manga_db.has_digit(b)}
        return len(parts) or None
    last = 0
    for number in sorted(numbers):
        if number > last + manga_db.MAX_VOLUME_JUMP:
            break
        last = number
    return int(last) or None


def find(group, shelf_asins):
    """group_shelf の 1 つのまとまりの巻数と、文庫版などの別の版かどうかを返す

    巻数は、シリーズ検索の最初の結果と同じ本から数える。
    """
    asins = [e["book"]["asin"] for e in group]
    books = manga_db.find_linked(asins)
    books = shelf_series.add_owned(asins[0], books, [group], shelf_asins)
    names = [e["book"]["title"] for e in group] + [b["label"] for b in books]
    return count(books, group), any(EDITION.search(n) for n in names)


def describe(volumes, edition, entry, edit=None):
    """巻数と、画面の表示を返す。それより新しい巻が出ているかもしれなければ、前に「〜」を付ける

    volumes は PCのデータなどで分かった巻数、edition は別の版かどうか、
    entry は manga_status の保存した結果(なければ None)、edit は手動で変えた内容(なければ None)。
    """
    fixed = edit["volumes"] if edit else 0
    if not volumes and not fixed:
        return 0, ""
    others = (entry or {}).get("volumes") or []
    ended = (manga_status.COMPLETE, manga_status.UNFINISHED)
    entry = series_edits.apply_status(entry, edit)
    finished = entry and entry["status"] in ended
    # 手動で終わったことにしたシリーズと、未完で終わったシリーズには、新しい巻は出ない
    confirmed = (edit and edit["status"] in ended) or (
        finished and entry["status"] == manga_status.UNFINISHED
    )
    if fixed:
        return fixed, str(fixed) if finished else "〜{}".format(fixed)
    if finished and volumes in others:
        return volumes, str(volumes)
    # MangaUpdates には、PCのデータにまだない新しい巻が載っていることがある
    # 版によって巻の区切りが違うので、同じ版と考えられて、差が小さいときだけ使う
    if len(others) == 1 and not edition and volumes < others[0] <= volumes + MAX_GAP:
        volumes = others[0]
    return volumes, str(volumes) if confirmed else "〜{}".format(volumes)


def owns_all(group, volumes):
    """1 巻から volumes 巻までを、抜けなく持っているかどうかを返す

    同じ巻を 2 冊持っていることなどがあるので、冊数ではなく巻で調べる。
    """
    numbers = {e["number"] for e in group if manga_db.has_digit(e)}
    missing = sum(number not in numbers for number in range(1, volumes + 1))
    # 「上」「下」のような巻は、どれかの巻に当たるとみなす。巻の分からない本は数えない
    parts = {e["number"] for e in group if e["number"] and not manga_db.has_digit(e)}
    return volumes > 0 and missing <= len(parts)


def load_cache():
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            return [e for e in json.load(f) if e["asins"] and e["volumes"]]
    except (OSError, ValueError, TypeError, KeyError):
        return []


def find_saved(asins, cache):
    """シリーズ検索で見つかった巻数を返す。保存していなければ 0 を返す"""
    asins = set(asins)
    return next((e["volumes"] for e in cache if asins & set(e["asins"])), 0)


def save(asins, volumes, complete):
    """シリーズ検索で見つかった巻数を保存する

    complete は、最後まで調べられたかどうか。調べられなかったときは、保存した巻数より少なくしない。
    """
    with cache_lock:
        cache = load_cache()
        if not volumes or (not complete and volumes <= find_saved(asins, cache)):
            return
        cache = [e for e in cache if not set(e["asins"]) & set(asins)]
        cache.append({"asins": sorted(set(asins)), "volumes": volumes})
        try:
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(cache, f)
        except OSError as e:
            print("巻数を保存できませんでした:", e)
