import copy
from urllib.parse import urlencode

import flet as ft
import util

# カテゴリの列に入る、ブクログのカテゴリではないもの
NOT_CATEGORIES = ("", util.UNREGISTERED, "エラー")


def create_item(icon, text, action):
    """action は、項目を選んだときに引数なしで呼ぶ関数"""
    return ft.PopupMenuItem(icon=icon, text=text, height=40, on_click=lambda _: action())


class RowMenu:
    """一覧の行の右端に置く、その行の本を調べたりコピーしたりするメニュー

    search_list などは、メニューを選んだときに呼ぶ関数。渡さなければ、その項目は出さない。
    search_info(asin): 「書籍情報」で検索する
    search_list(asin, title): 「シリーズ一覧」の一覧を絞り込む
    search_series(asins): 「シリーズ検索」で検索する
    search_author(asin): 「作者検索」で検索する
    open_inventory(category): 「棚卸」を開いてカテゴリを選ぶ
    """

    def __init__(
        self,
        page,
        search_info=None,
        search_list=None,
        search_series=None,
        search_author=None,
        open_inventory=None,
    ):
        self.page = page
        self.search_info = search_info
        self.search_list = search_list
        self.search_series = search_series
        self.search_author = search_author
        self.open_inventory = open_inventory

    def without(self, name):
        """name の項目を出さないメニューを返す。開いているタブ自身の操作を省くのに使う"""
        menu = copy.copy(self)
        setattr(menu, name, None)
        return menu

    def create(
        self,
        asin="",
        title="",
        author="",
        categories=(),
        asins=None,
        items=(),
        title_label="書名",
    ):
        """行にある項目だけを渡すと、その分のメニューを返す。項目がなければ空の部品を返す

        asins は、ASIN の列がない行で検索に使う本。
        items は、そのタブだけにある項目。create_item で作る。
        title_label は、title が書名ではないときの、項目での呼び名。
        """
        author = author.strip()
        asins = asins or ([asin] if asin else [])
        # 間を線で区切る項目のまとまり。移動先のタブごとに分け、タブを移らない操作は最後に置く
        groups = []

        def item(icon, text, action, *args):
            return create_item(icon, text, lambda: action(*args))

        def add_tab(icon, text, action, *args):
            if action:
                groups.append([item(icon, text, action, *args)])

        if asin:
            add_tab(ft.Icons.MENU_BOOK, "書籍情報で検索", self.search_info, asin)
        if title and asins:
            add_tab(
                ft.Icons.FORMAT_LIST_NUMBERED,
                "シリーズ一覧で検索",
                self.search_list,
                asins[0],
                title,
            )
            add_tab(
                ft.Icons.COLLECTIONS_BOOKMARK,
                "シリーズ検索で検索",
                self.search_series,
                asins,
            )
        # 作者は ASIN から調べるので、作者の分からない本でも検索できる
        if asin or (author and asins):
            add_tab(
                ft.Icons.PERSON_SEARCH, "作者検索で検索", self.search_author, asins[0]
            )
        if self.open_inventory:
            groups.append(
                [
                    item(
                        ft.Icons.MOVE_DOWN,
                        "「{}」の棚卸を開く".format(category),
                        self.open_inventory,
                        category,
                    )
                    # 変更前と変更後が同じときなどに、同じ項目を並べない
                    for category in dict.fromkeys(categories)
                    if category not in NOT_CATEGORIES
                ]
            )
        groups.append(list(items))
        texts = [("ASIN", asin), (title_label, title), ("作者名", author)]
        for icon, label, action in (
            (ft.Icons.OPEN_IN_BROWSER, "{}をブラウザで検索", self.search_web),
            (ft.Icons.COPY, "{}をコピー", self.copy),
        ):
            groups.append(
                [item(icon, label.format(name), action, text) for name, text in texts if text]
            )

        contents = []
        for group in filter(None, groups):
            if contents:
                contents.append(ft.PopupMenuItem())  # 中身がないと、区切り線になる
            contents.extend(group)
        if not contents:
            return ft.Container()
        return ft.PopupMenuButton(
            items=contents,
            icon=ft.Icons.MORE_VERT,
            icon_size=20,
            icon_color=ft.Colors.OUTLINE,
            padding=0,
            tooltip="メニュー",
        )

    def search_web(self, text):
        """普段使っているブラウザで、text の Google 検索を開く"""
        self.page.launch_url(
            "https://www.google.com/search?" + urlencode({"q": text})
        )

    def copy(self, text):
        self.page.set_clipboard(text)
        if self.page.web:
            return  # ブラウザでは、コピーできたかどうかを tap.js が表示する
        self.page.open(
            ft.SnackBar(ft.Text("コピーしました: " + text, max_lines=1), duration=1500)
        )
