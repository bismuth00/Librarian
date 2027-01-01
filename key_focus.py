import asyncio
import ctypes

import flet as ft

import util

VK_SHIFT = 0x10
VK_CAPITAL = 0x14
NUMPAD_KEYS = {"Decimal": ".", "Subtract": "-", "Add": "+", "Multiply": "*", "Divide": "/"}

# 打ち始めてから、この秒数だけ手が止まったら、入力欄に抜けがないかを確かめる
SETTLE_SECONDS = 0.05

user32 = ctypes.WinDLL("user32")
user32.VkKeyScanW.argtypes = [ctypes.c_wchar]
user32.VkKeyScanW.restype = ctypes.c_short


def to_char(key, shift):
    """キーの名前を、打ったときに入る文字にする。文字の入らないキーなら None を返す

    Flet からは「A」「2」のようなキーの名前と Shift の有無しか届かないので、
    実際に入る文字は、使っているキーボードの配列で調べる。
    """
    if key.startswith("Numpad "):
        name = key.removeprefix("Numpad ")
        return name if len(name) == 1 else NUMPAD_KEYS.get(name)
    if len(key) != 1:
        return None
    # 英字は小文字で調べる。大文字だと、Shift を押したときの文字とみなされる
    scan = user32.VkKeyScanW(key.lower())
    if scan == -1:
        return None
    state = (ctypes.c_ubyte * 256)()
    state[VK_SHIFT] = 0x80 if shift else 0
    state[VK_CAPITAL] = user32.GetKeyState(VK_CAPITAL) & 1
    buffer = ctypes.create_unicode_buffer(8)
    # 最後の 4 は、キーボードの状態を変えずに調べる指定
    count = user32.ToUnicode(scan & 0xFF, 0, state, buffer, len(buffer), 4)
    return buffer.value if count == 1 and buffer.value.isprintable() else None


class KeyFocus:
    """どこにもフォーカスがないときに文字を打ち始めたら、開いているタブの入力欄に入れる

    views は全タブの中身、get_view は開いているタブの中身を返す関数。
    入力欄は、その text 属性にあるものとする。

    日本語入力がオンの間に打ったキーは、フォーカスがないとアプリまで届かない。
    そこで、タブを開いたときに入力欄を選び、欄の外を押しても選んだままにしておく。
    表の文字を選択したときなどは、コピーできるようにフォーカスを移す。

    イベントの処理は、打った順を保つために async にしている。
    """

    def __init__(self, page, views, get_view):
        self.page = page
        self.get_view = get_view
        self.focused = None  # フォーカスのある入力欄
        self.target = None  # 打ち始めた文字を入れている途中の入力欄
        self.expected = ""  # target に入っているはずの内容
        self.timer = None
        if page.web:
            # 打った文字が届くまでに時間がかかり、順番どおりに入れられない
            self.focus()
            return
        for view in views:
            view.text.on_focus = self.on_focus
            view.text.on_blur = self.on_blur
            # 何か登録しておくと、欄の外を押してもフォーカスが外れない
            view.text.on_tap_outside = self.on_tap_outside
        page.on_keyboard_event = self.on_key
        page.update()
        self.focus()

    def focus(self):
        self.get_view().text.focus()

    async def on_focus(self, e):
        self.focused = e.control
        if self.target is e.control:
            # 1 行の入力欄は、フォーカスが移ると中身がすべて選択され、次の文字で消えてしまう。
            # 移ったあとに値を入れると、選択が外れて末尾から続けて打てる
            self.fill()

    async def on_blur(self, e):
        if self.focused is e.control:
            self.focused = None
        if self.target is e.control:
            self.target = None

    async def on_tap_outside(self, e):
        pass

    async def on_key(self, e):
        text = self.get_view().text
        if self.target is not text:
            # フォーカスがあれば、打った文字はそのまま入力欄に入っている
            if self.focused is text or util.has_open_dialog(self.page):
                return
            self.target = None
        char = None if e.ctrl or e.alt or e.meta else to_char(e.key, e.shift)
        if self.target:
            if char is None:
                # Enter で検索が始まる前に、抜けを直しておく
                self.finish()
                return
        # スペースは、選んでいるボタンを押すキーでもあるので、打ち始めとはみなさない
        elif char is None or char == " ":
            return
        else:
            self.target = text
            self.expected = text.value or ""
            text.focus()
        self.expected += char
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(SETTLE_SECONDS, self.finish)

    def finish(self):
        """フォーカスが移る前後に打った文字の抜けを直し、あとは普通の入力に任せる"""
        if self.target:
            # 大文字と小文字だけの違いは、直接入った文字のほうが正しい
            if (self.target.value or "").lower() != self.expected.lower():
                self.fill()
            self.target = None

    def fill(self):
        text = self.target
        text.value = self.expected
        text.update()
        if text.on_change:
            text.on_change(
                ft.ControlEvent(text.uid, "change", text.value, text, self.page)
            )
