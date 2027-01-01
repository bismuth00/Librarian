"""手入力のデータを Firestore に保存して、別の PC でも同じ内容を使えるようにする

表示や検索には PC のファイルを使うので、通信は起動したときと、変えたときだけに行う。
鍵(firebase.json)のない PC では、これまでどおり PC のファイルだけに保存する。
"""

import json
import os
import shutil
import threading
import zlib

KEY_FILE = "firebase.json"
# この PC のデータを Firestore に加え終えたものの記録
STATE_FILE = "cloud_state.json"
# 通信 1 回で待つ秒数の上限
TIMEOUT = 10
# 起動したときに、読み込みが終わるのを待つ秒数の上限
SYNC_SECONDS = 20
# 件数の多いキャッシュを、いくつの文書にまとめて保存するか
CACHE_DOCUMENTS = 8
client_lock = threading.Lock()
state_lock = threading.Lock()
client = None


def is_enabled():
    return os.path.exists(KEY_FILE)


def get_client():
    global client
    with client_lock:
        if client is None:
            # 読み込みに時間がかかるので、使うときまで読み込まない
            from google.cloud import firestore

            client = firestore.Client.from_service_account_json(KEY_FILE)
        return client


def write_json(path, data):
    # 書いている途中で終わっても、前の内容が残るようにする
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def load_state():
    """{Firebase のプロジェクト: [データを加え終えたコレクション]} を返す"""
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


class Store:
    """手入力のデータ 1 種類。Firestore のコレクションと、PC のファイルに同じ内容を保存する

    convert は、読み込んだ 1 件を決まった形にする関数。形が違えば例外を起こす。
    get_id は 1 件の ID を返す関数。is_same は、2 件が同じものを指すかどうかを返す関数。
    """

    def __init__(self, file, collection, convert, get_id, is_same):
        self.file = file
        self.collection = collection
        self.convert = convert
        self.get_id = get_id
        self.is_same = is_same
        self.lock = threading.Lock()

    def read(self):
        try:
            with open(self.file, "r", encoding="utf-8") as f:
                return [self.convert(e) for e in json.load(f)]
        except FileNotFoundError:
            return []

    def load(self):
        """PC のファイルの内容を返す。読めなければ、何もないものとして扱う"""
        try:
            return self.read()
        except (OSError, ValueError, TypeError, KeyError) as e:
            print(self.file, "を読み込めませんでした:", type(e).__name__, e)
            return []

    def change(self, edit):
        """edit に今の内容を渡し、返した内容を保存する。保存できなければ RuntimeError を起こす"""
        with self.lock:
            try:
                if is_enabled():
                    self.exchange(edit)
                else:
                    # 読めないファイルを上書きすると、ほかの内容まで消えてしまう
                    write_json(self.file, edit(self.read()))
            except Exception as e:
                print(self.file, "の保存エラー:", type(e).__name__, e)
                message = "変更を保存できませんでした"
                if is_enabled():
                    message += "。インターネットにつながっているか確かめてください"
                raise RuntimeError(message) from e

    def sync(self):
        """別の PC で変えた内容を、PC のファイルに反映する"""
        with self.lock:
            self.exchange(lambda entries: entries)

    def exchange(self, edit):
        """Firestore の最新の内容を edit で変えて、Firestore と PC のファイルに保存する

        PC のファイルは古いことがあるので、変えるときも Firestore の内容をもとにする。
        """
        db = get_client()
        collection = db.collection(self.collection)
        # つながらないときに長く待たせないよう、自動でのやり直しはしない
        docs = {
            d.id: self.convert(d.to_dict())
            for d in collection.stream(retry=None, timeout=TIMEOUT)
        }
        entries = list(docs.values())
        with state_lock:
            merged = self.collection in load_state().get(db.project, [])
        if not merged:
            # 初めてつないだ PC に、もとからあった内容も残す。重なれば Firestore を優先する
            entries += [
                e for e in self.read() if not any(self.is_same(e, d) for d in entries)
            ]
        if not (merged and docs) and self.load():
            # Firestore の内容で置き換えると消える内容があっても、戻せるようにする
            shutil.copy2(self.file, self.file + ".bak")

        entries = edit(entries)
        new = {self.get_id(e): e for e in entries}
        batch = db.batch()
        for key in docs.keys() - new.keys():
            batch.delete(collection.document(key))
        for key, entry in new.items():
            if docs.get(key) != entry:
                batch.set(collection.document(key), entry)
        if len(batch):
            batch.commit(retry=None, timeout=TIMEOUT)

        write_json(self.file, [new[key] for key in sorted(new)])
        if not merged:
            with state_lock:
                state = load_state()
                state.setdefault(db.project, []).append(self.collection)
                write_json(STATE_FILE, state)


def exchange_cache(collection, get_id, merge):
    """調べ直せるキャッシュを、Firestore と PC で同じ内容にする。できなければ例外を起こす

    merge は、Firestore の内容を受け取って PC の内容と合わせ、PC に保存して返す関数。
    件数が多いので、読み書きの回数を抑えるために、いくつかの文書にまとめて保存する。
    """
    db = get_client()
    collection = db.collection(collection)
    docs = {
        d.id: d.to_dict()["entries"]
        for d in collection.stream(retry=None, timeout=TIMEOUT)
    }
    new = {str(i): [] for i in range(CACHE_DOCUMENTS)}
    for entry in merge([e for entries in docs.values() for e in entries]):
        # 同じ 1 件は、どの PC でも同じ文書に入れる
        new[str(zlib.crc32(get_id(entry).encode()) % CACHE_DOCUMENTS)].append(entry)
    batch = db.batch()
    for key in docs.keys() - new.keys():
        batch.delete(collection.document(key))
    for key, entries in new.items():
        if docs.get(key, []) != entries:
            batch.set(collection.document(key), {"entries": entries})
    if len(batch):
        batch.commit(retry=None, timeout=TIMEOUT)


def start_sync(stores):
    """stores を裏で最新にする。終わるのを待って、最新にできたかどうかを返す関数を返す"""
    if not is_enabled():
        return lambda: True
    done = False

    def run():
        nonlocal done
        try:
            for store in stores:
                store.sync()
            done = True
        except Exception as e:
            print("手入力のデータを読み込めませんでした:", type(e).__name__, e)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()

    def finish():
        thread.join(SYNC_SECONDS)
        return done

    return finish
