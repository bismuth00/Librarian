"""「シリーズ情報」で手動で変えた、シリーズの状態と既刊の巻数を保存する

MangaUpdates などから調べた結果とは別のファイルに保存し、調べ直しても消えないようにする。
"""

import cloud_store


def convert(entry):
    return {
        "asins": list(entry["asins"]),
        "status": entry["status"],
        "volumes": int(entry["volumes"]),
    }


store = cloud_store.Store(
    "series_edits.json",
    "series_edits",
    convert,
    # 同じ本が 2 件に入ることはないので、最初の本で区別できる
    lambda e: min(e["asins"]),
    lambda a, b: bool(set(a["asins"]) & set(b["asins"])),
)


def load():
    """手動で変えた内容をすべて返す。読めなければ、変えていないものとして扱う"""
    return store.load()


def find(asins, edits=None):
    """asins のシリーズの、手動で変えた内容を返す。変えていなければ None を返す"""
    asins = set(asins)
    edits = load() if edits is None else edits
    return next((e for e in edits if asins & set(e["asins"])), None)


def save(asins, status, volumes):
    """手動で変えた内容を保存する。status が空、volumes が 0 なら、その項目は自動で決める

    保存できなければ RuntimeError を起こす。
    """

    def edit(edits):
        edits = [e for e in edits if not set(e["asins"]) & set(asins)]
        if status or volumes:
            edits.append(
                {"asins": sorted(set(asins)), "status": status, "volumes": volumes}
            )
        return edits

    store.change(edit)


def apply_status(entry, edit):
    """manga_status の結果 entry に、手動で変えた状態を反映する。どちらもなければ None を返す"""
    if not edit or not edit["status"]:
        return entry
    return {**(entry or {"title": "", "url": ""}), "status": edit["status"]}
