"""
viz.py : timelapse frames and video / GIF (maps, legends and charts are drawn by the website).
"""
import importlib
import io
import os
import tempfile

import numpy as np  # type: ignore[import-not-found]
from PIL import Image, ImageDraw, ImageFont  # type: ignore[import-not-found]

try:
    imageio = importlib.import_module("imageio")
except ImportError:
    imageio = None


def _font(size):
    for name in ("DejaVuSans-Bold.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def load_rgb(path_or_bytes):
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, (bytes, bytearray)) else path_or_bytes
    return np.array(Image.open(src).convert("RGB"))


def stamp(arr, text):
    img = Image.fromarray(arr)
    ImageDraw.Draw(img).text((20, 16), text, fill="white", font=_font(max(24, arr.shape[1] // 22)),
                             stroke_width=3, stroke_fill="black")
    return np.array(img)


def hstack(arrs):
    h = min(a.shape[0] for a in arrs)
    out = []
    for a in arrs:
        w = int(a.shape[1] * h / a.shape[0])
        out.append(np.array(Image.fromarray(a).resize((w, h))))
    return np.hstack(out)


def blank_like(arr, text="No data"):
    return stamp(np.full_like(arr, 40), text)


def build_outputs(frames, fps):
    """(gif_bytes, mp4_bytes_or_None)"""
    h, w = frames[0].shape[:2]
    h -= h % 2
    w -= w % 2
    frames = [np.array(Image.fromarray(f).resize((w, h))) for f in frames]
    pil = [Image.fromarray(f) for f in frames]
    buf = io.BytesIO()
    pil[0].save(buf, format="GIF", save_all=True, append_images=pil[1:], duration=int(1000 / fps), loop=0)
    mp4 = None
    if imageio is not None:
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "t.mp4")
                with imageio.get_writer(path, fps=fps, codec="libx264", quality=8,
                                        macro_block_size=2, pixelformat="yuv420p") as wr:
                    for f in frames:
                        wr.append_data(f)
                with open(path, "rb") as fh:
                    mp4 = fh.read()
        except Exception:
            mp4 = None
    return buf.getvalue(), mp4


def _merc_y(lat):
    import math
    return math.log(math.tan(math.pi / 4 + math.radians(max(-85, min(85, lat))) / 2))


def _hex(c, default=(120, 120, 120)):
    try:
        c = c.lstrip("#")
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return default


def compose_map(base_path=None, overlay_path=None, title="", sub="", legend=None, markers=None, bounds=None, width=900):
    """Return PNG bytes."""
    layers = [Image.open(p).convert("RGBA") for p in (base_path, overlay_path) if p]
    if layers:
        w0, h0 = layers[0].size
        canvas = layers[0].copy()
        for extra in layers[1:]:
            canvas = Image.alpha_composite(canvas, extra.resize(canvas.size))
    else:
        w0, h0 = 900, 900
        canvas = Image.new("RGBA", (w0, h0), (233, 238, 243, 255))
    scale = width / canvas.width
    canvas = canvas.resize((width, int(canvas.height * scale)))
    W, H = canvas.size
    d = ImageDraw.Draw(canvas, "RGBA")
    if bounds and markers:
        (s, w, n, e) = bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1]
        y0, y1 = _merc_y(s), _merc_y(n)
        for m in markers:
            if not (s <= m["lat"] <= n and w <= m["lon"] <= e):
                continue
            x = (m["lon"] - w) / (e - w) * W
            y = (1 - (_merc_y(m["lat"]) - y0) / (y1 - y0)) * H
            col = _hex(m.get("color", "#d7263d"))
            ring = (30, 160, 70) if m.get("status") == "new" else (255, 255, 255)
            d.ellipse([x - 6, y - 6, x + 6, y + 6], fill=col + (235,), outline=ring + (255,), width=2)
    f_big, f_mid, f_small = _font(max(18, W // 36)), _font(max(14, W // 52)), _font(max(12, W // 64))
    if title:
        d.rectangle([0, 0, W, f_big.size + 20], fill=(15, 23, 32, 200))
        d.text((12, 8), title[:90], fill="white", font=f_big)
    if legend:
        items = legend.get("items") or []
        rows = len(items) if legend.get("type") == "classes" else 2
        lh = f_small.size + 8
        box_h = lh * (rows + 1) + 12
        box_w = int(W * 0.46)
        x0, y_0 = 10, H - box_h - 28
        d.rectangle([x0, y_0, x0 + box_w, y_0 + box_h], fill=(255, 255, 255, 225), outline=(60, 70, 80, 255))
        d.text((x0 + 8, y_0 + 6), legend.get("title", "Legend"), fill=(20, 30, 40), font=f_mid)
        yy = y_0 + 8 + lh
        if legend.get("type") == "gradient":
            cols = [_hex(c) for c in legend.get("colors", [])] or [(0, 0, 0), (255, 255, 255)]
            gw = box_w - 16
            for i in range(gw):
                t = i / max(1, gw - 1) * (len(cols) - 1)
                k = min(int(t), len(cols) - 2)
                f = t - k
                c = tuple(int(cols[k][j] * (1 - f) + cols[k + 1][j] * f) for j in range(3)) if len(cols) > 1 else cols[0]
                d.line([x0 + 8 + i, yy, x0 + 8 + i, yy + 12], fill=c + (255,))
            d.text((x0 + 8, yy + 16), str(legend.get("left", "")), fill=(20, 30, 40), font=f_small)
            right = str(legend.get("right", ""))
            d.text((x0 + box_w - 8 - d.textlength(right, font=f_small), yy + 16), right, fill=(20, 30, 40), font=f_small)
        else:
            for it in items:
                d.rectangle([x0 + 8, yy + 2, x0 + 8 + f_small.size, yy + 2 + f_small.size], fill=_hex(it["color"]) + (255,), outline=(60, 70, 80, 255))
                d.text((x0 + 16 + f_small.size, yy), str(it["label"])[:60], fill=(20, 30, 40), font=f_small)
                yy += lh
    d.rectangle([0, H - 22, W, H], fill=(15, 23, 32, 200))
    d.text((8, H - 20), ("TerraLens " + (sub or ""))[:120], fill=(230, 235, 240), font=f_small)
    d.polygon([(W - 28, 52), (W - 38, 80), (W - 18, 80)], fill=(255, 255, 255, 235), outline=(20, 30, 40, 255))
    d.text((W - 34, 82), "N", fill=(255, 255, 255), font=f_mid, stroke_width=2, stroke_fill=(0, 0, 0))
    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()
