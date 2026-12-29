"""画像から ISBN を読み取る。バーコードを優先し、ない本は印刷された「ISBN978-…」を文字認識で読む"""

import os
import re
import shutil

import cv2
import pyocr
import pyocr.builders
from PIL import Image

import blurred_barcode

# 文字認識は時間がかかるので、画像の中央だけを対象にする (幅と高さの割合)
TEXT_AREA = (0.6, 0.5)

# ぼけたバーコードを探す範囲 (左、上、幅、高さの割合) と、拡大する倍率。
# 広い範囲では小さなバーコードが見つからないので、中央と周辺を狭めながら探す
BLURRED_AREAS = (
    (0.15, 0.1, 0.7, 0.8, 2),
    (0, 0, 1, 1, 1),
    (0.29, 0.22, 0.42, 0.55, 2),
    (0.36, 0.32, 0.28, 0.36, 3),
    (0, 0, 0.5, 0.55, 2),
    (0.5, 0, 0.5, 0.55, 2),
    (0, 0.45, 0.5, 0.55, 2),
    (0.5, 0.45, 0.5, 0.55, 2),
)

TESSERACT = shutil.which("tesseract") or r"C:\Program Files\Tesseract-OCR\tesseract.exe"
pyocr.tesseract.TESSERACT_CMD = TESSERACT


def check_digit(digits):
    """ISBN-13 の先頭 12 桁から、最後の 1 桁を計算する"""
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(digits))
    return str(-total % 10)


def is_isbn(code):
    """978 で始まる正しい ISBN-13 か。書籍 JAN の 2 段目 (192…) や誤読はここで外れる"""
    return bool(re.fullmatch(r"978[0-9]{10}", code)) and check_digit(code[:12]) == code[12]


def find_isbn(text):
    """文字認識の結果から ISBN-13 を探す。10 桁の ISBN は 13 桁に直す"""
    text = re.sub(r"[-‐‑–−—. ]", "", text)
    for m in re.finditer(r"(?=(978[0-9]{10}))", text):
        if is_isbn(m.group(1)):
            return m.group(1)
    # 13 桁の番号の一部と間違えないよう、「ISBN4」で始まる 10 桁だけを認める
    for m in re.finditer(r"ISBN(4[0-9]{8})([0-9X])(?![0-9])", text):
        body, last = m.groups()
        total = sum(int(d) * (10 - i) for i, d in enumerate(body))
        if (total + (10 if last == "X" else int(last))) % 11 == 0:
            return "978" + body + check_digit("978" + body)
    return None


def crop_center(gray, width, height):
    h, w = gray.shape
    top, left = int(h * (1 - height) / 2), int(w * (1 - width) / 2)
    return gray[top : h - top, left : w - left]


def enlarge(gray, scale):
    return cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def sharpen(gray, sigma, amount):
    blurred = cv2.GaussianBlur(gray, (0, 0), sigma)
    return cv2.addWeighted(gray, 1 + amount, blurred, -amount, 0)


def read_barcode(gray, detector):
    """画像全体からバーコードを探す。向きは問わない"""
    # 暗い画像はそのまま、ぼけや遠さは強調や拡大をしたほうが読めるので、順に試す
    for prepare in (
        lambda: gray,
        lambda: sharpen(gray, 3, 2),
        lambda: sharpen(enlarge(crop_center(gray, 0.7, 0.8), 2), 4, 3),
    ):
        _, codes, _, _ = detector.detectAndDecodeWithType(prepare())
        for code in codes or ():
            if is_isbn(code):
                return code
    # 線がつぶれるほどぼけた画像
    h, w = gray.shape
    for left, top, width, height, scale in BLURRED_AREAS:
        x, y = int(w * left), int(h * top)
        area = gray[y : y + int(h * height), x : x + int(w * width)]
        isbn = blurred_barcode.read(enlarge(area, scale), detector)
        if isbn:
            return isbn
    return None


def can_read_text():
    return os.path.exists(TESSERACT)


def read_text(gray):
    """画像の中央に印刷された ISBN を文字認識で読む"""
    area = crop_center(gray, *TEXT_AREA)
    builder = pyocr.builders.TextBuilder(tesseract_layout=6)
    builder.tesseract_flags = builder.tesseract_flags + [
        "-c",
        "tessedit_char_whitelist=0123456789X-ISBN",
    ]
    text = pyocr.tesseract.image_to_string(
        Image.fromarray(enlarge(area, 2 if area.shape[1] < 1000 else 1.5)),
        lang="eng",
        builder=builder,
    )
    return find_isbn(text)


class Votes:
    """同じ ISBN が続けて required 回読めたら確定とする。読めなかった回は数えない"""

    def __init__(self, required):
        self.required = required
        self.isbn = None
        self.count = 0

    def add(self, isbn):
        if isbn is None:
            return False
        self.count = self.count + 1 if isbn == self.isbn else 1
        self.isbn = isbn
        return self.count >= self.required


def barcode_votes():
    return Votes(2)


def text_votes():
    # 文字は同じ読み間違いが続くことがあるので、バーコードより多く確かめる
    return Votes(3)
