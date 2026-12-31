import subprocess
from returns.pipeline import is_successful
import flet as ft
import re
import util


class BooklogExlibris(ft.Column):
    def __init__(self, page, driver, menu):
        super().__init__()
        self.page = page
        self.driver = driver
        self.menu = menu

    def build(self):
        self.table = util.BookTable(
            self.page, ["number", "asin", "title", "author", "category", "menu"]
        )

        def lookup(asin):
            # Kindle 版などの、ISBN ではない ASIN
            is_kindle = re.match(r"^B[0-9A-Z]{9}$", asin)
            if not is_kindle and not re.match(r"^[0-9X]+$", asin):
                return None
            if not is_kindle and not util.verify_asin(asin):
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
            # 本が見つからなかった行の書名は、エラーの内容なので使わない
            found = book.get("found")
            menu = self.menu.create(
                asin=book["asin"],
                title=book["title"] if found else "",
                author=book["author"],
                categories=[book["category"]],
            )
            self.table.rows.insert(0, self.table.create_row({**book, "menu": menu}))

        def search(text):
            """text の本を調べて、検索履歴に加える"""
            with util.OpenWaitDialog(self.page, "書籍情報取得中…") as wait:
                for result in util.process_text(lookup, text, wait):
                    if not is_successful(result):
                        continue
                    add_row(result.unwrap())
                self.text.focus()
                self.page.update()

        def submit():
            text = self.text.value
            # 調べ終わったときに、結果と一緒に反映する
            self.text.value = ""
            search(text)

        def clear():
            self.table.rows.clear()
            self.text.focus()
            self.page.update()

        def copy():
            # 左端の番号と右端のメニューは除く
            text = "\t".join(map(lambda x: x.label.value, self.table.columns[1:-1]))
            for r in self.table.rows:
                text += "\n" + "\t".join(map(lambda x: x.content.value, r.cells[1:-1]))
            subprocess.run("clip", input=text, text=True)
            self.text.focus()

        self.search_book = search
        self.text = ft.TextField(
            label="ISBN or ASIN",
            on_submit=lambda _: submit(),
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
