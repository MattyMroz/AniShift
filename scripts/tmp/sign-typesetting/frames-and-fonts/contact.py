"""Put many pictures on one sheet: contact.py <out.png> <columns> <width> <picture>..."""
import sys
from PIL import Image
out, k, w = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
ps = [Image.open(p).convert("RGB") for p in sys.argv[4:]]
ps = [p.resize((w, round(p.height * w / p.width)), Image.LANCZOS) for p in ps]
h = max(p.height for p in ps)
s = Image.new("RGB", (k * (w + 6), -(-len(ps) // k) * (h + 6)), (90, 0, 90))
for n, p in enumerate(ps):
    s.paste(p, ((n % k) * (w + 6), (n // k) * (h + 6)))
s.save(out)
