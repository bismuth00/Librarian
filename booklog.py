import flet as ft
import author
import util
from booklog_author import BooklogAuthor
from booklog_exlibris import BooklogExlibris
from booklog_location import BooklogLocation
from booklog_inventory import BooklogInventory
from booklog_series import BooklogSeries
from booklog_series_list import BooklogSeriesList
from booklog_singles import BooklogSingles
from browser_window import BrowserSwitch, BrowserWindow
from row_menu import RowMenu


# 開いている画面すべてで使う、ブクログのブラウザと本棚
shared = {}


def open_booklog(config, wait):
    """ログインしたブラウザと本棚を返す。ほかの画面が使っていれば、同じものを返す

    待っている間に閉じられたり、ログインが切れたりしていれば直す。
    OpenWaitDialog の中で呼ぶので、2 つの画面が同時に起動することはない。
    """
    browser = shared.get("browser")
    if browser is None or not browser.is_driver_running():
        browser = BrowserWindow()
        shared["browser"] = browser
        shared["shelf"] = author.Shelf(browser.driver, config["username"])
    elif not browser.is_responding():
        browser.restart()
    util.login_booklog(config, browser, wait)
    return browser, shared["shelf"]


class Booklog(ft.Container):
    def __init__(self, page, config, wait):
        super().__init__()
        self.page = page
        self.config = config
        # build の中では進捗を表示できないので、時間のかかる処理はここで済ませる
        wait.status("ブクログにログイン中")
        self.browser, self.shelf = open_booklog(config, wait)
        self.driver = self.browser.driver
        wait.status("書棚の一覧を取得中")
        self.categories = util.get_book_categories(self.driver, self.config)
        wait.status("画面を準備中")
        if not page.web:
            BrowserSwitch(self.page, self.browser, self.config)

    def build(self):
        shelf = self.shelf

        def search_info(asin):
            """書籍情報のタブを開いて、asin の本を調べる"""
            util.open_tab(self.content, info)
            info.search_book(asin)

        def search_list(asin, title):
            """シリーズ一覧のタブを開いて、asin の本のシリーズに絞り込む"""
            series_list.request_search(asin, title)
            util.open_tab(self.content, series_list)

        def search_books(asins):
            """シリーズ検索のタブを開いて、asins のシリーズを検索する"""
            util.open_tab(self.content, series)
            series.search_books(asins)

        def search_author(asin):
            """作者検索のタブを開いて、asin の本の作者を検索する"""
            util.open_tab(self.content, authors)
            authors.search_book(asin)

        def open_inventory(category):
            """棚卸のタブを開いて、カテゴリを選ぶ。読み込みは始めない"""
            if inventory.select_category(category):
                util.open_tab(self.content, inventory)

        menu = RowMenu(
            self.page,
            search_info,
            search_list,
            search_books,
            search_author,
            open_inventory,
        )
        info = BooklogExlibris(
            self.page, self.driver, shelf, menu.without("search_info")
        )
        series_list = BooklogSeriesList(
            self.page, shelf, menu.without("search_list")
        )
        # この一覧の本は、シリーズ一覧には出てこない
        singles = BooklogSingles(self.page, shelf, menu.without("search_list"))
        series = BooklogSeries(
            self.page, self.driver, shelf, menu.without("search_series")
        )
        authors = BooklogAuthor(
            self.page, self.driver, shelf, menu.without("search_author")
        )
        inventory = BooklogInventory(
            self.page,
            self.driver,
            self.categories,
            shelf,
            menu.without("open_inventory"),
        )

        self.content = ft.Tabs(
            animation_duration=200,
            expand=True,
            is_secondary=True,
            tabs=[
                util.create_tab(
                    self.page,
                    text="書籍情報",
                    icon=ft.Icons.MENU_BOOK,
                    content=info,
                ),
                util.create_tab(
                    self.page,
                    text="単巻一覧",
                    icon=ft.Icons.BOOK_OUTLINED,
                    content=singles,
                ),
                util.create_tab(
                    self.page,
                    text="シリーズ一覧",
                    icon=ft.Icons.FORMAT_LIST_NUMBERED,
                    content=series_list,
                ),
                util.create_tab(
                    self.page,
                    text="シリーズ検索",
                    icon=ft.Icons.COLLECTIONS_BOOKMARK,
                    content=series,
                ),
                util.create_tab(
                    self.page,
                    text="作者検索",
                    icon=ft.Icons.PERSON_SEARCH,
                    content=authors,
                ),
                util.create_tab(
                    self.page,
                    text="書棚変更",
                    icon=ft.Icons.LIBRARY_BOOKS,
                    content=BooklogLocation(
                        self.page, self.driver, self.categories, menu
                    ),
                ),
                util.create_tab(
                    self.page,
                    text="棚卸",
                    icon=ft.Icons.MOVE_DOWN,
                    content=inventory,
                ),
            ],
        )
