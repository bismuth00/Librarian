import threading

import flet as ft
import manga_db
import series
import shelf_series
import util
import volumes


class BooklogSingles(ft.Column):
    """「シリーズ一覧」に出てこない、1冊で終わる本の一覧"""

    def __init__(self, page, shelf, menu):
        super().__init__()
        self.page = page
        self.shelf = shelf
        self.menu = menu
        self.items = None  # 本棚の本を volumes.group_shelf でまとめたもの
        self.books = []
        self.applied = None  # 一覧に反映してある、入力欄の内容
        self.lock = threading.Lock()

    def on_open(self):
        """タブを開いたときに呼ばれる。まだ読み込んでいなければ、一覧を表示する"""
        if self.items is None:
            self.show(False)
        else:
            self.refresh()

    def build(self):
        self.table = util.BookList(
            self.page, ["number", "asin", "title", "author", "category", "menu"]
        )
        self.scroll_position = util.ScrollPosition(self.table.view)
        self.summary = util.create_heading(self.page, "単巻一覧")

        def create_row(book):
            names = "、".join(book["authors"])
            menu = self.menu.create(
                asin=book["asin"],
                title=book["title"],
                author=names,
                categories=[book["category"]],
            )
            row = util.BookListRow(
                self.table.create_cells({**book, "author": names, "menu": menu}),
                self.table,
            )
            row.data = book["asin"]
            return row

        def apply():
            """入力欄の内容で一覧を絞り込む。見つからなければ、その理由を返す"""
            error = None
            query = self.text.value
            condition = ""
            matches = [True] * len(self.books)
            try:
                asin, name = util.parse_query(query)
                if name and not series.normalize(name):
                    raise RuntimeError("書名か ISBN、ASIN を入力してください")
                if asin:
                    matches = [b["asin"] == asin for b in self.books]
                elif name:
                    matches = shelf_series.match_keys(name, self.keys)
                if asin or name:
                    condition = "(「{}」で絞り込み)".format(asin or name)
                    if not any(matches):
                        error = "「{}」の単巻が見つかりませんでした".format(asin or name)
            except RuntimeError as e:
                error = str(e)
                matches = [False] * len(self.books)
            self.table.show_rows(matches)
            self.summary.value = error or "単巻一覧 {}冊{}".format(sum(matches), condition)
            if self.shelf.missing:
                self.summary.value += " ※本棚の{}冊を読み込めませんでした".format(
                    self.shelf.missing
                )
            self.applied = query
            return error

        def on_change(_):
            # 速く打つと処理が重なるので、順番を待ってから、そのときの内容を 1 回だけ反映する
            with self.lock:
                if self.items is None or self.text.value == self.applied:
                    return
                apply()
                self.scroll_position.reset()
                self.update()

        def load(wait):
            wait.status("本棚を確認中")
            books = self.shelf.load(
                lambda current, total: wait.progress("冊を読み込みました", current, total)
            )
            known = manga_db.find_known([b["asin"] for b in books])
            wait.status("出版されている巻数を確認中")
            items = volumes.group_shelf(books, known)
            wait.status("一覧を表示中")
            with self.lock:
                self.items = items
                self.table.rows.clear()
                update_books()

        def update_books():
            """items のうち、単巻の本の行をそろえる。前からある行はそのまま使う"""
            rows = {row.data: row for row in self.table.rows}
            self.books = sorted(
                (e["book"] for i in self.items if i["single"] for e in i["group"]),
                key=lambda b: (*shelf_series.title_order(b["title"]), b["asin"]),
            )
            self.keys = [
                shelf_series.search_key(shelf_series.strip_label(b["title"]))
                for b in self.books
            ]
            self.table.rows[:] = [
                rows.get(b["asin"]) or create_row(b) for b in self.books
            ]

        def refresh():
            """タブを開き直したときに、その間に状態や巻数が変わった本を反映する"""
            with self.lock:
                singles = [item["single"] for item in self.items]
                volumes.mark_singles(self.items)
                if singles != [item["single"] for item in self.items]:
                    update_books()
                    apply()
                    self.page.update()

        def show(reload):
            error = None
            with util.OpenWaitDialog(self.page, "単巻一覧取得中…") as wait:
                try:
                    if reload or self.items is None:
                        load(wait)
                    with self.lock:
                        error = apply()
                    if not reload:
                        self.scroll_position.reset()
                except Exception as e:
                    print("単巻一覧エラー:", type(e).__name__, e)
                    error = (
                        str(e)
                        if isinstance(e, RuntimeError)
                        else "単巻一覧の取得に失敗しました"
                    )
                finally:
                    self.text.focus()
                    self.page.update()
                    if error:
                        util.open_error_dialog(self.page, error)

        self.show = show
        self.refresh = refresh
        self.text = util.InputField(
            label="書名 or ISBN or ASIN",
            on_change=on_change,
            on_submit=lambda _: show(False),
        )
        if util.is_narrow(self.page.width):
            header = self.text
            heading = util.add_refresh_button(self.summary, lambda _: show(True))
        else:
            heading = self.summary
            header = ft.ResponsiveRow(
                [
                    ft.Column(col={"xs": 7, "md": 10}, controls=[self.text]),
                    ft.FilledButton(
                        "更新",
                        col={"xs": 5, "md": 2},
                        icon=ft.Icons.REFRESH,
                        on_click=lambda _: show(True),
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                header,
                ft.Divider(),
                heading,
                self.table,
            ]
        )
