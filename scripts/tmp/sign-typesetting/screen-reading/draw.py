"""Time every chosen block to the frame, lay a patch with Polish text on it and write the signs into the episode's ASS."""

from typing import Final
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from common import FFMPEG, HERE, LATE, WORK, clock, dialogue_of, scan_of, turned, used_subtitles, video_of
from fontTools.ttLib import TTFont
from PIL import Image, ImageFont
from scipy import ndimage

W, H, SMALL = 1920, 1080, (960, 540)
ZOOM: Final = W / 1280
"""Scale of the frame against a 720 line script."""
FACES: Final = {"serif": ("Palatino Linotype", "pala.ttf", "palab.ttf"), "sans": ("Segoe UI Semibold", "seguisb.ttf", "seguisb.ttf"),
         "hand": ("Segoe Print", "segoepr.ttf", "segoeprb.ttf")}
"""Family and files of each kind of typeface."""
FLAT, INK, LEAST, READING = 18, 38, 22, 30.0
OVERLAY: Final = {"caption", "title", "system"}
"""Kinds of text laid over the picture by its makers."""


def frames_between(video, start, end):
    """Return exact times and small gray frames of a stretch of the film."""
    start = max(0, start)
    run = subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "info", "-copyts", "-ss", f"{start:.3f}", "-i", video, "-map", "0:v:0", "-to", f"{end:.3f}",
         "-vf", f"showinfo=checksum=0,scale={SMALL[0]}:{SMALL[1]}:flags=area,format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True)
    times = [float(value) for value in re.findall(rb"pts_time:([\d.]+)", run.stderr)]
    frames = np.frombuffer(run.stdout, np.uint8).reshape(-1, SMALL[1], SMALL[0])
    return times[:len(frames)], frames


def follow(times, frames, best, area):
    """Find the first and last frame with the writing, its fades, its drift and whether something covers it."""
    x0, y0, x1, y1 = (max(0, round(area[0])), max(0, round(area[1])), min(SMALL[0], round(area[2])), min(SMALL[1], round(area[3])))
    middle = min(range(len(times)), key=lambda n: abs(times[n] - best))
    model = frames[middle, y0:y1, x0:x1].astype(np.float32)
    detail = model - ndimage.uniform_filter(model, 9)
    weight = ndimage.maximum_filter(np.abs(detail), 3) > max(8, np.percentile(np.abs(detail), 60))
    wanted = model[weight] - model[weight].mean()
    power = float((wanted**2).sum()) or 1.0
    reach = 5

    def score(n):
        top, strength, shift = -1.0, 0.0, (0, 0)
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                if (dx or dy) and (y0 + dy < 0 or x0 + dx < 0 or y1 + dy > SMALL[1] or x1 + dx > SMALL[0]):
                    continue
                if (abs(dx) > 1 or abs(dy) > 1) and (dx % 2 or dy % 2) and top > 0.9:
                    continue
                seen = frames[n, y0 + dy:y1 + dy, x0 + dx:x1 + dx][weight].astype(np.float32)
                seen = seen - seen.mean()
                alike = float((seen * wanted).sum()) / math.sqrt(power * (float((seen**2).sum()) or 1.0))
                if alike > top + (0.004 if dx or dy else 0):
                    top, strength, shift = alike, float((seen * wanted).sum()) / power, (dx, dy)
        return top, strength, shift

    rows = {n: score(n) for n in range(max(0, middle - 6), min(len(times), middle + 7))}
    usual = float(np.median([row[0] for row in rows.values()]))
    edges = []
    for steps in (range(middle + 1, len(times)), range(middle - 1, -1, -1)):
        edge, misses = middle, 0
        for n in steps:
            rows[n] = rows.get(n) or score(n)
            if rows[n][0] < 0.55 or rows[n][1] < 0.12 or (rows[n][0] < usual - 0.12 and rows[n][1] > 0.5):
                misses += 1
                if misses > 3:
                    break
            else:
                edge, misses = n, 0
        edges.append(edge)
    last, first = edges
    calm = [middle, middle]
    while calm[0] > first and max(map(abs, rows[calm[0] - 1][2])) <= 1:
        calm[0] -= 1
    while calm[1] < last and max(map(abs, rows[calm[1] + 1][2])) <= 1:
        calm[1] += 1
    if calm[0] - first <= 9 and last - calm[1] <= 9 and calm[1] - calm[0] >= 0.75 * (last - first):
        first, last = calm
    inside = [rows[n] for n in range(first, last + 1)]
    drift = max(max(abs(row[2][0]), abs(row[2][1])) for row in inside)
    steady = [row for row in inside if row[1] > 0.85]
    covered = sum(row[0] < 0.8 for row in steady) / max(1, len(steady))
    full = [n for n in range(first, last + 1) if rows[n][1] > 0.9] or [first, last]
    step = times[1] - times[0]
    rising = [rows[n][1] for n in range(first, full[0] + 1)]
    falling = [rows[n][1] for n in range(last, full[-1] - 1, -1)]
    sure = lambda span: np.mean([rows[n][0] for n in span]) > 0.85 or len(span) < 16
    if any(b < a - 0.12 for a, b in zip(rising, rising[1:], strict=False)) or rising[0] > 0.6 or not sure(range(first, full[0] + 1)):
        full[0] = first
    if any(b < a - 0.12 for a, b in zip(falling, falling[1:], strict=False)) or falling[0] > 0.6 or not sure(range(full[-1], last + 1)):
        full[-1] = last
    return {"start": times[first], "end": times[last + 1] if last + 1 < len(times) else times[last] + step, "drift": drift, "covered": round(covered, 2),
            "fade": tuple(value if value <= 1500 else 0 for value in (round((times[full[0]] - times[first]) * 1000), round((times[last] - times[full[-1]]) * 1000)))}


def surface(picture, box, high, others):
    """Fit a smooth color to the ring around the text and say how much of the ring follows it."""
    x0, y0, x1, y1 = box
    pad = max(5, round(0.25 * high))
    left, top, right, bottom = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
    ys, xs = np.mgrid[top:bottom, left:right]
    ring = ~((xs >= x0 - 2) & (xs < x1 + 2) & (ys >= y0 - 2) & (ys < y1 + 2))
    for a, b, c, d in others:
        ring &= ~((xs >= a - 3) & (xs < c + 3) & (ys >= b - 3) & (ys < d + 3))
    if ring.sum() < 60:
        return None, 0.0
    colors = picture[top:bottom, left:right][ring].astype(np.float32)
    cx, cy, wide, tall = (x0 + x1) / 2, (y0 + y1) / 2, max(1, x1 - x0), max(1, y1 - y0)

    def spots(x, y):
        x, y = (np.asarray(x, np.float32) - cx) / wide, (np.asarray(y, np.float32) - cy) / tall
        return np.stack([np.ones_like(x), x, y, x * x, y * y, x * y], -1)

    base = spots(xs[ring], ys[ring])
    keep = np.abs(colors - np.median(colors, 0)).max(1) < 50
    fit = None
    for _ in range(4):
        if keep.sum() < 40:
            return None, 0.0
        fit = np.linalg.lstsq(base[keep], colors[keep], rcond=None)[0]
        away = np.abs(colors - base @ fit).max(1)
        keep = away < FLAT
    low, top_color = np.percentile(colors[keep], 3, axis=0) - 3, np.percentile(colors[keep], 97, axis=0) + 3
    return (lambda x, y: np.clip(spots(x, y) @ fit, low, top_color)), float(keep.mean())


def grown(picture, taken, box, high, ground):
    """Widen the box over the surface of the same color, up to its edge or to other writing."""
    x0, y0, x1, y1 = box
    wide, step = x1 - x0, 3
    most_x, most_y, air = max(1.1 * wide, 6 * high), 1.0 * high, 0.25 * high
    reached = []
    for side, most in ((0, most_x), (1, most_x), (2, most_y), (3, most_y)):
        color, gone = np.array(ground, np.float32), 0
        while gone < most:
            area = [(slice(y0, y1), slice(x0 - gone - step, x0 - gone)), (slice(y0, y1), slice(x1 + gone, x1 + gone + step)),
                    (slice(y0 - gone - step, y0 - gone), slice(x0, x1)), (slice(y1 + gone, y1 + gone + step), slice(x0, x1))][side]
            if min(area[0].start, area[1].start) < 0 or area[0].stop > H or area[1].stop > W or taken[area].any():
                break
            strip = picture[area].reshape(-1, 3).astype(np.float32)
            if gone >= 6:
                away = np.abs(strip - color).max(1)
                if (away < 26).mean() < 0.95 or (away > 60).mean() > 0.01 or np.abs(np.median(strip, 0) - ground).max() > 50:
                    break
                color = np.median(strip, 0)
            else:
                color = np.median(strip, 0) if np.abs(np.median(strip, 0) - ground).max() < 30 else color
            gone += step
        reached.append(max(0, gone - (air if side < 2 else 0.4 * air)))
    return x0 - reached[0], y0 - reached[2], x1 + reached[1], y1 + reached[3]


class Face:
    """One font measured as libass measures it."""

    cache = {}

    def __init__(self, kind, bold):
        self.name, plain, heavy = FACES[kind]
        self.path = f"C:/Windows/Fonts/{heavy if bold else plain}"
        font = TTFont(self.path)
        self.ratio = (font["OS/2"].usWinAscent + font["OS/2"].usWinDescent) / font["head"].unitsPerEm
        self.rule = ImageFont.truetype(self.path, 200)

    def width(self, text, em):
        return self.rule.getlength(text) * em / 200

    @classmethod
    def of(cls, kind, bold):
        key = (kind if kind in FACES else "sans", bool(bold))
        cls.cache.setdefault(key, cls(*key))
        return cls.cache[key]


def wrapped(words, count, face):
    """Split words into a number of lines with the shortest longest line."""
    if count >= len(words):
        return words
    best = {(0, 0): (0.0, [])}
    for end in range(1, len(words) + 1):
        for lines in range(1, count + 1):
            options = [(max(best[start, lines - 1][0], face.width(" ".join(words[start:end]), 100)), best[start, lines - 1][1] + [" ".join(words[start:end])])
                       for start in range(end) if (start, lines - 1) in best]
            if options:
                best[end, lines] = min(options)
    return best[len(words), count][1]


def fitted(text, face, room_x, room_y, target, pitch, source_lines):
    """Return the lines, size and spacing that lose the least size and add the fewest lines."""
    given = [line.strip() for line in text.split("\n") if line.strip()]
    options = [given]
    if len(given) == 1:
        options += [wrapped(given[0].split(), count, face) for count in range(2, 9)]
    else:
        widest = max(range(len(given)), key=lambda index: face.width(given[index], 100))
        options += [[piece for index, line in enumerate(given) for piece in (wrapped(line.split(), 2, face) if index == widest else [line])]]
        options += [[piece for line in given for piece in wrapped(line.split(), 2, face)]]
    found = []
    for lines in options:
        em = min(target, room_x / max(face.width(line, 1) for line in lines))
        for _ in range(60):
            spacing = max(1.12 * em, min(pitch, 1.45 * em) if len(lines) <= source_lines else 0)
            if em + (len(lines) - 1) * spacing <= room_y:
                break
            em *= 0.97
        if em >= max(LEAST, 0.5 * target):
            found.append((em / target * 0.82 ** max(0, len(lines) - max(source_lines, len(given))), lines, em, spacing))
    return max(found, key=lambda row: row[0])[1:] if found else None


def ass_color(color, matrix601):
    red, green, blue = (float(value) for value in color)
    if matrix601:
        kr, kb = 0.2126, 0.0722
        y = kr * red + (1 - kr - kb) * green + kb * blue
        pb, pr = (blue - y) / (2 * (1 - kb)), (red - y) / (2 * (1 - kr))
        kr, kb = 0.299, 0.114
        red, blue = y + 2 * (1 - kr) * pr, y + 2 * (1 - kb) * pb
        green = (y - kr * red - kb * blue) / (1 - kr - kb)
    red, green, blue = (min(255, max(0, round(value))) for value in (red, green, blue))
    return f"&H{blue:02X}{green:02X}{red:02X}&"


def stamp(at):
    at = math.floor(at * 100 + 0.01) / 100
    return f"{int(at // 3600)}:{int(at // 60 % 60):02d}:{at % 60:05.2f}"


def said(text, lines):
    """Whether today's lines already hold every number, or nearly every word, of a translation."""
    plain = re.sub(r"(?<=\d)[ .,](?=\d{3})", "", " ".join(lines).casefold())
    mine = re.sub(r"(?<=\d)[ .,](?=\d{3})", "", text.casefold())
    numbers = set(re.findall(r"\d{4,}", mine))
    words = [word for word in re.findall(r"[^\W\d_]{4,}", mine)]
    stems = [word[:5] for word in re.findall(r"[^\W\d_]{4,}", plain)]
    return bool(numbers) and all(number in plain for number in numbers) or bool(words) and sum(word[:5] in stems for word in words) >= 0.6 * len(words)


def main():  # noqa: C901, PLR0912, PLR0914, PLR0915 - one pass of an experiment
    name = sys.argv[1]
    folder, video, source = WORK / "auto" / name, video_of(name), used_subtitles(name)
    screens = json.loads((folder / "plan.json").read_text(encoding="utf-8"))["screens"]
    answers = json.loads((folder / "answers.json").read_text(encoding="utf-8"))["blocks"]
    script = source.read_text(encoding="utf-8-sig")
    play = tuple(int(re.search(rf"^{key}:\s*(\d+)", script, re.MULTILINE).group(1)) for key in ("PlayResX", "PlayResY"))
    unit, matrix601 = play[0] / W, "TV.601" in script
    today = dialogue_of(source)
    scan = {frame["at"]: frame["rows"] for frame in scan_of(name)["frames"]}
    events, report, raised = [], [], []
    spent = {"time": 0.0, "draw": 0.0}
    for screen in screens:
        best = screen["best"] + LATE
        chosen = [(number, block, answers.get(f"{screen['id']}.{number}")) for number, block in enumerate(screen["blocks"])]
        chosen = [(number, block, answer) for number, block, answer in chosen
                  if answer and answer["use"] in {"needed", "nice"} and not answer["already"] and answer["pl"].strip()]
        if not chosen:
            continue
        shown = [row[4] for row in today if row[0] < screen["last"] + 1 and row[1] > screen["first"]]
        clocked = time.time()
        times, frames = frames_between(video, screen["first"] - 1.2, screen["last"] + 2.2)
        spent["time"] += time.time() - clocked
        picture = Image.open(folder / f"{screen['id']:03d}.png").convert("RGB")
        placed, tops = [], []
        mark = len(events), len(report), len(raised)
        for number, block, answer in chosen:
            row = {"id": f"{screen['id']}.{number}", "at": clock(screen["best"]), "best": best, "jp": block["text"], "pl": answer["pl"], "use": answer["use"], "kind": answer["kind"]}
            report.append(row)
            quads = [[value * ZOOM for value in line["quad"]] for line in block["rows"]]
            xs, ys = [x for quad in quads for x in quad[::2]], [y for quad in quads for y in quad[1::2]]
            clocked = time.time()
            moment = follow(times, frames, best, (min(xs) / 2 - 3, min(ys) / 2 - 3, max(xs) / 2 + 3, max(ys) / 2 + 3))
            spent["time"] += time.time() - clocked
            clocked = time.time()
            row["timing"] = moment
            length = moment["end"] - moment["start"]
            if said(answer["pl"], shown):
                row["result"] = "said today"
            elif moment["drift"] > 1:
                row["result"] = "moving"
            elif moment["covered"] > 0.15:
                row["result"] = "covered"
            elif length < 0.7 or len(answer["pl"]) / length > READING:
                row["result"] = "too short to read"
            if "result" in row:
                continue
            slope = block["angle"]
            if abs(slope) > 45:
                slope -= math.copysign(90, slope)
            if abs(slope) < 0.7:
                slope = 0.0
            cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

            def level_box(quad, cx=cx, cy=cy, slope=slope):
                a, b, c, d = turned([value - (cx, cy)[index % 2] for index, value in enumerate(quad)], slope)
                return a + cx, b + cy, c + cx, d + cy

            def back(x, y, cx=cx, cy=cy, slope=slope):
                c, s = math.cos(math.radians(slope)), math.sin(math.radians(slope))
                return cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c

            pixels = np.asarray(picture.rotate(slope, resample=Image.Resampling.BICUBIC, center=(cx, cy)) if slope else picture)
            local = [level_box(quad) for quad in quads]
            mine = {tuple(line["quad"]) for line in block["rows"]}
            others = [level_box([value * ZOOM for value in line["quad"]]) for line in scan[screen["best"]] if tuple(line["quad"]) not in mine] + [
                level_box((a, b, c, b, c, d, a, d)) for a, b, c, d in placed]
            box = (max(0, min(b[0] for b in local)), max(0, min(b[1] for b in local)), min(W, max(b[2] for b in local)), min(H, max(b[3] for b in local)))
            high = block["height"] * ZOOM
            whole = tuple(round(value) for value in box)
            shade, share = surface(pixels, whole, high, others)
            row["flat"] = round(share, 2)
            face = Face.of(answer["font"], answer["bold"])
            pitch = (local[-1][1] - local[0][1]) / max(1, block["lines"] - 1) if block["lines"] > 1 else 0
            drops = np.concatenate([pixels[max(0, round(b[1])):round(b[3]), max(0, round(b[0])):round(b[2])].reshape(-1, 3) for b in local]).astype(np.float32)
            fade = f"\\fad({moment['fade'][0]},{moment['fade'][1]})" if max(moment["fade"]) > 90 else ""
            taken = np.zeros((H, W), bool)
            for a, b, c, d in others:
                taken[max(0, round(b)):max(0, round(d)), max(0, round(a)):max(0, round(c))] = True
            begin, finish = stamp(moment["start"]), stamp(moment["end"])
            head = f"Dialogue: 0,{begin},{finish},AutoSign,,0,0,0,,"
            if share >= 0.8:
                row["mode"] = "patch"
                ground = shade((whole[0] + whole[2]) / 2, (whole[1] + whole[3]) / 2)
                room = grown(pixels, taken, whole, high, ground)
                fit = fitted(answer["pl"], face, room[2] - room[0], room[3] - room[1], 1.0 * high, pitch, block["lines"])
                if fit:
                    away = np.abs(drops - ground).max(1)
                    strong = drops[away >= max(INK, np.percentile(away[away > INK], 60))] if (away > INK).any() else drops
                    ink, tags, pad = np.median(strong, 0), "\\bord0", 0.12 * high
                    for b in local:
                        a, t, c, d = b[0] - 2 * pad, b[1] - pad, b[2] + 1.5 * pad, b[3] + pad
                        corner = np.array([shade(x, y) for x in (a, (a + c) / 2, c) for y in (t, d)])
                        smooth = float(np.ptp(corner, axis=0).max()) < 5
                        across, down = (1, 1) if smooth else (min(36, max(2, round((c - a) / 22))), min(6, max(2, round((d - t) / 22))))
                        for i in range(across):
                            for j in range(down):
                                part = (a + (c - a) * i / across, t + (d - t) * j / down, a + (c - a) * (i + 1) / across + 0.8 * (i + 1 < across), t + (d - t) * (j + 1) / down + 0.8 * (j + 1 < down))
                                color = shade((part[0] + part[2]) / 2, (part[1] + part[3]) / 2)
                                corners = [back(part[0], part[1]), back(part[2], part[1]), back(part[2], part[3]), back(part[0], part[3])]
                                path = " ".join(f"{'m' if index == 0 else 'l'} {round(x * unit * 8)} {round(y * unit * 8)}" for index, (x, y) in enumerate(corners))
                                events.append(f"{head}{{\\an7\\pos(0,0)\\bord0\\shad0{fade}\\blur{1.5 * unit * smooth:.2f}\\1c{ass_color(color, matrix601)}\\p4}}{path}")
            elif answer["kind"] in OVERLAY:
                row["mode"] = "plate"
                slope, pad = 0.0, 0.2 * high
                around = pixels[max(0, whole[1] - round(high)):whole[3] + round(high), max(0, whole[0] - round(high)):whole[2] + round(high)].reshape(-1, 3)
                ground = np.median(around, 0)
                ground = ground * min(1.0, 58 / max(1.0, ground.mean()))
                ink, edge = (255, 255, 255), (0, 0, 0)
                room = (max(30, box[0] - 0.12 * (box[2] - box[0]) - high), box[1] - pad, min(W - 30, box[2] + 0.12 * (box[2] - box[0]) + high), box[3] + pad)
                fit = fitted(answer["pl"], face, room[2] - room[0], room[3] - room[1], 0.95 * high, pitch, block["lines"])
                if fit:
                    tags = f"\\bord{max(2.4, 0.06 * fit[1]) * unit:.2f}\\3c{ass_color(edge, matrix601)}"
                    wide = max(face.width(line, fit[1]) for line in fit[0]) + 0.9 * high
                    middle = min(max((box[0] + box[2]) / 2, wide / 2 + 10), W - wide / 2 - 10)
                    a, c = min(box[0] - 0.3 * high, middle - wide / 2), max(box[2] + 0.3 * high, middle + wide / 2)
                    t, d = box[1] - 0.2 * high, box[3] + 0.2 * high
                    path = " ".join(f"{'m' if index == 0 else 'l'} {round(x * unit * 8)} {round(y * unit * 8)}" for index, (x, y) in enumerate(((a, t), (c, t), (c, d), (a, d))))
                    events.append(f"{head}{{\\an7\\pos(0,0)\\bord0\\shad0{fade}\\blur{0.05 * high * unit:.2f}\\1a&H10&\\1c{ass_color(ground, matrix601)}\\p4}}{path}")
            else:
                row["result"] = "busy picture"
                continue
            if not fit:
                row["result"] = "no room"
                continue
            lines, em, spacing = fit
            wide, tall = max(face.width(line, em) for line in lines), em + (len(lines) - 1) * spacing
            lefts, rights, mids = [b[0] for b in local], [b[2] for b in local], [(b[0] + b[2]) / 2 for b in local]
            spread = {5: max(mids) - min(mids), 4: max(lefts) - min(lefts), 6: max(rights) - min(rights)}
            align = 5
            if block["lines"] > 1:
                align = min(spread, key=lambda key: spread[key]) if spread[5] > 0.4 * high else 5
            elif row["mode"] == "patch" and room[2] - whole[2] > 2 * high and whole[0] - room[0] < 1.2 * high:
                align = 4
            anchor = {4: box[0], 5: (box[0] + box[2]) / 2, 6: box[2]}[align]
            span = {4: (0, wide), 5: (wide / 2, wide / 2), 6: (wide, 0)}[align]
            anchor = min(max(anchor, room[0] + span[0]), room[2] - span[1])
            level = min(max((box[1] + box[3]) / 2, room[1] + tall / 2), room[3] - tall / 2)
            area = [back(x, y) for x in (anchor - span[0], anchor + span[1]) for y in (level - tall / 2, level + tall / 2)]
            placed.append((min(x for x, _ in area), min(y for _, y in area), max(x for x, _ in area), max(y for _, y in area)))
            if placed[-1][3] > 0.81 * H and placed[-1][0] < 0.8 * W and placed[-1][2] > 0.2 * W and placed[-1][1] > 0.2 * H:
                raised.append((moment["start"], moment["end"]))
            row.update(result="drawn", lines=lines, em=round(em), angle=round(slope, 1), fade=fade, size_share=round(em / high, 2))
            for index, line in enumerate(lines):
                x, y = back(anchor, level + (index - (len(lines) - 1) / 2) * spacing) if slope else (anchor, level + (index - (len(lines) - 1) / 2) * spacing)
                turn = f"\\frz{-slope:.2f}" if slope else ""
                heavy = "\\b1" if answer["bold"] and FACES.get(answer["font"], FACES["sans"])[1] != "seguisb.ttf" else "\\b0"
                events.append(f"{head}{{\\an{align}\\pos({x * unit:.2f},{y * unit:.2f})\\fn{face.name}{heavy}\\fs{em * face.ratio * unit:.2f}{turn}{tags}\\shad0{fade}\\blur{0.7 * unit:.2f}\\1c{ass_color(ink, matrix601)}}}{line}")
            tops.append(placed[-1][1] < 0.19 * H)
            spent["draw"] += time.time() - clocked
        here = report[mark[1]:]
        if any(tops):
            del raised[mark[2]:]
        if any(row["result"] in {"too short to read", "no room", "busy picture"} for row in here) and all(row["use"] == "nice" for row in here if row["result"] == "drawn"):
            del events[mark[0]:], raised[mark[2]:]
            for row in here:
                row["result"] = "left with its screen" if row["result"] == "drawn" else row["result"]
    style = "Style: AutoSign,Segoe UI,20,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1\n"
    lifted = 0
    for start, end, _, raw, _ in today:
        if "\\an" not in raw and "\\pos" not in raw and any(min(end, b) - max(start, a) > 0.4 for a, b in raised):
            line = next(line for line in script.splitlines() if line.startswith("Dialogue:") and line.endswith("," + raw) and stamp(start + 0.001) in line)
            script = script.replace(line, line[:-len(raw)] + "{\\an8}" + raw, 1)
            lifted += 1
    print("dialogue lines moved to the top", lifted)
    script = re.sub(r"(\[Events\])", lambda found: style + "\n" + found.group(1), script, count=1)
    first = re.search(r"^Dialogue:", script, re.MULTILINE).start()
    script = script[:first] + "".join(event + "\n" for event in events) + script[first:]
    target = HERE / f"{Path(video).stem}.auto.pl.ass"
    target.write_text(script, encoding="utf-8-sig", newline="\n")
    (folder / "report.json").write_text(json.dumps({"spent": spent, "events": len(events), "rows": report}, ensure_ascii=False, indent=1), encoding="utf-8")
    results = {}
    for row in report:
        key = row["result"] + ("/" + row["mode"] if row["result"] == "drawn" else "")
        results[key] = results.get(key, 0) + 1
        timing = row["timing"]
        print(row["id"], row["at"], row["result"], row.get("mode", ""), f"{timing['start']:.2f}-{timing['end']:.2f}", "drift", timing["drift"], "cov", timing["covered"], "fade", timing["fade"],
              "flat", row.get("flat"), "size", row.get("size_share"), "angle", row.get("angle"), "|", " / ".join(row.get("lines", [row["pl"].replace("\n", " / ")]))[:90])
    print(name, results, {key: round(value, 1) for key, value in spent.items()}, "events", len(events), target)


if __name__ == "__main__":
    main()
