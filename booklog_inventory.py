from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.select import Select
from selenium.webdriver.support.ui import WebDriverWait
from selenium.common.exceptions import TimeoutException, WebDriverException
import author
import flet as ft
import re
import shelf_series
import time
import util


class BooklogInventory(ft.Column):
    def __init__(self, page, driver, categories, shelf, menu):
        super().__init__()
        self.page = page
        self.driver = driver
        self.categories = categories
        self.shelf = shelf
        self.menu = menu
        self.category = None  # 棚卸中のカテゴリ。データ取得のあとに選び直しても変わらない

    def is_editing(self):
        """まだ保存していない棚卸の結果があれば True を返す"""
        return any(
            row.cells[4].content.value != util.STATE_UNKNOWN_KEY
            for row in self.table.rows
        )

    def build(self):
        self.table = util.BookList(
            self.page, ["number", "asin", "title", "tags", "state", "menu"]
        )
        self.scroll_position = util.ScrollPosition(self.table.view)

        narrow = util.is_narrow(self.page.width)
        fetch = "取得" if narrow else "データ取得"  # ボタンの文字

        def show(message, error=False):
            self.message.value = message
            # 広い画面では、出したり消したりで下の表が動かないよう、空でも場所を取っておく
            self.message.visible = bool(message) or not narrow
            self.message.color = ft.Colors.ERROR if error else None

        def add_row(asin, title, authors, tags, state, states, moved_from=None):
            """moved_from は、別のカテゴリで見つかった本の、今のカテゴリ"""
            cells = self.table.create_cells(
                {
                    "asin": asin,
                    "title": title,
                    "tags": tags,
                    "state": "",
                    "menu": self.menu.create(
                        asin=asin, title=title, author="、".join(authors)
                    ),
                }
            )
            cells[4].content = ft.Dropdown(
                border_width=0,
                width=self.table.widths["state"],
                options=[
                    ft.DropdownOption(key=key, text=value)
                    for key, value in states.items()
                ],
                value=state,
            )
            row = util.BookListRow(cells, self.table)
            row.data = moved_from
            self.table.rows.append(row)

        def select_category(name):
            """カテゴリの欄で name を選ぶ。選べたら True を返す

            棚卸中の一覧を消さないよう、本の読み込みは「データ取得」を押すまで始めない。
            """
            category = next((c for c in self.categories if c["text"] == name), None)
            if not category:
                util.open_error_dialog(
                    self.page, "「{}」はカテゴリの一覧にありません".format(name)
                )
                return False
            self.dropdown.value = category["key"]
            if category is not self.category:
                message = "「{}」を選びました。「{}」を押すと読み込みます".format(name, fetch)
                if self.category:
                    message += "(今の「{}」の一覧は消えます)".format(self.category["text"])
                show(message)
            self.page.update()
            return True

        def download():
            with util.OpenWaitDialog(self.page, "カテゴリ情報取得中…") as wait:
                category = next(
                    c for c in self.categories if c["key"] == self.dropdown.value
                )
                wait.status("書棚を開いています")
                try:
                    books, missing = self.shelf.load_category(
                        author.UNSET if category["key"] == "0" else category["key"],
                        lambda current, total: wait.progress(
                            "冊を読み込みました", current, total
                        ),
                    )
                except (RuntimeError, WebDriverException) as e:
                    print("カテゴリ情報の取得エラー:", type(e).__name__, e)
                    show("カテゴリの本をブクログで取得できませんでした", error=True)
                    self.page.update()
                    return
                self.table.rows.clear()
                self.category = category
                if missing:
                    show("{}冊を読み込めませんでした".format(missing), error=True)
                else:
                    show("")
                wait.status("{}冊を表示しています".format(len(books)))
                for book in sorted(
                    books, key=lambda b: shelf_series.title_order(b["title"])
                ):
                    add_row(
                        book["asin"],
                        book["title"],
                        book["authors"],
                        " ".join(book["tags"]),
                        util.STATE_UNKNOWN_KEY,
                        util.STATE_DICT,
                    )
                self.table.show_all()
                self.scroll_position.reset()
                self.text.focus()
                self.page.update()

        def add_missing(asin):
            """一覧にない本をブクログで調べ、棚卸中のカテゴリに移す本として加える"""
            try:
                with util.OpenWaitDialog(self.page, "書籍情報取得中…") as wait:
                    wait.status("一覧にない本を調べています")
                    book = util.get_book_info(self.driver, asin)
                    if book["category"] == util.UNREGISTERED:
                        show(
                            "ブクログに登録されていない本です: {} {}".format(
                                asin, book["title"]
                            ),
                            error=True,
                        )
                        return
                    tags = self.driver.find_element(By.ID, "tags").get_attribute("value")
                    select = Select(self.driver.find_element(By.NAME, "category_id"))
                    keys = [o.get_attribute("value") for o in select.options]
                    current = select.first_selected_option.get_attribute("value")
            except WebDriverException as e:
                print("一覧にない本の取得エラー:", type(e).__name__, e.msg)
                show("{} の情報をブクログで取得できませんでした".format(asin), error=True)
                return
            authors = author.split_authors(book["authors"])
            if current == self.category["key"] or self.category["key"] not in keys:
                # 移す必要がないか、「すべて」のように移す先にできないとき
                add_row(
                    asin,
                    book["title"],
                    authors,
                    tags,
                    util.STATE_CHECKED_KEY,
                    util.STATE_DICT,
                )
                self.table.show_all()
                show("一覧に加えました: " + book["title"])
                return
            add_row(
                asin,
                book["title"],
                authors,
                tags,
                util.STATE_MOVE_KEY,
                util.MOVED_STATE_DICT,
                moved_from=book["category"],
            )
            self.table.show_all()
            show(
                "場所移動として一覧の最後に加えました: {}(今のカテゴリ: {})".format(
                    book["title"], book["category"]
                )
            )

        def submit():
            text = self.text.value.strip()
            asin = text
            if re.match(r"^[0-9]{13}$", text):
                asin = util.isbn_to_asin(text)
            row = next(
                (r for r in self.table.rows if r.cells[1].content.value == asin), None
            )
            show("")
            if row:
                row.cells[4].content.value = (
                    util.STATE_MOVE_KEY if row.data else util.STATE_CHECKED_KEY
                )
            elif text and not self.category:
                show("先に「{}」を押してください".format(fetch), error=True)
            # 13 桁でも、978 で始まらないものは本の下段のバーコードなど
            elif re.match(r"^(978[0-9]{10}|[0-9]{9}[0-9X]|B[0-9A-Z]{9})$", text):
                add_missing(asin)
            elif text:
                show("ISBN か ASIN が正しくありません: " + text, error=True)
            self.text.value = ""
            self.text.focus()
            self.page.update()

        def is_marked(row):
            return util.STATE_UNKNOWN_VALUE in row.cells[3].content.value.split()

        def get_targets():
            """ブクログで変更する本を (行, 状態) の一覧で返す"""
            targets = []
            for row in self.table.rows:
                state = row.cells[4].content.value
                marked = is_marked(row)
                if (
                    (state == util.STATE_UNKNOWN_KEY and not marked)
                    or (state == util.STATE_CHECKED_KEY and marked)
                    or state == util.STATE_MOVE_KEY
                ):
                    targets.append((row, state))
            return targets

        def confirm():
            if not self.category:
                util.open_error_dialog(
                    self.page, "先に「{}」を押してください".format(fetch)
                )
                return
            targets = get_targets()
            if not targets:
                util.open_error_dialog(self.page, "変更する本はありません")
                return

            def describe(row):
                title = "・" + row.cells[2].content.value
                if row.data:
                    title += "({} → {}{})".format(
                        row.data,
                        self.category["text"],
                        "、「所在不明」タグも外す" if is_marked(row) else "",
                    )
                return title

            details = []
            for state, label in (
                (
                    util.STATE_MOVE_KEY,
                    "カテゴリを「{}」に変える本".format(self.category["text"]),
                ),
                (util.STATE_UNKNOWN_KEY, "「所在不明」タグを付ける本"),
                (util.STATE_CHECKED_KEY, "「所在不明」タグを外す本"),
            ):
                titles = [describe(r) for r, s in targets if s == state]
                details.append(
                    ft.Text(
                        "{}: {}件".format(label, len(titles)),
                        weight=ft.FontWeight.BOLD,
                    )
                )
                details.extend(ft.Text(title) for title in titles)
            dialog = ft.AlertDialog(
                modal=True,
                title=ft.Text("棚卸を終了しますか?"),
                content=ft.Column(
                    [
                        ft.Text(
                            "一覧の{}件のうち、{}件をブクログで変更します。".format(
                                len(self.table.rows), len(targets)
                            )
                        ),
                        ft.Column(
                            details,
                            scroll=ft.ScrollMode.AUTO,
                            # 本が多いときは、この高さの中でスクロールさせる
                            height=min(28 * len(details), 360),
                            spacing=4,
                        ),
                    ],
                    tight=True,
                    width=600,
                ),
                actions=[
                    ft.TextButton("戻る", on_click=lambda _: self.page.close(dialog)),
                    ft.FilledButton("終了", on_click=lambda _: save(dialog, targets)),
                ],
            )
            self.page.open(dialog)

        def save(dialog, targets):
            self.page.close(dialog)
            with util.OpenWaitDialog(self.page, "書籍情報変更中…") as wait:
                for index, (row, state) in enumerate(targets, 1):
                    wait.progress("件目を変更中", index, len(targets))
                    book = util.get_book_info(self.driver, row.cells[1].content.value)
                    if state == util.STATE_MOVE_KEY:
                        Select(
                            self.driver.find_element(By.NAME, "category_id")
                        ).select_by_value(self.category["key"])
                    tags = self.driver.find_element(By.ID, "tags")
                    if state == util.STATE_UNKNOWN_KEY:
                        tags.send_keys(" " + util.STATE_UNKNOWN_VALUE)
                    elif is_marked(row):
                        # 「所在不明」だけを外し、ほかのタグは残す
                        rest = [
                            t
                            for t in tags.get_attribute("value").split()
                            if t != util.STATE_UNKNOWN_VALUE
                        ]
                        tags.clear()
                        tags.send_keys(" ".join(rest))
                    button = self.driver.find_element(By.CLASS_NAME, "positive")
                    time.sleep(0.2)
                    button.click()
                    # 保存による画面遷移の前に次の本を開くと、前の本を誤って編集しうる
                    try:
                        WebDriverWait(self.driver, 3).until(EC.staleness_of(button))
                    except TimeoutException:
                        pass
                    if state == util.STATE_MOVE_KEY:
                        for c in self.categories:
                            if c["text"] == book["category"]:
                                c["count"] -= 1
                        self.category["count"] += 1
                self.table.rows.clear()
                self.table.show_all()
                self.category = None
                show("")
                self.page.update()
            util.update_dropdown_location(self.dropdown, self.categories, self.page)

        self.select_category = select_category
        self.text = util.InputField(
            label="ISBN or ASIN", on_submit=lambda _: submit(), min_lines=1, max_lines=5
        )
        self.dropdown = util.create_dropdown_location(self.categories, "カテゴリ")
        self.message = ft.Text("", visible=not narrow)
        if narrow:
            util.shrink_dropdown(self.dropdown)
            header = [
                self.text,
                ft.Row(
                    [
                        self.dropdown,
                        util.create_small_button(fetch, lambda _: download()),
                        util.create_small_button("終了", lambda _: confirm()),
                    ],
                    spacing=6,
                ),
            ]
        else:
            header = [
                ft.ResponsiveRow(
                    [
                        ft.Column(col={"xs": 12, "md": 6, "lg": 8}, controls=[self.dropdown]),
                        ft.FilledButton(
                            "データ取得",
                            col={"xs": 6, "md": 3, "lg": 2},
                            icon=ft.Icons.DOWNLOAD,
                            on_click=lambda _: download(),
                        ),
                        ft.FilledButton(
                            "棚卸終了",
                            col={"xs": 6, "md": 3, "lg": 2},
                            icon=ft.Icons.PIN_END,
                            on_click=lambda _: confirm(),
                        ),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.text,
            ]
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                *header,
                self.message,
                ft.Divider(),
                self.table,
            ]
        )
