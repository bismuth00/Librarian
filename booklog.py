import flet as ft
import author
import util
from booklog_author import BooklogAuthor
from booklog_exlibris import BooklogExlibris
from booklog_location import BooklogLocation
from booklog_inventory import BooklogInventory
from booklog_series import BooklogSeries
from booklog_series_list import BooklogSeriesList
from browser_window import BrowserSwitch, BrowserWindow


class Booklog(ft.Container):
    def __init__(self, page, config, wait):
        super().__init__()
        self.page = page
        self.config = config
        # build の中では進捗を表示できないので、時間のかかる処理はここで済ませる
        wait.status("ブクログにログイン中")
        self.browser = BrowserWindow()
        self.driver = self.browser.driver
        util.login_booklog(self.config, self.browser, wait)
        wait.status("書棚の一覧を取得中")
        self.categories = util.get_book_categories(self.driver, self.config)
        wait.status("画面を準備中")
        BrowserSwitch(self.page, self.browser, self.config)

    def build(self):
        shelf = author.Shelf(self.driver, self.config["username"])
        series = BooklogSeries(self.page, self.driver, shelf)

        authors = BooklogAuthor(self.page, self.driver, shelf)

        def open_tab(view):
            tabs = self.content
            tabs.selected_index = [tab.content for tab in tabs.tabs].index(view)
            tabs.update()
            # コードからタブを変えたときは、イベントが起きない
            tabs.on_change(None)

        def search_books(asins):
            """シリーズ検索のタブを開いて、asins のシリーズを検索する"""
            open_tab(series)
            series.search_books(asins)

        def search_author(asin):
            """作者検索のタブを開いて、asin の本の作者を検索する"""
            open_tab(authors)
            authors.search_book(asin)

        self.content = ft.Tabs(
            animation_duration=200,
            expand=True,
            is_secondary=True,
            tabs=[
                ft.Tab(
                    text="書籍情報",
                    icon=ft.Icons.MENU_BOOK,
                    content=BooklogExlibris(
                        self.page,
                        self.driver,
                        lambda asin: search_books([asin]),
                        search_author,
                    ),
                ),
                ft.Tab(
                    text="シリーズ情報",
                    icon=ft.Icons.FORMAT_LIST_NUMBERED,
                    content=BooklogSeriesList(self.page, shelf, search_books),
                ),
                ft.Tab(
                    text="シリーズ検索",
                    icon=ft.Icons.COLLECTIONS_BOOKMARK,
                    content=series,
                ),
                ft.Tab(
                    text="作者検索",
                    icon=ft.Icons.PERSON_SEARCH,
                    content=authors,
                ),
                ft.Tab(
                    text="書棚変更",
                    icon=ft.Icons.LIBRARY_BOOKS,
                    content=BooklogLocation(self.page, self.driver, self.categories),
                ),
                ft.Tab(
                    text="棚卸",
                    icon=ft.Icons.MOVE_DOWN,
                    content=BooklogInventory(
                        self.page,
                        self.driver,
                        self.categories,
                        shelf,
                        lambda asin: search_books([asin]),
                    ),
                ),
            ],
        )
