"""シリーズの状態と既刊の巻数を、手動で変えるダイアログ"""

import flet as ft
import manga_status
import series_edits
import util

# 状態の欄で「自動」を選んだときの値
AUTO = "auto"


class EditButton(util.SmallButton):
    """状態の横に置く鉛筆のボタン。手動で変えたシリーズでは色を付ける"""

    def __init__(self, on_click):
        super().__init__(ft.Icons.EDIT, None, on_click)
        self.mark(None)

    def mark(self, edit):
        """edit は series_edits.find の結果"""
        self.icon_color = ft.Colors.PRIMARY if edit else ft.Colors.OUTLINE
        self.tooltip = "状態と既刊を変える" + ("(手動で変更しています)" if edit else "")


def open_dialog(page, title, asins, auto_status, auto_volumes, on_saved):
    """asins のシリーズを変えるダイアログを開く。保存したら on_saved を呼ぶ

    auto_status と auto_volumes は、手動で変えないときに表示する状態と巻数。
    """
    edit = series_edits.find(asins) or {"status": "", "volumes": 0}
    status = ft.Dropdown(
        label="状態",
        value=edit["status"] or AUTO,
        options=[
            ft.DropdownOption(key=AUTO, text="自動 ({})".format(auto_status or "未確認")),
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
        if new_status == AUTO:
            new_status = ""
        # Firestore への保存には少し時間がかかるので、その間は押せないようにする
        for button in dialog.actions:
            button.disabled = True
        page.update()
        try:
            series_edits.save(asins, new_status, int(new_count or 0))
        except RuntimeError as e:
            page.close(dialog)
            util.open_error_dialog(page, str(e))
            return
        page.close(dialog)
        on_saved()

    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text(title),
        content=ft.Column([status, count], spacing=20, tight=True, width=320),
        actions=[
            ft.TextButton(
                "自動に戻す",
                on_click=lambda _: save("", ""),
                disabled=not (edit["status"] or edit["volumes"]),
            ),
            ft.TextButton("キャンセル", on_click=lambda _: page.close(dialog)),
            ft.FilledButton("保存", on_click=lambda _: save(status.value, count.value)),
        ],
    )
    page.open(dialog)
