import sys

import restart

if __name__ == "__main__" and "--web" in sys.argv[1:]:
    # 待つだけの親が、使わない部品まで読み込まないよう、ほかの import より先に行う
    restart.supervise()

import json
import os
import signal
import threading

import flet as ft

import added_volumes
import book_volumes
import browser_window
import camera
import cloud_store
import key_focus
import manga_status
import series_edits
import util
import volumes
import web
import web_camera
from booklog import Booklog
from cosmos import Cosmos

window_page = None  # この PC で開いているウィンドウ
window_requested = threading.Event()
open_pages = {}  # 開いている画面と、その各タブの中身


def open_window():
    """この PC のウィンドウを開く。開いていれば手前に出す。待たずに戻る"""
    if window_page:
        threading.Thread(
            target=util.window_on_top, args=(window_page,), daemon=True
        ).start()
    else:
        window_requested.set()


def main(page: ft.Page):
    global window_page
    with open("config.json", "r", encoding="utf-8") as f:
        config = json.load(f)
    page.title = "蔵書管理"
    if page.web:
        # 日本語の字形で表示する
        locale = ft.Locale("ja", "JP")
        page.locale_configuration = ft.LocaleConfiguration([locale], locale)
        page.padding = util.NARROW_PADDING
        web.Reconnect(page)
    else:
        window_page = page
        page.window.width = 1200
        page.window.height = 960
    page.update()
    # ブクログの準備をしている間に、別の PC で変えた内容を読み込んでおく
    finish_sync = cloud_store.start_sync([series_edits.store, added_volumes.store])
    for cache in (manga_status.store, volumes.store, book_volumes.store):
        cache.start_sync()
    with util.OpenWaitDialog(page, "初期化中…") as wait:
        tabs = ft.Tabs(
            animation_duration=200,
            expand=True,
            tabs=[
                util.create_tab(
                    page,
                    text="私物漫画管理",
                    icon=ft.Icons.BOOK,
                    content=Booklog(page, config, wait),
                ),
                util.create_tab(
                    page,
                    text="会社資料管理",
                    icon=ft.Icons.BUSINESS,
                    content=Cosmos(page),
                ),
            ],
        )
        wait.status("手入力のデータを確認中")
        synced = finish_sync()
        page.add(tabs)
        groups = [tab.content.content for tab in tabs.tabs]

        def get_view():
            tab = tabs.tabs[tabs.selected_index].content.content
            return tab.tabs[tab.selected_index].content

        # ほかの端末では、その端末のカメラを使う
        scanner = web_camera.WebCamera if page.web else camera.CameraPanel
        camera_panel = scanner(page, get_view)
        focus = key_focus.KeyFocus(
            page, [tab.content for group in groups for tab in group.tabs], get_view
        )

        opened = get_view()
        if page.web:
            open_pages[page] = [tab.content for group in groups for tab in group.tabs]
            page.on_close = lambda _: open_pages.pop(page, None)

        def keep_scroll(view):
            if get_view() is not view:
                view.scroll_position.restore()

        def on_change(e):
            nonlocal opened
            focus.focus()
            view = get_view()
            # 検索ボタンなど、コードからタブを開いたときは None が渡される
            if e is None:
                camera_panel.skip_seen(view)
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
        if not page.web:
            util.window_on_top(page)
    if not synced:
        util.open_error_dialog(
            page,
            "手入力のデータを Firestore から読み込めませんでした。この PC にある内容を表示します",
        )


def interrupt():
    """Ctrl+C を受けたときに、アプリを終わらせる"""
    browser_window.interrupt()
    # ブラウザがなくなって進めなくなった処理を待たずに、1 回の Ctrl+C で終わらせる
    os._exit(0)


def run_window():
    """ウィンドウを開いて、閉じるまで待つ"""
    global window_page
    ft.app(target=main)
    window_page = None
    camera.shutdown()
    # Flet は Ctrl+C を受けると、2 回目で強制終了するように SIGINT の設定を戻す
    if signal.getsignal(signal.SIGINT) is signal.SIG_DFL:
        interrupt()


def is_busy():
    """起動し直すと失われる入力や、途中の操作があれば True を返す"""
    return any(
        util.has_open_dialog(page)
        or any(view.is_editing() for view in views if hasattr(view, "is_editing"))
        for page, views in list(open_pages.items())
    )


def restart_app():
    """処理や入力の途中でなければ、新しいプログラムで起動し直す"""
    if not util.work_lock.acquire(blocking=False):
        return
    if is_busy():
        util.work_lock.release()
        return
    print("アプリが新しくなったので、起動し直します", flush=True)
    browser_window.shutdown()
    os._exit(restart.RESTART_CODE)


def serve():
    """ウィンドウを出さずに、ほかの端末のブラウザで開けるようにして待つ"""
    if not web.is_enabled():
        web.setup()
    try:
        port = web.start(main, open_window)
    except OSError:
        sys.exit("アプリがもう動いているか、ほかのアプリが同じポートを使っています")
    print("http://{}:{} で開けます。終わるときは Ctrl+C を押してください".format(web.HOST, port))
    watcher = restart.Watcher()
    while True:
        # Flet が変えたままだと、待っている間の Ctrl+C が効かない
        signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            # Windows では、時間を区切らないと Ctrl+C を受け取れない
            while not window_requested.wait(0.5):
                if watcher.is_outdated():
                    restart_app()
                    watcher.notify_waiting()
        except KeyboardInterrupt:
            interrupt()
        window_requested.clear()
        run_window()


def start():
    if "--web" in sys.argv[1:]:
        serve()
    if web.is_enabled():
        # 別に起動すると、ブクログの操作や保存する内容がぶつかる
        if web.request_window():
            return
        try:
            web.start(main, open_window)
        except OSError as e:
            print("ほかの端末のブラウザでは開けません:", e)
    run_window()


if __name__ == "__main__":
    start()
