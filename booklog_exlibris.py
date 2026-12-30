import subprocess
from returns.pipeline import is_successful
import flet as ft
import re
import util


class BooklogExlibris(ft.Column):
    def __init__(self, page, driver, search_series, search_author):
        super().__init__()
        self.page = page
        self.driver = driver
        # 本の ASIN を渡すと、シリーズ検索や作者検索のタブで検索する関数
        self.search_series = search_series
        self.search_author = search_author

    def build(self):
        self.table = util.BookTable(
            self.page, ["number", "asin", "title", "author", "category"]
        )

        def lookup(asin):
            if not re.match(r"^[0-9X]+$", asin):
                return None
            if not util.verify_asin(asin):
                return {
                    "asin": asin,
                    "title": "不正な入力",
                    "author": "",
                    "category": "",
                }
            try:
                return {**util.get_book_info(self.driver, asin), "found": True}
            except:
                return {
                    "asin": asin,
                    "title": "エラー",
                    "author": "",
                    "category": "",
                }

        def add_row(book):
            row = self.table.create_row(book)
            # 本が見つからなかった行には、検索のボタンを付けない
            if book.get("found"):
                add_button(row.cells[2], "シリーズ検索", self.search_series, book)
                if book["author"].strip():
                    add_button(row.cells[3], "作者検索", self.search_author, book)
            self.table.rows.insert(0, row)

        def add_button(cell, tooltip, search, book):
            cell.content = util.TextWithButton(
                cell.content,
                util.SmallButton(
                    ft.Icons.SEARCH, tooltip, lambda _: search(book["asin"])
                ),
            )

        def submit(control):
            with util.OpenWaitDialog(self.page, "書籍情報取得中…") as wait:
                for result in util.process_text(lookup, control.value, wait):
                    if not is_successful(result):
                        continue
                    add_row(result.unwrap())
                control.value = ""
                control.focus()
                self.page.update()

        def clear():
            self.table.rows.clear()
            self.text.focus()
            self.page.update()

        def copy():
            text = "\t".join(map(lambda x: x.label.value, self.table.columns[1:]))
            for r in self.table.rows:
                text += "\n" + "\t".join(map(lambda x: x.content.value, r.cells[1:]))
            subprocess.run("clip", input=text, text=True)
            self.text.focus()

        self.text = ft.TextField(
            label="ISBN or ASIN",
            on_submit=lambda e: submit(e.control),
            min_lines=1,
            max_lines=5,
        )
        scroller = util.ScrollColumn(ft.SelectionArea(self.table))
        self.scroll_position = util.ScrollPosition(scroller)
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                self.text,
                ft.Divider(),
                ft.ResponsiveRow(
                    [
                        ft.Text(
                            "検索履歴", col=10, theme_style=ft.TextThemeStyle.TITLE_LARGE
                        ),
                        ft.FilledButton(
                            "コピー",
                            col=1,
                            icon=ft.Icons.COPY,
                            on_click=lambda _: copy(),
                        ),
                        ft.FilledButton(
                            "クリア",
                            col=1,
                            icon=ft.Icons.CLEAR,
                            on_click=lambda _: clear(),
                        ),
                    ]
                ),
                scroller,
            ]
        )
