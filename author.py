"""ブクログの本棚から、同じ作者の本を探す"""

import json
import os
import re
import time
import unicodedata
from collections import Counter, defaultdict

import series
import util

# 同じ作者でも本によって字体が違うことがある
VARIANTS = str.maketrans("髙﨑澤濱邊邉齋齊廣眞櫻國", "高崎沢浜辺辺斎斉広真桜国")

CACHE_FILE = "shelf_cache.json"
# 保存する内容を変えたら増やす。古い保存内容は使わずに読み込み直す
CACHE_VERSION = 1
UNSET = "none"
PAGE_SIZE = 24
CHUNK = 12
SORTS = ("sort_desc", "sort_asc", "release_desc", "release_asc")

FETCH = """
const [urls, done] = arguments;
const queue = urls.map((url, i) => [url, i]);
const results = urls.map(() => [0, null]);
async function worker() {
    while (queue.length) {
        const [url, i] = queue.shift();
        try {
            const r = await fetch(url);
            results[i] = [r.status, r.ok ? await r.json() : null];
        } catch (e) {}
    }
}
Promise.all(Array.from({length: 4}, worker)).then(() => done(results));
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


def fetch_pages(driver, urls, retry=2):
    """本棚のページをまとめて読み込む。失敗したページは、少し待ってやり直す"""
    results = driver.execute_async_script(FETCH, urls)
    failed = [i for i, (status, _) in enumerate(results) if status != 200]
    if failed:
        if retry == 0:
            raise RuntimeError(
                "本棚を取得できませんでした({})".format(results[failed[0]][0])
            )
        time.sleep(3)
        pages = fetch_pages(driver, [urls[i] for i in failed], retry - 1)
        for i, page in zip(failed, pages):
            results[i] = 200, page
    pages = [page for _, page in results]
    # ログインが切れていると、非公開の本が黙って抜ける
    if not all(page.get("login") for page in pages):
        raise RuntimeError("ブクログのログインが切れています")
    return pages


def to_book(data):
    item = data.get("item") or {}
    category = str(data["category_id"])
    return {
        "asin": data["id"],
        "title": data["title"],
        "authors": split_authors(item.get("authors") or []),
        "category_id": UNSET if category == "0" else category,
    }


def to_tagged_book(data):
    return {
        **to_book(data),
        # 余分な空白のある書名がある
        "title": " ".join(data["title"].split()),
        "tags": data.get("tags") or [],
    }


class Shelf:
    """本棚の全冊。PC に保存しておき、ブクログ側で変わった書棚だけを読み込み直す"""

    def __init__(self, driver, username):
        self.driver = driver
        self.username = username
        self.names = {}
        self.books = self.read_cache()
        self.missing = 0

    def read_cache(self):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
            if (cache["version"], cache["username"]) == (CACHE_VERSION, self.username):
                return cache["books"]
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return {}

    def save_cache(self):
        cache = {
            "version": CACHE_VERSION,
            "username": self.username,
            "books": self.books,
        }
        try:
            # 書き込みの途中で終了しても、前に保存した内容が壊れないようにする
            with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False)
            os.replace(CACHE_FILE + ".tmp", CACHE_FILE)
        except OSError as e:
            print("本棚を保存できませんでした:", e)

    def fetch(self, pages):
        """(書棚, 並び順, ページ) のリストを読み込む"""
        return fetch_pages(
            self.driver,
            [
                "/users/{}?display=card&category_id={}&sort={}&page={}&json=true".format(
                    self.username, *page
                )
                for page in pages
            ],
        )

    def read_categories(self, counts, progress, convert=to_book):
        """書棚ごとの冊数を受け取り、その書棚にある本を返す"""
        found = {category: {} for category in counts}
        total = sum(counts.values())
        # 同時に登録した本は並び順が定まらず、ページの境目で重複と抜けが起きる。
        # 冊数が足りない書棚は、並び順を変えると境目がずれるので、読み直して補う
        for sort in SORTS:
            pages = [
                (category, sort, page + 1)
                for category, count in counts.items()
                if len(found[category]) < count
                for page in range(-(-count // PAGE_SIZE))
            ]
            for i in range(0, len(pages), CHUNK):
                chunk = pages[i : i + CHUNK]
                for (category, _, _), data in zip(chunk, self.fetch(chunk)):
                    for book in map(convert, data["books"]):
                        if book["category_id"] == category:
                            found[category][book["asin"]] = book
                progress(min(sum(map(len, found.values())), total), total)
        return {asin: b for books in found.values() for asin, b in books.items()}

    def load_category(self, category, progress):
        """1 つの書棚の今の本を、タグも付けて読み込む。(本のリスト, 読み込めなかった冊数) を返す

        棚卸で実際の棚と照らし合わせるため、PC に保存した内容は使わない。
        """
        self.driver.set_script_timeout(60)
        self.driver.get("https://booklog.jp/users/{}".format(self.username))
        # 起動したあとに冊数が変わっていることがある
        data = self.fetch([(category, SORTS[0], 1)])[0]
        shelf = data["categories"].get(category)
        if shelf is None:
            raise RuntimeError("ブクログにないカテゴリです")
        count = int(shelf["num"])
        books = self.read_categories({category: count}, progress, to_tagged_book)
        return list(books.values()), max(count - len(books), 0)

    def load(self, progress):
        self.driver.set_script_timeout(60)
        self.driver.get("https://booklog.jp/users/{}".format(self.username))
        data = self.fetch([("all", SORTS[0], 1)])[0]
        self.names = {key: c["name"] for key, c in data["categories"].items()}
        counts = {key: int(c["num"]) for key, c in data["categories"].items()}

        books = dict(self.books)
        # 登録と削除が同じ数だけあると冊数では分からないので、新しい本は中身も比べる
        changed = set()
        for book in map(to_book, data["books"]):
            if books.get(book["asin"]) != book:
                changed.add(book["category_id"])
        done = set()
        while True:
            local = Counter(b["category_id"] for b in books.values())
            changed |= {k for k in {*counts, *local} if counts.get(k, 0) != local[k]}
            changed -= done
            if not changed:
                changed = self.find_moved(self.books.keys() - books.keys()) - done
            if not changed:
                break
            # 移動元と移動先の両方を読み直すと、別の書棚の冊数が合わなくなることが
            # あるので、すべての書棚の冊数が合うまで繰り返す
            books = {k: b for k, b in books.items() if b["category_id"] not in changed}
            books |= self.read_categories(
                {k: counts[k] for k in sorted(changed) if counts.get(k)}, progress
            )
            done |= changed
        self.missing = sum(max(n - local[key], 0) for key, n in counts.items())
        if books != self.books:
            self.books = books
            self.save_cache()
        return self.get_books()

    def find_moved(self, asins):
        """読み直した書棚から消えた本のうち、別の書棚に移っていた本の書棚を返す

        移動先でも別の本が減っていると、冊数だけでは移動先が変わったと分からないため。
        """
        ids = {name: key for key, name in self.names.items()}
        latest = self.get_categories(sorted(asins), lambda *_: None)
        return {ids[name] for name in latest.values() if name in ids}

    def get_categories(self, asins, progress):
        latest = {}
        for i in range(0, len(asins), PAGE_SIZE):
            progress(i, len(asins))
            latest |= util.get_registered_categories(
                self.driver, asins[i : i + PAGE_SIZE]
            )
        return latest

    def get_books(self):
        return [
            {**b, "category": self.names.get(b["category_id"], "")}
            for b in self.books.values()
        ]

    def refresh(self, books, progress):
        """本の今のカテゴリをブクログで確かめ、本棚から消えた本を除いて返す

        本の入れ替えなどで冊数が変わらないと、load では変更に気づけないため。
        """
        ids = {name: key for key, name in self.names.items()}
        latest = self.get_categories([b["asin"] for b in books], progress)
        result = []
        updated = False
        for book in books:
            # 確かめられなかった本は、保存した内容のまま表示する
            name = latest.get(book["asin"]) or book["category"]
            if name != book["category"]:
                updated = True
                if name in ids:
                    self.books[book["asin"]]["category_id"] = ids[name]
                else:
                    self.books.pop(book["asin"], None)
            if name != util.UNREGISTERED:
                result.append({**book, "category": name})
        if updated:
            self.save_cache()
        return result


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


def sort_books(shelf, authors, order):
    """order に含まれる作者の本を、作者、題名、巻の順に返す"""
    found = [b for b in shelf if authors[b["asin"]] & set(order)]
    return sorted(
        found,
        key=lambda b: (
            min(order.index(k) for k in authors[b["asin"]] if k in order),
            *split_title(b["title"]),
            b["asin"],
        ),
    )


def find_books_by_name(name, shelf):
    """作者名で本を探す。同じ名前の作者がいなければ、名前の一部が合う作者の本を返す"""
    names = {author_key(a) for a in split_authors([name])}
    authors = complete_authors(shelf)
    known = set().union(*authors.values())
    order = set()
    for key in names:
        order |= {key} if key in known else {k for k in known if key in k}
    return sort_books(shelf, authors, sorted(order))


def find_books(seed, shelf):
    """seed の作者名と、同じ作者の本を返す。本は作者、題名、巻の順に並べる"""
    others = [b for b in shelf if b["asin"] != seed["asin"]]
    authors = complete_authors([seed] + others)
    order = [author_key(a) for a in seed["authors"]]
    order += sorted(authors[seed["asin"]] - set(order))
    # ほかの巻から補った作者も、本に登録されている表記で返す
    names = {}
    for book in [seed] + others:
        for name in book["authors"]:
            names.setdefault(author_key(name), name)
    found = sort_books(shelf, authors, order)
    return [names[key] for key in dict.fromkeys(order)], found
