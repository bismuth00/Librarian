import json
import os
import shutil
import threading
from datetime import date

BOOKS_PATH = "books.json"
# 開いている画面すべてで使うデータ。別々に持つと、あとから保存した画面が、ほかの画面の変更を消してしまう
shared_books = {}
lock = threading.Lock()  # shared_books を変えるときに持つ


def load_books():
    with open(BOOKS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_shared_books():
    with lock:
        books = load_books()
        if books != shared_books:
            shared_books.clear()
            shared_books.update(books)
    return shared_books


def save_books(books):
    """その日の最初の保存前の内容を .bak に残し、書き終えてから置き換える(途中で失敗しても元のファイルは壊れない)"""
    tmp = BOOKS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(books, f, ensure_ascii=False, indent=2)
    backup = "{}.{}.bak".format(BOOKS_PATH, date.today().strftime("%Y%m%d"))
    if not os.path.exists(backup):
        shutil.copy2(BOOKS_PATH, backup)
    os.replace(tmp, BOOKS_PATH)
