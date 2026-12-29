from returns.pipeline import is_successful
import flet as ft
import series
import util

UNREGISTERED = util.UNREGISTERED
CHUNK = 24


class BooklogSeries(ft.Column):
    def __init__(self, page, driver):
        super().__init__()
        self.page = page
        self.driver = driver

    def build(self):
        self.table = ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("巻")),
                ft.DataColumn(ft.Text("書名")),
                ft.DataColumn(ft.Text("ASIN")),
                ft.DataColumn(ft.Text("カテゴリ")),
            ],
        )
        self.summary = ft.Text("検索結果", theme_style=ft.TextThemeStyle.TITLE_LARGE)

        def append(book, category):
            color = ft.Colors.ERROR if category == UNREGISTERED else None
            self.table.rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(book["volume"], selectable=True)),
                        ft.DataCell(ft.Text(book["title"], selectable=True)),
                        ft.DataCell(util.CopyableText(book["asin"])),
                        ft.DataCell(ft.Text(category, selectable=True, color=color)),
                    ]
                )
            )

        def submit():
            error = None
            with util.OpenWaitDialog(self.page, "シリーズ検索中…") as wait:
                try:
                    # process_text で URL や ISBN を ASIN に揃える
                    line = next(iter(self.text.value.strip().splitlines()), "")
                    results = list(util.process_text(lambda asin: asin, line))
                    if not results or not is_successful(results[0]):
                        return
                    asin = results[0].unwrap()
                    if not util.verify_asin(asin):
                        error = "ISBN か ASIN を入力してください"
                        return
                    wait.status("国会図書館サーチでシリーズを検索中")
                    books = series.find_series(asin)
                    if not books:
                        error = "国会図書館サーチで本が見つかりませんでした"
                        return
                    self.table.rows.clear()
                    owned = 0
                    failed = 0
                    categories = {}
                    asins = [b["asin"] for b in books]
                    for i in range(0, len(asins), CHUNK):
                        wait.progress("冊の登録状況を確認しました", i, len(asins))
                        categories |= util.get_registered_categories(
                            self.driver, asins[i : i + CHUNK]
                        )
                    for book in books:
                        category = categories.get(book["asin"]) or "エラー"
                        failed += category == "エラー"
                        owned += category not in (UNREGISTERED, "エラー")
                        append(book, category)
                    self.summary.value = "検索結果 {}冊(登録済み {} / 未登録 {}{})".format(
                        len(books),
                        owned,
                        len(books) - owned - failed,
                        " / エラー {}".format(failed) if failed else "",
                    )
                    self.text.value = ""
                except Exception as e:
                    print("シリーズ検索エラー:", type(e).__name__, e)
                    error = "シリーズの検索に失敗しました"
                finally:
                    self.text.focus()
                    self.page.update()
                    if error:
                        util.open_error_dialog(self.page, error)

        self.text = ft.TextField(label="ISBN or ASIN", on_submit=lambda _: submit())
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                self.text,
                ft.Divider(),
                self.summary,
                ft.Column(
                    controls=[self.table],
                    scroll=ft.ScrollMode.AUTO,
                    expand=True,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                ),
            ]
        )
