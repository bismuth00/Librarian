import subprocess
import flet as ft
import re
import shelf_series
import util

# 1 つの書名で見つかった本がこれより多ければ、履歴に加えない。「の」のような短い言葉で、
# 本棚の何割もの本が履歴を埋めないようにする。1 つのシリーズの全巻なら収まる
MAX_FOUND = 200


def parse_line(line):
    """入力欄の 1 行を (ASIN, 書名) にする。どちらか一方だけが入る"""
    # util.parse_query は、Kindle 版などの、ISBN ではない ASIN を受け付けない
    code = line.split("\t")[0].strip().rstrip("/").split("/")[-1]
    if re.match(r"^B0[0-9A-Z]{8}$", code):
        return code, None
    asin, title = util.parse_query(line)
    # 「コピー」で写した検索履歴を貼り付けたときの、見出しの行は読み飛ばす
    return asin, None if title == "ASIN" else title


class BooklogExlibris(ft.Column):
    def __init__(self, page, driver, shelf, menu):
        super().__init__()
        self.page = page
        self.driver = driver
        self.shelf = shelf
        self.menu = menu

    def build(self):
        self.table = util.BookTable(
            self.page, ["number", "asin", "title", "author", "category", "menu"]
        )

        def lookup(asin):
            try:
                return {**util.get_book_info(self.driver, asin), "found": True}
            except:
                return {
                    "asin": asin,
                    "title": "エラー",
                    "author": "",
                    "category": "",
                }

        def find(title, shelf, wait):
            """本棚から、書名に title を含む本を探す"""
            found = shelf_series.find_books_by_title(title, shelf)
            if len(found) > MAX_FOUND:
                raise RuntimeError(
                    "「{}」の本が{}冊あります。{}冊以下になるように、書名を詳しく入力してください".format(
                        title, len(found), MAX_FOUND
                    )
                )
            books = self.shelf.refresh(
                found,
                lambda current, total: wait.progress(
                    "冊のカテゴリを確認しました", current, total
                ),
            )
            # 確かめている間に、本棚から消えたと分かることもある
            if not books:
                raise RuntimeError(
                    "本棚に「{}」の本が見つかりませんでした".format(title)
                )
            return [
                {**b, "author": "、".join(b["authors"]), "found": True} for b in books
            ]

        def load_shelf(wait):
            wait.status("本棚を確認中")
            books = self.shelf.load(
                lambda current, total: wait.progress(
                    "冊を読み込みました", current, total
                )
            )
            self.summary.value = "検索履歴"
            if self.shelf.missing:
                self.summary.value += " ※本棚の{}冊を読み込めませんでした".format(
                    self.shelf.missing
                )
            return books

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

        def search(text, typed=False):
            """text の本を調べて、検索履歴に加える。1 行に 1 つの ISBN、ASIN、書名を書く

            typed は、入力欄の内容を調べるとき。調べられなかった書名だけを入力欄に残す。
            """
            lines = [line for line in text.split("\n") if line.strip()]
            failed = []
            errors = []
            shelf = None
            shelf_error = None

            def fail(line, error):
                print("書名検索エラー:", type(error).__name__, error)
                message = (
                    str(error)
                    if isinstance(error, RuntimeError)
                    else "書名の検索に失敗しました"
                )
                failed.append(line)
                # 本棚を読み込めなかったときは、どの書名でも同じエラーになる
                if message not in errors:
                    errors.append(message)

            with util.OpenWaitDialog(self.page, "書籍情報取得中…") as wait:
                for index, line in enumerate(lines, 1):
                    wait.progress("件目を処理中", index, len(lines))
                    try:
                        asin, title = parse_line(line)
                    except RuntimeError:
                        add_row(
                            {
                                "asin": line.split("\t")[0].strip(),
                                "title": "不正な入力",
                                "author": "",
                                "category": "",
                            }
                        )
                        continue
                    if asin:
                        add_row(lookup(asin))
                    elif title:
                        if shelf is None and not shelf_error:
                            try:
                                shelf = load_shelf(wait)
                            except Exception as e:
                                shelf_error = e
                        if shelf_error:
                            fail(line, shelf_error)
                            continue
                        try:
                            # 新しい行ほど上に加えるので、1 巻が上になるように逆順にする
                            for book in reversed(find(title, shelf, wait)):
                                add_row(book)
                        except Exception as e:
                            fail(line, e)
                if typed:
                    # 調べ終わったときに、結果と一緒に反映する
                    self.text.value = "\n".join(failed)
                self.text.focus()
                self.page.update()
            if errors:
                util.open_error_dialog(self.page, "\n".join(errors))

        def submit():
            search(self.text.value, typed=True)

        def clear():
            self.table.rows.clear()
            self.text.focus()
            self.page.update()

        def copy():
            # 左端の番号と右端のメニューは除く
            text = "\t".join(map(lambda x: x.label.value, self.table.columns[1:-1]))
            for r in self.table.rows:
                text += "\n" + "\t".join(map(lambda x: x.content.value, r.cells[1:-1]))
            if self.page.web:
                self.page.set_clipboard(text)
            else:
                subprocess.run("clip", input=text, text=True)
            self.text.focus()

        self.search_book = search
        self.text = util.InputField(
            label="書名 or ISBN or ASIN",
            on_submit=lambda _: submit(),
            min_lines=1,
            max_lines=5,
        )
        self.summary = ft.Text(
            "検索履歴", col={"xs": 12, "md": 10}, theme_style=ft.TextThemeStyle.TITLE_LARGE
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
                        self.summary,
                        ft.FilledButton(
                            "コピー",
                            col={"xs": 6, "md": 1},
                            icon=ft.Icons.COPY,
                            on_click=lambda _: copy(),
                        ),
                        ft.FilledButton(
                            "クリア",
                            col={"xs": 6, "md": 1},
                            icon=ft.Icons.CLEAR,
                            on_click=lambda _: clear(),
                        ),
                    ]
                ),
                scroller,
            ]
        )
