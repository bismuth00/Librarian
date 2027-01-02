import flet as ft
import util

class CosmosExlibris(ft.Column):
    def __init__(self, page, books, menu):
        super().__init__()
        self.page = page
        self.books = books
        self.menu = menu

    def build(self):
        self.list = ft.Column()

        def appendBookTable(book):
            menu = self.menu.create(
                title=book["title"], categories=[book["category"]]
            )
            self.table.rows.insert(
                0,
                self.table.create_row(
                    {**book, "location": book.get("location", "不明"), "menu": menu}
                ),
            )
            self.list.clean()
            self.text.value = ""
            self.text.focus()
            self.page.update()

        def submit(e):
            if (len(e.data) == 13):
                book = util.get_book_from_google_books(e.data)
                if book:
                    util.open_cosmos_dialog(self.page, book)
                    return
            if len(self.list.controls) != 1:
                e.control.focus()
                return
            appendBookTable(self.list.controls[0].book)

        def change(e):
            candidate = []
            for book in self.books.values():
                ids = book["class_id"].split("-")
                if len(ids) > 1 and not ids[0].isdecimal():
                    id = ids[1]
                else:
                    id = ids[0]
                if id == e.data:
                    candidate.append(book)
            self.list.controls.clear()
            if len(candidate) > 0:
                for c in candidate:
                    tile = ft.CupertinoListTile(
                            additional_info=ft.Text(c["class_id"]),
                            leading=ft.Icon(name=ft.CupertinoIcons.BOOK),
                            title=ft.Text(c["title"]),
                            on_click=lambda _, book=c: appendBookTable(book)
                        )
                    tile.book = c
                    self.list.controls.append(tile)
            self.page.update()

        self.text = util.InputField(label="管理番号 or ISBN", on_change=change, on_submit=submit)

        self.table = util.BookTable(
            self.page, ["number", "class_id", "category", "title", "location", "menu"]
        )

        scroller = util.ScrollColumn(ft.SelectionArea(self.table))
        self.scroll_position = util.ScrollPosition(scroller)
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                ft.ResponsiveRow(
                    [
                        ft.Column(col={"xs": 12, "md": 4}, controls=[self.text]),
                        ft.Column(col={"xs": 12, "md": 8}, controls=[self.list]),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    # 狭い画面で縦に並んだとき、候補がないのに空きができないようにする
                    run_spacing=0,
                ),
                # 狭い画面では、ほかのタブと同じように入力欄と一覧を区切る
                ft.Divider(visible=util.is_narrow(self.page.width)),
                scroller,
            ]
        )
