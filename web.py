"""スマートフォンなど、ほかの端末のブラウザでもアプリを開けるようにする

待ち受けるのはこの PC の中(127.0.0.1)だけ。ほかの端末には Tailscale などで中継する。
中継の先で誰が開いても使われないよう、暗証番号を入れるまで、どのページも出さない。

ウィンドウと同じプロセスで動かして、ブクログ用のブラウザや保存するデータを共有する。
"""

import asyncio
import functools
import getpass
import hashlib
import hmac
import html
import json
import logging
import math
import os
import secrets
import socket
import shutil
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs

import requests

import util
import web_camera

# 暗証番号を確かめるための値。このファイルがあれば、ブラウザで使う設定が済んでいる
SETTINGS_FILE = "web.json"
HOST = "127.0.0.1"
DEFAULT_PORT = 8550
MIN_PIN_LENGTH = 6
COOKIE = "librarian"
COOKIE_SECONDS = 90 * 24 * 60 * 60
# 続けてこの回数まちがえたら、しばらく受け付けない
MAX_FAILURES = 5
LOCK_SECONDS = 5 * 60
MAX_BODY = 4096
# 通信が切れてから、切れたと分かるまでの秒数の上限
NOTICE_SECONDS = 60
# ホーム画面に加えるときに、ブラウザがログインの印を付けずに読み込むもの。アプリの名前とアイコンだけが入っている
PUBLIC_PATHS = ("/manifest.json", "/favicon.png", "/icons/")
CAMERA_PATH = "/camera"  # 端末のカメラの映像を受け取る
SCRIPTS = ("camera.js", "tap.js")  # Flet のページに加えるスクリプト
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VERSION_PATH = "/version"  # 端末で開いているページが古くないかを確かめる
MAX_IMAGE = 2 * 1024 * 1024
WINDOW_PATH = "/open-window"  # 動いているアプリに、ウィンドウを開いてもらう

LOGIN_PAGE = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>蔵書管理</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font-family: sans-serif; max-width: 320px; margin: 20vh auto 0; padding: 0 16px; }}
h1 {{ font-size: 24px; }}
input, button {{ width: 100%; box-sizing: border-box; font-size: 18px; padding: 12px; margin-top: 12px; }}
p {{ color: #c62828; }}
</style>
</head>
<body>
<h1>蔵書管理</h1>
<form method="post" action="/login">
<label for="pin">暗証番号</label>
<input id="pin" name="pin" type="password" autocomplete="current-password" required autofocus>
<button>開く</button>
</form>
<p role="alert">{message}</p>
</body>
</html>
"""


def is_enabled():
    return os.path.exists(SETTINGS_FILE)


def load_settings():
    with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
        settings = json.load(f)
    return {
        "salt": bytes.fromhex(settings["salt"]),
        "hash": bytes.fromhex(settings["hash"]),
        "key": bytes.fromhex(settings["key"]),
        "port": int(settings.get("port", DEFAULT_PORT)),
    }


def hash_pin(pin, salt):
    return hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1)


def save_pin(pin):
    salt = secrets.token_bytes(16)
    settings = {
        "salt": salt.hex(),
        "hash": hash_pin(pin, salt).hex(),
        # ログインの印に使う鍵。暗証番号を決め直すと変わり、前のログインは無効になる
        "key": secrets.token_hex(32),
        "port": DEFAULT_PORT,
    }
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=1)


def setup():
    """初めて使うときに、暗証番号を決めてもらう"""
    print("ブラウザで開くときの暗証番号を決めてください({}文字以上)。".format(MIN_PIN_LENGTH))
    print("入力した文字は、画面に表示されません。")
    while True:
        pin = getpass.getpass("暗証番号: ").strip()
        if len(pin) < MIN_PIN_LENGTH:
            print("{}文字以上にしてください。".format(MIN_PIN_LENGTH))
        elif getpass.getpass("もう一度: ").strip() != pin:
            print("同じ暗証番号ではありません。")
        else:
            save_pin(pin)
            return


def sign(settings, text):
    return hmac.new(settings["key"], text.encode(), hashlib.sha256).hexdigest()


def create_token(settings):
    limit = str(int(time.time()) + COOKIE_SECONDS)
    return "{}.{}".format(limit, sign(settings, limit))


def is_valid_token(settings, token):
    limit, _, signature = token.partition(".")
    if not hmac.compare_digest(signature.encode(), sign(settings, limit).encode()):
        return False
    return int(limit) > time.time()


def handle_loop_error(loop, context):
    """待ち受けの裏で起きた例外を表示する。端末が先に通信を切っただけのものは、表示しない

    Windows の asyncio は、ブラウザを閉じるなどして切れた通信を片付けるときに、
    もう切れているという例外を起こす。アプリへの切断の知らせは、その前に済んでいる。
    """
    if isinstance(
        context.get("exception"), (ConnectionResetError, ConnectionAbortedError)
    ) and "_call_connection_lost" in context.get("message", ""):
        return
    loop.default_exception_handler(context)


class PinGate:
    """暗証番号を入れた端末だけを、app に通す"""

    def __init__(self, app, settings, open_window):
        self.app = app
        self.settings = settings
        self.open_window = open_window
        self.lock = threading.Lock()
        self.failures = 0
        self.locked_until = 0

    async def __call__(self, scope, receive, send):
        from starlette.requests import HTTPConnection
        from starlette.responses import Response

        if scope["type"] == "lifespan":
            asyncio.get_running_loop().set_exception_handler(handle_loop_error)
            await self.app(scope, receive, send)
            return
        token = HTTPConnection(scope).cookies.get(COOKIE, "")
        allowed = is_valid_token(self.settings, token)
        if scope["type"] == "websocket":
            if allowed:
                await self.app(scope, receive, send)
            else:
                await send({"type": "websocket.close", "code": 1008})
            return
        request = scope["method"], scope["path"]
        if request == ("POST", "/login"):
            response = await self.login(scope, receive)
        elif not allowed and not (
            request[0] == "GET" and request[1].startswith(PUBLIC_PATHS)
        ):
            response = self.login_page("", 401)
        elif request == ("POST", WINDOW_PATH):
            self.open_window()
            response = Response(status_code=204)
        elif request == ("GET", VERSION_PATH):
            response = Response(script_version(), headers={"Cache-Control": "no-store"})
        elif request == ("POST", CAMERA_PATH):
            response = await self.read_image(scope, receive)
        else:
            await self.app(scope, receive, self.without_old_cache(send))
            return
        await response(scope, receive, send)

    def without_old_cache(self, send):
        """アプリを新しくしたあとに、端末に残っている古いページが使われないようにする"""

        async def send_checked(message):
            if message["type"] == "http.response.start":
                # 使う前に、変わっていないかを確かめさせる。変わっていなければ、送り直さない
                headers = [*message.get("headers", []), (b"cache-control", b"no-cache")]
                message = {**message, "headers": headers}
            await send(message)

        return send_checked

    def login_page(self, message, status):
        from starlette.responses import HTMLResponse

        return HTMLResponse(
            LOGIN_PAGE.format(message=html.escape(message)),
            status,
            headers={"Cache-Control": "no-store"},
        )

    async def read_body(self, scope, receive, limit):
        """送られた内容を返す。limit より長ければ None を返す"""
        from starlette.requests import Request

        body = b""
        async for chunk in Request(scope, receive).stream():
            body += chunk
            if len(body) > limit:
                return None
        return body

    async def read_image(self, scope, receive):
        """端末のカメラの 1 コマから ISBN を読み取り、その端末で開いているタブに入力する"""
        from starlette.concurrency import run_in_threadpool
        from starlette.requests import Request
        from starlette.responses import JSONResponse, Response

        session = Request(scope).query_params.get("session", "")
        scanner = web_camera.scanners.get(session)
        if scanner is None:
            return Response(status_code=404)
        image = await self.read_body(scope, receive, MAX_IMAGE)
        if image is None:
            return Response(status_code=413)
        return JSONResponse(await run_in_threadpool(scanner.read, image))

    async def login(self, scope, receive):
        from starlette.concurrency import run_in_threadpool
        from starlette.responses import RedirectResponse

        body = await self.read_body(scope, receive, MAX_BODY)
        if body is None:
            return self.login_page("暗証番号が長すぎます", 413)
        pin = parse_qs(body.decode("utf-8", "replace")).get("pin", [""])[0].strip()
        error = await run_in_threadpool(self.check_pin, pin)
        if error:
            return self.login_page(error, 403)
        response = RedirectResponse("/", 303)
        response.set_cookie(
            COOKIE,
            create_token(self.settings),
            max_age=COOKIE_SECONDS,
            httponly=True,
            samesite="lax",
            secure=scope["scheme"] == "https",
        )
        return response

    def check_pin(self, pin):
        """暗証番号を確かめる。違えば、その理由を返す"""
        # 同時に送って回数の制限をすり抜けられないよう、1 つずつ確かめる
        with self.lock:
            if time.monotonic() < self.locked_until:
                return "まちがいが続いたので、しばらく受け付けません。数分待ってください"
            found = hash_pin(pin, self.settings["salt"])
            if hmac.compare_digest(found, self.settings["hash"]):
                self.failures = 0
                return None
            self.failures += 1
            if self.failures >= MAX_FAILURES:
                self.failures = 0
                self.locked_until = time.monotonic() + LOCK_SECONDS
            return "暗証番号が違います"


def request_window():
    """同じ設定のアプリがもう動いていれば、そのアプリにウィンドウを開いてもらう"""
    settings = load_settings()
    session = requests.Session()
    # この PC の中への通信なので、プロキシを通さない
    session.trust_env = False
    try:
        response = session.post(
            "http://{}:{}{}".format(HOST, settings["port"], WINDOW_PATH),
            cookies={COOKIE: create_token(settings)},
            timeout=(1, 5),
        )
    except requests.RequestException:
        return False
    return response.status_code == 204


class Reconnect:
    """通信が切れてつなぎ直したときに、閉じたはずのダイアログが残らないようにする

    Flet は、つなぎ直す前に出していたダイアログを閉じられず、画面を操作できなくなる。
    ダイアログが出ていたかもしれないときは、ページを読み込み直す。開いている内容はそのまま残る。
    """

    def __init__(self, page):
        self.page = page
        self.closed = -math.inf  # 最後にダイアログを閉じた時刻
        self.lost = None  # 通信が切れたと分かった時刻
        self.reloading = False
        self.close_dialog = page.close
        page.close = self.close
        page.on_disconnect = self.on_disconnect
        page.on_connect = self.on_connect

    def close(self, dialog):
        self.closed = time.monotonic()
        self.close_dialog(dialog)

    def on_disconnect(self, _):
        self.lost = time.monotonic()

    def on_connect(self, _):
        lost, self.lost = self.lost or time.monotonic(), None
        if self.reloading:
            self.reloading = False
            return
        # 切れたことは、少し遅れて分かる
        if util.has_open_dialog(self.page) or self.closed > lost - NOTICE_SECONDS:
            self.reloading = True
            self.page.launch_url("/", web_window_name="_self")


@functools.cache
def script_version():
    """起動したときのスクリプトの版"""
    digest = hashlib.sha256()
    for name in SCRIPTS:
        with open(os.path.join(SCRIPT_DIR, name), "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()[:8]


def create_assets():
    """Flet のページにスクリプトを加えて、その置き場所を返す"""
    import flet_web

    # 参照がなくなると消えるので、アプリが終わるまで持っておく
    global assets
    assets = tempfile.TemporaryDirectory(prefix="librarian-")
    for name in SCRIPTS:
        shutil.copy(os.path.join(SCRIPT_DIR, name), assets.name)
    with open(
        os.path.join(flet_web.get_package_web_dir(), "index.html"), encoding="utf-8"
    ) as f:
        page = f.read()
    # 内容を変えたときに、端末に残っている古いスクリプトが使われないよう、版を付ける
    tags = "".join(
        '<script src="{}?v={}"></script>\n'.format(name, script_version())
        for name in SCRIPTS
    )
    with open(os.path.join(assets.name, "index.html"), "w", encoding="utf-8") as f:
        f.write(page.replace("</body>", tags + "</body>"))
    return assets.name


def start(main, open_window):
    """待ち受けを裏で始めて、ポートを返す。ポートがふさがっていれば OSError を起こす"""
    settings = load_settings()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        # 付けないと、Windows ではほかのアプリも同じポートを使えてしまう
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((HOST, settings["port"]))
    except OSError:
        sock.close()
        raise

    # 使わないときの起動を遅くしないよう、ここで読み込む
    import flet_web.fastapi
    import uvicorn

    app = flet_web.fastapi.app(
        main,
        app_name="蔵書管理",
        app_description="蔵書管理",
        assets_dir=create_assets(),
    )
    config = uvicorn.Config(
        PinGate(app, settings, open_window),
        # コンソールなしで動かすと、標準のログの設定は使えない
        log_config=None,
        log_level=logging.WARNING,
    )
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, args=([sock],), daemon=True).start()
    return settings["port"]
