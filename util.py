import html
import threading
import time
import re
import os
import json
import unicodedata
import requests
from returns.result import Failure, Success
from selenium.webdriver.common.by import By
from selenium.webdriver.support.select import Select
import flet as ft

UNREGISTERED = "未登録"
ITEM_URL = "https://booklog.jp/item/1/"
HEADERS = {"User-Agent": "Librarian/1.0 (+https://github.com/bismuth00/Librarian)"}
STATE_UNKNOWN_KEY = "unknown"
STATE_UNKNOWN_VALUE = "所在不明"
STATE_CHECKED_KEY = "checked"
STATE_CHECKED_VALUE = "確認済み"
STATE_MOVE_KEY = "move"
STATE_MOVE_VALUE = "場所移動"
STATE_KEEP_KEY = "keep"
STATE_KEEP_VALUE = "変更しない"
STATE_DICT = {
    STATE_UNKNOWN_KEY: STATE_UNKNOWN_VALUE,
    STATE_CHECKED_KEY: STATE_CHECKED_VALUE,
}
# 棚卸中に見つかった、別のカテゴリの本の状態
MOVED_STATE_DICT = {
    STATE_MOVE_KEY: STATE_MOVE_VALUE,
    STATE_KEEP_KEY: STATE_KEEP_VALUE,
}

# ブクログのブラウザは 1 つなので、いくつかの画面を開いていても、処理は 1 つずつ行う
work_lock = threading.RLock()
WAIT_SECONDS = 0.3  # ほかの画面の処理を、これより長く待つなら知らせる

NARROW_PADDING = 8
NARROW_WIDTH = 700  # 幅がこれより狭ければ、スマートフォン向けに並べる

LOGIN_SECONDS = 10  # 自動でのログインがこの秒数で終わらなければ、ブラウザを表示する


def is_narrow(width):
    return width < NARROW_WIDTH


def create_tab(page, text, icon, content):
    """狭い画面では、一覧を広く使えるように、アイコンを省いて高さを抑える"""
    return ft.Tab(
        text=text, icon=None if is_narrow(page.width) else icon, content=content
    )


def shrink_dropdown(dropdown):
    """狭い画面で、ほかの部品と並べても選んだ項目が読めるように、文字と余白を小さくする"""
    dropdown.text_size = 12
    dropdown.content_padding = ft.padding.only(left=8)
    dropdown.expand = True


def create_narrow_dropdown(label, value, options):
    """狭い画面で、ボタンなどと何個も並べる選択の欄。options は (key, 文字) のリスト

    ft.Dropdown は矢印だけで 56px を使うので、矢印の小さい DropdownM2 にする。
    """
    return ft.DropdownM2(
        label=label,
        value=value,
        options=[
            ft.dropdownm2.Option(
                key=key,
                content=ft.Text(
                    text, size=12, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS
                ),
            )
            for key, text in options
        ],
        select_icon_size=18,
        content_padding=ft.padding.only(left=6, top=16, right=2, bottom=16),
        expand=True,
    )


def create_small_button(text, on_click):
    """狭い画面で、入力欄や見出しの横に並べるボタン"""
    return ft.FilledButton(
        text,
        height=36,
        style=ft.ButtonStyle(padding=ft.padding.symmetric(horizontal=10)),
        on_click=on_click,
    )


def create_heading(page, text, **kwargs):
    """各タブの一覧の見出し。狭い画面では、件数を付けても 1 行に収まる大きさにする"""
    return ft.Text(
        text,
        theme_style=ft.TextThemeStyle.TITLE_LARGE,
        size=20 if is_narrow(page.width) else None,
        **kwargs,
    )


def add_refresh_button(page, heading, on_click):
    """見出しの右に「更新」のアイコンを置いた行を作る。狭い画面では、右端にそろえる"""
    heading.expand = True
    heading.expand_loose = not is_narrow(page.width)
    button = ft.IconButton(
        ft.Icons.REFRESH,
        tooltip="更新",
        width=36,
        height=36,
        padding=0,
        on_click=on_click,
    )
    return ft.Row([heading, button], spacing=0 if is_narrow(page.width) else 8)


class InputField(ft.TextField):
    """各タブの入力欄"""

    def focus(self):
        # スマートフォンでは、選ぶだけでキーボードが出て、画面の半分が隠れてしまう
        if self.page and self.page.web and self.page.platform in (
            ft.PagePlatform.ANDROID,
            ft.PagePlatform.IOS,
        ):
            return
        super().focus()


def login_booklog(config, browser, wait):
    driver = browser.driver

    # 未ログインだとログイン画面に転送されるページで、ログイン状態を判定する
    home_url = "https://booklog.jp/home"
    login_url = "https://booklog.jp/login"

    # 前からのブラウザなら、もうログインしている。起動したばかりならログイン画面になる
    driver.get(home_url)
    logged_in = not driver.current_url.startswith(login_url)
    if not logged_in and os.path.exists("cookies.json"):
        with open("cookies.json", "r", encoding="utf-8") as f:
            cookies = json.load(f)
            for cookie in cookies:
                driver.add_cookie(cookie)
        driver.get(home_url)
        logged_in = not driver.current_url.startswith(login_url)

    if not logged_in:
        # 期限切れのクッキーが残っていると邪魔になるので消してからログインし直す
        driver.delete_all_cookies()
        driver.get(login_url)

        e = driver.find_element(By.ID, "account")
        e.clear()
        e.send_keys(config["username"])
        time.sleep(0.1)
        e = driver.find_element(By.ID, "password")
        e.clear()
        e.send_keys(config["password"])
        time.sleep(1)

        # フォームを送信
        button = driver.find_element(By.ID, "login_submit_button")
        driver.execute_script("arguments[0].click();", button)
        time.sleep(0.1)
        button.click()  # <- これだけだと不正検知に引っ掛かるので上の行でイベントを発火させる

        limit = time.monotonic() + LOGIN_SECONDS
        shown = False
        while driver.current_url.startswith(login_url):
            if not shown and time.monotonic() > limit:
                # 追加の確認などで自動では進めないときは、手で操作してもらう
                shown = True
                browser.show()
                wait.status("PC に表示されたブラウザで、ブクログにログインしてください")
            time.sleep(1)
        if shown:
            browser.hide()
            wait.status("ブクログにログイン中")

        driver.get("https://booklog.jp/users/{}".format(config["username"]))
        with open("cookies.json", "w", encoding="utf-8") as f:
            json.dump(driver.get_cookies(), f, ensure_ascii=False, indent=2)


def verify_asin(asin):
    return True if re.match(r"^[0-9]{9}[0-9X]$", asin) else False


def process_text(func, text, wait=None):
    def process_line(line):
        i = line.split("\t")[0]
        if i.startswith("https://"):
            i = i.split("/")[-1]
        elif re.match(r"^[0-9X]{12}[0-9X]$", i):
            i = isbn_to_asin(i)
        ret = func(i)
        return Success(ret) if ret else Failure(line)

    lines = [line for line in text.split("\n") if line.strip()]
    for index, line in enumerate(lines, 1):
        if wait:
            wait.progress("件目を処理中", index, len(lines))
        yield process_line(line)


def parse_query(text):
    """検索欄の 1 行目を (ASIN, 名前) にする。どちらか一方だけが入り、もう一方は None になる

    数字だけの書名もあるので、桁数が ISBN や ASIN と合うものだけを ASIN とみなす。
    """
    line = next(iter(text.strip().splitlines()), "").split("\t")[0]
    line = unicodedata.normalize("NFKC", line).strip()
    is_url = line.startswith("https://")
    code = line.rstrip("/").split("/")[-1] if is_url else line
    code = re.sub(r"[-‐‑–−]", "", code).upper()
    if re.match(r"^[0-9]{13}$", code):
        code = isbn_to_asin(code)
    if verify_asin(code):
        return code, None
    # 桁の足りない ISBN や Kindle 版の ASIN を、名前として検索しないようにする
    if is_url or re.match(r"^([0-9]{8,}X?|B0[0-9A-Z]{8})$", code):
        raise RuntimeError("ISBN か ASIN が正しくありません")
    return None, line


def isbn_to_asin(isbn):
    asin = isbn[:-1][3:]
    value = int(asin)
    digit = 2
    check = 0
    for i in range(9):
        check += (value % 10) * digit
        value = int(value / 10)
        digit += 1
    check = 11 - (check % 11)
    if check == 10:
        asin = asin + "X"
    elif check == 11:
        asin = asin + "0"
    else:
        asin = asin + str(check)
    return asin


def window_on_top(page):
    page.window.minimized = False
    page.window.always_on_top = True
    page.update()
    time.sleep(0.2)
    page.window.always_on_top = False
    page.update()


def get_book_info(driver, asin):
    driver.get("https://booklog.jp/edit/1/{}".format(asin))
    title = driver.find_element(By.CLASS_NAME, "titleLink").text
    author = driver.find_element(By.CLASS_NAME, "item-info-author")
    # 作者は 1 行に 1 人ずつ書かれているが、text では改行が空白になり、区切りが分からなくなる
    lines = author.get_attribute("textContent").splitlines()
    try:
        category = (
            Select(driver.find_element(By.NAME, "category_id"))
            .all_selected_options[0]
            .text
        )
        tags = driver.find_element(By.ID, "tags").text
    except:
        category = "未登録"
        tags = ""
    return {
        "asin": asin,
        "title": title,
        "author": author.text,
        "authors": [line.strip() for line in lines if line.strip()],
        "category": category,
        "tags": tags,
    }


FETCH_BOOKS = """
const done = arguments[arguments.length - 1];
const asins = [...arguments[0]];
const result = {};
async function fetchBook(asin, retry) {
    try {
        const r = await fetch('/edit/1/' + asin);
        if (r.url.includes('/login')) return null;
        // ブクログにない本は登録もできない
        if (r.status === 404) return {category: '未登録', title: ''};
        if (r.ok) {
            const page = new DOMParser().parseFromString(await r.text(), 'text/html');
            const select = page.querySelector('[name=category_id]');
            const link = page.querySelector('.titleLink');
            return {
                category: select ? select.options[select.selectedIndex].text.trim() : '未登録',
                title: link ? link.textContent.replace(/\\s+/g, ' ').trim() : '',
            };
        }
    } catch (e) {}
    return retry > 0 ? fetchBook(asin, retry - 1) : null;
}
async function worker() {
    while (asins.length) {
        const asin = asins.shift();
        result[asin] = await fetchBook(asin, 1);
    }
}
Promise.all(Array.from({length: 6}, worker)).then(() => done(result));
"""


def get_registered_books(driver, asins):
    """ASIN ごとのカテゴリと書名をまとめて調べる。失敗した本は None になる

    未登録の本のカテゴリは「未登録」、ブクログにない本の書名は空になる。
    1 冊ずつ画面を開くと時間がかかるので、数冊ずつ同時に読み込む。
    """
    if not driver.current_url.startswith("https://booklog.jp/"):
        driver.get("https://booklog.jp/home")
    driver.set_script_timeout(60)
    return driver.execute_async_script(FETCH_BOOKS, asins)


def fetch_title(asin):
    """ブクログの本のページから書名を調べる。ブクログにない本は空の文字列を返す

    ログインしなくても見られるページなので、画面(driver)を使わず、裏でも呼べる。
    続けて呼ぶときは、呼ぶ側で間隔を空ける。
    """
    response = requests.get(ITEM_URL + asin, headers=HEADERS, timeout=20)
    if response.status_code == 404:
        return ""
    response.raise_for_status()
    m = re.search(r"<h1[^>]*>(.*?)</h1>", response.text, re.DOTALL)
    if not m:
        raise ValueError("ブクログの本のページの形式が変わっています")
    title = html.unescape(re.sub(r"<[^>]+>", "", m.group(1)))
    return re.sub(r"\s+", " ", title).strip()


def get_registered_categories(driver, asins):
    """ASIN ごとのカテゴリをまとめて調べる。未登録の本は「未登録」、失敗した本は None になる"""
    books = get_registered_books(driver, asins)
    return {asin: book and book["category"] for asin, book in books.items()}


def get_book_categories(driver, config):
    driver.get("https://booklog.jp/users/{}".format(config["username"]))
    driver.find_element(By.CLASS_NAME, "shelf-header-menu-category-modal").click()
    links = driver.find_elements(By.XPATH, "//*[@id='categories']/*/a")
    categories = []
    for link in links:
        r = re.search(r"\?category_id=([0-9a-z]+)", link.get_attribute("href"))
        key = r.group(1)
        if key == "none":
            key = "0"
        r = re.search(r" \(([0-9]+)\)", link.text)
        categories.append(
            {
                "key": key,
                "text": link.text.replace(r.group(), ""),
                "count": int(r.group(1)),
            }
        )
    driver.find_element(By.CLASS_NAME, "modal-close").click()
    return categories


def create_dropdown_location(categories, label="場所"):
    dropdown = ft.Dropdown(label=label, value="0")
    for c in categories:
        dropdown.options.append(
            ft.dropdown.Option(
                key=c["key"], text="{} ({})".format(c["text"], c["count"])
            )
        )
    return dropdown


def update_dropdown_location(dropdown, categories, page):
    value = dropdown.value
    dropdown.options.clear()
    for c in categories:
        dropdown.options.append(
            ft.dropdown.Option(
                key=c["key"], text="{} ({})".format(c["text"], c["count"])
            )
        )
    dropdown.options.append(ft.dropdown.Option(key=-1, text=" "))
    dropdown.value = -1
    page.update()
    time.sleep(0.005)
    dropdown.options.pop()
    dropdown.value = value
    page.update()


def has_open_dialog(page):
    # 開いているダイアログを調べる公開の API がない
    return any(
        getattr(c, "open", False) and not isinstance(c, ft.SnackBar)
        for c in page._Page__offstage.controls
    )


def open_tab(tabs, view):
    """tabs のうち、中身が view のタブを開く"""
    tabs.selected_index = [tab.content for tab in tabs.tabs].index(view)
    tabs.update()
    # コードからタブを変えたときは、イベントが起きない
    tabs.on_change(None)


class OpenWaitDialog:
    def __init__(self, page, title):
        self.message = ft.Text("")
        self.bar = ft.ProgressBar()
        self.dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text(title),
            content=ft.Column([self.message, self.bar], tight=True, width=400),
        )
        self.page = page

    def __enter__(self):
        self.page.open(self.dialog)
        if not work_lock.acquire(timeout=WAIT_SECONDS):
            self.status("ほかの画面の処理が終わるのを待っています")
            work_lock.acquire()
        return self

    def status(self, message):
        """件数の分からない処理の内容を表示する"""
        self.message.value = message
        self.bar.value = None
        self.dialog.update()

    def progress(self, message, current, total):
        """「3 / 10 件目を処理中」のように表示する"""
        self.message.value = "{} / {} {}".format(current, total, message)
        self.bar.value = current / total if total else None
        self.dialog.update()

    def __exit__(self, exc_type, exc_value, traceback):
        work_lock.release()
        self.page.close(self.dialog)


class SmallButton(ft.IconButton):
    """文字の横に置く、目立たない小さなボタン"""

    def __init__(self, icon, tooltip, on_click):
        super().__init__(
            icon=icon,
            icon_size=14,
            icon_color=ft.Colors.OUTLINE,
            width=24,
            height=24,
            padding=0,
            tooltip=tooltip,
            on_click=on_click,
        )


class SourceLink(ft.Row):
    """画面の下の隅に小さく出す、データの出典。押すと url のページを開く"""

    def __init__(self, text, url):
        self.url = url
        button = ft.TextButton(
            content=ft.Text(text, size=11, color=ft.Colors.OUTLINE),
            height=24,
            style=ft.ButtonStyle(padding=ft.padding.symmetric(horizontal=8)),
            on_click=lambda _: self.page.launch_url(self.url),
        )
        super().__init__([button], alignment=ft.MainAxisAlignment.END, visible=False)


class Banner(ft.Container):
    """裏の処理が続いているかどうかと、その結果を表示する帯"""

    def __init__(self):
        self.ring = ft.ProgressRing(width=20, height=20, stroke_width=3)
        self.icon = ft.Icon(size=20)
        self.message = ft.Text(expand=True)
        super().__init__(
            ft.Row([self.ring, self.icon, self.message], spacing=12),
            padding=12,
            border_radius=8,
            visible=False,
        )

    def show(self, message, icon=None):
        """message を表示する。空なら帯を隠す。icon を渡さなければ処理中とみなす"""
        working = icon is None
        self.message.value = message
        self.message.weight = ft.FontWeight.BOLD if working else None
        self.ring.visible = working
        self.icon.visible = not working
        self.icon.name = icon
        self.bgcolor = (
            ft.Colors.PRIMARY_CONTAINER if working else ft.Colors.SURFACE_CONTAINER_HIGHEST
        )
        self.visible = bool(message)


class CopyButton(SmallButton):
    """get_value の返す文字列をコピーするボタン"""

    def __init__(self, get_value):
        super().__init__(ft.Icons.COPY, "コピー", lambda _: self.copy())
        self.get_value = get_value

    def copy(self):
        self.page.set_clipboard(self.get_value() or "")
        # コピーできたことを、しばらくチェックマークで示す
        self.show_icon(ft.Icons.CHECK)
        time.sleep(1)
        self.show_icon(ft.Icons.COPY)

    def show_icon(self, icon):
        self.icon = icon
        # 待っている間に一覧が消されていることがある
        if self.page:
            self.update()


class CopyableText(ft.Row):
    """横にコピーボタンの付いた文字列。ft.Text と同じく value で値を読める"""

    def __init__(self, value):
        super().__init__(
            [ft.Text(value, selectable=True), CopyButton(lambda: value)],
            spacing=4,
            tight=True,
        )
        self.value = value


class ScrollPosition:
    """スクロールする部品の位置を覚えておき、タブを開き直したときに元の位置に戻す

    タブを移ると部品が作り直されて、先頭に戻ってしまうため。
    """

    def __init__(self, control):
        self.control = control
        self.offset = 0
        control.on_scroll = self.on_scroll
        control.on_scroll_interval = 50

    def on_scroll(self, e):
        self.offset = e.pixels

    def restore(self):
        """元の位置に戻す。表示されていない間に呼ぶと、次に表示されたときに戻る"""
        if self.offset:
            self.control.scroll_to(offset=self.offset, duration=0)

    def reset(self):
        """別の内容を表示するときに、先頭に戻す"""
        self.offset = 0
        if self.control.page:
            self.control.scroll_to(offset=0, duration=0)


class ScrollColumn(ft.Column):
    """表を入れる、縦にスクロールする入れ物"""

    def __init__(self, content):
        super().__init__(
            controls=[content],
            scroll=ft.ScrollMode.AUTO,
            expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )


class CellText(ft.Container):
    """一覧の 1 マスの文字列。文字のない余白では、ツールチップを出さない

    幅を ft.Text に付けると、余白もツールチップの出る範囲に入ってしまう。
    そこで幅はこの入れ物に付け、中の text は文字の長さに縮める。
    """

    def __init__(self, value, width):
        self.text = ft.Text(
            value, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS, tooltip=value
        )
        super().__init__(self.text, width=width, alignment=ft.alignment.center_left)

    @property
    def value(self):
        return self.text.value

    @value.setter
    def value(self, value):
        self.text.value = value


class BookColumns:
    """本の一覧の列。書名の列を、ほかの列が使わない幅いっぱいまで広げる

    入りきらない文字は 2 行で省略し、ツールチップで見せる。selectable にすると省略や縦の
    中央揃えが効かないので、文字を選択させたいときは、一覧ごと ft.SelectionArea に入れる。
    menu の列には、row_menu.RowMenu で作った部品を渡す。
    """

    LABELS = {
        "number": "",
        "asin": "ASIN",
        "title": "書名",
        "author": "作者",
        "category": "カテゴリ",
        "volume": "巻",
        "count": "所持数",
        "volumes": "既刊",
        "categories": "カテゴリ",
        "tags": "タグ",
        "state": "状態",
        "status": "状態",
        "class_id": "管理番号",
        "inventory": "前回の棚卸",
        "checked": "確認済み",
        "before": "変更前",
        "after": "変更後",
        "location": "場所",
        "menu": "",
    }
    # 中身の長さがおおよそ決まっている列の幅
    WIDTHS = {
        "number": 32,
        "volume": 88,
        "asin": 96,
        "category": 120,
        "count": 48,
        "volumes": 64,
        "categories": 168,
        "tags": 120,
        "state": 152,
        "status": 48,
        "class_id": 88,
        "inventory": 160,
        "checked": 64,
        "before": 120,
        "after": 120,
        "location": 64,
        "menu": 32,
    }
    # 狭い画面では、どの本かと、今の状態が分かる列だけを出す。ASIN や作者はメニューで使える
    NARROW_HIDDEN = {
        "number",
        "asin",
        "author",
        "count",
        "categories",
        "tags",
        "before",
        "inventory",
    }
    NARROW_WIDTHS = {
        "volume": 32,
        "category": 72,
        "after": 72,
        "state": 136,
        "class_id": 64,
        "location": 48,
    }
    SPACING = 28
    MARGIN = 16
    PAGE_PADDING = 24
    MIN_TITLE_WIDTH = 200

    def init_columns(self, page, columns):
        self.names = columns
        self.set_width(page.width)
        # 1 冊もないときも列の位置が変わらないよう、見出しにも幅を付ける
        self.labels = [ft.Text(self.LABELS[c], width=self.widths[c]) for c in columns]
        # イベントの受け手は 1 つしか持てないので、先に登録された処理も呼ぶ
        previous = page.on_resized

        def resized(e):
            if previous:
                previous(e)
            self.fit(e.width)

        page.on_resized = resized

    def is_shown(self, name):
        return not (self.narrow and name in self.NARROW_HIDDEN)

    def set_width(self, page_width):
        """画面の幅に合わせて、列の幅と間隔を決める"""
        self.narrow = is_narrow(page_width)
        self.gap = 8 if self.narrow else self.SPACING
        self.side = 0 if self.narrow else self.MARGIN
        self.widths = self.calc_widths(page_width)

    def calc_widths(self, total):
        total -= 20 if self.narrow else self.PAGE_PADDING
        widths = {c: self.WIDTHS[c] for c in self.names if c in self.WIDTHS}
        if self.narrow:
            widths |= {c: w for c, w in self.NARROW_WIDTHS.items() if c in widths}
        if "author" in self.names:
            # 作者も長くなりうるので少しだけ広げ、残りはすべて書名に使う
            widths["author"] = min(max(int(total * 0.14), 140), 240)
        shown = [c for c in self.names if self.is_shown(c)]
        rest = total - sum(widths.get(c, 0) for c in shown)
        rest -= self.gap * (len(shown) - 1) + self.side * 2
        least = 100 if self.narrow else self.MIN_TITLE_WIDTH
        widths["title"] = max(int(rest), least)
        return widths

    def fit(self, page_width):
        previous = self.widths, self.narrow
        self.set_width(page_width)
        if (self.widths, self.narrow) == previous:
            return
        for name, label in zip(self.names, self.labels):
            label.width = self.widths[name]
        for row in self.rows:
            for name, cell in zip(self.names, row.cells):
                cell.content.width = self.widths[name]
                cell.visible = self.is_shown(name)
        self.fit_columns()
        # 表示されていないタブのテーブルは、開いたときに新しい幅で描かれる
        if self.page:
            self.update()

    def create_cells(self, book):
        def content(name):
            width = self.widths[name]
            if name == "number":
                return ft.Text(len(self.rows) + 1, width=width)
            if name == "menu":
                book["menu"].width = width
                return book["menu"]
            return CellText(book[name], width)

        cells = [ft.DataCell(content(name)) for name in self.names]
        for name, cell in zip(self.names, cells):
            cell.visible = self.is_shown(name)
        return cells


class BookTable(BookColumns, ft.DataTable):
    """本の一覧。columns には表示する列を順に渡す。幅はウィンドウに合わせて伸び縮みする"""

    def __init__(self, page, columns):
        self.init_columns(page, columns)
        super().__init__(
            columns=[ft.DataColumn(label) for label in self.labels],
        )
        self.fit_columns()

    def fit_columns(self):
        """見出しの行と、列の間隔を、画面の幅に合わせる"""
        self.column_spacing = self.gap
        self.horizontal_margin = self.side
        for name, column in zip(self.names, self.columns):
            column.visible = self.is_shown(name)

    def create_row(self, book):
        return ft.DataRow(cells=self.create_cells(book))


class BookListRow(ft.Container):
    """BookList の 1 行。ft.DataRow と同じく cells で中身を読める"""

    def __init__(self, cells, table):
        super().__init__(
            ft.Row([c.content for c in cells]),
            border=ft.border.only(top=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)),
        )
        self.cells = cells
        self.fit(table)

    def fit(self, table):
        self.content.spacing = table.gap
        self.padding = ft.padding.symmetric(horizontal=table.side)
        for cell in self.cells:
            cell.content.visible = cell.visible


class BookList(BookColumns, ft.Column):
    """BookTable と同じ見た目で、数百行あっても重くならない一覧。見出しは上に残る

    ft.DataTable は、見えていない行も含めて、タブを開くたびにすべて描き直す。
    ft.ListView は、行の高さがそろっていれば、見えている行だけを描く。
    rows にすべての行を入れ、show_rows で表示する行を選ぶ。
    """

    ROW_HEIGHT = 48
    HEADING_HEIGHT = 56

    def __init__(self, page, columns):
        self.init_columns(page, columns)
        for label in self.labels:
            label.theme_style = ft.TextThemeStyle.TITLE_SMALL
        self.rows = []
        self.view = ft.ListView(item_extent=self.ROW_HEIGHT, expand=True)
        self.heading = ft.Container(
            ft.Row(self.labels), height=self.HEADING_HEIGHT
        )
        self.fit_columns()
        super().__init__(
            [
                self.heading,
                ft.Container(ft.SelectionArea(self.view), expand=True),
            ],
            spacing=0,
            expand=True,
        )

    def fit_columns(self):
        """見出しと、それぞれの行を、画面の幅に合わせる"""
        self.heading.content.spacing = self.gap
        self.heading.padding = ft.padding.symmetric(horizontal=self.side)
        for name, label in zip(self.names, self.labels):
            label.visible = self.is_shown(name)
        for row in self.rows:
            row.fit(self)

    def show_all(self):
        """rows のすべての行を表示する。rows を変えたあとに呼ぶ"""
        self.show_rows([True] * len(self.rows))

    def show_rows(self, matches):
        """rows のうち、matches の同じ位置が True の行だけを、番号を付け直して表示する"""
        # visible で隠すと、ft.ListView が、隠した行の分だけ灰色の四角を出してしまう
        rows = [row for row, match in zip(self.rows, matches) if match]
        for number, row in enumerate(rows, 1):
            row.cells[0].content.value = number
        self.view.controls = rows


def open_error_dialog(page, title):
    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text(title),
        content=ft.Text(""),
        actions=[ft.TextButton("閉じる", on_click=lambda e: page.close(dialog))],
    )
    page.open(dialog)

def open_book_dialog(page, book):
    table = ft.DataTable(
        heading_row_height=0,
        show_bottom_border=True,
        columns=[
            ft.DataColumn(ft.Text("")),
            ft.DataColumn(ft.Text("")),
        ],
    )
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text("ASIN", selectable=True)), ft.DataCell(CopyableText(book["asin"]))]))
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text("書名", selectable=True)), ft.DataCell(ft.Text(book["title"], selectable=True))]))
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text("作者", selectable=True)), ft.DataCell(ft.Text(book["author"], selectable=True))]))
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text("カテゴリ", selectable=True)), ft.DataCell(ft.Text(book["category"], selectable=True))]))
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text("ISBN", selectable=True)), ft.DataCell(ft.TextField(hint_text="ISBNを入力してください", border=ft.InputBorder.NONE, hint_style=ft.TextStyle(italic=True)))]))
    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text("書籍情報"),
        content=ft.Column(controls=[
            table,
        ], tight=True),
    )
    page.open(dialog)

def open_cosmos_dialog(page, book):
    table = ft.DataTable(
        heading_row_height=0,
        show_bottom_border=True,
        columns=[
            ft.DataColumn(ft.Text("")),
            ft.DataColumn(ft.Text("")),
        ],
    )
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text("書名", selectable=True)), ft.DataCell(ft.Text(book["title"], selectable=True))]))
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Text("カテゴリ", selectable=True)), ft.DataCell(ft.Text(book["category"], selectable=True))]))
    isbn = ft.TextField(book["isbn"], hint_text="ISBNを入力してください", border=ft.InputBorder.NONE, hint_style=ft.TextStyle(italic=True))
    table.rows.append(ft.DataRow(cells=[ft.DataCell(ft.Row([ft.Text("ISBN", selectable=True), CopyButton(lambda: isbn.value)], spacing=4, tight=True)), ft.DataCell(isbn)]))
    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text("書籍情報"),
        content=ft.Column(controls=[
            table,
        ], tight=True, width=800),
        actions=[ft.TextButton("閉じる", on_click=lambda e: page.close(dialog))],
    )
    page.open(dialog)

def get_book_from_google_books(isbn):
    url = f"https://www.googleapis.com/books/v1/volumes?q=isbn:{isbn}"
    try:
        response = requests.get(url)
        data = response.json()
        if data['totalItems'] > 0:
            book = {}
            info = data['items'][0]['volumeInfo']
            book['title'] = info.get('title', 'N/A')
            book['category'] = ""
            book['isbn'] = isbn
            return book
        else:
            print("書籍が見つかりませんでした")
            return None
    except Exception as e:
        print(f"エラー: {e}")
        return None
