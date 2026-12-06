#!/usr/bin/env python3
"""一次性回填：为 /var/lib/ocstore/themes/<id>/previews/ 下所有预览图生成 thumbs/<stem>.jpg。
与 store_server.ensure_thumb 逻辑保持一致（最长边 960、JPEG q80、透明铺白底）。"""
from pathlib import Path
from PIL import Image

ROOT = Path("/var/lib/ocstore/themes")
MAXW, Q = 960, 80
EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
count = ok = skipped = 0

for tdir in sorted(ROOT.iterdir()):
    pdir = tdir / "previews"
    if not pdir.is_dir():
        continue
    tdir_t = tdir / "thumbs"
    tdir_t.mkdir(exist_ok=True)
    for f in sorted(pdir.iterdir()):
        if not f.is_file() or f.suffix.lower() not in EXTS:
            continue
        count += 1
        dest = tdir_t / (f.stem + ".jpg")
        if dest.is_file() and dest.stat().st_mtime >= f.stat().st_mtime:
            skipped += 1
            ok += 1
            continue
        try:
            im = Image.open(f)
            if im.mode != "RGB":
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    bg = Image.new("RGB", im.size, (255, 255, 255))
                    bg.paste(im, mask=im.split()[-1])
                    im = bg
                else:
                    im = im.convert("RGB")
            im.thumbnail((MAXW, MAXW), Image.LANCZOS)
            im.save(dest, "JPEG", quality=Q, optimize=True)
            ok += 1
        except Exception as e:
            print("FAIL", tdir.name, f.name, repr(e))

print(f"previews={count} thumbs_ok={ok} reused={skipped}")
