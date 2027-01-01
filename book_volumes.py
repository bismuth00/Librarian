"""書名でも PCのデータでも巻が分からない本の巻を、国会図書館サーチで調べて保存する

ブクログの書名には、巻の番号が入っていないことがある。
"""

import threading
import time

import cloud_store
import requests
import series

# 国会図書館サーチにも巻がなかった本を、調べ直すまでの秒数。巻が分かった本は調べ直さない
RETRY_SECONDS = 90 * 24 * 60 * 60
# 国会図書館サーチに続けて問い合わせるときに空ける秒数
INTERVAL = 5
lookup_lock = threading.Lock()


def read(data):
    # 前は、ASIN をキーにした辞書で保存していた
    if isinstance(data, dict):
        data = [{"asin": asin, **e} for asin, e in data.items()]
    return [e for e in data if e["asin"] and e["time"] and "volume" in e]


store = cloud_store.SharedCache(
    "book_volumes.json",
    "book_volumes",
    1,
    read,
    lambda e: [e["asin"]],
    # どちらかの PC で巻が分かっていれば、それを使う
    lambda e: (bool(e["volume"]), e["time"]),
)


def load_cache():
    return {e["asin"]: e for e in store.load()}


def fill(entries):
    """巻の分からない本に、保存してある巻を入れる。1 冊でも入れたら True を返す"""
    unknown = [e for e in entries if e["number"] is None]
    cache = load_cache() if unknown else {}
    filled = False
    for entry in unknown:
        volume = cache.get(entry["book"]["asin"], {}).get("volume", "")
        number = series.parse_volume(volume)
        if number is not None:
            entry.update(volume=volume, number=number)
            filled = True
    return filled


def lookup(asins):
    """まだ調べていない本の巻を調べて保存する。時間がかかるので、裏で呼ぶ"""
    # 一覧を更新したときなどに、同じ本を重ねて調べないよう、前の処理が終わるのを待つ
    lookup_lock.acquire()
    try:
        cache = load_cache()
        limit = time.time() - RETRY_SECONDS
        asins = [
            a
            for a in asins
            # Kindle の本などには ISBN がない
            if series.to_asin(a)
            and not (a in cache and (cache[a]["volume"] or cache[a]["time"] > limit))
        ]
        for i, asin in enumerate(asins):
            if i:
                time.sleep(INTERVAL)
            found = [b for b in series.search(isbn=asin, cnt=20) if b["asin"] == asin]
            volume = next((b["volume"] for b in found if b["number"] is not None), "")
            store.put(
                {"asin": asin, "volume": volume, "time": time.time()},
                lambda e: e["asin"] == asin,
            )
    except (requests.RequestException, RuntimeError, OSError, SyntaxError) as e:
        # 調べられなかった本は、次に一覧を読み込んだときに調べる
        print("巻を調べられませんでした:", type(e).__name__, e)
    finally:
        lookup_lock.release()
    if asins:
        store.start_sync()
