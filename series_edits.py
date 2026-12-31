"""「シリーズ情報」で手動で変えた、シリーズの状態と既刊の巻数を保存する

MangaUpdates などから調べた結果とは別のファイルに保存し、調べ直しても消えないようにする。
"""

import json
import os
import threading

EDITS_FILE = "series_edits.json"
edits_lock = threading.Lock()


def read():
    try:
        with open(EDITS_FILE, "r", encoding="utf-8") as f:
            return [
                {"asins": e["asins"], "status": e["status"], "volumes": int(e["volumes"])}
                for e in json.load(f)
            ]
    except FileNotFoundError:
        return []


def load():
    """手動で変えた内容をすべて返す。読めなければ、変えていないものとして扱う"""
    try:
        return read()
    except (OSError, ValueError, TypeError, KeyError) as e:
        print("手動で変えた内容を読み込めませんでした:", type(e).__name__, e)
        return []


def find(asins, edits=None):
    """asins のシリーズの、手動で変えた内容を返す。変えていなければ None を返す"""
    asins = set(asins)
    edits = load() if edits is None else edits
    return next((e for e in edits if asins & set(e["asins"])), None)


def save(asins, status, volumes):
    """手動で変えた内容を保存する。status が空、volumes が 0 なら、その項目は自動で決める

    保存できなければ RuntimeError を起こす。
    """
    with edits_lock:
        try:
            # 読めないファイルを上書きすると、ほかのシリーズの内容まで消えてしまう
            edits = [e for e in read() if not set(e["asins"]) & set(asins)]
            if status or volumes:
                edits.append(
                    {"asins": sorted(set(asins)), "status": status, "volumes": volumes}
                )
            # 書いている途中で終わっても、前の内容が残るようにする
            with open(EDITS_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(edits, f, ensure_ascii=False, indent=1)
            os.replace(EDITS_FILE + ".tmp", EDITS_FILE)
        except (OSError, ValueError, TypeError, KeyError) as e:
            print("手動で変えた内容の保存エラー:", type(e).__name__, e)
            raise RuntimeError("変更を保存できませんでした") from e


def apply_status(entry, edit):
    """manga_status の結果 entry に、手動で変えた状態を反映する。どちらもなければ None を返す"""
    if not edit or not edit["status"]:
        return entry
    return {**(entry or {"title": "", "url": ""}), "status": edit["status"]}
