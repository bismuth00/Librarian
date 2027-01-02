import threading
import time
from collections import Counter

import book_volumes
import flet as ft
import manga_db
import manga_status
import row_menu
import series
import series_edit_dialog
import series_edits
import shelf_series
import util
import volumes

# 状態で絞り込む欄の選択肢。シリーズの状態が空文字のものは、まだ調べていない
STATUS_ALL = "all"
STATUS_NONE = "none"
STATUS_EDITED = "edited"
# 状態を続けて何シリーズ調べられなければ、つながらないとみなしてやめるか
MAX_FAILURES = 3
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
            "出版されている巻数です。「〜30」は30巻まで確認できたもので、さらに出るかもしれません。\n"
            "完結か未完で終わったシリーズには、「〜」を付けません。\n"
            "チェックは、その巻まですべて持っている印です"
        )
        self.table.labels[4].tooltip = (
            "「更新」を押すと、未確認のシリーズをまとめて調べます。シリーズ検索をしたときにも調べます。\n"
            "行の右端のメニューで、既刊と一緒に変えられます"
        )
        self.source = util.SourceLink(
            "状態と巻数の一部の出典: " + manga_status.SOURCE, manga_status.SOURCE_URL
        )
        self.banner = util.Banner()
        self.scroll_position = util.ScrollPosition(self.table.view)
        self.summary = ft.Text("シリーズ一覧", theme_style=ft.TextThemeStyle.TITLE_LARGE)

        def create_row(item):
            names = [name for name, _ in item["categories"]]
            # いくつかのカテゴリに分かれているときだけ、それぞれの冊数を付ける
            if len(names) > 1:
                names = ["{} ({})".format(*c) for c in item["categories"]]
            # 作品のページが分かっているときだけ表示する
            item["link"] = row_menu.create_item(
                ft.Icons.OPEN_IN_NEW,
                "作品のページを見る",
                lambda: self.page.launch_url(item["link"].data),
            )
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
                        title_label="シリーズ名",
                        author="、".join(shelf_series.list_authors([], item["group"])),
                        categories=[name for name, _ in item["categories"]],
                        asins=item["asins"],
                        items=[
                            row_menu.create_item(
                                ft.Icons.EDIT,
                                "状態と既刊を変える",
                                lambda: edit_series(item),
                            ),
                            item["link"],
                        ],
                    ),
                }
            )
            cells[5].content.text.tooltip = "\n".join(names)
            # 出版されている巻数。すべて持っていれば、横に印を付ける
            cells[3].content = ft.Row(
                [
                    ft.Text(width=40),
                    ft.Icon(ft.Icons.CHECK_CIRCLE, size=18, color=ft.Colors.GREEN),
                ],
                spacing=4,
                width=cells[3].content.width,
            )
            return util.BookListRow(cells, self.table)

        def edit_series(item):
            """状態と既刊の巻数を、手動で変えるダイアログを開く"""
            series_edit_dialog.open_dialog(
                self.page, item["title"], item["asins"], *item["auto"], refresh
            )

        def status_of(row):
            return row.cells[4].content.value or STATUS_NONE

        def has_status(item, row, status):
            return item["edited"] if status == STATUS_EDITED else status_of(row) == status

        def update_options():
            """状態で絞り込む欄の選択肢に付けた、シリーズの数を更新する"""
            shown = [
                (item, row)
                for item, row in zip(self.series or [], self.table.rows)
                if not item["single"]
            ]
            counts = Counter(status_of(row) for _, row in shown)
            options = [(STATUS_ALL, "すべて", len(shown))]
            options += [(s, s, counts[s]) for s in manga_status.ALL_STATUSES]
            options.append((STATUS_NONE, STATUS_LABELS[STATUS_NONE], counts[STATUS_NONE]))
            edited = sum(item["edited"] for item, _ in shown)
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
            if narrow:
                util.shrink_dropdown(self.status)
                self.status.text_size = 12
                self.status.content_padding = ft.padding.only(left=8)
            self.status_box.controls = [self.status]

        def update_statuses(only=None):
            """保存した状態と巻数、手動で変えた内容を一覧に反映する

            only を渡すと、そのシリーズの行だけに反映し、絞り込む欄の数は変えない。
            """
            loaded = volumes.load_saved()
            with self.lock:
                for item, row in zip(self.series, self.table.rows):
                    if only is not None and item is not only:
                        continue
                    *found, entry, edit = volumes.collect(item, loaded)
                    item["single"] = volumes.is_single(item, *found, entry, edit)
                    item["edited"] = edit is not None
                    item["auto"] = (
                        entry["status"] if entry else "",
                        volumes.describe(*found, entry)[1],
                    )
                    shown = series_edits.apply_status(entry, edit)
                    text, mark = row.cells[3].content.controls
                    count, text.value = volumes.describe(*found, entry, edit)
                    mark.visible = volumes.owns_all(item["group"], count)
                    mark.tooltip = "{}巻まですべて持っています".format(count)
                    text = row.cells[4].content.text
                    text.value = shown["status"] if shown else ""
                    text.tooltip = "手動で変更しています" if edit else None
                    item["link"].data = entry["url"] if entry else ""
                    item["link"].visible = bool(item["link"].data)
                    # 状態を 1 つでも表示しているときは、出典を示す
                    self.source.visible = self.source.visible or bool(entry)
                # 欄を作り直すと、開いている選択肢が閉じてしまう
                if only is None:
                    update_options()
                self.page.update()

        def refresh():
            """タブを開き直したときに、その間のシリーズ検索の結果を反映する"""
            singles = [item["single"] for item in self.series]
            update_statuses()
            with self.lock:
                # 状態が変わったシリーズや、単巻になった本があるかもしれないので、絞り込みをやり直す
                changed = singles != [item["single"] for item in self.series]
                if changed or self.status.value != STATUS_ALL:
                    apply()
                    self.page.update()

        def lookup_volumes(found, shelf_asins):
            """書名に巻のない本の巻を裏で調べ、分かったら一覧に反映する"""
            unknown = [
                e["book"]["asin"]
                for item in found
                for e in item["group"]
                if e["number"] is None and not item["single"]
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
                refresh()

        def check_statuses(found, shelf_asins):
            """状態が未確認のシリーズを裏で順に調べ、分かったものから一覧に反映する

            1 シリーズごとに保存するので、途中で終わっても、次は残りだけを調べる。
            """

            def show_banner(message, icon=None):
                """帯に表示する。「更新」で読み込み直していたら、何もせずに False を返す"""
                with self.lock:
                    if self.series is not found:
                        return False
                    self.banner.show(message, icon)
                    # 画面全体の更新は、行の数が多くて重い
                    self.banner.update()
                    return True

            with self.lock:
                if self.series is not found:
                    return
                unknown = [
                    item
                    for item, row in zip(found, self.table.rows)
                    if status_of(row) == STATUS_NONE and not item["single"]
                ]
            checked = 0
            failures = 0  # 続けて調べられなかった数
            for i, item in enumerate(unknown):
                if not show_banner(
                    "未確認の状態を調べています({} / {}シリーズ)".format(i, len(unknown))
                ):
                    break
                try:
                    books = volumes.find_books(item["group"], shelf_asins)
                    # データになく、本棚から加えた本(作者が空)の題名は、巻やレーベルが付いている
                    named = [b for b in books if b["creator"]]
                    entry = manga_status.find_status(
                        item["asins"] + [b["asin"] for b in books],
                        *shelf_series.describe_series(named, item["group"]),
                        sync=False,
                    )
                except Exception as e:
                    print("状態の確認エラー:", type(e).__name__, e)
                    entry = None
                if entry:
                    checked += 1
                    failures = 0
                    if self.series is found:
                        update_statuses(item)
                else:
                    failures += 1
                    if failures == MAX_FAILURES:
                        break
                # 続けて調べると、シリーズ検索の問い合わせが割り込めない
                time.sleep(0.1)
            if checked:
                manga_status.store.start_sync()
            if not unknown:
                show_banner("")
                return
            message = "{}シリーズの状態を調べました".format(checked)
            icon = ft.Icons.CHECK
            if checked < len(unknown):
                message += "。残りの{}シリーズは調べられませんでした。時間をおいて「更新」を押してください".format(
                    len(unknown) - checked
                )
                icon = ft.Icons.INFO_OUTLINE
            if show_banner(message, icon):
                refresh()

        def search(asin, name):
            """シリーズ名の一部か、シリーズに含まれる本で絞り込む"""
            if asin:
                matches = [asin in s["asins"] for s in self.series]
            else:
                matches = shelf_series.match_keys(name, self.keys)
            return [m and not s["single"] for m, s in zip(matches, self.series)]

        def apply():
            """入力欄と状態の欄の内容で一覧を絞り込む。見つからなければ、その理由を返す"""
            error = None
            query = self.text.value
            matches = [False] * len(self.series)
            searched = ""
            title = "シリーズ一覧"
            status = self.status.value
            try:
                asin, name = util.parse_query(query)
                if name and not series.normalize(name):
                    error = "シリーズ名か ISBN、ASIN を入力してください"
                elif asin or name:
                    matches = search(asin, name)
                    searched = "「{}」".format(asin or name)
                    if not any(matches):
                        error = searched + "のシリーズが見つかりませんでした"
                else:
                    matches = [not s["single"] for s in self.series]
            except RuntimeError as e:
                error = str(e)
            if status != STATUS_ALL:
                found = any(matches)
                matches = [
                    match and has_status(item, row, status)
                    for match, item, row in zip(matches, self.series, self.table.rows)
                ]
                label = STATUS_LABELS.get(status, status)
                title = label + " 一覧"
                if found and searched and not any(matches):
                    error = "{}と状態「{}」のシリーズが見つかりませんでした".format(
                        searched, label
                    )
            self.table.show_rows(matches)
            self.summary.value = error or "{} {}シリーズ{}冊{}".format(
                title,
                sum(matches),
                sum(s["count"] for s, match in zip(self.series, matches) if match),
                "({}で絞り込み)".format(searched) if searched else "",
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
            check = None
            with util.OpenWaitDialog(self.page, "シリーズ一覧取得中…") as wait:
                try:
                    if reload or self.series is None:
                        wait.status("本棚を確認中")
                        books = self.shelf.load(
                            lambda current, total: wait.progress(
                                "冊を読み込みました", current, total
                            )
                        )
                        known = manga_db.find_known([b["asin"] for b in books])
                        wait.status("出版されている巻数を確認中")
                        # あとで単巻になったり戻ったりするので、単巻も入れておき、表示だけを省く
                        found = volumes.group_shelf(books, known)
                        shelf_asins = {b["asin"] for b in books}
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
                        if reload:
                            check = found, shelf_asins
                    update_statuses()
                    with self.lock:
                        if self.requested:
                            fill_requested()
                        error = apply()
                    if not reload:
                        self.scroll_position.reset()
                except Exception as e:
                    print("シリーズ一覧エラー:", type(e).__name__, e)
                    error = (
                        str(e)
                        if isinstance(e, RuntimeError)
                        else "シリーズ一覧の取得に失敗しました"
                    )
                finally:
                    self.text.focus()
                    self.page.update()
                    if error:
                        util.open_error_dialog(self.page, error)
            if check:
                threading.Thread(target=check_statuses, args=check, daemon=True).start()

        self.show = show
        self.refresh = refresh
        # 狭い画面では、入力欄と状態の欄を 1 行に収め、更新は見出しの右端に置く
        narrow = util.is_narrow(self.page.width)
        self.text = util.InputField(
            label="シリーズ名 or ISBN" if narrow else "シリーズ名 or ISBN or ASIN",
            on_change=on_change,
            on_submit=lambda _: show(False),
        )
        self.status = ft.Dropdown(value=STATUS_ALL)
        self.status_box = ft.Row(width=158 if narrow else 184)
        update_options()
        self.text.expand = True
        if narrow:
            button = ft.IconButton(
                ft.Icons.REFRESH, tooltip="更新", width=36, height=36, padding=0
            )
            # ボタンと並べても、絞り込んだときの見出しが 1 行に収まる大きさ
            self.summary.size = 20
            self.summary.expand = True
            header = ft.Row([self.text, self.status_box], spacing=6)
            summary = ft.Row([self.summary, button], spacing=0)
        else:
            button = ft.FilledButton("更新", icon=ft.Icons.REFRESH)
            header = ft.Row([self.text, self.status_box, button])
            summary = self.summary
        button.on_click = lambda _: show(True)
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                header,
                ft.Divider(),
                summary,
                self.banner,
                self.table,
                self.source,
            ]
        )
