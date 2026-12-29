from selenium.common.exceptions import NoSuchElementException
import flet as ft
import author
import util


class BooklogAuthor(ft.Column):
    def __init__(self, page, driver, config):
        super().__init__()
        self.page = page
        self.driver = driver
        self.shelf = author.Shelf(driver, config["username"])

    def get_seed(self, asin, books):
        """作者を調べる本を返す。持っていない本はブクログの書籍情報から調べる"""
        for book in books:
            if book["asin"] == asin:
                return book
        try:
            info = util.get_book_info(self.driver, asin)
        except NoSuchElementException:
            if "/login" in self.driver.current_url:
                raise RuntimeError("ブクログのログインが切れています")
            return None
        return {
            "asin": asin,
            "title": info["title"],
            "authors": author.split_authors([info["author"]]),
        }

    def build(self):
        self.table = ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("作者")),
                ft.DataColumn(ft.Text("書名")),
                ft.DataColumn(ft.Text("ASIN")),
                ft.DataColumn(ft.Text("カテゴリ")),
            ],
        )
        self.summary = ft.Text("検索結果", theme_style=ft.TextThemeStyle.TITLE_LARGE)

        def append(book):
            authors = "、".join(book["authors"])
            self.table.rows.append(
                ft.DataRow(
                    cells=[
                        # 作者の多い本で表が画面からはみ出さないようにする
                        ft.DataCell(
                            ft.Text(
                                authors,
                                width=240,
                                max_lines=2,
                                overflow=ft.TextOverflow.ELLIPSIS,
                                tooltip=authors,
                            )
                        ),
                        ft.DataCell(ft.Text(book["title"], selectable=True)),
                        ft.DataCell(util.CopyableText(book["asin"])),
                        ft.DataCell(ft.Text(book["category"], selectable=True)),
                    ]
                )
            )

        def submit():
            error = None
            with util.OpenWaitDialog(self.page, "作者検索中…") as wait:
                try:
                    asin, name = util.parse_query(self.text.value)
                    if not asin and not author.split_authors([name]):
                        if name:
                            error = "作者名か ISBN、ASIN を入力してください"
                        return
                    wait.status("本棚を確認中")
                    shelf = self.shelf.load(
                        lambda current, total: wait.progress(
                            "冊を読み込みました", current, total
                        )
                    )
                    if asin:
                        wait.status("作者を確認中")
                        seed = self.get_seed(asin, shelf)
                        if not seed:
                            error = "ブクログで本が見つかりませんでした"
                            return
                        if not seed["authors"]:
                            error = "この本には作者が登録されていません"
                            return
                        found = author.find_books(seed, shelf)
                        condition = "「{}」と同じ作者".format(seed["title"])
                    else:
                        found = author.find_books_by_name(name, shelf)
                        if not found:
                            error = "本棚に「{}」の本が見つかりませんでした".format(name)
                            return
                        condition = "作者名「{}」".format(name)
                    books = self.shelf.refresh(
                        found,
                        lambda current, total: wait.progress(
                            "冊のカテゴリを確認しました", current, total
                        ),
                    )
                    self.table.rows.clear()
                    for book in books:
                        append(book)
                    self.summary.value = "検索結果 {}冊({})".format(
                        len(books), condition
                    )
                    if self.shelf.missing:
                        self.summary.value += " ※本棚の{}冊を読み込めませんでした".format(
                            self.shelf.missing
                        )
                    self.text.value = ""
                except Exception as e:
                    print("作者検索エラー:", type(e).__name__, e)
                    error = (
                        str(e)
                        if isinstance(e, RuntimeError)
                        else "作者の検索に失敗しました"
                    )
                finally:
                    self.text.focus()
                    self.page.update()
                    if error:
                        util.open_error_dialog(self.page, error)

        self.text = ft.TextField(
            label="作者名 or ISBN or ASIN", on_submit=lambda _: submit()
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
