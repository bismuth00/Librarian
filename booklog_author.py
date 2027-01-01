from selenium.common.exceptions import NoSuchElementException
import flet as ft
import author
import util


class BooklogAuthor(ft.Column):
    def __init__(self, page, driver, shelf, menu):
        super().__init__()
        self.page = page
        self.driver = driver
        self.shelf = shelf
        self.menu = menu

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
            "authors": author.split_authors(info["authors"]),
        }

    def build(self):
        self.table = util.BookTable(
            self.page, ["number", "asin", "title", "author", "category", "menu"]
        )
        self.summary = ft.Text("検索結果", theme_style=ft.TextThemeStyle.TITLE_LARGE)

        def append(book):
            names = "、".join(book["authors"])
            menu = self.menu.create(
                asin=book["asin"],
                title=book["title"],
                author=names,
                categories=[book["category"]],
            )
            self.table.rows.append(
                self.table.create_row({**book, "author": names, "menu": menu})
            )

        def submit(asin=None):
            """asin の本の作者を検索する。None なら入力欄の内容で検索する"""
            error = None
            name = None
            with util.OpenWaitDialog(self.page, "作者検索中…") as wait:
                try:
                    if not asin:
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
                        names, found = author.find_books(seed, shelf)
                        condition = "作者名「{}」".format("、".join(names))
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
                    self.scroll_position.reset()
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

        self.search_book = submit
        self.text = util.InputField(
            label="作者名 or ISBN or ASIN", on_submit=lambda _: submit()
        )
        scroller = util.ScrollColumn(ft.SelectionArea(self.table))
        self.scroll_position = util.ScrollPosition(scroller)
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                self.text,
                ft.Divider(),
                self.summary,
                scroller,
            ]
        )
