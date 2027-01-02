from returns.pipeline import is_successful
from selenium.webdriver.common.by import By
from selenium.webdriver.support.select import Select
import author
import flet as ft
import re
import time
import util


class BooklogLocation(ft.Column):
    def __init__(self, page, driver, categories, menu):
        super().__init__()
        self.page = page
        self.driver = driver
        self.categories = categories
        self.menu = menu

    def is_editing(self):
        """まだ変更していない本の入力があれば True を返す"""
        return bool((self.text.value or "").strip())

    def build(self):
        self.table = util.BookTable(
            self.page, ["number", "asin", "title", "before", "after", "menu"]
        )

        def clear():
            self.table.rows.clear()
            self.text.focus()
            self.page.update()

        def submit():
            with util.OpenWaitDialog(self.page, "書籍情報変更中…") as wait:
                category_key = self.dropdown.value
                category_val = next(
                    (o.text for o in self.dropdown.options if o.key == category_key)
                )
                category_val = re.sub(r" \([0-9]+\)", "", category_val)
                print("category_key:", category_key, "category_val:", category_val)
                pending = []

                def process(item):
                    try:
                        book = util.get_book_info(self.driver, item)
                        select = Select(
                            self.driver.find_element(By.NAME, "category_id")
                        )
                        select.select_by_value(category_key)
                        button = self.driver.find_element(By.CLASS_NAME, "positive")
                        time.sleep(0.2)
                        button.click()
                        time.sleep(0.2)
                        return book
                    except:
                        return None

                for result in util.process_text(process, self.text.value, wait):
                    if is_successful(result):
                        book = result.unwrap()
                        next((c for c in self.categories if c["text"] == category_val))[
                            "count"
                        ] += 1
                        next(
                            (
                                c
                                for c in self.categories
                                if c["text"] == book["category"]
                            )
                        )["count"] -= 1
                        menu = self.menu.create(
                            asin=book["asin"],
                            title=book["title"],
                            author="、".join(author.split_authors(book["authors"])),
                            categories=[book["category"], category_val],
                        )
                        self.table.rows.insert(
                            0,
                            self.table.create_row(
                                {
                                    **book,
                                    "before": book["category"],
                                    "after": category_val,
                                    "menu": menu,
                                }
                            ),
                        )
                    else:
                        pending.append(result.failure())
            util.update_dropdown_location(self.dropdown, self.categories, self.page)
            if len(pending) == 1 and not re.match(
                r"^[0-9X]+$", pending[0].split("\t")[0]
            ):
                pending.clear()
            self.text.value = "\n".join(pending)
            self.text.focus()
            self.page.update()
            if len(pending) > 0:
                util.open_error_dialog(
                    self.page, "{}件の変更に失敗しました".format(len(pending))
                )

        narrow = util.is_narrow(self.page.width)
        self.text = util.InputField(
            label="ISBN or ASIN",
            multiline=True,
            min_lines=2 if narrow else 5,
            max_lines=5,
        )
        self.dropdown = util.create_dropdown_location(self.categories)
        scroller = util.ScrollColumn(ft.SelectionArea(self.table))
        self.scroll_position = util.ScrollPosition(scroller)
        if narrow:
            util.shrink_dropdown(self.dropdown)
            header = ft.Row(
                [
                    self.dropdown,
                    util.create_small_button("まとめて変更", lambda _: submit()),
                ],
                spacing=6,
            )
        else:
            header = ft.ResponsiveRow(
                [
                    ft.Column(col={"xs": 12, "md": 9, "lg": 10}, controls=[self.dropdown]),
                    ft.FilledButton(
                        "まとめて変更",
                        col={"xs": 12, "md": 3, "lg": 2},
                        icon=ft.Icons.CHANGE_CIRCLE,
                        on_click=lambda _: submit(),
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        self.controls.extend(
            [
                ft.Divider(color=ft.Colors.TRANSPARENT),
                self.text,
                header,
                ft.Divider(),
                ft.Row(
                    [
                        ft.Text(
                            "変更履歴",
                            expand=True,
                            theme_style=ft.TextThemeStyle.TITLE_LARGE,
                        ),
                        ft.FilledButton(
                            "クリア",
                            icon=ft.Icons.CLEAR,
                            on_click=lambda _: clear(),
                        ),
                    ]
                ),
                scroller,
            ]
        )
