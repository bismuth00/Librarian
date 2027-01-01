"""MangaUpdates を使って、漫画が完結しているかどうかを調べる

「完結」と「未完」は、連載の終わり方ではなく、物語が終わりまで描かれたかどうかで分ける。

利用条件: https://api.mangaupdates.com/ 。アプリ名と連絡方法を User-Agent に入れる、
結果を保存して使い回す、間隔を空けて問い合わせる、表示するときに出典を示す、の 4 つを守る。
"""

import json
import re
import threading
import time
import unicodedata

import author
import cloud_store
import requests
import series

API_URL = "https://api.mangaupdates.com/v1"
HEADERS = {"User-Agent": "Librarian/1.0 (+https://github.com/bismuth00/Librarian)"}
SOURCE = "MangaUpdates"
SOURCE_URL = "https://www.mangaupdates.com/"
SOURCE_NOTE = "状態の出典: " + SOURCE
CACHE_FILE = "status_cache.json"
DAY = 24 * 60 * 60

COMPLETE = "完結"
ONGOING = "連載中"
HIATUS = "休載"
UNFINISHED = "未完"
UNKNOWN = "不明"
ALL_STATUSES = [ONGOING, HIATUS, COMPLETE, UNFINISHED, UNKNOWN]
# 保存した結果を使い回す秒数。終わった作品は、めったに変わらない
CACHE_SECONDS = {COMPLETE: 180 * DAY, UNFINISHED: 180 * DAY}
DEFAULT_CACHE_SECONDS = 30 * DAY

# 問い合わせの間隔の秒数
INTERVAL = 1
# 混雑しているときに、待つ秒数の上限。これより長く待つように言われたら、今回はあきらめる
MAX_WAIT = 60
# 詳しく調べる候補の数の上限
MAX_CANDIDATES = 3

# 「完全版」のような版の名前。MangaUpdates は、版が違っても 1 つの作品として登録している
EDITION = re.compile(
    r"[\s(（【〔\[「～~-]*(?:完全|新装|新装再編|文庫|愛蔵|豪華|新|ワイド|デラックス|カラー|復刻)版"
    r"[\s)）】〕\]」～~-]*$"
)
# 状態の欄のうち、文庫版などの別の版について書かれた行
EDITION_LINE = re.compile(r"\w+ban\b|edition|omnibus|re-?release", re.IGNORECASE)
# 欄の中に続いているものがあれば、終わったものより優先する
# 「Cancelled」だけでは、物語が終わりまで描かれたか分からないので、UNKNOWN にする
STATUSES = [
    (r"ongoing", ONGOING),
    (r"hiatus", HIATUS),
    # 「Complete/Discontinued due to mangaka's death」のような欄もあるので、完結より先に調べる
    (r"\bdeath\b|\bdied\b", UNFINISHED),
    (r"\bcomplete", COMPLETE),
    (r"\bincomplete|discontinued", UNFINISHED),
]

# 問い合わせを 1 つずつにするためのロックと、ファイルを書き換えるためのロック
request_lock = threading.Lock()
cache_lock = threading.RLock()
# Firestore とのやりとりを 1 つずつにするためのロック
sync_lock = threading.Lock()
next_request = 0


def request(method, path, **params):
    """間隔を空けて問い合わせる。混雑しているときは、指定された秒数だけ待って 1 回だけやり直す"""
    global next_request
    for retry in (True, False):
        wait = next_request - time.time()
        if wait > MAX_WAIT:
            raise RuntimeError(SOURCE + "が混み合っています")
        time.sleep(max(wait, 0))
        response = requests.request(
            method, API_URL + path, headers=HEADERS, timeout=30, **params
        )
        next_request = time.time() + INTERVAL
        if response.status_code not in (429, 503):
            break
        after = response.headers.get("Retry-After", "")
        next_request = time.time() + (int(after) if after.isdecimal() else 10)
        if not retry:
            raise RuntimeError(SOURCE + "が混み合っています")
    response.raise_for_status()
    return response.json()


def strip_edition(title):
    title = unicodedata.normalize("NFKC", title).strip()
    return EDITION.sub("", title) or title


def title_key(title):
    return series.normalize(strip_edition(title))


def parse_status(text):
    """「8 Volumes (Complete)」のような欄を、画面に表示する状態にする"""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    lines = [line for line in lines if not EDITION_LINE.search(line)] or lines
    for pattern, status in STATUSES:
        if any(re.search(pattern, line, re.IGNORECASE) for line in lines):
            return status
    return UNKNOWN


def parse_volumes(text):
    """「8 Volumes (Complete)」のような欄から巻数を読む。別の版の巻数もあれば、そのあとに並べる"""
    lines = (text or "").splitlines()
    lines.sort(key=lambda line: bool(EDITION_LINE.search(line)))
    pattern = re.compile(r"\s*(\d+)\s+(?:\w+\s+)?Volumes?\b", re.IGNORECASE)
    return [int(m[1]) for m in map(pattern.match, lines) if m]


def is_same_title(result, keys):
    """検索結果の題名が同じかどうかを返す。同じ題名の作品には「題名 (作者)」と付いている"""
    titles = [result.get("hit_title") or "", result["record"].get("title") or ""]
    titles += [re.sub(r"\s*\([^()]*\)$", "", t) for t in titles]
    return bool(keys & {title_key(t) for t in titles if t})


def count_authors(details, creators):
    """同じ作者の人数を返す。日本語の名前が登録されておらず、確かめられなければ None を返す"""
    unknown = not creators
    same = set()
    for author_id in {a["author_id"] for a in details["authors"] if a.get("author_id")}:
        data = request("GET", "/authors/{}".format(author_id))
        names = [data.get("actualname"), *(n["name"] for n in data.get("associated") or [])]
        # 片仮名だけの読みがなは、漢字の名前と比べられない
        names = [n for n in names if n and re.search(r"[^\x00-\x7f]", n)]
        same |= creators & {author.author_key(n) for n in names}
        if same and same == creators:
            break
        unknown = unknown or not any(re.search(r"[一-龥ぁ-ゖ]", n) for n in names)
    if same:
        return len(same)
    return None if unknown or not details["authors"] else 0


def search(titles, creators):
    """題名と作者が同じ作品を探し、状態を返す。見つからなければ UNKNOWN にする"""
    creators = {author.author_key(c) for c in creators}
    keys = {title_key(t) for t in titles} - {""}
    asked = set()
    uncertain = {}
    for title in titles:
        key = title_key(title)
        if not key or key in asked:
            continue
        asked.add(key)
        matched = []
        found = request(
            "POST",
            "/series/search",
            json={"search": strip_edition(title), "perpage": 10},
        )
        for result in [
            r
            for r in found["results"]
            if is_same_title(r, keys)
            and r["record"].get("type") not in ("Doujinshi", "Novel", "Artbook")
        ][:MAX_CANDIDATES]:
            series_id = result["record"]["series_id"]
            if series_id in uncertain:
                continue
            details = request("GET", "/series/{}".format(series_id))
            same = count_authors(details, creators)
            if same == 0:
                continue
            entry = {
                "status": parse_status(details.get("status")),
                "volumes": parse_volumes(details.get("status")),
                "title": details.get("title") or "",
                "url": details.get("url") or "",
            }
            if same == len(creators):
                return entry
            if same:
                matched.append((same, entry))
            else:
                uncertain[series_id] = entry
        # 原作が同じで漫画家の違う作品もあるので、同じ作者が最も多いものを選ぶ
        if matched:
            return max(matched, key=lambda m: m[0])[1]
    # 作者を確かめられなくても、同じ題名の作品がほかになければ、その作品とみなす
    if len(uncertain) == 1:
        return next(iter(uncertain.values()))
    return {"status": UNKNOWN, "title": "", "url": ""}


def load_cache():
    try:
        # 読んでいる間は、ファイルを置き換えられない
        with cache_lock, open(CACHE_FILE, "r", encoding="utf-8") as f:
            cache = json.load(f)
        return [e for e in cache if e["asins"] and e["status"] and e["time"]]
    except (OSError, ValueError, TypeError, KeyError):
        return []


def is_same_series(asins, others):
    """半分より多くの本が重なっていれば、同じシリーズとみなす

    国会図書館のデータの誤りで、前後のシリーズの本が 1 冊だけ混ざっていることがある。
    """
    asins, others = set(asins), set(others)
    return len(asins & others) * 2 > min(len(asins), len(others))


def save_cache(asins, entry):
    """asins のシリーズの状態を保存する。同じシリーズの古い結果は置き換える"""
    with cache_lock:
        cache = [e for e in load_cache() if not is_same_series(e["asins"], asins)]
        cache.append({**entry, "asins": sorted(set(asins)), "time": time.time()})
        try:
            cloud_store.write_json(CACHE_FILE, cache)
        except OSError as e:
            print("完結の情報を保存できませんでした:", e)


def merge_caches(*caches):
    """保存した結果を合わせる。同じシリーズの結果は、調べた日時の新しいほうを残す"""
    merged = []
    # 同じシリーズなら同じ本があるので、本ごとに探せば、すべての組を比べずに済む
    by_asin = {}
    for entry in sorted(
        (e for cache in caches for e in cache),
        key=lambda e: (-e["time"], min(e["asins"])),
    ):
        others = [o for a in entry["asins"] for o in by_asin.get(a, [])]
        if any(is_same_series(entry["asins"], o["asins"]) for o in others):
            continue
        merged.append(entry)
        for asin in entry["asins"]:
            by_asin.setdefault(asin, []).append(entry)
    return sorted(merged, key=lambda e: (min(e["asins"]), e["time"]))


def sync():
    """調べた結果を、Firestore を通して別の PC と合わせる

    つながらなければ何もしない。PC に保存してあるので、次に呼んだときに合わせられる。
    """

    def merge(found):
        # 通信している間に調べた結果も残すよう、ここで読み直す
        with cache_lock:
            saved = load_cache()
            merged = merge_caches(found, saved)
            if merged != saved:
                cloud_store.write_json(CACHE_FILE, merged)
            return merged

    with sync_lock:
        try:
            cloud_store.exchange_cache("status_cache", lambda e: min(e["asins"]), merge)
        except Exception as e:
            print("完結の情報を Firestore と合わせられませんでした:", type(e).__name__, e)


def start_sync():
    """裏で sync を呼ぶ。つながらないときも、画面を待たせない"""
    if cloud_store.is_enabled():
        threading.Thread(target=sync, daemon=True).start()


def find_saved(asins, cache=None):
    """保存した結果を返す。古くても返す。なければ None を返す"""
    cache = load_cache() if cache is None else cache
    return next((e for e in cache if is_same_series(e["asins"], asins)), None)


def is_fresh(entry):
    seconds = CACHE_SECONDS.get(entry["status"], DEFAULT_CACHE_SECONDS)
    return time.time() - entry["time"] < seconds


def find_status(asins, titles, creators):
    """asins のシリーズの状態を返す。保存した結果が新しければ、問い合わせずに返す

    調べられなかったときは、保存した古い結果を返す。それもなければ None を返す。
    """
    with request_lock:
        saved = find_saved(asins)
        if saved and is_fresh(saved):
            return saved
        try:
            entry = search(titles, creators)
        except (requests.RequestException, RuntimeError, ValueError, KeyError, TypeError) as e:
            print("完結の情報を調べられませんでした:", type(e).__name__, e)
            return saved
        save_cache(asins, entry)
        start_sync()
        return entry
