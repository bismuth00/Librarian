"""シリーズ検索で見つからない巻を、手で加えるダイアログ"""

import added_volumes
import flet as ft
import manga_db
import series
import shelf_series
import util


def open_dialog(page, driver, title, asins, books, owned, on_saved):
    """asins のシリーズに巻を加えるダイアログを開く。保存したら on_saved を呼ぶ

    books は、表示している検索結果の本。owned は、そのうち本棚にある本の ASIN。
    """
    # 別のシリーズの本かもしれないと知らせた本。もう一度押されたら、そのまま加える
    warned = None

    def save(_):
        nonlocal warned
        code.error_text = count.error_text = None
        button.disabled = True
        message.value = "ブクログで書名を確認しています…"
        page.update()
        try:
            asin, _ = util.parse_query(code.value)
            if not asin:
                raise RuntimeError("ISBN か ASIN を入力してください")
            if any(b["asin"] == asin for b in books):
                raise RuntimeError("この本は、もう一覧にあります")
            try:
                # ほかの画面の処理の途中なら、終わるのを待つ
                with util.work_lock:
                    book = util.get_registered_books(driver, [asin])[asin]
            except Exception as e:
                print("書名の確認エラー:", type(e).__name__, e)
                book = None
            if not book:
                raise RuntimeError("ブクログで書名を確認できませんでした")
            if not book["title"]:
                raise RuntimeError("ブクログに、この本が見つかりませんでした")
            name, number = shelf_series.split_title(book["title"])
            number = int(count.value or number or 0)
            if not number:
                count.error_text = "書名から巻が分からないので、入力してください"
                return
            # 持っていない特装版は、加えた本と入れ替える
            if any(
                b["number"] == number
                and (b["asin"] in owned or not manga_db.is_special(b))
                for b in books
            ):
                count.error_text = "{}巻は、もう一覧にあります".format(number)
                return
            names = {shelf_series.name_key(title)}
            for b in books:
                names |= {shelf_series.name_key(t) for t in series.split_title(b["title"])[0]}
                names.add(shelf_series.name_key(shelf_series.split_title(b["title"])[0]))
            if shelf_series.name_key(name) not in names and warned != asin:
                warned = asin
                raise RuntimeError(
                    "書名は「{}」です。このシリーズの本なら、もう一度「加える」を押してください".format(
                        book["title"]
                    )
                )
            added_volumes.add(asins, asin, book["title"], number)
        except RuntimeError as e:
            code.error_text = str(e)
            return
        finally:
            button.disabled = False
            message.value = ""
            page.update()
        page.close(dialog)
        on_saved()

    code = ft.TextField(
        label="ISBN or ASIN", autofocus=True, error_max_lines=4, width=400, on_submit=save
    )
    count = ft.TextField(
        label="巻",
        helper_text="空欄なら、ブクログの書名から調べます",
        input_filter=ft.NumbersOnlyInputFilter(),
        max_length=3,
        counter_text=" ",
        width=400,
        on_submit=save,
    )
    message = ft.Text()
    button = ft.FilledButton("加える", on_click=save)
    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text("「{}」に巻を加える".format(title)),
        content=ft.Column(
            [
                ft.Text("検索で見つからない巻を、一覧に加えます。ブクログには登録しません。"),
                code,
                count,
                message,
            ],
            spacing=16,
            tight=True,
            width=400,
        ),
        actions=[
            ft.TextButton("キャンセル", on_click=lambda _: page.close(dialog)),
            button,
        ],
    )
    page.open(dialog)
