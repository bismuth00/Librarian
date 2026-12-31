"""シリーズ検索で見つからない巻を、手で加えて保存する

漫画のデータにも国会図書館サーチにも登録のない巻があるため。ブクログの登録は変えない。
"""

import json
import os
import threading

import manga_status

FILE = "added_volumes.json"
lock = threading.Lock()


def read():
    try:
        with open(FILE, "r", encoding="utf-8") as f:
            return [
                {
                    "asins": list(e["asins"]),
                    "asin": e["asin"],
                    "title": e["title"],
                    "number": int(e["number"]),
                }
                for e in json.load(f)
            ]
    except FileNotFoundError:
        return []


def load():
    """手で加えた巻をすべて返す。読めなければ、加えていないものとして扱う"""
    try:
        return read()
    except (OSError, ValueError, TypeError, KeyError) as e:
        print("手で加えた巻を読み込めませんでした:", type(e).__name__, e)
        return []


def change(asin, *entries):
    """ASIN の巻を除いて、entries を加える。保存できなければ RuntimeError を起こす"""
    with lock:
        try:
            # 読めないファイルを上書きすると、ほかの巻まで消えてしまう
            saved = [e for e in read() if e["asin"] != asin] + list(entries)
            # 書いている途中で終わっても、前の内容が残るようにする
            with open(FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(saved, f, ensure_ascii=False, indent=1)
            os.replace(FILE + ".tmp", FILE)
        except (OSError, ValueError, TypeError, KeyError) as e:
            print("手で加えた巻の保存エラー:", type(e).__name__, e)
            raise RuntimeError("変更を保存できませんでした") from e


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


def fill(books):
    """シリーズの検索結果に、手で加えた巻を加えて返す。あとからデータに入った巻は加えない"""
    asins = {b["asin"] for b in books}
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
