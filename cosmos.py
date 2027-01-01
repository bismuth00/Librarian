import cosmos_store
import flet as ft
from cosmos_exlibris import CosmosExlibris
from cosmos_inventory import CosmosInventory
from row_menu import RowMenu
import util

class Cosmos(ft.Container):
    def __init__(self, page):
        super().__init__()
        self.books = cosmos_store.load_shared_books()
        self.page = page

    def build(self):
        inventory = CosmosInventory(self.page, self.books, RowMenu(self.page))

        def open_inventory(category):
            """棚卸のタブを開いて、カテゴリを選ぶ。読み込みは始めない"""
            inventory.select_category(category)
            util.open_tab(self.content, inventory)

        menu = RowMenu(self.page, open_inventory=open_inventory)
        self.content = ft.Tabs(
            animation_duration=200,
            expand=True,
            is_secondary=True,
            tabs=[
                util.create_tab(
                    self.page,
                    text="書籍情報",
                    icon=ft.Icons.MENU_BOOK,
                    content=CosmosExlibris(self.page, self.books, menu)
                ),
                util.create_tab(
                    self.page,
                    text="棚卸",
                    icon=ft.Icons.MOVE_DOWN,
                    content=inventory
                ),
            ],
        )
