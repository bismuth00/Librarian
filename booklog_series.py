import flet as ft
import manga_db
import series
import shelf_series
import util

UNREGISTERED = util.UNREGISTERED
# 同じ巻の登録済みの版も一覧にあるときに、もう一方の版のカテゴリの欄に表示する
DUPLICATE = "別の版で登録済み"
CHUNK = 24
MAX_CANDIDATES = 50


class BooklogSeries(ft.Column):
    def __init__(self, page, driver, shelf):
        super().__init__()
        self.page = page
        self.driver = driver
        self.shelf = shelf

    def find_owned(self, books, categories, wait):
        """未登録の本のうち、同じ巻の別の版が本棚にあるものを {ASIN: 本棚の本} で返す"""
        books = [b for b in books if categories.get(b["asin"]) == UNREGISTERED]
        if not books:
            return {}
        wait.status("別の版の登録を確認中")
        shelf = self.shelf.load(
            lambda current, total: wait.progress("冊を読み込みました", current, total)
        )
        return shelf_series.find_other_editions(books, shelf)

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

        def append(book, category, other=None):
            color = {UNREGISTERED: ft.Colors.ERROR, DUPLICATE: ft.Colors.OUTLINE}.get(
                category
            )
            tooltip = other and "登録済みの版: {} {}".format(
                other["asin"], other["title"]
            )
            self.table.rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(book["volume"], selectable=True)),
                        ft.DataCell(ft.Text(book["title"], selectable=True)),
                        ft.DataCell(util.CopyableText(book["asin"])),
                        ft.DataCell(
                            ft.Text(
                                category, selectable=True, color=color, tooltip=tooltip
                            )
                        ),
                    ]
                )
            )

        def submit(asin=None):
            candidates = search(asin)
            if candidates:
                choose(candidates)

        def search(asin):
            """検索結果を表示する。シリーズの候補が複数あるときは、表示せずに候補を返す"""
            error = None
            with util.OpenWaitDialog(self.page, "シリーズ検索中…") as wait:
                try:
                    if not asin:
                        asin, name = util.parse_query(self.text.value)
                    if not asin:
                        if not series.normalize(name):
                            if name:
                                error = "書名か ISBN、ASIN を入力してください"
                            return
                        candidates = manga_db.find_candidates(name, wait.status)
                        if not candidates:
                            error = "「{}」が見つかりませんでした".format(name)
                            return
                        if len(candidates) > 1:
                            return candidates
                        asin = candidates[0][0]["asin"]
                    books, note = manga_db.find_series(asin, wait.status)
                    if not books:
                        error = "本が見つかりませんでした"
                        return
                    owned = 0
                    failed = 0
                    duplicated = 0
                    categories = {}
                    asins = [b["asin"] for b in books]
                    for i in range(0, len(asins), CHUNK):
                        wait.progress("冊の登録状況を確認しました", i, len(asins))
                        categories |= util.get_registered_categories(
                            self.driver, asins[i : i + CHUNK]
                        )
                    others = self.find_owned(books, categories, wait)
                    self.table.rows.clear()
                    # 同じ巻を 2 回数えないよう、登録済みとして数えた本を覚えておく
                    counted = set(asins)
                    for book in books:
                        category = categories.get(book["asin"]) or "エラー"
                        other = others.get(book["asin"])
                        if other and other["asin"] in counted:
                            category = DUPLICATE
                        elif other:
                            counted.add(other["asin"])
                            category = "{} (別の版)".format(other["category"])
                        failed += category == "エラー"
                        duplicated += category == DUPLICATE
                        owned += category not in (UNREGISTERED, "エラー", DUPLICATE)
                        append(book, category, other)
                    self.summary.value = "検索結果 {}冊(登録済み {} / 未登録 {}{}{})".format(
                        len(books),
                        owned,
                        len(books) - owned - failed - duplicated,
                        " / 登録済みの巻の別の版 {}".format(duplicated)
                        if duplicated
                        else "",
                        " / エラー {}".format(failed) if failed else "",
                    )
                    if note:
                        self.summary.value += " " + note
                    self.text.value = ""
                except Exception as e:
                    print("シリーズ検索エラー:", type(e).__name__, e)
                    error = (
                        str(e)
                        if isinstance(e, RuntimeError)
                        else "シリーズの検索に失敗しました"
                    )
                finally:
                    self.text.focus()
                    self.page.update()
                    if error:
                        util.open_error_dialog(self.page, error)

        def choose(candidates):
            """書名に合うシリーズが複数あるときに、どれを調べるか選んでもらう"""

            def select(asin):
                self.page.close(dialog)
                submit(asin)

            def tile(books):
                book = books[0]
                title = book["title"]
                # 版の違いが分かるように、出版社とレーベルも表示する
                details = [
                    series.creator_name(book["creator"]),
                    book["publisher"],
                    book["label"],
                    "{}冊".format(len(books)),
                ]
                return ft.ListTile(
                    title=ft.Text(title),
                    subtitle=ft.Text(" / ".join(d for d in details if d)),
                    on_click=lambda _: select(book["asin"]),
                )

            shown = candidates[:MAX_CANDIDATES]
            note = "調べるシリーズを選んでください。"
            if len(candidates) > len(shown):
                note += "候補が多いので、冊数の多い{}件だけを表示しています。".format(
                    len(shown)
                )
            note += "見つからないときは、書名をもっと詳しく入力してください。"
            dialog = ft.AlertDialog(
                modal=True,
                title=ft.Text("{}件の候補があります".format(len(candidates))),
                content=ft.Column(
                    [
                        ft.Text(note),
                        ft.ListView([tile(books) for books in shown], expand=True),
                    ],
                    width=700,
                    height=500,
                ),
                actions=[
                    ft.TextButton(
                        "キャンセル", on_click=lambda _: self.page.close(dialog)
                    )
                ],
            )
            self.page.open(dialog)

        self.text = ft.TextField(
            label="書名 or ISBN or ASIN", on_submit=lambda _: submit()
        )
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
