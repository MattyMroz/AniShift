"""Put moments side by side: today, the OCR prototype and the signs borrowed from another track."""

import shutil
import sys
from pathlib import Path

from common import HERE, WORK, used_subtitles, video_of
from PIL import Image, ImageDraw, ImageFont
from render import shot

name, target, *moments = sys.argv[1:]
folder = WORK / "render"
shutil.copy(used_subtitles(name), folder / "today.ass")
shutil.copy(HERE / f"{Path(video_of(name)).stem}.auto.pl.ass", folder / "after.ass")
scripts = [("dziś", "today.ass"), ("OCR", "after.ass"), ("szyldy z innej ścieżki", f"borrowed-{name}.ass")]
head = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 22)
page = Image.new("RGB", (3 * 648, len(moments) * 396), "#181818")
draw = ImageDraw.Draw(page)
for row, moment in enumerate(moments):
    for column, (title, script) in enumerate(scripts):
        path = folder / f"cmp-{row}-{column}.png"
        shot(name, script, float(moment), path)
        page.paste(Image.open(path).convert("RGB").resize((640, 360), Image.Resampling.LANCZOS), (column * 648, row * 396 + 32))
        draw.text((column * 648 + 6, row * 396 + 1), f"{int(float(moment) // 60)}:{float(moment) % 60:04.1f} {title}", font=head, fill="#ffd040")
page.save(target, quality=88)
