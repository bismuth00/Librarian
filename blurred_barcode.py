"""ぼやけて線のつぶれた、日本の本のバーコード (978-4-…) を読む

線を 1 本ずつ見分けるのではなく、「この番号をぼかすとこう写る」という波形を番号ごとに作り、
写っている波形と最も近い番号を選ぶ。先頭の 9784 は決まっているので、位置とぼけ具合の手掛かりになる。
"""

import cv2
import numpy as np

LEFT = "0001101 0011001 0010011 0111101 0100011 0110001 0101111 0111011 0110111 0001011".split()
RIGHT = [c.translate(str.maketrans("01", "10")) for c in LEFT]
EVEN = [c[::-1] for c in RIGHT]
# 先頭が 9 のとき、左半分の 6 桁の並び方は必ずこの順になる
CODES = [LEFT, EVEN, EVEN, LEFT, EVEN, LEFT] + [RIGHT] * 6
STARTS = [3 + 7 * i for i in range(6)] + [50 + 7 * i for i in range(6)]
FIXED = {0: 7, 1: 8, 2: 4}
WEIGHTS = [3, 1] * 6  # 検査数字の計算で各桁に掛ける数 (先頭の 9 を除く)

MODULES = 95  # バーコードの幅。いちばん細い線の幅を 1 とする
STEP = 1 / 3  # 波形を比べる間隔
QUIET = 4  # 両端の余白のうち、比べるのに使う幅
FINE = 12  # ぼけた波形を計算するときの、幅 1 あたりの細かさ
# BEFORE[重み][桁の数字, 計算後の値] は、その桁を足す前の検査数字の途中計算
D, T = np.mgrid[0:10, 0:10]
BEFORE = {w: (T - w * D) % 10 for w in (1, 3)}
# 位置と幅を合わせるときの動かし方
MOVES = ((0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5), (0.5, 0.5), (-0.5, -0.5))
BLURS = (0.35, 0.55, 0.75, 0.95, 1.15, 1.4)

POSITIONS = np.arange(-QUIET, MODULES + QUIET, STEP) + STEP / 2
KNOWN = POSITIONS < 23  # 余白から「784」まで
# 桁の中心で区切ると、各区間の波形は両隣の 2 桁だけで決まる
EDGES = [-QUIET] + [s + 3.5 for s in STARTS] + [MODULES + QUIET]
SEGMENTS = [
    np.flatnonzero((POSITIONS >= a) & (POSITIONS < b)) for a, b in zip(EDGES, EDGES[1:])
]

GIVE_UP = 5  # 波形のずれがこれより大きければ、細かく合わせても無駄とみなす


def make_templates(blur):
    """区間ごとに、両隣の桁の組み合わせ 100 通りの波形を作る (黒が 1)"""
    pad = 10
    size = (MODULES + 2 * pad) * FINE
    kernel = np.exp(-0.5 * ((np.arange(-5 * FINE, 5 * FINE + 1) / FINE) / blur) ** 2)
    kernel /= kernel.sum()
    index = ((POSITIONS + pad) * FINE).astype(int)

    def blurred(bits, start):
        wave = np.zeros(size)
        for i, bit in enumerate(bits):
            if bit == "1":
                wave[(start + i + pad) * FINE : (start + i + 1 + pad) * FINE] = 1
        return np.convolve(wave, kernel, "same")[index]

    guards = blurred("101", 0) + blurred("01010", 45) + blurred("101", 92)
    digits = np.array(
        [[blurred(c, s) for c in codes] for codes, s in zip(CODES, STARTS)]
    )
    average = digits.mean(axis=1)
    result = []
    for n, segment in enumerate(SEGMENTS):
        near = [i for i in (n - 1, n) if 0 <= i < 12]
        base = guards + sum(average[i] for i in range(12) if i not in near)
        wave = np.broadcast_to(base[segment], (10, 10, len(segment))).copy()
        if n > 0:
            wave += digits[n - 1][:, None, segment]
        if n < 12:
            wave += digits[n][None, :, segment]
        result.append(wave)
    prefix = guards + sum(digits[i][d] for i, d in FIXED.items())
    prefix += sum(average[i] for i in range(3, 12))
    return result, prefix[KNOWN], digits, guards


TEMPLATES = [make_templates(b) for b in BLURS]


def full_wave(blur, digits):
    _, _, waves, guards = TEMPLATES[blur]
    return guards + sum(waves[i][d] for i, d in enumerate(digits))


def best_digits(profile, blur):
    """検査数字の合う番号のうち、波形が最も近いものと、2 番目との差を返す"""
    templates = TEMPLATES[blur][0]
    costs = [
        ((t - profile[s]) ** 2).sum(axis=2) for t, s in zip(templates, SEGMENTS)
    ]
    inf = 1e9
    # state[桁の数字, 検査数字の途中計算] に、近い順に 2 通りの道筋を残す
    cost = np.full((10, 10, 2), inf)
    d = FIXED[0]
    cost[d, (9 + WEIGHTS[0] * d) % 10, 0] = costs[0][0, d]
    history = []
    for i in range(1, 12):
        # paths[桁の数字, 検査数字の途中計算, 直前の桁と道筋]
        paths = cost[:, BEFORE[WEIGHTS[i]]].transpose(1, 2, 0, 3)
        paths = (paths + costs[i].T[:, None, :, None]).reshape(10, 10, 20)
        if i in FIXED:
            paths[np.arange(10) != FIXED[i]] = inf
        new = np.empty((10, 10, 2))
        back = np.empty((10, 10, 2), int)
        for k in range(2):
            back[..., k] = paths.argmin(axis=2)
            new[..., k] = paths[D, T, back[..., k]]
            paths[D, T, back[..., k]] = inf
        history.append(back)
        cost = new
    final = cost[:, 0, :] + costs[12][:, 0, None]
    order = np.argsort(final, axis=None)[:2]
    first, second = final.ravel()[order]
    d, k = divmod(int(order[0]), 2)
    total, digits = 0, [d]
    for i in range(11, 0, -1):
        previous, k_previous = divmod(int(history[i - 1][d, total, k]), 2)
        total = (total - WEIGHTS[i] * d) % 10
        d, k = previous, k_previous
        digits.append(d)
    return digits[::-1], first, second - first


def normalize(profile, wave):
    """明るさのむら (傾き) を含めて、波形の明るさを 0~1 に合わせる"""
    u = (POSITIONS - 47) / 50
    basis = np.stack([np.ones_like(u), u, wave, wave * u], axis=1)
    c, *_ = np.linalg.lstsq(basis, profile, rcond=None)
    contrast = c[2] + c[3] * u
    if contrast.max() > -1:  # 黒いほど暗いはず
        return None
    return (profile - c[0] - c[1] * u) / contrast


def is_clear(cost, margin):
    """波形がよく合い、2 番目に近い番号とも十分に差があるか"""
    return cost < 2 and margin > cost * 0.3


def sample(line, start, width, bend=0.0):
    t = POSITIONS / MODULES
    return np.interp(
        start + width * (t + bend * t * (1 - t)), np.arange(len(line)), line
    )


def decode_line(line, start, width):
    """1 本の波形を読む。(ISBN, 波形とのずれ, 2 番目に近い番号とのずれの差) を返す

    「9784」の波形が見当たらなければ None を返す。
    start と width は、バーコードのおおよその左端と幅。
    """
    starts = start + width * np.linspace(-0.08, 0.08, 33)
    widths = width * np.linspace(0.88, 1.12, 25)
    # まず「9784」の波形との一致だけで、位置とぼけ具合の候補を絞る
    s, w = (a.ravel() for a in np.meshgrid(starts, widths))
    where = s[:, None] + w[:, None] * POSITIONS[KNOWN] / MODULES
    heads = np.interp(where, np.arange(len(line)), line)
    heads = heads - heads.mean(axis=1, keepdims=True)
    heads /= np.linalg.norm(heads, axis=1, keepdims=True) + 1e-6
    candidates = []
    for b in range(len(BLURS)):
        head = TEMPLATES[b][1] - TEMPLATES[b][1].mean()
        score = -heads @ (head / np.linalg.norm(head))
        for i in np.argsort(-score)[:12]:
            candidates.append((score[i], s[i], w[i], b))
    candidates.sort(reverse=True)

    def evaluate(s, w, bend, b, digits=None):
        profile = sample(line, s, w, bend)
        if digits is None:
            head = TEMPLATES[b][1]
            slope, offset = np.polyfit(head, profile[KNOWN], 1)
            if slope > -1:
                return None
            normal = (profile - offset) / slope
        else:
            normal = normalize(profile, full_wave(b, digits))
            if normal is None:
                return None
        digits, cost, margin = best_digits(normal, b)
        return cost, margin, digits, (s, w, bend, b)

    results = []
    for score, s, w, b in candidates[:16]:
        if score < 0.9:
            break
        r = evaluate(s, w, 0.0, b)
        if r:
            results.append(r)
    results.sort(key=lambda r: r[0])
    best = None
    for r in results[:3]:
        r = evaluate(*r[3], r[2]) or r
        if is_clear(r[0], r[1]):
            best = r
            break
        # 「9784」以外が大きくずれているなら、別の種類のバーコードか模様
        if r[0] > GIVE_UP:
            continue
        # 位置、幅、遠近のゆがみ、ぼけ具合を少しずつ動かして、最も合うところを探す
        unit = width / MODULES
        for scale in (1, 0.5, 0.25):
            improved = True
            rounds = 0
            while improved and rounds < 6:
                improved = False
                rounds += 1
                s, w, bend, b = r[3]
                trials = [
                    (s + d * scale * unit, w - e * scale * unit, bend, b)
                    for d, e in MOVES
                ]
                trials += [(s, w, bend + d * scale * 0.02, b) for d in (1, -1)]
                trials += [(s, w, bend, c) for c in (b - 1, b + 1) if 0 <= c < len(BLURS)]
                for trial in trials:
                    t = evaluate(*trial, r[2])
                    if t and t[0] < r[0] - 1e-6:
                        r, improved = t, True
        if best is None or r[0] < best[0]:
            best = r
    if best is None:
        return None
    cost, margin, digits, _ = best
    return "9" + "".join(map(str, digits)), cost, margin


def find_boxes(gray, detector):
    """バーコードらしい場所を、(中心, 向き, 幅, 高さ) で返す"""
    found, corners = detector.detect(gray)
    if not found or corners is None:
        return []
    boxes = []
    for box in corners.reshape(-1, 4, 2):
        center, (w, h), angle = cv2.minAreaRect(box.astype(np.float32))
        if w < h:
            w, h, angle = h, w, angle + 90
        angle = np.radians(angle)
        boxes.append((center, angle, w, h))
        if w < h * 3.2:
            # ノイズが多いと、中央の区切りで左右半分に分かれて見つかる。残り半分を左右に補う
            for side in (-0.46, 0.46):
                x = center[0] + np.cos(angle) * w * side
                y = center[1] + np.sin(angle) * w * side
                boxes.append(((x, y), angle, w * 2.08, h))
    return boxes


def to_linear(line):
    """画像の明るさ (sRGB) を実際の光の量に戻す。範囲は 0~255 のまま

    ぼけは光の量の平均なので、画像の明るさのまま比べると、波形が合わなくなる。
    """
    v = line / 255
    return 255 * np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def cut_lines(gray, center, angle, width, height):
    """バーコードを横切る波形を、高さを変えて数本取り出す。ノイズは縦に平均して減らす"""
    cos, sin = np.cos(angle), np.sin(angle)
    length = int(width * 1.3)
    rows = max(int(height * 0.6), 3)
    matrix = np.array(
        [
            [cos, -sin, center[0] - cos * length / 2 + sin * rows / 2],
            [sin, cos, center[1] - sin * length / 2 - cos * rows / 2],
        ]
    )
    area = cv2.warpAffine(
        gray,
        matrix,
        (length, rows),
        flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return [part.mean(axis=0) for part in np.array_split(area, 3)]


def read(gray, detector):
    """画像の中から 978-4-… のバーコードを探して ISBN を返す。確かでなければ None"""
    lines = [
        (line, width * MODULES / 120)  # 検出される枠は、両端の余白を含めて幅 120 ほどになる
        for center, angle, width, height in find_boxes(gray, detector)
        for line in cut_lines(gray, center, angle, width, height)
    ]
    # 明るさの補正のしかたはカメラによって違うので、合わなければ元の明るさのままでも試す
    for tone in (to_linear, lambda line: line):
        for line, width in lines:
            for wave in (tone(line), tone(line[::-1])):
                result = decode_line(wave, (len(wave) - width) / 2, width)
                if result and is_clear(*result[1:]):
                    return result[0]
    return None
