from collections import Counter
from datetime import date
import re
import flet as ft
import cosmos_store
import shelf_series
import util

FILTER_ALL = "all"
FILTER_PREFIX = "is:"
LOCATION_NONE = "不明"


def get_location(book):
    return book.get("location") or LOCATION_NONE


def book_order(book):
    """書名と巻の順に並べるための値を返す。同じ書名の本は、管理番号の小さい順にする"""
    number = [int(n) for n in re.findall(r"[0-9]+", book["class_id"])]
    return shelf_series.title_order(book["title"]), number, book["class_id"]


def match_book(book, text):
    """管理番号(全体または番号部分)かISBNが一致するか"""
    class_id = book["class_id"]
    ids = class_id.split("-")
    number = ids[1] if len(ids) > 1 and not ids[0].isdecimal() else ids[0]
    isbn = str(book.get("isbn") or "").replace("-", "")
    return text in (class_id, number) or (isbn != "" and text.replace("-", "") == isbn)


class CosmosInventory(ft.Column):
    def __init__(self, page, books, menu):
        super().__init__()
        self.page = page
        self.books = books
        self.menu = menu

    def is_editing(self):
        """まだ保存していない棚卸の結果があれば True を返す"""
        return any(checkbox.value for checkbox in list(self.checks.values()))

    def build(self):
        self.checks = {}
        narrow = util.is_narrow(self.page.width)
        fetch = "取得" if narrow else "データ取得"  # ボタンの文字

        def create_filter(label, get_value):
            counts = Counter(get_value(b) for b in self.books.values())
            options = [(FILTER_ALL, "すべて ({})".format(len(self.books)))]
            for k in sorted(counts):
                options.append((FILTER_PREFIX + k, "{} ({})".format(k, counts[k])))
            if narrow:
                return util.create_narrow_dropdown(label, FILTER_ALL, options)
            return ft.Dropdown(
                label=label,
                value=FILTER_ALL,
                options=[ft.dropdown.Option(key=k, text=text) for k, text in options],
            )

        def is_target(book):
            return self.location.value in (
                FILTER_ALL,
                FILTER_PREFIX + get_location(book),
            ) and self.category.value in (FILTER_ALL, FILTER_PREFIX + book["category"])

        def show(message, error=False):
            self.message.value = message
            self.message.visible = bool(message)
            self.message.color = ft.Colors.ERROR if error else None

        def count():
            checked = sum(1 for c in self.checks.values() if c.value)
            return checked, len(self.checks) - checked

        def select_category(name):
            """場所は「すべて」にして、カテゴリの欄で name を選ぶ

            棚卸中の一覧を消さないよう、「データ取得」を押すまで読み込みは始めない。
            """
            self.location.value = FILTER_ALL
            self.category.value = FILTER_PREFIX + name
            message = "「{}」を選びました。「{}」を押すと読み込みます".format(name, fetch)
            if self.checks:
                message += "(今の一覧は消えます)"
            show(message)
            self.page.update()

        def update_summary():
            self.summary.value = "確認済み {}件 / 未確認 {}件".format(*count())

        def on_check(_):
            update_summary()
            self.page.update()

        def download():
            with util.OpenWaitDialog(self.page, "データ取得中…") as wait:
                load(wait)

        def clear_candidates():
            self.candidates.controls.clear()
            self.candidates.visible = False

        def load(wait):
            self.table.rows.clear()
            self.checks.clear()
            clear_candidates()
            targets = sorted(
                ((k, b) for k, b in self.books.items() if is_target(b)),
                key=lambda item: book_order(item[1]),
            )
            # 時間がかかるのは一覧の描画で、途中経過は取れないため件数だけ示す
            wait.status("{}件を表示しています".format(len(targets)))
            for key, book in targets:
                self.checks[key] = ft.Checkbox(value=False, on_change=on_check)
                last = "{} {}".format(
                    book.get("inventory_state", ""), book.get("inventory_date", "")
                )
                cells = self.table.create_cells(
                    {
                        "class_id": book["class_id"],
                        "title": book["title"],
                        "inventory": last.strip(),
                        "checked": "",
                        "menu": self.menu.create(title=book["title"]),
                    }
                )
                cells[4].content = ft.Container(
                    self.checks[key],
                    width=self.table.widths["checked"],
                    alignment=ft.alignment.center_left,
                )
                self.table.rows.append(util.BookListRow(cells, self.table))
            self.table.show_all()
            self.scroll_position.reset()
            show("")
            update_summary()
            self.text.focus()
            self.page.update()

        def describe(key):
            book = self.books[key]
            return "{} {}".format(book["class_id"], book["title"])

        def check(key, others=()):
            self.checks[key].value = True
            message = "確認済み: " + describe(key)
            if others:
                message += "(同じ番号の別の本: {})".format(
                    "、".join(describe(k) for k in others)
                )
            show(message)

        def select(key):
            check(key)
            clear_candidates()
            update_summary()
            self.text.focus()
            self.page.update()

        def submit():
            text = self.text.value.strip().upper()
            self.text.value = ""
            clear_candidates()
            if text and not self.checks:
                show("先に「{}」を押してください".format(fetch), error=True)
            elif text:
                found = [k for k, b in self.books.items() if match_book(b, text)]
                listed = [k for k in found if k in self.checks]
                others = [k for k in found if k not in self.checks]
                if len(listed) == 1:
                    check(listed[0], others)
                elif listed:
                    show("「{}」の候補が複数あります。選んでください".format(text))
                    self.candidates.visible = True
                    for k in listed:
                        self.candidates.controls.append(
                            ft.OutlinedButton(
                                describe(k), on_click=lambda _, key=k: select(key)
                            )
                        )
                elif others:
                    show(
                        "一覧にない本です: "
                        + "、".join(
                            "{}(場所: {}、カテゴリ: {})".format(
                                describe(k),
                                get_location(self.books[k]),
                                self.books[k]["category"],
                            )
                            for k in others
                        ),
                        error=True,
                    )
                else:
                    show("「{}」は登録されていません".format(text), error=True)
            update_summary()
            self.text.focus()
            self.page.update()

        def save(dialog):
            self.page.close(dialog)
            today = date.today().isoformat()
            with cosmos_store.lock:
                books = dict(self.books)
                for key, checkbox in self.checks.items():
                    books[key] = {
                        **books[key],
                        "inventory_state": util.STATE_CHECKED_VALUE
                        if checkbox.value
                        else util.STATE_UNKNOWN_VALUE,
                        "inventory_date": today,
                    }
                try:
                    cosmos_store.save_books(books)
                except OSError as e:
                    util.open_error_dialog(
                        self.page, "保存に失敗しました: {}".format(e)
                    )
                    return
                # 書籍情報タブと共有している辞書なので、差し替えずに更新する
                self.books.update(books)
            checked, unknown = count()
            self.table.rows.clear()
            self.table.show_all()
            self.checks.clear()
            clear_candidates()
            update_summary()
            show("保存しました(確認済み {}件、所在不明 {}件)".format(checked, unknown))
            self.page.update()

        def confirm():
            if not self.checks:
                show("先に「{}」を押してください".format(fetch), error=True)
                self.page.update()
                return
            dialog = ft.AlertDialog(
                modal=True,
                title=ft.Text("棚卸を終了しますか?"),
                content=ft.Text(
                    "確認済み {}件、所在不明 {}件として保存します。".format(*count())
                ),
                actions=[
                    ft.TextButton("戻る", on_click=lambda _: self.page.close(dialog)),
                    ft.FilledButton("終了", on_click=lambda _: save(dialog)),
                ],
            )
            self.page.open(dialog)

        self.select_category = select_category
        self.location = create_filter("場所", get_location)
        self.category = create_filter("カテゴリ", lambda b: b["category"])
        # 全件の表示は時間がかかるので、最初のカテゴリを選んでおく
        if len(self.category.options) > 1:
            self.category.value = self.category.options[1].key
        self.candidates = ft.Row(wrap=True, visible=False)
        self.text = util.InputField(
            label="管理番号 or ISBN", on_submit=lambda _: submit()
        )
        self.message = ft.Text("", visible=False)
        self.summary = ft.Text("")

        self.table = util.BookList(
            self.page, ["number", "class_id", "title", "inventory", "checked", "menu"]
        )
        self.scroll_position = util.ScrollPosition(self.table.view)
        if narrow:
            # カテゴリの名前のほうが長い
            self.location.expand = 5
            self.category.expand = 6
            header = [
                self.text,
                ft.Row(
                    [
                        self.location,
                        self.category,
                        util.create_small_button(fetch, lambda _: download()),
                        util.create_small_button("終了", lambda _: confirm()),
                    ],
                    spacing=4,
                ),
            ]
        else:
            header = [
                self.text,
                ft.ResponsiveRow(
                    [
                        # 2 つの欄は左に詰め、幅が足りないときだけ半分ずつに縮める
                        ft.Row(
                            [
                                ft.Container(d, expand=True, expand_loose=True)
                                for d in (self.location, self.category)
                            ],
                            col={"xs": 12, "md": 6, "lg": 8},
                        ),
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
            ]
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                *header,
                self.message,
                self.candidates,
                ft.Divider(),
                ft.Row(
                    [util.create_heading(self.page, "棚卸書籍一覧"), self.summary],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                self.table,
            ]
        )
