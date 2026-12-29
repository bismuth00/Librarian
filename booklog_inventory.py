from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from selenium.common.exceptions import TimeoutException
import flet as ft
import re
import time
import util


class BooklogInventory(ft.Column):
    def __init__(self, page, driver, categories, config):
        super().__init__()
        self.page = page
        self.driver = driver
        self.categories = categories
        self.config = config

    def build(self):
        self.table = ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("")),
                ft.DataColumn(ft.Text("ASIN")),
                ft.DataColumn(ft.Text("書名")),
                ft.DataColumn(ft.Text("タグ")),
                ft.DataColumn(ft.Text("状態")),
            ],
        )

        def download():
            with util.OpenWaitDialog(self.page, "カテゴリ情報取得中…") as wait:
                expected = next(
                    (
                        c["count"]
                        for c in self.categories
                        if c["key"] == self.dropdown.value
                    ),
                    0,
                )
                wait.status("書棚を開いています")
                self.driver.get(
                    "https://booklog.jp/users/{}?category_id={}&display=card".format(
                        self.config["username"], self.dropdown.value
                    )
                )
                actions = ActionChains(self.driver)
                items = self.driver.find_elements(By.CLASS_NAME, "shelf-item")
                while True and len(items) > 0:
                    wait.progress(
                        "件を読み込みました", len(items), max(expected, len(items))
                    )
                    actions.move_to_element(items[-1])
                    actions.perform()
                    time.sleep(1.5)
                    item_new = self.driver.find_elements(By.CLASS_NAME, "shelf-item")
                    if len(items) == len(item_new):
                        break
                    items = item_new
                self.table.rows.clear()

                options = []
                for key, value in util.STATE_DICT.items():
                    options.append(
                        ft.DropdownOption(
                            key=key,
                            text=value,
                        )
                    )

                for index, i in enumerate(items, 1):
                    wait.progress("件目の情報を取得中", index, len(items))
                    title = i.find_element(
                        By.XPATH, ".//*[@class='item-area-info-title']/a"
                    ).text
                    asin = (
                        i.find_element(By.XPATH, ".//*[@class='item-area-image']/a")
                        .get_attribute("href")
                        .split("/")[-1]
                    )
                    tags = " ".join(
                        t.text
                        for t in i.find_elements(
                            By.XPATH, ".//*[@class='more-info-tags']/ul/li/a"
                        )
                    )
                    dd = ft.Dropdown(
                        border_width=0,
                        options=options,
                        value="unknown",
                    )
                    self.table.rows.append(
                        ft.DataRow(
                            cells=[
                                ft.DataCell(
                                    ft.Text(len(self.table.rows) + 1, selectable=True)
                                ),
                                ft.DataCell(util.CopyableText(asin)),
                                ft.DataCell(ft.Text(title, selectable=True)),
                                ft.DataCell(ft.Text(tags, selectable=True)),
                                ft.DataCell(dd),
                            ]
                        )
                    )
                self.text.focus()
                self.page.update()

        def submit():
            asin = self.text.value.strip()
            if re.match(r"^[0-9X]{12}[0-9X]$", asin):
                asin = util.isbn_to_asin(asin)
            for row in self.table.rows:
                if row.cells[1].content.value == asin:
                    row.cells[4].content.value = util.STATE_CHECKED_KEY
                    break
            self.text.value = ""
            self.text.focus()
            self.page.update()

        def get_targets():
            """タグを変更する本を (行, 状態) の一覧で返す"""
            targets = []
            for row in self.table.rows:
                state = row.cells[4].content.value
                marked = util.STATE_UNKNOWN_VALUE in row.cells[3].content.value.split()
                if (state == util.STATE_UNKNOWN_KEY and not marked) or (
                    state == util.STATE_CHECKED_KEY and marked
                ):
                    targets.append((row, state))
            return targets

        def confirm():
            if not self.table.rows:
                util.open_error_dialog(
                    self.page, "先に「データ取得」を押してください"
                )
                return
            targets = get_targets()
            if not targets:
                util.open_error_dialog(self.page, "変更する本はありません")
                return
            details = []
            for state, label in (
                (util.STATE_UNKNOWN_KEY, "「所在不明」タグを付ける本"),
                (util.STATE_CHECKED_KEY, "「所在不明」タグを外す本"),
            ):
                titles = [r.cells[2].content.value for r, s in targets if s == state]
                details.append(
                    ft.Text(
                        "{}: {}件".format(label, len(titles)),
                        weight=ft.FontWeight.BOLD,
                    )
                )
                details.extend(ft.Text("・" + title) for title in titles)
            dialog = ft.AlertDialog(
                modal=True,
                title=ft.Text("棚卸を終了しますか?"),
                content=ft.Column(
                    [
                        ft.Text(
                            "一覧の{}件のうち、{}件のタグをブクログで変更します。".format(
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
                    if state == util.STATE_UNKNOWN_KEY:
                        util.get_book_info(self.driver, row.cells[1].content.value)
                        tags = self.driver.find_element(By.ID, "tags")
                        tags.send_keys(" " + util.STATE_UNKNOWN_VALUE)
                    else:
                        util.get_book_info(self.driver, row.cells[1].content.value)
                        tags = self.driver.find_element(By.ID, "tags")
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
                self.table.rows.clear()
                self.page.update()

        self.text = ft.TextField(
            label="ISBN or ASIN", on_submit=lambda _: submit(), min_lines=1, max_lines=5
        )
        self.dropdown = util.create_dropdown_location(self.categories)
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                ft.ResponsiveRow(
                    [
                        ft.Column(col=8, controls=[self.dropdown]),
                        ft.FilledButton(
                            "データ取得",
                            col=2,
                            icon=ft.Icons.DOWNLOAD,
                            on_click=lambda _: download(),
                        ),
                        ft.FilledButton(
                            "棚卸終了",
                            col=2,
                            icon=ft.Icons.PIN_END,
                            on_click=lambda _: confirm(),
                        ),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.text,
                ft.Divider(),
                ft.Column(
                    controls=[self.table],
                    scroll=ft.ScrollMode.AUTO,
                    expand=True,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                ),
            ]
        )
