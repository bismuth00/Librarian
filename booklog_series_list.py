import re
import threading

import flet as ft
import manga_db
import manga_status
import series
import shelf_series
import util
import volumes


class BooklogSeriesList(ft.Column):
    def __init__(self, page, shelf, search_books):
        super().__init__()
        self.page = page
        self.shelf = shelf
        # シリーズの本の ASIN を渡すと、シリーズ検索のタブで検索する関数
        self.search_books = search_books
        self.series = None
        self.applied = None  # 一覧に反映してある、入力欄の内容
        self.lock = threading.Lock()

    def on_open(self):
        """タブを開いたときに呼ばれる。まだ読み込んでいなければ、一覧を表示する"""
        if self.series is None:
            self.show(False)
        else:
            self.update_statuses()

    def build(self):
        self.table = util.BookList(
            self.page, ["number", "title", "count", "volumes", "status", "categories"]
        )
        self.table.labels[1].value = "シリーズ名"
        self.table.labels[3].tooltip = (
            "出版されている巻数です。「〜」は、それより多いかもしれないものです"
        )
        self.table.labels[4].tooltip = "シリーズ検索をしたシリーズだけに表示します"
        self.source = util.SourceLink(
            "状態と巻数の一部の出典: " + manga_status.SOURCE, manga_status.SOURCE_URL
        )
        self.scroll_position = util.ScrollPosition(self.table.view)
        self.summary = ft.Text("シリーズ一覧", theme_style=ft.TextThemeStyle.TITLE_LARGE)

        def create_row(item):
            names = [name for name, _ in item["categories"]]
            # いくつかのカテゴリに分かれているときだけ、それぞれの冊数を付ける
            if len(names) > 1:
                names = ["{} ({})".format(*c) for c in item["categories"]]
            cells = self.table.create_cells(
                {
                    "title": item["title"],
                    "count": str(item["count"]),
                    "volumes": "",
                    "status": "",
                    # 2 行に収まらない分は、ツールチップで見せる
                    "categories": "\n".join(names[:2]) + (" …" if names[2:] else ""),
                }
            )
            cells[-1].content.tooltip = "\n".join(names)
            cells[1].content = util.TextWithButton(
                cells[1].content,
                util.SmallButton(
                    ft.Icons.SEARCH,
                    "シリーズ検索",
                    lambda _: self.search_books(item["asins"]),
                ),
            )
            # 完結しているかどうか。押すと、出典のページを開く
            cells[4].content = ft.Row(
                [
                    ft.Text(),
                    util.SmallButton(
                        ft.Icons.OPEN_IN_NEW,
                        "作品のページを見る",
                        lambda e: self.page.launch_url(e.control.data),
                    ),
                ],
                spacing=4,
                width=cells[4].content.width,
            )
            return util.BookListRow(cells)

        def update_statuses():
            """シリーズ検索のときに保存した、完結しているかどうかと巻数を一覧に反映する"""
            cache = manga_status.load_cache()
            saved = volumes.load_cache()
            with self.lock:
                for item, row in zip(self.series, self.table.rows):
                    entry = manga_status.find_saved(item["asins"], cache)
                    row.cells[3].content.value = volumes.describe(
                        max(item["volumes"] or 0, volumes.find_saved(item["asins"], saved)),
                        item["edition"],
                        entry,
                    )
                    text, link = row.cells[4].content.controls
                    text.value = entry["status"] if entry else ""
                    link.data = entry["url"] if entry else ""
                    link.visible = bool(link.data)
                    # 状態を 1 つでも表示しているときは、出典を示す
                    self.source.visible = self.source.visible or bool(entry)
                self.page.update()

        def search(asin, name):
            """シリーズ名の一部か、シリーズに含まれる本で絞り込む"""
            if asin:
                return [asin in s["asins"] for s in self.series]
            matches = [shelf_series.search_key(name) in key for key in self.keys]
            # 「きんg」のような、ローマ字で入力している途中の文字は除いて探す
            typing = re.fullmatch(r"(.*[ぁ-ゖァ-ヺー])[a-zA-Z]{1,3}", name)
            if typing and not any(matches):
                return search(None, typing[1])
            return matches

        def apply():
            """入力欄の内容で一覧を絞り込む。見つからなければ、その理由を返す"""
            error = None
            query = self.text.value
            matches = [False] * len(self.series)
            condition = ""
            try:
                asin, name = util.parse_query(query)
                if name and not series.normalize(name):
                    error = "シリーズ名か ISBN、ASIN を入力してください"
                elif asin or name:
                    matches = search(asin, name)
                    condition = "(「{}」で絞り込み)".format(asin or name)
                    if not any(matches):
                        error = "「{}」のシリーズが見つかりませんでした".format(
                            asin or name
                        )
                else:
                    matches = [True] * len(self.series)
            except RuntimeError as e:
                error = str(e)
            self.table.show_rows(matches)
            self.summary.value = error or "シリーズ一覧 {}シリーズ {}冊{}".format(
                sum(matches),
                sum(s["count"] for s, match in zip(self.series, matches) if match),
                condition,
            )
            if self.shelf.missing:
                self.summary.value += " ※本棚の{}冊を読み込めませんでした".format(
                    self.shelf.missing
                )
            self.applied = query
            return error

        def on_change(_):
            # 速く打つと処理が重なるので、順番を待ってから、そのときの内容を 1 回だけ反映する
            with self.lock:
                if self.series is None or self.text.value == self.applied:
                    return
                apply()
                self.scroll_position.reset()
                self.update()

        def show(reload):
            error = None
            with util.OpenWaitDialog(self.page, "シリーズ情報取得中…") as wait:
                try:
                    if reload or self.series is None:
                        wait.status("本棚を確認中")
                        books = self.shelf.load(
                            lambda current, total: wait.progress(
                                "冊を読み込みました", current, total
                            )
                        )
                        known = manga_db.find_known([b["asin"] for b in books])
                        found = shelf_series.group_books(books, known)
                        wait.status("出版されている巻数を確認中")
                        shelf_asins = {b["asin"] for b in books}
                        for item in found:
                            item["volumes"], item["edition"] = volumes.find(
                                item["group"], shelf_asins
                            )
                        wait.status("一覧を表示中")
                        rows = [create_row(item) for item in found]
                        with self.lock:
                            self.series = found
                            self.keys = [shelf_series.search_key(s["title"]) for s in found]
                            self.table.rows[:] = rows
                            self.applied = None
                    update_statuses()
                    with self.lock:
                        error = apply()
                    if not reload:
                        self.scroll_position.reset()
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
        self.update_statuses = update_statuses
        self.text = ft.TextField(
            label="シリーズ名 or ISBN or ASIN",
            on_change=on_change,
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
                self.table,
                self.source,
            ]
        )
