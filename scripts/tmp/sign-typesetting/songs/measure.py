"""Measure libass alone, frame by frame, the way mpv calls it: measure.py <height> <file> [file ...]

Prints the time of ass_render_frame for every film frame (the best of 3 passes, because other work shares the machine)
and how many megapixels of bitmaps the player must send to the card.
"""

from typing import Final
import ctypes as C
import os
import re
import statistics
import sys
import time
from pathlib import Path

ROOT: Final = Path(__file__).parent
"""Root folder that the paths of this script start from."""
os.add_dll_directory(str(ROOT / "work/libass"))
A: Final = C.CDLL(str(ROOT / "work/libass/libass-9.dll"))
"""Handle of the libass library."""
FPS: Final = 24000 / 1001
"""Frame rate of the films."""


class Image(C.Structure):
    pass


Image._fields_ = [("w", C.c_int), ("h", C.c_int), ("stride", C.c_int), ("bitmap", C.c_void_p), ("color", C.c_uint32), ("dst_x", C.c_int), ("dst_y", C.c_int), ("next", C.POINTER(Image)), ("type", C.c_int)]
A.ass_library_init.restype = A.ass_renderer_init.restype = A.ass_read_memory.restype = C.c_void_p
A.ass_renderer_init.argtypes = [C.c_void_p]
A.ass_set_extract_fonts.argtypes = [C.c_void_p, C.c_int]
A.ass_set_fonts_dir.argtypes = [C.c_void_p, C.c_char_p]
A.ass_set_frame_size.argtypes = A.ass_set_storage_size.argtypes = [C.c_void_p, C.c_int, C.c_int]
A.ass_set_fonts.argtypes = [C.c_void_p, C.c_char_p, C.c_char_p, C.c_int, C.c_char_p, C.c_int]
A.ass_read_memory.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t, C.c_char_p]
A.ass_render_frame.argtypes = [C.c_void_p, C.c_void_p, C.c_longlong, C.POINTER(C.c_int)]
A.ass_render_frame.restype = C.POINTER(Image)
MSG: Final = C.CFUNCTYPE(None, C.c_int, C.c_char_p, C.c_void_p, C.c_void_p)
"""Type of the message callback of libass."""
quiet = MSG(lambda *_: None)
A.ass_set_message_cb.argtypes = [C.c_void_p, MSG, C.c_void_p]


def measure(path, height):
    lib = A.ass_library_init()
    A.ass_set_message_cb(lib, quiet, None)
    A.ass_set_extract_fonts(lib, 1)
    A.ass_set_fonts_dir(lib, str(ROOT / "work/reffonts").encode())
    ren = A.ass_renderer_init(lib)
    A.ass_set_frame_size(ren, height * 16 // 9, height)
    A.ass_set_storage_size(ren, 1920, 1080)
    A.ass_set_fonts(ren, None, b"Arial", 1, None, 1)
    data = path.read_bytes()
    track = A.ass_read_memory(lib, data, len(data), None)
    ends = [int(h) * 3600 + int(m) * 60 + float(s) for h, m, s in re.findall(rb"Dialogue: \d+,[^,]+,(\d+):(\d+):([\d.]+)", data)]
    times, pixels, count = [], [], []
    change = C.c_int()
    for n in range(int(min(max(ends), 40) * FPS)):
        t0 = time.perf_counter()
        img = A.ass_render_frame(ren, track, round(n * 1000 / FPS), C.byref(change))
        times.append(1000 * (time.perf_counter() - t0))
        area = k = 0
        while img:
            i = img.contents
            area += i.w * i.h
            k += 1
            img = i.next
        pixels.append(area / 1e6)
        count.append(k)
    return times, pixels, count


height = int(sys.argv[1])
for f in map(Path, sys.argv[2:]):
    passes = [measure(f, height) for _ in range(3)]
    t = [min(x) for x in zip(*(p[0] for p in passes))]
    _, px, k = passes[0]
    s = sorted(t)
    late = sum(x > 1000 / FPS for x in t)
    print(f"{f.stem:22} {height}p mean {statistics.mean(t):5.1f}  95% {s[len(s) * 95 // 100]:5.1f}  99% {s[len(s) * 99 // 100]:5.1f}  max {max(t):5.1f} ms at {t.index(max(t)) / FPS:5.1f}s  over {1000 / FPS:.1f} ms: {late}/{len(t)}  bitmaps max {max(k)}  Mpx mean {statistics.mean(px):.1f} max {max(px):.1f}")
