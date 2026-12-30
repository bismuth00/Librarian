import json
import threading

import flet as ft

import camera
import key_focus
import util
from booklog import Booklog
from cosmos import Cosmos


def main(page: ft.Page):
    with open("config.json", "r", encoding="utf-8") as f:
        config = json.load(f)
    page.title = "蔵書管理"
    page.window.width = 1200
    page.window.height = 960
    page.update()
    with util.OpenWaitDialog(page, "初期化中…") as wait:
        tabs = ft.Tabs(
            animation_duration=200,
            expand=True,
            tabs=[
                ft.Tab(
                    text="私物漫画管理",
                    icon=ft.Icons.BOOK,
                    content=Booklog(page, config, wait),
                ),
                ft.Tab(
                    text="会社資料管理",
                    icon=ft.Icons.BUSINESS,
                    content=Cosmos(page),
                ),
            ],
        )
        page.add(tabs)

        def get_view():
            tab = tabs.tabs[tabs.selected_index].content.content
            return tab.tabs[tab.selected_index].content

        camera.CameraPanel(page, get_view)
        groups = [tab.content.content for tab in tabs.tabs]
        focus = key_focus.KeyFocus(
            page, [tab.content for group in groups for tab in group.tabs], get_view
        )

        opened = get_view()

        def keep_scroll(view):
            if get_view() is not view:
                view.scroll_position.restore()

        def on_change(_):
            nonlocal opened
            focus.focus()
            view = get_view()
            if opened is not view:
                # 離れたタブの表示が消えてから指示しておくと、次に開いたときに
                # 先頭が一瞬見えることなく、元の位置で表示される
                timer = threading.Timer(0.3, keep_scroll, [opened])
                timer.daemon = True
                timer.start()
                opened = view
            # すぐに戻ってきて、上の指示が間に合わなかったときのため
            view.scroll_position.restore()
            # 開いたときに読み込みを始めるタブがある
            if hasattr(view, "on_open"):
                view.on_open()

        for control in [tabs, *groups]:
            control.on_change = on_change
        util.window_on_top(page)


ft.app(target=main)
camera.shutdown()
