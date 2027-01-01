import base64
import json
import threading
import time
import winsound

import cv2
import flet as ft

import isbn_reader
import util

# 最後に使ったカメラの番号を覚えておくファイル
SETTINGS_FILE = "camera.json"
MAX_CAMERAS = 4
PREVIEW_WIDTH = 320
PREVIEW_HEIGHT = 180
# タブの切り替えやダイアログの直後は、この秒数が過ぎるまで入力しない
SETTLE_SECONDS = 1
SHUTDOWN_SECONDS = 10  # 終了時に、カメラの処理が終わるのを待つ上限
# 入力した本がこの秒数続けて映らなければ、同じ本でももう一度入力する
LEAVE_SECONDS = 5
STILL_FRAMES = 6  # 同じ映像がこの回数続いたら、読み取る間隔を空ける
PREVIEW_INTERVAL = 1 / 15


def load_camera_index():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return int(json.load(f)["index"]) % MAX_CAMERAS
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def save_camera_index(index):
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump({"index": index}, f)


def open_capture(start):
    """start 番から順に、映像の届くカメラを探す。(カメラ, 番号) を返し、なければ (None, start)"""
    for offset in range(MAX_CAMERAS):
        index = (start + offset) % MAX_CAMERAS
        capture = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if capture.isOpened():
            width = capture.get(cv2.CAP_PROP_FRAME_WIDTH)
            height = capture.get(cv2.CAP_PROP_FRAME_HEIGHT)
            # 細い線まで写るよう高い解像度にする。スマートフォンなど縦長のカメラもある
            size = (1080, 1920) if height > width else (1920, 1080)
            # 無圧縮のままだと、高い解像度ではコマ数が大きく落ちる
            capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter.fourcc(*"MJPG"))
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
            if capture.read()[0]:
                return capture, index
        capture.release()
    return None, start


def encode_preview(frame):
    """表示用に縮小した JPEG を base64 で返す"""
    h, w = frame.shape[:2]
    scale = min(PREVIEW_WIDTH / w, PREVIEW_HEIGHT / h)
    view = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    _, data = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return base64.b64encode(data).decode()


PANELS = []  # アプリの終了時に止めるカメラ


def shutdown():
    """アプリの終了時に、カメラの処理が終わるのを待つ

    文字認識の途中で Python が終了すると、使用中の一時ファイルを消そうとしてエラーになる。
    """
    for panel in PANELS:
        panel.stopping.set()
    for panel in PANELS:
        for thread in panel.threads:
            thread.join(SHUTDOWN_SECONDS)


class IsbnScanner:
    """カメラで読み取った ISBN を、開いているタブの入力欄に入れて Enter を押したのと同じ動きをさせる

    get_view は、開いているタブの中身を返す関数。入力欄は、その text 属性にあるものとする。
    """

    ENTERED = "{} を入力しました"

    def __init__(self, page, get_view):
        self.page = page
        self.get_view = get_view
        self.stopping = threading.Event()
        self.barcode_seen = 0.0
        self.accepting = threading.Lock()
        self.entering = False  # 入力した内容を、タブが処理している間は True
        self.view = None
        self.unsettled = 0.0  # 最後にタブやダイアログが変わった時刻
        # タブごとに、入力した ISBN が最後に映った時刻。キーは (タブの id, ISBN)
        self.last_seen = {}

    def set_status(self, message):
        """読み取りの様子を表示する"""
        raise NotImplementedError

    def notify(self):
        """読み取ったことを音で知らせる"""
        raise NotImplementedError

    def is_closed(self):
        return self.page.loop.is_closed()

    def watch_screen(self):
        """タブの切り替えと、ダイアログが開いていることを記録する"""
        view = self.get_view()
        if view is not self.view or self.entering or util.has_open_dialog(self.page):
            self.view = view
            self.unsettled = time.monotonic()

    def accept(self, isbn, taken, confirmed):
        """taken に撮影したコマから読んだ ISBN を、入力してよい状況なら入力する"""
        with self.accepting:
            # 入力を待つ間も、ほかのタブを開いている間も、映った時刻は記録する
            for key, seen in self.last_seen.items():
                if key[1] == isbn and taken - seen <= LEAVE_SECONDS:
                    self.last_seen[key] = max(taken, seen)
            if not confirmed or self.stopping.is_set():
                return
            # 検索中やダイアログの表示中は待つ。前のタブのときに撮ったコマも使わない
            self.watch_screen()
            if taken - self.unsettled < SETTLE_SECONDS:
                return
            # 映り続けている本を、同じタブに何度も入力しない
            key = id(self.view), isbn
            if key in self.last_seen and taken - self.last_seen[key] <= LEAVE_SECONDS:
                return
            self.last_seen[key] = taken
            self.entering = True
        self.notify()
        # 検索には時間がかかるので、その間も映像と読み取りが止まらないよう別に動かす
        threading.Thread(target=self.enter, args=(self.view, isbn), daemon=True).start()

    def skip_seen(self, view):
        """今映っている本を、view にはもう入力したものとして扱う

        読み取った本の検索ボタンで開いたタブで、同じ本をもう一度検索しないため。
        """
        with self.accepting:
            limit = time.monotonic() - LEAVE_SECONDS
            for (_, isbn), seen in list(self.last_seen.items()):
                if seen >= limit:
                    key = id(view), isbn
                    self.last_seen[key] = max(seen, self.last_seen.get(key, 0))

    def enter(self, view, isbn):
        try:
            self.set_status(self.ENTERED.format(isbn))
            type_isbn(self.page, view.text, isbn)
        except Exception as e:
            if self.is_closed():
                return
            print("カメラからの入力エラー:", type(e).__name__, e)
            self.set_status("{} の処理に失敗しました".format(isbn))
        finally:
            self.entering = False


class CameraPanel(IsbnScanner):
    """右上のスイッチで ON/OFF する、全タブ共通のカメラ。この PC につないだものを使う"""

    def __init__(self, page, get_view):
        super().__init__(page, get_view)
        self.toggling = threading.Lock()
        PANELS.append(self)
        self.switching = threading.Event()
        # 撮影と読み取りを別のスレッドで行い、最新の 1 コマだけを受け渡す
        self.frame_ready = threading.Condition()
        self.frame = None
        self.frame_time = 0.0
        self.threads = []

        self.toggle = ft.Switch(
            label="カメラ",
            tooltip="読み取った ISBN を、開いているタブに入力します",
            on_change=lambda _: self.on_toggle(),
        )
        self.image = ft.Image(
            src="",
            width=PREVIEW_WIDTH,
            height=PREVIEW_HEIGHT,
            fit=ft.ImageFit.CONTAIN,
            gapless_playback=True,
            visible=False,
        )
        self.status = ft.Text("", size=12, max_lines=2, expand=True)
        self.panel = ft.GestureDetector(
            ft.Container(
                ft.Column(
                    [
                        ft.Container(
                            self.image,
                            width=PREVIEW_WIDTH,
                            height=PREVIEW_HEIGHT,
                            bgcolor=ft.Colors.BLACK,
                        ),
                        ft.Container(
                            ft.Row(
                                [
                                    self.status,
                                    ft.IconButton(
                                        ft.Icons.CAMERASWITCH,
                                        icon_size=18,
                                        tooltip="カメラを切り替え",
                                        on_click=lambda _: self.switch(),
                                    ),
                                ]
                            ),
                            width=PREVIEW_WIDTH,
                            height=44,
                            padding=ft.padding.only(left=12, right=4),
                        ),
                    ],
                    spacing=0,
                    tight=True,
                ),
                bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
                border_radius=8,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                shadow=ft.BoxShadow(blur_radius=12, color=ft.Colors.BLACK54),
            ),
            right=24,
            bottom=24,
            visible=False,
            mouse_cursor=ft.MouseCursor.MOVE,
            drag_interval=20,
            on_pan_update=self.on_drag,
        )
        # 画面の配置を変えないよう、上に重ねて表示する
        page.overlay.extend(
            [ft.Container(self.toggle, top=14, right=20), self.panel]
        )
        page.update()

    def on_drag(self, e):
        """一覧に重なって邪魔なときのために、ドラッグで動かせるようにする"""
        right = self.page.width - PREVIEW_WIDTH
        bottom = self.page.height - PREVIEW_HEIGHT - 44
        self.panel.right = min(max(self.panel.right - e.delta_x, 0), max(right, 0))
        self.panel.bottom = min(max(self.panel.bottom - e.delta_y, 0), max(bottom, 0))
        self.panel.update()

    def on_toggle(self):
        # 続けて切り替えられても、始める処理と終える処理が重ならないようにする
        with self.toggling:
            if self.toggle.value and not self.threads:
                self.start()
            elif not self.toggle.value and self.threads:
                self.stop()

    def start(self):
        self.stopping.clear()
        self.switching.clear()
        self.frame = None
        self.last_seen.clear()
        self.unsettled = time.monotonic()
        self.image.visible = False
        self.status.value = "カメラを準備中…"
        self.panel.visible = True
        self.panel.update()
        targets = [self.capture_loop, self.barcode_loop]
        if isbn_reader.can_read_text():
            targets.append(self.text_loop)
        self.threads = [threading.Thread(target=t, daemon=True) for t in targets]
        for thread in self.threads:
            thread.start()

    def stop(self):
        self.stopping.set()
        self.panel.visible = False
        self.panel.update()
        for thread in self.threads:
            thread.join()
        self.threads = []

    def switch(self):
        self.set_status("カメラを切り替え中…")
        self.switching.set()

    def set_status(self, message):
        if not self.stopping.is_set():
            self.status.value = message
            self.refresh(self.status)

    def notify(self):
        winsound.MessageBeep()

    def refresh(self, control):
        """control の表示を更新する。アプリの画面が閉じたあとなら、カメラの処理を終わらせる"""
        try:
            control.update()
        except RuntimeError:
            # 画面が閉じてから shutdown が呼ばれるまでの間も、映像は届き続ける
            if not self.is_closed():
                raise
            self.stopping.set()

    def capture_loop(self):
        index = load_camera_index()
        capture = None
        shown = 0.0
        try:
            while not self.stopping.is_set():
                if capture is None or self.switching.is_set():
                    if self.switching.is_set():
                        index += 1
                    if capture:
                        capture.release()
                    capture, index = open_capture(index)
                    if capture is None:
                        self.switching.clear()
                        self.set_status(
                            "カメラを開けません。接続と、ほかのアプリで使っていないかを確認してください"
                        )
                        self.stopping.wait(3)
                        continue
                    if self.switching.is_set():
                        self.switching.clear()
                        save_camera_index(index)
                    self.set_status(
                        "バーコードを映してください。ない本は、ISBN の文字を中央に"
                    )
                ok, frame = capture.read()
                if not ok:
                    # 途中で抜かれたときなど。開き直しを試みる
                    capture.release()
                    capture = None
                    continue
                self.watch_screen()
                with self.frame_ready:
                    self.frame = frame
                    self.frame_time = time.monotonic()
                    self.frame_ready.notify_all()
                if time.monotonic() - shown >= PREVIEW_INTERVAL:
                    shown = time.monotonic()
                    self.image.src_base64 = encode_preview(frame)
                    self.image.visible = True
                    self.refresh(self.image)
        finally:
            if capture:
                capture.release()

    def frames(self, interval):
        """新しいコマを白黒にし、撮影した時刻と一緒に順に返す

        つけたままでも PC の負担にならないよう、interval 秒ずつ間を空ける。
        同じ映像が続くときは、何度読んでも結果は変わりにくいので、さらに間を空ける。
        """
        shown = 0.0
        last = None
        still = 0
        while not self.stopping.wait(interval if still < STILL_FRAMES else 1):
            with self.frame_ready:
                if self.frame is None or self.frame_time == shown:
                    self.frame_ready.wait(0.2)
                    continue
                shown = self.frame_time
                frame = self.frame
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA)
            same = last is not None and cv2.absdiff(small, last).mean() < 2
            still = still + 1 if same else 0
            last = small
            yield shown, gray

    def barcode_loop(self):
        detector = cv2.barcode.BarcodeDetector()
        votes = isbn_reader.barcode_votes()
        for taken, gray in self.frames(0.05):
            isbn = isbn_reader.read_barcode(gray, detector)
            if isbn:
                self.barcode_seen = time.monotonic()
            self.accept(isbn, taken, votes.add(isbn))

    def text_loop(self):
        votes = isbn_reader.text_votes()
        for taken, gray in self.frames(0.3):
            # バーコードが読めている間は、重い文字認識をしない
            if time.monotonic() - self.barcode_seen < 1:
                continue
            isbn = isbn_reader.read_text(gray)
            self.accept(isbn, taken, votes.add(isbn))


def type_isbn(page, text, isbn):
    """入力欄に ISBN を入れて、Enter を押したのと同じ動きをさせる"""
    if text.on_submit is None:
        # 「書棚変更」の入力欄では Enter は改行なので、行を足すだけにする
        lines = [line for line in (text.value or "").split("\n") if line.strip()]
        if isbn not in lines:
            text.value = "\n".join(lines + [isbn]) + "\n"
            text.update()
        return
    text.value = isbn
    text.update()
    for name, handler in (("change", text.on_change), ("submit", text.on_submit)):
        if handler:
            handler(ft.ControlEvent(text.uid, name, isbn, text, page))
