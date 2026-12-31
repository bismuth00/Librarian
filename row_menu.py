import copy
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

    def without(self, name):
        """name の項目を出さないメニューを返す。開いているタブ自身の操作を省くのに使う"""
        menu = copy.copy(self)
        setattr(menu, name, None)
        return menu

    def create(self, asin="", title="", author="", categories=(), asins=None, edit=None):
        """行にある項目だけを渡すと、その分のメニューを返す。項目がなければ空の部品を返す

        asins は、ASIN の列がない行で検索に使う本。
        edit は、シリーズの状態と既刊を変えるダイアログを開く関数。
        """
        author = author.strip()
        asins = asins or ([asin] if asin else [])
        # 間を線で区切る項目のまとまり。移動先のタブごとに分け、タブを移らない操作は最後に置く
        groups = []

        def item(icon, text, action, *args):
            return ft.PopupMenuItem(
                icon=icon, text=text, height=40, on_click=lambda _: action(*args)
            )

        def add_tab(icon, text, action, *args):
            if action:
                groups.append([item(icon, text, action, *args)])

        if asin:
            add_tab(ft.Icons.MENU_BOOK, "書籍情報で検索", self.search_info, asin)
        if title and asins:
            add_tab(
                ft.Icons.FORMAT_LIST_NUMBERED,
                "シリーズ情報で検索",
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
        if author and asins:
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
        if edit:
            groups.append([item(ft.Icons.EDIT, "状態と既刊を変える", edit)])
        texts = [("ASIN", asin), ("書名", title), ("作者名", author)]
        for icon, label, action in (
            (ft.Icons.OPEN_IN_BROWSER, "{}をブラウザで検索", self.search_web),
            (ft.Icons.COPY, "{}をコピー", self.copy),
        ):
            groups.append(
                [item(icon, label.format(name), action, text) for name, text in texts if text]
            )

        items = []
        for group in filter(None, groups):
            if items:
                items.append(ft.PopupMenuItem())  # 中身がないと、区切り線になる
            items.extend(group)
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
