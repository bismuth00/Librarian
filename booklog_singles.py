import threading

import added_volumes
import flet as ft
import manga_db
import manga_status
import series
import series_edits
import shelf_series
import util
import volumes

KIND_ALL = "all"
KIND_SINGLE = "single"
KIND_SERIES = "series"
KIND_LABELS = {
    KIND_ALL: "すべて",
    KIND_SINGLE: "単独の本",
    KIND_SERIES: "1冊だけ持つシリーズ",
}


class BooklogSingles(ft.Column):
    """「シリーズ情報」に出てこない本、つまり同じシリーズの本がほかに本棚にない本の一覧"""

    def __init__(self, page, shelf, menu):
        super().__init__()
        self.page = page
        self.shelf = shelf
        self.menu = menu
        self.items = None
        self.applied = None  # 一覧に反映してある、入力欄と種類の欄の内容
        self.lock = threading.Lock()

    def on_open(self):
        """タブを開いたときに呼ばれる。まだ読み込んでいなければ、一覧を表示する"""
        if self.items is None:
            self.show(False)
        else:
            self.refresh()

    def build(self):
        self.table = util.BookList(
            self.page,
            ["number", "asin", "title", "volumes", "author", "category", "menu"],
        )
        self.table.labels[3].tooltip = (
            "1冊だけ持っているシリーズの、出版されている巻数です。\n"
            "「〜30」は30巻まで確認できたもので、さらに出るかもしれません"
        )
        self.scroll_position = util.ScrollPosition(self.table.view)
        self.summary = ft.Text("シリーズ外の本", theme_style=ft.TextThemeStyle.TITLE_LARGE)
        self.source = util.SourceLink(
            "巻数の一部の出典: " + manga_status.SOURCE, manga_status.SOURCE_URL
        )

        def create_row(item):
            book = item["entry"]["book"]
            names = "、".join(book["authors"])
            return util.BookListRow(
                self.table.create_cells(
                    {
                        **book,
                        "author": names,
                        "volumes": "",
                        "menu": self.menu.create(
                            asin=book["asin"],
                            title=book["title"],
                            author=names,
                            categories=[book["category"]],
                        ),
                    }
                )
            )

        def update_volumes():
            """シリーズ検索のときに保存した巻数なども使って、既刊と本の種類を決める"""
            cache = manga_status.load_cache()
            saved = volumes.load_cache()
            edits = series_edits.load()
            added = added_volumes.load()
            for item, row in zip(self.items, self.table.rows):
                asins = [item["entry"]["book"]["asin"]]
                entry = manga_status.find_saved(asins, cache)
                count, text = volumes.describe(
                    max(
                        item["volumes"] or 0,
                        volumes.find_saved(asins, saved),
                        added_volumes.last(asins, added),
                    ),
                    item["edition"],
                    entry,
                    series_edits.find(asins, edits),
                )
                # 1巻しか出ていなくても、書名に巻があれば、続きのあるシリーズとみなす
                is_series = count > 1 or item["titled"]
                item["kind"] = KIND_SERIES if is_series else KIND_SINGLE
                row.cells[3].content.value = text if is_series else ""
                self.source.visible = self.source.visible or bool(entry)

        def update_options():
            """種類で絞り込む欄の選択肢に付けた冊数を更新する"""
            kinds = [item["kind"] for item in self.items or []]
            counts = {kind: kinds.count(kind) for kind in KIND_LABELS}
            counts[KIND_ALL] = len(kinds)
            texts = {k: "{} ({})".format(t, counts[k]) for k, t in KIND_LABELS.items()}
            if texts == self.kind.data:
                return
            # 選択肢だけを変えても、選んである項目の表示は古いままなので、欄ごと作り直す
            self.kind = ft.Dropdown(
                label="種類",
                value=self.kind.value,
                options=[ft.DropdownOption(key=k, text=t) for k, t in texts.items()],
                on_change=on_change,
                expand=True,
                data=texts,
            )
            self.kind_box.controls = [self.kind]

        def apply():
            """入力欄と種類の欄の内容で一覧を絞り込む。見つからなければ、その理由を返す"""
            error = None
            query, kind = self.text.value, self.kind.value
            matches = [True] * len(self.items)
            conditions = []
            try:
                asin, name = util.parse_query(query)
                if name and not series.normalize(name):
                    raise RuntimeError("書名か ISBN、ASIN を入力してください")
                if asin:
                    matches = [i["entry"]["book"]["asin"] == asin for i in self.items]
                elif name:
                    matches = shelf_series.match_keys(name, self.keys)
                if asin or name:
                    conditions.append("「{}」".format(asin or name))
            except RuntimeError as e:
                error = str(e)
                matches = [False] * len(self.items)
            if kind != KIND_ALL:
                matches = [m and i["kind"] == kind for m, i in zip(matches, self.items)]
                conditions.append("種類「{}」".format(KIND_LABELS[kind]))
            condition = "と".join(conditions)
            if conditions and not error and not any(matches):
                error = "シリーズ外の本に、{}の本が見つかりませんでした".format(condition)
            self.table.show_rows(matches)
            self.summary.value = error or "シリーズ外の本 {}冊{}".format(
                sum(matches), "({}で絞り込み)".format(condition) if conditions else ""
            )
            if self.shelf.missing:
                self.summary.value += " ※本棚の{}冊を読み込めませんでした".format(
                    self.shelf.missing
                )
            self.applied = query, kind
            return error

        def refresh():
            """タブを開き直したときに、その間のシリーズ検索の結果を反映する"""
            with self.lock:
                update_volumes()
                update_options()
                apply()
                self.page.update()

        def on_change(_):
            # 速く打つと処理が重なるので、順番を待ってから、そのときの内容を 1 回だけ反映する
            with self.lock:
                current = self.text.value, self.kind.value
                if self.items is None or current == self.applied:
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
            groups = shelf_series.find_singles(books, known)
            shelf_asins = {b["asin"] for b in books}
            items = []
            for index, group in enumerate(groups, 1):
                if index % 50 == 0:
                    wait.progress("冊の巻数を確認しました", index, len(groups))
                count, edition = volumes.find(group, shelf_asins)
                title = group[0]["book"]["title"]
                items.append(
                    {
                        "entry": group[0],
                        "volumes": count,
                        "edition": edition,
                        "titled": shelf_series.split_title(title)[1] is not None,
                    }
                )
            wait.status("一覧を表示中")
            rows = [create_row(item) for item in items]
            with self.lock:
                self.items = items
                self.keys = [
                    shelf_series.search_key(
                        shelf_series.strip_label(i["entry"]["book"]["title"])
                    )
                    for i in items
                ]
                self.table.rows[:] = rows

        def show(reload):
            error = None
            with util.OpenWaitDialog(self.page, "シリーズ外の本を取得中…") as wait:
                try:
                    if reload or self.items is None:
                        load(wait)
                    with self.lock:
                        update_volumes()
                        update_options()
                        error = apply()
                    if not reload:
                        self.scroll_position.reset()
                except Exception as e:
                    print("シリーズ外の本エラー:", type(e).__name__, e)
                    error = (
                        str(e)
                        if isinstance(e, RuntimeError)
                        else "シリーズ外の本の取得に失敗しました"
                    )
                finally:
                    self.text.focus()
                    self.page.update()
                    if error:
                        util.open_error_dialog(self.page, error)

        self.show = show
        self.refresh = refresh
        self.text = ft.TextField(
            label="書名 or ISBN or ASIN",
            on_change=on_change,
            on_submit=lambda _: show(False),
        )
        self.kind = ft.Dropdown(value=KIND_ALL)
        self.kind_box = ft.Row(col=3)
        update_options()
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                ft.ResponsiveRow(
                    [
                        ft.Column(col=7, controls=[self.text]),
                        self.kind_box,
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
