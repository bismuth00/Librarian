"""ほかの端末のカメラで ISBN を読み取る

端末のブラウザ(camera.js)が、枠の中の映像を 1 コマずつ送ってくる。読み取りは PC で行うので、
どの端末でも、PC のカメラと同じように、ぼけたバーコードや印刷された文字も読める。
"""

import threading
import time
import weakref

import cv2
import numpy as np

import isbn_reader
from camera import IsbnScanner

# Flet のセッションの ID から、その画面の WebCamera を探す。画面が終わると消える
scanners = weakref.WeakValueDictionary()
# 最後に来たコマからこの秒数が過ぎていれば、カメラをつけ直したとみなす
RESTART_SECONDS = 3


class WebCamera(IsbnScanner):
    # スマートフォンの小さな映像の下でも、1 行に収まる長さにする
    ENTERED = "✓ {}"

    def __init__(self, page, get_view):
        super().__init__(page, get_view)
        self.detector = cv2.barcode.BarcodeDetector()
        self.barcode_votes = isbn_reader.barcode_votes()
        self.text_votes = isbn_reader.text_votes()
        self.reading = threading.Lock()
        self.reading_text = threading.Lock()
        self.last_frame = 0.0
        self.status = ""
        self.count = 0  # 入力した回数。増えたら、端末で音を鳴らす
        scanners[page.session_id] = self

    def set_status(self, message):
        self.status = message

    def notify(self):
        self.count += 1

    def read(self, image):
        """JPEG の 1 コマを読み取り、端末に表示する内容を返す"""
        taken = time.monotonic()
        try:
            gray = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_GRAYSCALE)
        except cv2.error:
            gray = None
        if gray is not None:
            with self.reading:
                if taken - self.last_frame > RESTART_SECONDS:
                    self.status = ""
                self.last_frame = taken
                self.watch_screen()
                self.read_barcode(gray, taken)
        return {"count": self.count, "status": self.status}

    def read_barcode(self, gray, taken):
        isbn = isbn_reader.read_barcode(gray, self.detector)
        if isbn:
            self.barcode_seen = taken
            self.accept(isbn, taken, self.barcode_votes.add(isbn))
        # 文字認識は重いので、バーコードが映っていないときだけ、次のコマを待たせずに行う
        elif (
            taken - self.barcode_seen > 1
            and isbn_reader.can_read_text()
            and self.reading_text.acquire(blocking=False)
        ):
            threading.Thread(
                target=self.read_text, args=(gray, taken), daemon=True
            ).start()

    def read_text(self, gray, taken):
        try:
            isbn = isbn_reader.read_text(gray)
            self.accept(isbn, taken, self.text_votes.add(isbn))
        except Exception as e:
            print("文字の読み取りエラー:", type(e).__name__, e)
        finally:
            self.reading_text.release()
