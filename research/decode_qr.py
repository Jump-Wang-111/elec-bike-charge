"""解码充电桩照片中的二维码，尝试全图 + 多种预处理/裁剪策略。"""
import cv2
import numpy as np
import glob
import sys

detector = cv2.QRCodeDetector()


def try_decode(img):
    """返回 (data, points)；失败返回 (None, None)。"""
    data, pts, _ = detector.detectAndDecode(img)
    if data:
        return data, pts
    # 灰度+二值化重试
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    for th in (100, 127, 160, 200):
        _, bw = cv2.threshold(gray, th, 255, cv2.THRESH_BINARY)
        data, pts, _ = detector.detectAndDecode(bw)
        if data:
            return data, pts
    return None, None


def scan_image(path):
    img = cv2.imread(path)
    if img is None:
        print(f"[!] 无法读取 {path}")
        return
    h, w = img.shape[:2]
    print(f"\n=== {path}  ({w}x{h}) ===")

    # 策略1: 全图
    data, pts = try_decode(img)
    if data:
        print(f"[OK 全图] {data}")
        return

    # 策略2: 放大后全图
    for scale in (1.5, 2.0):
        big = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        data, pts = try_decode(big)
        if data:
            print(f"[OK 放大x{scale}] {data}")
            return

    # 策略3: 九宫格裁剪 + 放大（二维码在照片局部，裁掉无关区域提高分辨率）
    ys = [0, h // 3, 2 * h // 3]
    xs = [0, w // 3, 2 * w // 3]
    for scale in (1.5, 2.0):
        for y0 in ys:
            for x0 in xs:
                crop = img[y0:y0 + h // 2, x0:x0 + w // 2]
                if crop.size == 0:
                    continue
                big = cv2.resize(crop, None, fx=scale, fy=scale,
                                 interpolation=cv2.INTER_CUBIC)
                data, _ = try_decode(big)
                if data:
                    print(f"[OK 裁剪@({x0},{y0}) x{scale}] {data}")
                    return
    print("[FAIL] 未能解码")


for p in sorted(glob.glob("images/img*.jpg")):
    scan_image(p)
