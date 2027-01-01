import threading
import time

import added_volume_dialog
import added_volumes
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

UNREGISTERED = util.UNREGISTERED
CHUNK = 24
MAX_CANDIDATES = 50
# ブクログの書名を裏で 1 冊ずつ調べるときの間隔(秒)
TITLE_INTERVAL = 1
SEARCHING = "… 見つかったら表に追加します"


class Cancelled(Exception):
    """別のシリーズの検索結果を表示したので、裏の検索をやめる"""


class BooklogSeries(ft.Column):
    def __init__(self, page, driver, shelf, menu):
        super().__init__()
        self.page = page
        self.driver = driver
        self.shelf = shelf
        self.menu = menu
        # 画面に結果を出すたびに増やす。裏の検索が、別の検索の結果を上書きしないため
        self.shown = 0
        self.lock = threading.Lock()
        # 状態を表示しているシリーズの本と、調べた状態
        self.members = []
        self.entry = None
        # 状態を変えるダイアログに出す、題名と、巻数(volumes.find の結果)
        self.title = ""
        self.found = None, False
        # 表示している検索結果の本
        self.books = []
        # そのうち本棚にある本の ASIN。登録状況が分からない本も、あるものとして扱う
        self.owned = set()

    def find_owned(self, books, categories, shelf):
        """未登録の本のうち、同じ巻の別の版が本棚にあるものを {ASIN: 本棚の本} で返す"""
        books = [b for b in books if categories.get(b["asin"]) == UNREGISTERED]
        if not books:
            return {}
        # 保存した本棚が古いと、未登録になった本そのものが残っていることがある
        unregistered = {b["asin"] for b in books}
        shelf = [b for b in shelf if b["asin"] not in unregistered]
        return shelf_series.find_other_editions(books, shelf)

    def on_open(self):
        """タブを開いたときと、状態を変えたときに呼ばれる。変えた状態を反映する"""
        with self.lock:
            self.show_status(self.entry)
            self.page.update()

    def build(self):
        self.table = util.BookTable(
            self.page, ["number", "asin", "title", "volume", "category", "menu"]
        )
        self.summary = ft.Text("検索結果", theme_style=ft.TextThemeStyle.TITLE_LARGE)
        # 裏の検索が続いているかどうかと、その結果を表示する帯
        self.ring = ft.ProgressRing(width=20, height=20, stroke_width=3)
        self.icon = ft.Icon(size=20)
        self.message = ft.Text(expand=True)
        self.banner = ft.Container(
            ft.Row([self.ring, self.icon, self.message], spacing=12),
            padding=12,
            border_radius=8,
            visible=False,
        )
        # シリーズが完結しているかどうかと、その出典
        self.status = ft.Text(theme_style=ft.TextThemeStyle.TITLE_MEDIUM)
        self.pencil = series_edit_dialog.EditButton(lambda _: edit_status())
        self.plus = util.SmallButton(
            ft.Icons.ADD, "見つからない巻を手で加える", lambda _: add_volume()
        )
        # 同じ大きさでは、鉛筆より小さく見える
        self.plus.icon_size = 18
        self.status_box = ft.Row(
            [
                self.status,
                self.pencil,
                self.plus,
            ],
            spacing=4,
            tight=True,
            visible=False,
        )
        self.source = util.SourceLink(
            manga_status.SOURCE_NOTE, manga_status.SOURCE_URL
        )

        self.library = util.SourceLink(series.SOURCE_NOTE, series.SOURCE_URL)
        self.library.visible = True

        def show_status(entry):
            """完結しているかどうかを表示する。entry は manga_status の結果。なければ None"""
            self.entry = entry
            edit = series_edits.find(self.members)
            shown = series_edits.apply_status(entry, edit)
            self.status.value = "状態: " + (shown["status"] if shown else "未確認")
            self.pencil.mark(edit)
            self.status_box.visible = bool(self.members)
            self.source.visible = entry is not None
            if entry:
                # 作品が見つかっていれば、その作品のページを開く
                self.source.url = entry["url"] or manga_status.SOURCE_URL

        def count_volumes():
            """表示しているシリーズの巻数と、別の版かどうかを返す"""
            count, edition = self.found
            count = max(
                count or 0,
                volumes.find_saved(self.members, volumes.load_cache()),
                added_volumes.last(self.members, added_volumes.load()),
            )
            return count, edition

        def edit_status():
            """状態と既刊の巻数を、手動で変えるダイアログを開く"""
            count, edition = count_volumes()
            series_edit_dialog.open_dialog(
                self.page,
                self.title,
                self.members,
                self.entry["status"] if self.entry else "",
                volumes.describe(count, edition, self.entry)[1],
                self.on_open,
            )

        def add_volume():
            """検索で見つからない巻を手で加えるダイアログを開く"""
            members = self.members
            added_volume_dialog.open_dialog(
                self.page,
                self.driver,
                self.title,
                members,
                self.books,
                self.owned,
                lambda: submit(members),
            )

        def remove_volume(asin):
            """手で加えた巻を取り消す"""
            try:
                added_volumes.remove(asin)
            except RuntimeError as e:
                util.open_error_dialog(self.page, str(e))
                return
            submit([a for a in self.members if a != asin])

        def check_status(number, asins, titles, creators):
            """完結しているかどうかを裏で調べて表示する。number は表示した結果の番号"""
            entry = manga_status.find_status(asins, titles, creators)
            with self.lock:
                if self.shown == number:
                    show_status(entry)
                    self.page.update()

        def show_banner(message, icon=None):
            """帯に message を表示する。空なら帯を隠す。icon を渡さなければ検索中とみなす"""
            searching = icon is None
            self.message.value = message
            self.message.weight = ft.FontWeight.BOLD if searching else None
            self.ring.visible = searching
            self.icon.visible = not searching
            self.icon.name = icon
            self.banner.bgcolor = (
                ft.Colors.PRIMARY_CONTAINER
                if searching
                else ft.Colors.SURFACE_CONTAINER_HIGHEST
            )
            self.banner.visible = bool(message)

        def append(book, category):
            items = []
            if book.get("added"):
                items.append(
                    row_menu.create_item(
                        ft.Icons.PLAYLIST_REMOVE,
                        "手で加えた巻を取り消す",
                        lambda: remove_volume(book["asin"]),
                    )
                )
            menu = self.menu.create(
                asin=book["asin"],
                title=book["title"],
                categories=[category],
                items=items,
            )
            row = self.table.create_row({**book, "category": category, "menu": menu})
            if category == UNREGISTERED:
                row.cells[4].content.text.color = ft.Colors.ERROR
            self.table.rows.append(row)

        def load_shelf(wait):
            """本棚の本と、それをシリーズごとにまとめたリストを返す"""
            wait.status("本棚を確認中")
            shelf = self.shelf.load(
                lambda current, total: wait.progress(
                    "冊を読み込みました", current, total
                )
            )
            known = manga_db.find_known([b["asin"] for b in shelf])
            return shelf, shelf_series.group_shelf(shelf, known)

        def use_regular(asin, books, registered, check_registered, same_series):
            """ブクログの書名で限定版などと分かった、持っていない巻を、通常版に替える

            check_registered は、渡した ASIN の本を調べて registered に加える関数。
            """
            titles = {a: b["title"] for a, b in registered.items() if b}
            owned = {
                a for a, b in registered.items() if b and b["category"] != UNREGISTERED
            }
            keep = {asin, *same_series, *owned}
            marked = manga_db.mark_special(books, titles, keep)
            if not marked:
                return books
            others = [o for b in marked for o in b.get("others", [])]
            check_registered([b["asin"] for b in others])
            titles = {a: b["title"] for a, b in registered.items() if b}
            manga_db.mark_special(others, titles, ())
            regular = {
                b["asin"]: next(
                    (o for o in b.get("others", []) if not manga_db.is_special(o)), b
                )
                for b in marked
            }
            books = [regular.get(b["asin"], b) for b in books]
            # データに通常版がなければ、前に国会図書館サーチで見つけたものを使う
            books = manga_db.replace_special(asin, books, None, same_series)
            books = added_volumes.fill(books, keep)
            check_registered([b["asin"] for b in books])
            return books

        def show(books, registered, shelf):
            """検索結果を表にする。registered は get_registered_books の結果"""
            self.books = books
            categories = {a: b["category"] for a, b in registered.items() if b}
            self.owned = {
                b["asin"] for b in books if categories.get(b["asin"]) != UNREGISTERED
            }
            others = self.find_owned(books, categories, shelf)
            owned = 0
            failed = 0
            self.table.rows.clear()
            shown = {b["asin"] for b in books}
            for book in books:
                category = categories.get(book["asin"]) or "エラー"
                # 書名は「書籍情報」と同じブクログのものにする。ブクログになければ元の題名を使う
                found = registered.get(book["asin"])
                title = found and found["title"] or book["title"]
                # 別の版で持っている巻は、持っている本のほうを表示する
                if other := others.get(book["asin"]):
                    if other["asin"] in shown:
                        continue
                    shown.add(other["asin"])
                    book = {**book, "asin": other["asin"]}
                    title = other["title"]
                    category = other["category"]
                failed += category == "エラー"
                owned += category not in (UNREGISTERED, "エラー")
                append({**book, "title": title}, category)
            total = len(self.table.rows)
            self.summary.value = "検索結果 {}冊(登録済み {} / 未登録 {}{})".format(
                total,
                owned,
                total - owned - failed,
                " / エラー {}".format(failed) if failed else "",
            )

        def complete(
            number,
            asin,
            books,
            missing,
            shown,
            registered,
            shelf,
            add_owned,
            same_series,
            group,
            last,
        ):
            """足りない巻を裏で調べ、見つかったら表に加える。number は表示した結果の番号

            ほかのタブの操作とぶつからないよう、ここではブクログの画面(driver)を使わない。
            """

            def update(change):
                with self.lock:
                    if self.shown != number:
                        raise Cancelled
                    change()
                    self.page.update()

            def add_titles(found, latest):
                """最初の表示のあとに見つかった巻の書名を、ブクログのものにする"""
                titles = {}
                for book in found:
                    # 最初の表示で調べた本と、本棚にある本は、書名が分かっている
                    if book["asin"] in registered or latest[book["asin"]]["title"]:
                        continue
                    if self.shown != number:
                        raise Cancelled
                    if titles:
                        time.sleep(TITLE_INTERVAL)
                    try:
                        titles[book["asin"]] = util.fetch_title(book["asin"])
                    except Exception as e:
                        # 元の書名のまま表示できるので、続けて問い合わせずにやめる
                        print("書名を調べられませんでした:", type(e).__name__, e)
                        break
                if any(titles.values()):
                    named = latest | {
                        a: {**latest[a], "title": t} for a, t in titles.items()
                    }
                    update(lambda: show(found, named, shelf))

            asked = False

            def status(message):
                nonlocal asked
                asked = True
                update(lambda: show_banner(message + SEARCHING))

            try:
                try:
                    found, note = manga_db.complete_series(
                        asin, books, missing, status, add_owned, same_series, last
                    )
                except Cancelled:
                    raise
                except Exception as e:
                    print("足りない巻の検索エラー:", type(e).__name__, e)
                    found, note = shown, "足りない巻は調べられませんでした"
                else:
                    # 「シリーズ一覧」にも、見つかった巻数を表示できるようにする
                    volumes.save(
                        same_series + [b["asin"] for b in found],
                        volumes.count(added_volumes.drop(found), group),
                        complete=not note,
                    )
                # 国会図書館サーチでも見つからない本は、本棚の本だけを表示する
                found = found or shown
                owned = {b["asin"]: b for b in shelf}
                unregistered = {"title": "", "category": UNREGISTERED}
                latest = {
                    b["asin"]: owned.get(b["asin"], unregistered) for b in found
                } | registered

                replaced = sum(
                    manga_db.is_special(b) and b not in found for b in shown
                )

                def finish():
                    before = len(self.table.rows)
                    show(found, latest, shelf)
                    added = len(self.table.rows) - before
                    # 問い合わせていなければすぐに終わるので、検索したことは知らせない
                    if not asked:
                        show_banner(note or "", ft.Icons.INFO_OUTLINE)
                        return
                    messages = ["検索が終わりました。"]
                    if added > 0:
                        messages.append("新しく{}冊が見つかりました。".format(added))
                    if replaced > 0:
                        messages.append(
                            "特装版だった{}冊を通常版に替えました。".format(replaced)
                        )
                    if not added and not replaced and not note:
                        messages.append("追加で見つかった巻はありません。")
                    if note:
                        messages.append(note)
                    show_banner(
                        "".join(messages),
                        ft.Icons.INFO_OUTLINE if note else ft.Icons.CHECK_CIRCLE_OUTLINE,
                    )

                update(finish)
                add_titles(found, latest)
            except Cancelled:
                pass

        def submit(asins=None):
            candidates = search(asins)
            if candidates:
                choose(candidates)

        def search(asins):
            """検索結果を表示する。シリーズの候補が複数あるときは、表示せずに候補を返す

            asins は調べるシリーズの本。None なら入力欄の内容で検索する。
            """
            error = None
            job = None
            check = None
            with util.OpenWaitDialog(self.page, "シリーズ検索中…") as wait:
                try:
                    if asins:
                        asin = manga_db.choose_known(asins, wait.status)
                    else:
                        asin, name = util.parse_query(self.text.value)
                        # 手で加えた巻はデータにないので、同じシリーズの本で調べる
                        if asin and (others := added_volumes.find_series(asin)):
                            asin = manga_db.choose_known(others, wait.status)
                    if not asin:
                        if not series.normalize(name):
                            if name:
                                error = "書名か ISBN、ASIN を入力してください"
                            return
                        candidates = shelf_series.add_shelf_candidates(
                            name,
                            manga_db.find_candidates(name, wait.status),
                            load_shelf(wait)[1],
                            lambda asins: manga_db.choose_known(asins, wait.status),
                        )
                        if not candidates:
                            wait.status("国会図書館サーチで書名を検索中")
                            candidates = series.find_candidates(name)
                        if not candidates:
                            error = "「{}」が見つかりませんでした".format(name)
                            return
                        if len(candidates) > 1:
                            return candidates
                        asin = candidates[0][0]["asin"]
                    shelf, groups = load_shelf(wait)
                    shelf_asins = {b["asin"] for b in shelf}
                    # 持っている巻と同じ版の本を選べるようにする
                    same_series = shelf_series.find_owned(asin, groups)
                    # データからほかの巻が見つからなければ、持っている別の巻で調べる
                    asin = manga_db.choose_linked(asin, same_series, wait.status)

                    # 持っている本がデータになくても、検索結果に出るようにする
                    def add_owned(books):
                        return added_volumes.fill(
                            shelf_series.add_owned(asin, books, groups, shelf_asins),
                            {asin, *same_series, *shelf_asins},
                        )

                    local, missing = manga_db.find_local_series(
                        asin, wait.status, add_owned, same_series
                    )
                    # データにないシリーズでも、持っている本は先に表示する
                    books, note = local or add_owned([]), None
                    background = bool(books)
                    if not background:
                        books, note = manga_db.complete_series(
                            asin, [], [], wait.status, add_owned, same_series
                        )
                    if not books:
                        error = "本が見つかりませんでした"
                        return
                    registered = {}

                    def check_registered(asins):
                        asins = [a for a in asins if a not in registered]
                        for i in range(0, len(asins), CHUNK):
                            wait.progress("冊の登録状況を確認しました", i, len(asins))
                            registered.update(
                                util.get_registered_books(
                                    self.driver, asins[i : i + CHUNK]
                                )
                            )

                    check_registered([b["asin"] for b in books])
                    books = use_regular(
                        asin, books, registered, check_registered, same_series
                    )
                    if background:
                        local = local and books
                    asins = [b["asin"] for b in books]
                    group = shelf_series.find_group(asin, books, groups)
                    if group:
                        # 「シリーズ一覧」と同じ題名と巻数にする
                        title = shelf_series.choose_title([e["name"] for e in group])
                        counted = volumes.find(group, shelf_asins)
                    else:
                        title = books[0]["title"]
                        counted = volumes.count(books, []), False
                    with self.lock:
                        self.shown += 1
                        number = self.shown
                        show(books, registered, shelf)
                        self.scroll_position.reset()
                        show_banner(note or "", ft.Icons.INFO_OUTLINE)
                        # 前に調べた結果があれば、古くても先に表示しておく
                        self.members = members = same_series + asins
                        self.title, self.found = title, counted
                        show_status(manga_status.find_saved(members))
                        last = volumes.find_last(
                            *count_volumes(),
                            self.entry,
                            series_edits.find(members),
                            volumes.find_saved(members, volumes.load_cache()),
                        )
                    check = (
                        number,
                        members,
                        *shelf_series.describe_series(added_volumes.drop(books), group),
                    )
                    if background:
                        job = (
                            number,
                            asin,
                            local,
                            missing,
                            books,
                            registered,
                            shelf,
                            add_owned,
                            same_series,
                            group,
                            last,
                        )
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
            if check:
                threading.Thread(target=check_status, args=check, daemon=True).start()
            if job:
                # 国会図書館サーチは返事に時間がかかるので、待たずに結果を見せる
                threading.Thread(target=complete, args=job, daemon=True).start()

        def choose(candidates):
            """書名に合うシリーズが複数あるときに、どれを調べるか選んでもらう"""

            def select(asin):
                self.page.close(dialog)
                submit([asin])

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

        self.search_books = submit
        self.show_status = show_status
        self.text = ft.TextField(
            label="書名 or ISBN or ASIN", on_submit=lambda _: submit()
        )
        scroller = util.ScrollColumn(ft.SelectionArea(self.table))
        self.scroll_position = util.ScrollPosition(scroller)
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                self.text,
                ft.Divider(),
                ft.Row(
                    [self.summary, self.status_box],
                    spacing=16,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.banner,
                scroller,
                ft.Row(
                    [self.library, self.source],
                    alignment=ft.MainAxisAlignment.END,
                    spacing=0,
                ),
            ]
        )
