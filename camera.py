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
PREVIEW_WIDTH = 640
PREVIEW_HEIGHT = 360
TABLE_WIDTH = 1040
TABLE_HEIGHT = 300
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
    """表示用に縮小し、文字認識の範囲を枠で示した JPEG を base64 で返す"""
    h, w = frame.shape[:2]
    scale = min(PREVIEW_WIDTH / w, PREVIEW_HEIGHT / h)
    view = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    h, w = view.shape[:2]
    dx = int(w * (1 - isbn_reader.TEXT_AREA[0]) / 2)
    dy = int(h * (1 - isbn_reader.TEXT_AREA[1]) / 2)
    cv2.rectangle(view, (dx, dy), (w - dx, h - dy), (0, 200, 0), 2)
    _, data = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return base64.b64encode(data).decode()


class CameraDialog:
    """カメラに本をかざし、続けて読み取る画面

    読み取るたびに on_isbn(isbn) を呼び、返ってきた本の情報を一覧に表示する。
    同じ本は、画面を閉じるまで一度しか読み取らない。
    """

    def __init__(self, page, on_isbn):
        self.page = page
        self.on_isbn = on_isbn
        self.stopping = threading.Event()
        self.switching = threading.Event()
        # 撮影と読み取りを別のスレッドで行い、最新の 1 コマだけを受け渡す
        self.frame_ready = threading.Condition()
        self.frame = None
        self.frame_number = 0
        self.barcode_seen = 0.0
        self.reading = threading.Lock()
        self.seen = set()
        self.threads = []

        self.image = ft.Image(
            src_base64=None,
            src="",
            width=PREVIEW_WIDTH,
            height=PREVIEW_HEIGHT,
            fit=ft.ImageFit.CONTAIN,
            gapless_playback=True,
            visible=False,
        )
        self.status = ft.Text("カメラを準備中…", size=16)
        self.table = ft.DataTable(
            columns=[
                ft.DataColumn(ft.Text("")),
                ft.DataColumn(ft.Text("ASIN")),
                ft.DataColumn(ft.Text("書名")),
                ft.DataColumn(ft.Text("作者")),
                ft.DataColumn(ft.Text("カテゴリ")),
            ],
            width=TABLE_WIDTH,
        )
        self.switch_button = ft.TextButton(
            "カメラを切り替え",
            icon=ft.Icons.CAMERASWITCH,
            on_click=lambda _: self.switch(),
        )
        self.close_button = ft.FilledButton("閉じる", on_click=lambda _: self.close())
        self.dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("カメラで読み取り"),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Container(
                                self.image,
                                width=PREVIEW_WIDTH,
                                height=PREVIEW_HEIGHT,
                                bgcolor=ft.Colors.BLACK,
                            ),
                            ft.Container(self.status, expand=True),
                        ],
                        width=TABLE_WIDTH,
                        spacing=24,
                    ),
                    ft.Column(
                        [self.table], height=TABLE_HEIGHT, scroll=ft.ScrollMode.AUTO
                    ),
                ],
                tight=True,
            ),
            actions=[self.switch_button, self.close_button],
        )

    def open(self):
        self.page.open(self.dialog)
        targets = [self.capture_loop, self.barcode_loop]
        if isbn_reader.can_read_text():
            targets.append(self.text_loop)
        self.threads = [threading.Thread(target=t, daemon=True) for t in targets]
        for thread in self.threads:
            thread.start()

    def close(self):
        self.close_button.disabled = True
        self.switch_button.disabled = True
        self.status.value = "終了しています…"
        self.dialog.update()
        self.stopping.set()
        # 本の情報の取得中にほかの画面を操作されないよう、終わるのを待ってから閉じる
        for thread in self.threads:
            thread.join()
        self.page.close(self.dialog)

    def switch(self):
        self.set_status("カメラを切り替え中…")
        self.switching.set()

    def set_status(self, message):
        if not self.stopping.is_set():
            self.status.value = message
            self.status.update()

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
                    self.set_status("本の裏のバーコードか、ISBN の文字を枠に入れてください")
                ok, frame = capture.read()
                if not ok:
                    # 途中で抜かれたときなど。開き直しを試みる
                    capture.release()
                    capture = None
                    continue
                with self.frame_ready:
                    self.frame = frame
                    self.frame_number += 1
                    self.frame_ready.notify_all()
                if time.monotonic() - shown >= PREVIEW_INTERVAL:
                    shown = time.monotonic()
                    self.image.src_base64 = encode_preview(frame)
                    self.image.visible = True
                    self.image.update()
        finally:
            if capture:
                capture.release()

    def frames(self):
        """読み取りが追いつかない分は飛ばしながら、新しいコマを白黒にして順に返す"""
        number = 0
        while not self.stopping.is_set():
            with self.frame_ready:
                if self.frame_number == number:
                    self.frame_ready.wait(0.2)
                    continue
                number = self.frame_number
                frame = self.frame
            yield cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    def barcode_loop(self):
        detector = cv2.barcode.BarcodeDetector()
        votes = isbn_reader.barcode_votes()
        for gray in self.frames():
            isbn = isbn_reader.read_barcode(gray, detector)
            if isbn:
                self.barcode_seen = time.monotonic()
            if votes.add(isbn):
                self.accept(isbn)

    def text_loop(self):
        votes = isbn_reader.text_votes()
        for gray in self.frames():
            # バーコードが読めている間は、重い文字認識をしない
            if time.monotonic() - self.barcode_seen < 1:
                self.stopping.wait(0.1)
                continue
            isbn = isbn_reader.read_text(gray)
            if votes.add(isbn):
                self.accept(isbn)

    def create_row(self, book):
        def cell(value, width):
            # 長い書名で表がはみ出さないよう、入りきらない分は省略してツールチップで見せる
            return ft.DataCell(
                ft.Text(
                    value,
                    width=width,
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    tooltip=value,
                )
            )

        return ft.DataRow(
            cells=[
                ft.DataCell(ft.Text(len(self.table.rows) + 1)),
                ft.DataCell(util.CopyableText(book["asin"])),
                cell(book["title"], 360),
                cell(book["author"], 160),
                cell(book["category"], 120),
            ]
        )

    def accept(self, isbn):
        with self.reading:
            if isbn in self.seen or self.stopping.is_set():
                return
            self.seen.add(isbn)
            winsound.MessageBeep()
            self.set_status("{} の情報を取得中…".format(isbn))
            book = self.on_isbn(isbn)
            self.table.rows.insert(0, self.create_row(book))
            self.table.update()
            self.set_status(
                "{} 冊読み取りました。次の本をかざしてください".format(len(self.seen))
            )
