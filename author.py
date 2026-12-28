"""ブクログの本棚から、同じ作者の本を探す"""

import re
import time
import unicodedata
from collections import defaultdict

import series

# 同じ作者でも本によって字体が違うことがある
VARIANTS = str.maketrans("髙﨑澤濱邊邉齋齊廣眞櫻國", "高崎沢浜辺辺斎斉広真桜国")

FETCH = """
const done = arguments[arguments.length - 1];
fetch(arguments[0])
    .then(async r => done([r.status, r.ok ? await r.json() : null]))
    .catch(() => done([0, null]));
"""


def author_key(name):
    """「髙橋 ツトム」と「高橋ツトム」、「マキ・ヒロチ」と「マキヒロチ」を同じとみなす"""
    return series.normalize(name).translate(VARIANTS)


def split_authors(names):
    """「佐賀崎しげる/鍋島テツヒロ」のように 1 つにまとまった作者を分ける"""
    authors = [a.strip() for name in names for a in re.split(r"[/／、,，;；\n]", name)]
    return [a for a in authors if author_key(a)]


def split_title(title):
    """「題名 (3) (レーベル)」や「題名 3 (レーベル)」を題名と巻に分ける"""
    title = unicodedata.normalize("NFKC", title).strip()
    while m := re.search(r"\s*\((?!\d+\)$)[^()]*\)$", title):
        if not m.start():
            break
        title = title[: m.start()]
    name, volume = series.split_volume(title)
    if not volume and (m := re.match(r"(.*\D)\s*第?(\d{1,3})巻?$", title)):
        name, volume = m.groups()
    return series.normalize(name), int(volume or 0)


def fetch_page(driver, username, page, sort="sort_desc", retry=2):
    status, data = driver.execute_async_script(
        FETCH,
        "/users/{}?display=card&sort={}&page={}&json=true".format(username, sort, page),
    )
    if status != 200:
        if retry > 0:
            time.sleep(3)
            return fetch_page(driver, username, page, sort, retry - 1)
        raise RuntimeError("本棚を取得できませんでした({})".format(status))
    # ログインが切れていると、非公開の本が黙って抜ける
    if not data.get("login"):
        raise RuntimeError("ブクログのログインが切れています")
    return data


def to_book(data):
    item = data.get("item") or {}
    return {
        "asin": data["id"],
        "title": data["title"],
        "authors": split_authors(item.get("authors") or []),
        "category": data["category_name"] or "未設定",
    }


class Shelf:
    """本棚の全冊。一度読み込んだら、本棚が変わるまで使い回す"""

    def __init__(self, driver, username):
        self.driver = driver
        self.username = username
        self.state = None
        self.books = []
        self.missing = 0

    def load(self, progress):
        self.driver.set_script_timeout(60)
        self.driver.get("https://booklog.jp/users/{}".format(self.username))
        data = fetch_page(self.driver, self.username, 1)
        # 冊数か先頭の本が変わっていたら、登録や書棚変更があったとみなす
        counts = {key: int(c["num"]) for key, c in data["categories"].items()}
        state = counts, [to_book(b) for b in data["books"]]
        if state == self.state:
            return self.books

        total = sum(counts.values())
        size = len(data["books"])
        books = {}
        repeated = []
        index = 0
        page = 1
        while data["books"]:
            for b in data["books"]:
                if b["id"] in books:
                    repeated.append(index)
                books[b["id"]] = to_book(b)
                index += 1
            progress(min(len(books), total), total)
            page += 1
            data = fetch_page(self.driver, self.username, page)

        # 同時に登録した本は並び順が定まらず、ページの境目で重複と抜けが起きる。
        # 逆順ではページの境目がずれるので、重複した場所の近くを逆順で読んで補う
        pages = {
            (total - 1 - i + shift) // size + 1
            for i in repeated
            for shift in (-size // 2, 0, size // 2)
        }
        for page in sorted(p for p in pages if p > 0):
            if len(books) >= total:
                break
            data = fetch_page(self.driver, self.username, page, "sort_asc")
            books.update((b["id"], to_book(b)) for b in data["books"])
        self.missing = max(total - len(books), 0)
        # 抜けがあれば、次の検索で読み込み直す
        self.state = None if self.missing else state
        self.books = list(books.values())
        return self.books


def complete_authors(books):
    """ASIN ごとに、作者の表記をまとめたキーの集合を返す

    原作と作画のうち片方しか登録されていない巻があるので、同じ題名で
    作者が重なる巻どうしは、作者を補い合う。
    """
    groups = defaultdict(list)
    for book in books:
        keys = {author_key(a) for a in book["authors"]}
        merged = [book["asin"]], keys
        rest = []
        for group in groups[split_title(book["title"])[0]]:
            if group[1] & merged[1]:
                merged = merged[0] + group[0], merged[1] | group[1]
            else:
                rest.append(group)
        groups[split_title(book["title"])[0]] = rest + [merged]
    return {
        asin: keys for group in groups.values() for asins, keys in group for asin in asins
    }


def find_books(seed, shelf):
    """seed と同じ作者の本を、作者、題名、巻の順に返す"""
    others = [b for b in shelf if b["asin"] != seed["asin"]]
    authors = complete_authors([seed] + others)
    order = [author_key(a) for a in seed["authors"]]
    order += sorted(authors[seed["asin"]] - set(order))
    found = [b for b in shelf if authors[b["asin"]] & set(order)]
    return sorted(
        found,
        key=lambda b: (
            min(order.index(k) for k in authors[b["asin"]] if k in order),
            *split_title(b["title"]),
            b["asin"],
        ),
    )
