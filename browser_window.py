import atexit
import ctypes
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import flet as ft
from selenium import webdriver
from selenium.common.exceptions import WebDriverException

import util

WINDOW_CLASS = "Chrome_WidgetWin_1"
FIND_SECONDS = 5  # 起動したブラウザのウィンドウが見つかるのを待つ上限
WATCH_INTERVAL = 0.5
INTERRUPT_SECONDS = 2  # Ctrl+C で ChromeDriver が終わるのを待つ上限
SW_HIDE = 0
SW_SHOW = 5
SW_RESTORE = 9
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SPI_GETWORKAREA = 0x0030
DPI_PER_MONITOR_AWARE_V2 = -4

user32 = ctypes.WinDLL("user32", use_last_error=True)
ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [ENUM_PROC, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.SetThreadDpiAwarenessContext.argtypes = [wintypes.HANDLE]
user32.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 5


def find_window(pid):
    """pid のブラウザの、表示中のウィンドウを返す。なければ None"""
    found = []

    def check(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, len(name))
            if name.value == WINDOW_CLASS:
                found.append(hwnd)
        return True

    user32.EnumWindows(ENUM_PROC(check), 0)
    return found[0] if found else None


BROWSERS = []  # アプリの終了時に閉じるブラウザ
STARTING = threading.Lock()  # ブラウザの起動中に持つ


def interrupt():
    """Ctrl+C での終了時に、ブラウザが残らないようにする。以後、新しいブラウザは起動しない"""
    # 起動の途中なら、終わるのを待ってから閉じる。隠れたまま残ると気付けない
    STARTING.acquire()
    for browser in BROWSERS:
        try:
            # Ctrl+C は同じコンソールの ChromeDriver にも届き、Chrome と一緒に終わる
            browser.driver.service.process.wait(INTERRUPT_SECONDS)
        except subprocess.TimeoutExpired:
            browser.quit()


def shutdown():
    """アプリを起動し直す前に、ブラウザを閉じる。以後、新しいブラウザは起動しない"""
    STARTING.acquire()
    for browser in BROWSERS:
        try:
            browser.quit()
        except Exception as e:
            print("ブラウザの終了エラー:", type(e).__name__, e)


class BrowserWindow:
    """ブクログの情報取得に使う Chrome。普段はウィンドウを隠しておく

    ヘッドレスでは途中から表示に切り替えられないので、普通に起動してウィンドウだけを隠す。
    """

    def __init__(self):
        self.options = webdriver.ChromeOptions()
        self.options.set_capability("pageLoadStrategy", "eager")
        # 隠すまでの間に一瞬見えてしまわないよう、画面の外で起動する
        self.options.add_argument("--window-position=-32000,-32000")
        with STARTING:
            service = webdriver.ChromeService()
            if sys.stdout is None:
                # アプリにコンソールがないと、ChromeDriver のコンソールが開いてしまう
                service.creation_flags = subprocess.CREATE_NO_WINDOW
            self.driver = webdriver.Chrome(options=self.options, service=service)
            BROWSERS.append(self)
        # 終了時に必ず閉じる。カメラのスレッドが画面を参照したままだと、自動では閉じない
        atexit.register(self.quit)
        self.setup()

    def quit(self):
        # ChromeDriver がもう終わっていると、quit は応答を待って 16 秒ほど戻ってこない
        if self.is_driver_running():
            self.driver.quit()

    def is_driver_running(self):
        return self.driver.service.process.poll() is None

    def is_responding(self):
        """ブラウザが閉じられていなければ True を返す"""
        try:
            self.driver.current_url
            return True
        except WebDriverException:
            return False

    def setup(self):
        self.driver.implicitly_wait(0)
        self.placed = False
        pid = self.driver.capabilities.get("goog:processID")
        limit = time.monotonic() + FIND_SECONDS
        self.hwnd = find_window(pid)
        while self.hwnd is None and time.monotonic() < limit:
            time.sleep(0.1)
            self.hwnd = find_window(pid)
        self.hide()

    def restart(self):
        """閉じられたブラウザを起動し直す。各タブが持っている driver は、そのまま使える"""
        try:
            self.driver.close()
        except WebDriverException:
            pass  # もう閉じている
        self.driver.start_session(self.options.to_capabilities())
        self.setup()

    def exists(self):
        return bool(self.hwnd and user32.IsWindow(self.hwnd))

    def hide(self):
        if self.exists():
            user32.ShowWindow(self.hwnd, SW_HIDE)

    def show(self):
        if not self.exists():
            return
        if not self.placed:
            self.place()
        minimized = user32.IsIconic(self.hwnd)
        user32.ShowWindow(self.hwnd, SW_RESTORE if minimized else SW_SHOW)
        # アプリの後ろに隠れないよう、いったん最前面にする
        for order in (HWND_TOPMOST, HWND_NOTOPMOST):
            user32.SetWindowPos(self.hwnd, order, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)

    def place(self):
        """画面の外で起動したウィンドウを、画面の中に置く"""
        # 画面の拡大率によって大きさが変わらないよう、実際のピクセル数で扱う
        before = user32.SetThreadDpiAwarenessContext(DPI_PER_MONITOR_AWARE_V2)
        area = wintypes.RECT()
        user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(area), 0)
        rect = wintypes.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(rect))
        width = min(rect.right - rect.left, area.right - area.left)
        height = min(rect.bottom - rect.top, area.bottom - area.top)
        user32.SetWindowPos(
            self.hwnd,
            None,
            area.left + (area.right - area.left - width) // 2,
            area.top + (area.bottom - area.top - height) // 2,
            width,
            height,
            0,
        )
        user32.SetThreadDpiAwarenessContext(before)
        self.placed = True


class BrowserSwitch:
    """右上に置く、ブクログのブラウザの表示を切り替えるスイッチ"""

    def __init__(self, page, browser, config):
        self.page = page
        self.browser = browser
        self.config = config
        self.lock = threading.Lock()
        self.toggle = ft.Switch(
            label="ブラウザ",
            value=False,
            tooltip="ブクログの情報取得に使っているブラウザを表示します",
            on_change=lambda _: self.on_toggle(),
        )
        page.overlay.append(ft.Container(self.toggle, top=14, right=150))
        page.update()

    def on_toggle(self):
        with self.lock:
            if not self.toggle.value:
                self.browser.hide()
                return
            if not self.browser.exists() and not self.reopen():
                return
            self.browser.show()
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self):
        """表示中のブラウザが × で閉じられたら、隠した状態で開き直す"""
        while True:
            time.sleep(WATCH_INTERVAL)
            with self.lock:
                if not self.toggle.value:
                    return
                # ほかの処理の途中なら、終わるのを待ってから開き直す
                if self.browser.exists() or util.has_open_dialog(self.page):
                    continue
                self.reopen()
                self.set_value(False)
                return

    def reopen(self):
        """ブラウザを開き直してログインする。できたら True を返す"""
        try:
            with util.OpenWaitDialog(self.page, "ブラウザを開き直し中…") as wait:
                self.browser.restart()
                util.login_booklog(self.config, self.browser, wait)
            return True
        except Exception as e:
            print("ブラウザの起動エラー:", type(e).__name__, e)
            self.set_value(False)
            util.open_error_dialog(self.page, "ブラウザを開き直せませんでした")
            return False

    def set_value(self, value):
        self.toggle.value = value
        self.toggle.update()
