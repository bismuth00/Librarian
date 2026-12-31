import re
import threading
from collections import Counter

import book_volumes
import flet as ft
import manga_db
import manga_status
import series
import series_edits
import shelf_series
import util
import volumes

# 状態で絞り込む欄の選択肢。シリーズの状態が空文字のものは、まだ調べていない
STATUS_ALL = "all"
STATUS_NONE = "none"
STATUS_EDITED = "edited"
STATUS_LABELS = {STATUS_NONE: "未確認", STATUS_EDITED: "手動で変更"}


class BooklogSeriesList(ft.Column):
    def __init__(self, page, shelf, menu):
        super().__init__()
        self.page = page
        self.shelf = shelf
        self.menu = menu
        self.series = None
        self.applied = None  # 一覧に反映してある、入力欄と状態の欄の内容
        self.lock = threading.Lock()
        self.requested = None  # 次にタブを開いたときに絞り込む本の (ASIN, 書名)

    def request_search(self, asin, title):
        """次にタブを開いたときに、本のシリーズに絞り込む"""
        self.requested = asin, title

    def on_open(self):
        """タブを開いたときに呼ばれる。まだ読み込んでいなければ、一覧を表示する"""
        if self.series is None or self.requested:
            self.show(False)
        else:
            self.refresh()

    def build(self):
        self.table = util.BookList(
            self.page,
            ["number", "title", "count", "volumes", "status", "categories", "menu"],
        )
        self.table.labels[1].value = "シリーズ名"
        self.table.labels[3].tooltip = (
            "出版されている巻数です。「〜30」は30巻まで確認できたもので、さらに出ているかもしれません。\n"
            "チェックは、その巻まですべて持っている印です"
        )
        self.table.labels[4].tooltip = (
            "シリーズ検索をしたシリーズだけに表示します。鉛筆のボタンで、既刊と一緒に変えられます"
        )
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
                    "menu": self.menu.create(
                        title=item["title"],
                        categories=[name for name, _ in item["categories"]],
                        asins=item["asins"],
                    ),
                }
            )
            cells[5].content.tooltip = "\n".join(names)
            # 出版されている巻数。すべて持っていれば、横に印を付ける
            cells[3].content = ft.Row(
                [
                    ft.Text(width=40),
                    ft.Icon(ft.Icons.CHECK_CIRCLE, size=18, color=ft.Colors.GREEN),
                ],
                spacing=4,
                width=cells[3].content.width,
            )
            # 完結しているかどうか。手動で変えるボタンと、出典のページを開くボタンを付ける
            cells[4].content = ft.Row(
                [
                    ft.Text(width=44),
                    util.SmallButton(ft.Icons.EDIT, None, lambda _: edit_series(item)),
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

        def edit_series(item):
            """状態と既刊の巻数を、手動で変えるダイアログを開く"""
            edit = series_edits.find(item["asins"]) or {"status": "", "volumes": 0}
            auto_status, auto_volumes = item["auto"]
            status = ft.Dropdown(
                label="状態",
                value=edit["status"] or STATUS_ALL,
                options=[
                    ft.DropdownOption(
                        key=STATUS_ALL, text="自動 ({})".format(auto_status or "未確認")
                    ),
                    *(ft.DropdownOption(key=s, text=s) for s in manga_status.ALL_STATUSES),
                ],
                width=320,
            )
            count = ft.TextField(
                label="既刊の巻数",
                value=str(edit["volumes"] or ""),
                helper_text="空欄なら自動 ({})".format(auto_volumes or "不明"),
                input_filter=ft.NumbersOnlyInputFilter(),
                max_length=3,
                counter_text=" ",
                width=320,
                on_submit=lambda _: save(status.value, count.value),
            )

            def save(new_status, new_count):
                # 自動は、状態を指定していないものとして保存する
                if new_status == STATUS_ALL:
                    new_status = ""
                try:
                    series_edits.save(item["asins"], new_status, int(new_count or 0))
                except RuntimeError as e:
                    self.page.close(dialog)
                    util.open_error_dialog(self.page, str(e))
                    return
                self.page.close(dialog)
                refresh()

            dialog = ft.AlertDialog(
                modal=True,
                title=ft.Text(item["title"]),
                content=ft.Column([status, count], spacing=20, tight=True, width=320),
                actions=[
                    ft.TextButton(
                        "自動に戻す",
                        on_click=lambda _: save("", ""),
                        disabled=not (edit["status"] or edit["volumes"]),
                    ),
                    ft.TextButton("キャンセル", on_click=lambda _: self.page.close(dialog)),
                    ft.FilledButton("保存", on_click=lambda _: save(status.value, count.value)),
                ],
            )
            self.page.open(dialog)

        def status_of(row):
            return row.cells[4].content.controls[0].value or STATUS_NONE

        def has_status(item, row, status):
            return item["edited"] if status == STATUS_EDITED else status_of(row) == status

        def update_options():
            """状態で絞り込む欄の選択肢に付けた、シリーズの数を更新する"""
            counts = Counter(status_of(row) for row in self.table.rows)
            options = [(STATUS_ALL, "すべて", len(self.table.rows))]
            options += [(s, s, counts[s]) for s in manga_status.ALL_STATUSES]
            options.append((STATUS_NONE, STATUS_LABELS[STATUS_NONE], counts[STATUS_NONE]))
            edited = sum(item["edited"] for item in self.series or [])
            options.append((STATUS_EDITED, STATUS_LABELS[STATUS_EDITED], edited))
            texts = {key: "{} ({})".format(text, count) for key, text, count in options}
            if texts == self.status.data:
                return
            # 選択肢だけを変えても、選んである項目の表示は古いままなので、欄ごと作り直す
            self.status = ft.Dropdown(
                label="状態",
                value=self.status.value,
                options=[ft.DropdownOption(key=k, text=t) for k, t in texts.items()],
                on_change=on_change,
                expand=True,
                data=texts,
            )
            self.status_box.controls = [self.status]

        def update_statuses():
            """シリーズ検索のときに保存した状態と巻数、手動で変えた内容を一覧に反映する"""
            cache = manga_status.load_cache()
            saved = volumes.load_cache()
            edits = series_edits.load()
            with self.lock:
                for item, row in zip(self.series, self.table.rows):
                    entry = manga_status.find_saved(item["asins"], cache)
                    edit = series_edits.find(item["asins"], edits)
                    found = (
                        max(item["volumes"] or 0, volumes.find_saved(item["asins"], saved)),
                        item["edition"],
                    )
                    item["edited"] = edit is not None
                    item["auto"] = (
                        entry["status"] if entry else "",
                        volumes.describe(*found, entry)[1],
                    )
                    shown = series_edits.apply_status(entry, edit)
                    text, mark = row.cells[3].content.controls
                    count, text.value = volumes.describe(
                        *found, shown, edit["volumes"] if edit else 0
                    )
                    mark.visible = volumes.owns_all(item["group"], count)
                    mark.tooltip = "{}巻まですべて持っています".format(count)
                    text, pencil, link = row.cells[4].content.controls
                    text.value = shown["status"] if shown else ""
                    pencil.icon_color = ft.Colors.PRIMARY if edit else ft.Colors.OUTLINE
                    pencil.tooltip = "状態と既刊を変える" + (
                        "(手動で変更しています)" if edit else ""
                    )
                    link.data = entry["url"] if entry else ""
                    link.visible = bool(link.data)
                    # 状態を 1 つでも表示しているときは、出典を示す
                    self.source.visible = self.source.visible or bool(entry)
                update_options()
                self.page.update()

        def refresh():
            """タブを開き直したときに、その間のシリーズ検索の結果を反映する"""
            update_statuses()
            with self.lock:
                # 状態が変わったシリーズがあるかもしれないので、絞り込みをやり直す
                if self.status.value != STATUS_ALL:
                    apply()
                    self.page.update()

        def lookup_volumes(found, shelf_asins):
            """書名に巻のない本の巻を裏で調べ、分かったら一覧に反映する"""
            unknown = [
                e["book"]["asin"]
                for item in found
                for e in item["group"]
                if e["number"] is None
            ]
            if not unknown:
                return
            book_volumes.lookup(unknown)
            filled = False
            for item in found:
                if book_volumes.fill(item["group"]):
                    item["volumes"], item["edition"] = volumes.find(
                        item["group"], shelf_asins
                    )
                    filled = True
            # 調べている間に「更新」で読み込み直していたら、新しい一覧のほうに任せる
            if filled and self.series is found:
                update_statuses()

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
            """入力欄と状態の欄の内容で一覧を絞り込む。見つからなければ、その理由を返す"""
            error = None
            query = self.text.value
            matches = [False] * len(self.series)
            conditions = []
            status = self.status.value
            try:
                asin, name = util.parse_query(query)
                if name and not series.normalize(name):
                    error = "シリーズ名か ISBN、ASIN を入力してください"
                elif asin or name:
                    matches = search(asin, name)
                    conditions.append("「{}」".format(asin or name))
                    if not any(matches):
                        error = "「{}」のシリーズが見つかりませんでした".format(
                            asin or name
                        )
                else:
                    matches = [True] * len(self.series)
            except RuntimeError as e:
                error = str(e)
            if status != STATUS_ALL:
                found = any(matches)
                matches = [
                    match and has_status(item, row, status)
                    for match, item, row in zip(matches, self.series, self.table.rows)
                ]
                label = STATUS_LABELS.get(status, status)
                conditions.append("状態「{}」".format(label))
                if found and conditions[1:] and not any(matches):
                    error = "{}のシリーズが見つかりませんでした".format("と".join(conditions))
            self.table.show_rows(matches)
            self.summary.value = error or "シリーズ一覧 {}シリーズ {}冊{}".format(
                sum(matches),
                sum(s["count"] for s, match in zip(self.series, matches) if match),
                "({}で絞り込み)".format("と".join(conditions)) if conditions else "",
            )
            if self.shelf.missing:
                self.summary.value += " ※本棚の{}冊を読み込めませんでした".format(
                    self.shelf.missing
                )
            self.applied = query, status
            return error

        def fill_requested():
            """ほかの一覧のメニューから検索するときに、その本を入力欄に入れる"""
            asin, title = self.requested
            self.requested = None
            # 持っていない本は、同じシリーズの本を持っているかもしれないので、書名で探す
            if not util.verify_asin(asin) or not any(search(asin, None)):
                asin = shelf_series.split_title(title)[0]
            self.text.value = asin
            self.status.value = STATUS_ALL

        def on_change(_):
            # 速く打つと処理が重なるので、順番を待ってから、そのときの内容を 1 回だけ反映する
            with self.lock:
                current = self.text.value, self.status.value
                if self.series is None or current == self.applied:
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
                        threading.Thread(
                            target=lookup_volumes, args=(found, shelf_asins), daemon=True
                        ).start()
                    update_statuses()
                    with self.lock:
                        if self.requested:
                            fill_requested()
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
        self.refresh = refresh
        self.text = ft.TextField(
            label="シリーズ名 or ISBN or ASIN",
            on_change=on_change,
            on_submit=lambda _: show(False),
        )
        self.status = ft.Dropdown(value=STATUS_ALL)
        self.status_box = ft.Row(col=2)
        update_options()
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                ft.ResponsiveRow(
                    [
                        ft.Column(col=8, controls=[self.text]),
                        self.status_box,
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
