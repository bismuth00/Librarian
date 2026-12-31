from urllib.parse import urlencode

import flet as ft
import util

# カテゴリの列に入る、ブクログのカテゴリではないもの
NOT_CATEGORIES = ("", util.UNREGISTERED, "エラー")


class RowMenu:
    """一覧の行の右端に置く、その行の本を調べたりコピーしたりするメニュー

    search_list などは、メニューを選んだときに呼ぶ関数。渡さなければ、その項目は出さない。
    search_info(asin): 「書籍情報」で検索する
    search_list(asin, title): 「シリーズ情報」の一覧を絞り込む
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

    def create(self, asin="", title="", author="", categories=(), asins=None):
        """行にある項目だけを渡すと、その分のメニューを返す。項目がなければ空の部品を返す

        asins は、ASIN の列がない行で検索に使う本。
        """
        asins = asins or ([asin] if asin else [])
        items = []

        def add(icon, text, action, *args):
            items.append(
                ft.PopupMenuItem(
                    icon=icon, text=text, height=40, on_click=lambda _: action(*args)
                )
            )

        if asin:
            if self.search_info:
                add(ft.Icons.MENU_BOOK, "書籍情報で検索", self.search_info, asin)
            add(ft.Icons.OPEN_IN_BROWSER, "ASINをブラウザで検索", self.search_web, asin)
            add(ft.Icons.COPY, "ASINをコピー", self.copy, asin)
        if title:
            if asins and self.search_list:
                add(
                    ft.Icons.FORMAT_LIST_NUMBERED,
                    "シリーズ情報で検索",
                    self.search_list,
                    asins[0],
                    title,
                )
            if asins and self.search_series:
                add(
                    ft.Icons.COLLECTIONS_BOOKMARK,
                    "シリーズ検索で検索",
                    self.search_series,
                    asins,
                )
            add(ft.Icons.OPEN_IN_BROWSER, "書名をブラウザで検索", self.search_web, title)
            add(ft.Icons.COPY, "書名をコピー", self.copy, title)
        if author.strip():
            if asins and self.search_author:
                add(
                    ft.Icons.PERSON_SEARCH,
                    "作者検索で検索",
                    self.search_author,
                    asins[0],
                )
            add(ft.Icons.OPEN_IN_BROWSER, "作者名をブラウザで検索", self.search_web, author)
            add(ft.Icons.COPY, "作者名をコピー", self.copy, author)
        if self.open_inventory:
            # 変更前と変更後が同じときなどに、同じ項目を並べない
            for category in dict.fromkeys(categories):
                if category not in NOT_CATEGORIES:
                    add(
                        ft.Icons.MOVE_DOWN,
                        "「{}」の棚卸を開く".format(category),
                        self.open_inventory,
                        category,
                    )
        if not items:
            return ft.Container()
        return ft.PopupMenuButton(
            items=items,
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
        self.page.open(
            ft.SnackBar(ft.Text("コピーしました: " + text, max_lines=1), duration=1500)
        )
