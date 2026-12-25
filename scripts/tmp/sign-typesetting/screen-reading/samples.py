"""Draw three ways to show Polish text on one untranslated card."""

import json
import sys
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

folder, target = sys.argv[1:3]
frame = cv2.imread(f"{folder}/v1005.png")
rows = json.load(open(f"{folder}/v1005.json", encoding="utf-8"))[:3]
polish = ["Jan Przykład", "Uczeń", "Lv 100"]
SERIF, SANS = "C:/Windows/Fonts/palab.ttf", "C:/Windows/Fonts/segoeuib.ttf"
quads = [np.float32(row["points"]) for row in rows]
card = np.float32([quads[0][0], quads[0][1], quads[2][2] + (30, -8), quads[2][3] + (-30, 12)])


def text_layer(text, quad, font_path, color, soft):
    across = float(np.linalg.norm(quad[1] - quad[0]))
    high = float(np.linalg.norm(quad[3] - quad[0]))
    scale = 4
    font = ImageFont.truetype(font_path, round(high * 0.92 * scale))
    left, top, right, bottom = font.getbbox(text)
    width, height = right - left, bottom - top
    fit = min(1.0, across * 1.35 * scale / width)
    font = ImageFont.truetype(font_path, round(high * 0.92 * scale * fit))
    left, top, right, bottom = font.getbbox(text)
    wide, tall = round(across * 1.5 * scale), round(high * 1.4 * scale)
    image = Image.new("L", (wide, tall), 0)
    ImageDraw.Draw(image).text(((wide - right - left) / 2, (tall - bottom - top) / 2), text, font=font, fill=255)
    center = quad.mean(axis=0)
    grown = center + (quad - center) * np.float32([1.0, 1.0])
    axis_x, axis_y = (grown[1] - grown[0]) * 1.5, (grown[3] - grown[0]) * 1.4
    corners = np.float32([
        center - axis_x / 2 - axis_y / 2, center + axis_x / 2 - axis_y / 2,
        center + axis_x / 2 + axis_y / 2, center - axis_x / 2 + axis_y / 2,
    ])
    matrix = cv2.getPerspectiveTransform(np.float32([[0, 0], [wide, 0], [wide, tall], [0, tall]]), corners)
    alpha = cv2.warpPerspective(np.array(image), matrix, (frame.shape[1], frame.shape[0]), flags=cv2.INTER_AREA)
    if soft:
        alpha = cv2.GaussianBlur(alpha, (0, 0), soft)
    return alpha.astype(np.float32)[..., None] / 255, np.float32(color)


def drawn(base, font_path, color, soft=0.0):
    out = base.astype(np.float32)
    for text, quad in zip(polish, quads, strict=True):
        alpha, ink = text_layer(text, quad, font_path, color, soft)
        out = out * (1 - alpha) + ink * alpha
    return out.clip(0, 255).astype(np.uint8)


def beside():
    image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).convert("RGBA")
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = ImageFont.truetype(SANS, 38)
    text = "Jan Przykład · Uczeń · Lv 100"
    wide = draw.textlength(text, font=font)
    x, y = 660 - wide / 2, 672
    draw.rounded_rectangle((x - 22, y - 8, x + wide + 22, y + 56), 12, fill=(16, 24, 32, 205))
    draw.text((x, y), text, font=font, fill="white")
    return cv2.cvtColor(np.array(Image.alpha_composite(image, layer).convert("RGB")), cv2.COLOR_RGB2BGR)


ink_mask = np.zeros(frame.shape[:2], np.uint8)
region = np.zeros_like(ink_mask)
for quad in quads:
    center = quad.mean(axis=0)
    cv2.fillPoly(region, [np.int32(center + (quad - center) * (1.1, 1.18))], 255)
gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
paper = np.median(frame[(region > 0) & (gray > 150)], axis=0)
ink = np.median(frame[(region > 0) & (gray < 70)], axis=0)
ink_mask[(region > 0) & (gray < 165)] = 255
ink_mask = cv2.dilate(ink_mask, np.ones((9, 9), np.uint8))

covered = frame.copy()
cv2.fillPoly(covered, [np.int32(card.mean(axis=0) + (card - card.mean(axis=0)) * (1.12, 1.12))], paper.tolist(), cv2.LINE_AA)
boxed = drawn(covered, SANS, ink)

from mangashift.services.inpainting.config import InpaintConfig
from mangashift.services.inpainting.service import InpaintService

with InpaintService(InpaintConfig(engine="lama", model_id=sys.argv[3], mask_dilation_ratio=0.0)) as service:
    service.inpaint_sync(frame, ink_mask)
    before = time.time()
    result = service.inpaint_sync(frame, ink_mask)
    print("LaMa ms:", round((time.time() - before) * 1000))
clean = next(value for value in (getattr(result, name, None) for name in ("image", "image_bgr", "result", "inpainted")) if value is not None)
cv2.imwrite(f"{folder}/clean.png", clean)
cut = drawn(clean, SERIF, ink, 0.9)

names = ("Dziś", "A: dopisek obok", "B: ramka na tekście", "C: wycięte i napisane od nowa")
crops = [image[190:760, 330:1130] for image in (frame, beside(), boxed, cut)]
page = Image.new("RGB", (2 * 800 + 48, 2 * (570 + 60) + 16), "#111111")
draw = ImageDraw.Draw(page)
title = ImageFont.truetype(SANS, 34)
for index, (name, crop) in enumerate(zip(names, crops, strict=True)):
    x, y = 16 + (index % 2) * 816, 8 + (index // 2) * 630
    draw.text((x, y + 4), name, font=title, fill="white")
    page.paste(Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)), (x, y + 54))
page.save(target)
print(page.size, paper, ink)
