"""シリーズの、出版されている巻数を調べる

PCに保存した漫画のデータと、持っている本の巻から数えるので、問い合わせはしない。
新しい巻はデータに入るまでに時間がかかるので、シリーズ検索で見つかった巻数も保存しておいて使う。
状態と一緒に保存した MangaUpdates の巻数は、足りない巻を補うのと、確かめるのに使う。
"""

import re
import time

import added_volumes
import cloud_store
import manga_db
import manga_status
import series_edits
import shelf_series

# 続いているシリーズで、MangaUpdates の巻数がこれより多ければ、別の版などの巻数とみなす
MAX_GAP = 3
# 「勇午 台湾編」のような編は、MangaUpdates では全体で1つの作品になっている
EDITION = re.compile(r"文庫|版|編(?!集)|bunko", re.IGNORECASE)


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


def find_books(group, shelf_asins):
    """group_shelf の 1 つのまとまりのシリーズの本を、シリーズ検索の最初の結果と同じ形で返す"""
    asins = [e["book"]["asin"] for e in group]
    books = manga_db.find_linked(asins)
    return shelf_series.add_owned(asins[0], books, [group], shelf_asins)


def find(group, shelf_asins):
    """group_shelf の 1 つのまとまりの巻数と、文庫版などの別の版や、作品の一部の編かどうかを返す

    巻数は、シリーズ検索の最初の結果と同じ本から数える。
    """
    books = find_books(group, shelf_asins)
    names = [e["book"]["title"] for e in group] + [b["label"] for b in books]
    return count(books, group), any(EDITION.search(n) for n in names)


def group_shelf(shelf, known):
    """本棚の本を、shelf_series.group_books の形にまとめ、find の結果と、単巻かどうかを加える"""
    shelf_asins = {b["asin"] for b in shelf}
    items = shelf_series.group_books(shelf_series.group_shelf(shelf, known))
    for item in items:
        item["volumes"], item["edition"] = find(item["group"], shelf_asins)
    mark_singles(items)
    return items


def load_saved():
    """collect に渡す、保存した状態と巻数、手動で変えた内容をまとめて読む"""
    return (
        manga_status.load_cache(),
        load_cache(),
        series_edits.load(),
        added_volumes.load(),
    )


def collect(item, loaded):
    """describe に渡す (巻数, 別の版かどうか, 状態, 手動で変えた内容) を返す"""
    asins = item["asins"]
    cache, saved, edits, added = loaded
    last = max(
        item["volumes"] or 0, find_saved(asins, saved), added_volumes.last(asins, added)
    )
    return (
        last,
        item["edition"],
        manga_status.find_saved(asins, cache),
        series_edits.find(asins, edits),
    )


def is_single(item, volumes, edition, entry, edit):
    """「シリーズ一覧」ではなく「単巻一覧」に出す、1冊で終わる本かどうかを返す

    1冊しか持っていなくても、書名に巻があるか、2巻以上出ていれば、シリーズとみなす。
    ただし、1巻だけで完結していれば単巻とする。volumes から後ろは collect の結果。
    """
    count, _ = describe(volumes, edition, entry, edit)
    group = item["group"]
    title = group[0]["book"]["title"]
    if len(group) == 1 and count < 2 and shelf_series.split_title(title)[1] is None:
        return True
    status = series_edits.apply_status(entry, edit)
    return count == 1 and bool(status) and status["status"] == manga_status.COMPLETE


def mark_singles(items):
    """items のそれぞれが単巻かどうかを、今の保存した内容で決め直す"""
    loaded = load_saved()
    for item in items:
        item["single"] = is_single(item, *collect(item, loaded))


def describe(volumes, edition, entry, edit=None):
    """巻数と、画面の表示を返す。まだ終わっていないシリーズの巻数には、前に「〜」を付ける

    volumes は PCのデータなどで分かった巻数、edition は別の版かどうか、
    entry は manga_status の保存した結果(なければ None)、edit は手動で変えた内容(なければ None)。
    """
    fixed = edit["volumes"] if edit else 0
    if not volumes and not fixed:
        return 0, ""
    others = (entry or {}).get("volumes") or []
    ended = (manga_status.COMPLETE, manga_status.UNFINISHED)
    # MangaUpdates で終わっているシリーズの巻数は、最後の巻まで数えたもの
    counted = entry and entry["status"] in ended
    entry = series_edits.apply_status(entry, edit)
    # 完結や未完で終わったシリーズには、新しい巻は出ない
    finished = entry and entry["status"] in ended
    if fixed:
        volumes = fixed
    # MangaUpdates には、PCのデータにない新しい巻が載っていることがある
    # 版によって巻の区切りが違うので、同じ版と考えられるときだけ使う
    elif len(others) == 1 and not edition and volumes < others[0]:
        if counted or others[0] <= volumes + MAX_GAP:
            volumes = others[0]
    return volumes, str(volumes) if finished else "〜{}".format(volumes)


def find_last(volumes, edition, entry, edit, searched):
    """終わったシリーズで、最後の巻が確かなら、その巻を返す。分からなければ 0 を返す

    searched は find_saved の結果で、ほかの引数は describe と同じ。
    PCのデータは古いことがあり、原作が完結していても文庫版などは続きが出ることがある。
    そのため、MangaUpdates の巻数と合うか、手動で変えた巻数か、
    手動で終わったことにしたシリーズを前に検索しているときだけ、確かとみなす。
    """
    count, text = describe(volumes, edition, entry, edit)
    if text.startswith("〜"):
        return 0
    if count in ((entry or {}).get("volumes") or []):
        return count
    sure = edit and (edit["volumes"] or edit["status"] and searched >= count)
    return count if sure else 0


def owns_all(group, volumes):
    """1 巻から volumes 巻までを、抜けなく持っているかどうかを返す

    同じ巻を 2 冊持っていることなどがあるので、冊数ではなく巻で調べる。
    """
    numbers = {e["number"] for e in group if manga_db.has_digit(e)}
    missing = sum(number not in numbers for number in range(1, volumes + 1))
    # 「上」「下」のような巻は、どれかの巻に当たるとみなす。巻の分からない本は数えない
    parts = {e["number"] for e in group if e["number"] and not manga_db.has_digit(e)}
    return volumes > 0 and missing <= len(parts)


# time は、最後まで調べられた日時。まだなければ 0 にする
store = cloud_store.SharedCache(
    "volumes_cache.json",
    "volumes_cache",
    1,
    lambda data: [{"time": 0, **e} for e in data if e["asins"] and e["volumes"]],
    lambda e: e["asins"],
    # 最後まで調べた日時の新しいほうを使うので、多すぎた巻数も、調べ直せばどの PC でも直る。
    # 同じ日時なら、あとで見つかった巻を加えたほうを使う
    lambda e: (e["time"], e["volumes"]),
)


def load_cache():
    return store.load()


def find_saved(asins, cache):
    """シリーズ検索で見つかった巻数を返す。保存していなければ 0 を返す"""
    asins = set(asins)
    return next((e["volumes"] for e in cache if asins & set(e["asins"])), 0)


def save(asins, volumes, complete):
    """シリーズ検索で見つかった巻数を保存する

    complete は、最後まで調べられたかどうか。調べられなかったときは、保存した巻数より少なくしない。
    """
    asins = set(asins)
    with store.lock:
        cache = load_cache()
        if not volumes or (not complete and volumes <= find_saved(asins, cache)):
            return
        times = [e["time"] for e in cache if asins & set(e["asins"])]
        store.put(
            {
                "asins": sorted(asins),
                "volumes": volumes,
                "time": time.time() if complete else max(times, default=0),
            },
            lambda e: asins & set(e["asins"]),
        )
    store.start_sync()
