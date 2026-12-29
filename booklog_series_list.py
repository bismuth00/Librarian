import flet as ft
import manga_db
import series
import shelf_series
import util


class BooklogSeriesList(ft.Column):
    def __init__(self, page, shelf, search_books):
        super().__init__()
        self.page = page
        self.shelf = shelf
        # シリーズの本の ASIN を渡すと、シリーズ検索のタブで検索する関数
        self.search_books = search_books
        self.series = None

    def on_open(self):
        """タブを開いたときに呼ばれる。まだ読み込んでいなければ、一覧を表示する"""
        if self.series is None:
            self.show(False)

    def build(self):
        self.table = util.BookTable(
            self.page, ["number", "title", "count", "categories"]
        )
        self.table.columns[1].label.value = "シリーズ名"
        self.summary = ft.Text("シリーズ一覧", theme_style=ft.TextThemeStyle.TITLE_LARGE)

        def append(item):
            names = [name for name, _ in item["categories"]]
            # いくつかのカテゴリに分かれているときだけ、それぞれの冊数を付ける
            if len(names) > 1:
                names = ["{} ({})".format(*c) for c in item["categories"]]
            row = self.table.create_row(
                {
                    "title": item["title"],
                    "count": str(item["count"]),
                    # 2 行に収まらない分は、ツールチップで見せる
                    "categories": "\n".join(names[:2]) + (" …" if names[2:] else ""),
                }
            )
            row.cells[-1].content.tooltip = "\n".join(names)
            # シリーズ名のすぐ右にボタンを置く。長いシリーズ名は、ボタンの分だけ狭くして省略する
            cell = row.cells[1]
            name = cell.content
            name.width = None
            name.expand = name.expand_loose = True
            cell.content = ft.Row(
                [
                    name,
                    util.SmallButton(
                        ft.Icons.SEARCH,
                        "シリーズ検索",
                        lambda _: self.search_books(item["asins"]),
                    ),
                ],
                spacing=4,
                width=self.table.widths["title"],
            )
            self.table.rows.append(row)

        def search(asin, name):
            """シリーズ名の一部か、シリーズに含まれる本で絞り込む"""
            if asin:
                return [s for s in self.series if asin in s["asins"]]
            key = shelf_series.name_key(name)
            return [s for s in self.series if key in shelf_series.name_key(s["title"])]

        def show(reload):
            error = None
            with util.OpenWaitDialog(self.page, "シリーズ情報取得中…") as wait:
                try:
                    asin, name = util.parse_query(self.text.value)
                    if name and not series.normalize(name):
                        error = "シリーズ名か ISBN、ASIN を入力してください"
                        return
                    if reload or self.series is None:
                        wait.status("本棚を確認中")
                        books = self.shelf.load(
                            lambda current, total: wait.progress(
                                "冊を読み込みました", current, total
                            )
                        )
                        known = manga_db.find_known([b["asin"] for b in books])
                        self.series = shelf_series.group_books(books, known)
                    wait.status("一覧を表示中")
                    found = search(asin, name) if asin or name else self.series
                    if not found and (asin or name):
                        error = "「{}」のシリーズが見つかりませんでした".format(
                            asin or name
                        )
                        return
                    self.table.rows.clear()
                    for item in found:
                        append(item)
                    self.summary.value = "シリーズ一覧 {}シリーズ {}冊".format(
                        len(found), sum(s["count"] for s in found)
                    )
                    if asin or name:
                        self.summary.value += "(「{}」で絞り込み)".format(asin or name)
                    if self.shelf.missing:
                        self.summary.value += " ※本棚の{}冊を読み込めませんでした".format(
                            self.shelf.missing
                        )
                except Exception as e:
                    print("シリーズ情報エラー:", type(e).__name__, e)
                    error = (
                        str(e)
                        if isinstance(e, RuntimeError)
                        else "シリーズ情報の取得に失敗しました"
                    )
                finally:
                    self.text.focus()
                    self.page.update()
                    if error:
                        util.open_error_dialog(self.page, error)

        self.show = show
        self.text = ft.TextField(
            label="シリーズ名 or ISBN or ASIN",
            on_submit=lambda _: show(False),
        )
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                ft.ResponsiveRow(
                    [
                        ft.Column(col=10, controls=[self.text]),
                        ft.FilledButton(
                            "更新",
                            col=2,
                            icon=ft.Icons.REFRESH,
                            on_click=lambda _: show(True),
                        ),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Divider(),
                self.summary,
                ft.Column(
                    controls=[ft.SelectionArea(self.table)],
                    scroll=ft.ScrollMode.AUTO,
                    expand=True,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                ),
            ]
        )
