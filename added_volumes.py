"""シリーズ検索で見つからない巻を、手で加えて保存する

漫画のデータにも国会図書館サーチにも登録のない巻があるため。ブクログの登録は変えない。
"""

import cloud_store
import manga_db
import manga_status


def convert(entry):
    return {
        "asins": list(entry["asins"]),
        "asin": entry["asin"],
        "title": entry["title"],
        "number": int(entry["number"]),
    }


store = cloud_store.Store(
    "added_volumes.json",
    "added_volumes",
    convert,
    lambda e: e["asin"],
    lambda a, b: a["asin"] == b["asin"],
)


def load():
    """手で加えた巻をすべて返す。読めなければ、加えていないものとして扱う"""
    return store.load()


def change(asin, *entries):
    """ASIN の巻を除いて、entries を加える。保存できなければ RuntimeError を起こす"""
    store.change(lambda saved: [e for e in saved if e["asin"] != asin] + list(entries))


def add(asins, asin, title, number):
    """asins のシリーズの number 巻として、ASIN の本を保存する"""
    asins = sorted(set(asins) - {asin})
    change(asin, {"asins": asins, "asin": asin, "title": title, "number": number})


def remove(asin):
    change(asin)


def find_series(asin):
    """ASIN が手で加えた巻なら、同じシリーズの本を返す。そうでなければ空にする"""
    return next((e["asins"] for e in load() if e["asin"] == asin), [])


def last(asins, entries):
    """asins のシリーズに手で加えた、最後の巻を返す。なければ 0 を返す"""
    return max(
        (e["number"] for e in entries if manga_status.is_same_series(e["asins"], asins)),
        default=0,
    )


def fill(books, keep):
    """シリーズの検索結果に、手で加えた巻を加えて返す。あとからデータに入った巻は加えない

    同じ巻に特装版しかなければ、特装版と入れ替える。keep の ASIN の本は入れ替えない。
    """
    asins = {b["asin"] for b in books}
    by_number = {
        e["number"]: e["asin"]
        for e in load()
        if manga_status.is_same_series(e["asins"], asins)
    }
    books = [
        b
        for b in books
        if by_number.get(b["number"], b["asin"]) == b["asin"]
        or b["asin"] in keep
        or not manga_db.is_special(b)
    ]
    numbers = {b["number"] for b in books}
    added = [
        {
            "asin": e["asin"],
            "title": e["title"],
            "subtitle": "",
            "volume": str(e["number"]),
            "number": float(e["number"]),
            "creator": "",
            "publisher": "",
            "label": "",
            "added": True,
        }
        for e in load()
        if e["asin"] not in asins
        and e["number"] not in numbers
        and manga_status.is_same_series(e["asins"], asins)
    ]
    return sorted(books + added, key=lambda b: (b["number"] or 0, b["asin"]))


def drop(books):
    """手で加えた巻を除いて返す"""
    return [b for b in books if not b.get("added")]
