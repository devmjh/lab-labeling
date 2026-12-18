"""All coordinates are integer print dots. White canvas, black ink."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from math import ceil
from PIL import Image, ImageDraw, ImageFont, ImageOps
import reportlab
import zxingcpp as zx


@dataclass(frozen=True)
class Media:
    width: int = 456
    height: int = 253
    dpi: int = 203
    margin: int = 8
    top: int = 68
    sensing: str = "gap"
    darkness: int | None = None
    speed: int | None = None

    @property
    def is_lab_stock(self):
        return (self.width, self.height, self.dpi, self.sensing) == (456, 253, 203, "gap")

    @classmethod
    def measured(cls, size, dpi=203, **kwargs):
        unit = 1 / 25.4 if size.endswith("mm") else 1
        w, h = size.removesuffix("mm").removesuffix("in").split("x")
        return cls(
            round(float(w) * dpi * unit),
            round(float(h) * dpi * unit),
            dpi,
            top=0,
            **kwargs,
        )

    def check(self):
        if self.dpi not in (203, 300) or self.sensing not in (
            "gap",
            "continuous",
            "mark",
        ):
            raise ValueError("Check resolution and sensor")
        for value, lo, hi in [
            (self.width, 32, 832 if self.dpi == 203 else 1248),
            (self.height, 32, 4000),
            (self.margin, 0, 500),
            (self.top, -120, 120),
            (self.darkness, 0, 30),
            (self.speed, 1, 6),
        ]:
            if value is None and (lo, hi) in [(0, 30), (1, 6)]:
                continue
            if type(value) != int or not lo <= value <= hi:
                raise ValueError(f"Media value {value} outside {lo}–{hi}")


@dataclass(frozen=True)
class Design:
    text: str = ""
    mode: str = "best"
    font: str = ""
    header_font: str = ""
    header: int = 45
    points: int = 16
    minimum: int = 6
    align: str = "center"
    rotation: int = 0
    border: str = "none"
    icon: str = ""
    dither: bool = False
    code: str = "none"
    data: str = ""


@dataclass
class Proof:
    image: Image.Image
    native: str = ""
    area: tuple | None = None
    warning: str = ""


@lru_cache(96)
def face(path, size):
    return ImageFont.truetype(path, size)


def fit(lines, path, width, height, minimum, wrap=False, fixed=None, maximum=4096):
    def measure(size):
        font = face(path, size)
        rows = []
        for line in lines:
            if wrap:
                row = ""
                for word in line.split():
                    trial = (row + " " + word).strip()
                    if row and font.getlength(trial) > width:
                        rows.append(row)
                        row = word
                    else:
                        row = trial
                rows.append(row)
            else:
                rows.append(line)
        boxes = [font.getbbox(line) for line in rows]
        if any(r - l > width or b - t > height for l, t, r, b in boxes):
            return
        gap = max(2, size // 10)
        total = sum(b - t for l, t, r, b in boxes) + gap * (len(rows) - 1)
        if total <= height:
            return font, rows, boxes, total, gap

    low, high = (fixed, fixed) if fixed else (minimum, min(maximum, height * 4))
    best = None
    while low <= high:
        mid = (low + high) // 2
        result = measure(mid)
        if result:
            best = result
            low = mid + 1
        else:
            high = mid - 1
    if not best:
        raise ValueError(
            "Text overflows. Reduce type size or margins, wrap, or use fewer lines."
        )
    return best


def artwork(path, size, dither):
    if path == "cake":
        im = Image.new("L", (128, 128), 255)
        pen = ImageDraw.Draw(im)
        for x in (32, 64, 96):
            pen.polygon([(x, 3), (x - 7, 18), (x, 24), (x + 7, 18)], 0)
            pen.rectangle((x - 4, 29, x + 4, 52), 0)
        pen.rounded_rectangle((9, 48, 119, 114), 10, 0)
        for x in range(24, 120, 20):
            pen.ellipse((x - 8, 60, x + 6, 75), 255)
        pen.rectangle((2, 118, 126, 124), 0)
    elif path.lower().endswith(".svg"):
        from PySide6.QtSvg import QSvgRenderer
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter

        svg = QSvgRenderer(path)
        if not svg.isValid():
            raise ValueError("Invalid SVG")
        shape = svg.defaultSize()
        shape.scale(size, size, Qt.KeepAspectRatio)
        img = QImage(shape, QImage.Format_RGBA8888)
        img.fill(0xFFFFFFFF)
        with QPainter(img) as painter:
            svg.render(painter)
        im = Image.frombytes(
            "RGBA", (img.width(), img.height()), bytes(img.bits())
        ).convert("L")
    else:
        with Image.open(path) as src:
            rgba = src.convert("RGBA")
            im = Image.new("RGB", src.size, "white")
            im.paste(rgba, mask=rgba.getchannel("A"))
            im = im.convert("L")
    im = ImageOps.contain(im, (size, size), Image.Resampling.LANCZOS)
    return im.convert(
        "1", dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE
    )


def barcode(design, w, h):
    data = design.data
    if not data or len(data) > 2000:
        raise ValueError("Enter a code value (1–2000 characters)")
    if design.code == "native128":
        from reportlab.graphics.barcode.code128 import setb, _patterns

        if (
            not data.isascii()
            or not data.isprintable()
            or any(c in data for c in "^~>")
        ):
            raise ValueError("For special characters use raster Code 128")
        values = [104] + [setb[c] for c in data]
        values.extend([(104 + sum(i * v for i, v in enumerate(values))) % 103, 106])
        bars = "".join(_patterns[v] for v in values)
        modules = 11 * (len(values) - 1) + 13 + 20
        scale = min(10, w // modules)
        if scale < 1 or h < 16:
            raise ValueError("Code 128 too wide or short")
        im = Image.new("1", (modules * scale, h), 1)
        x = scale * 10
        for c in bars:
            end = x + scale * (ord(c.lower()) - 96)
            if c.isupper():
                im.paste(0, (x, 0, end, h))
            x = end
        return im, scale
    fmt = {
        "qr": zx.BarcodeFormat.QRCode,
        "matrix": zx.BarcodeFormat.DataMatrix,
        "128": zx.BarcodeFormat.Code128,
    }[design.code]
    raw = memoryview(zx.write_barcode_to_image(zx.create_barcode(data, fmt)))
    im = Image.frombytes("L", tuple(reversed(raw.shape)), raw.tobytes())
    scale = (
        w // im.width if design.code == "128" else min(w // im.width, h // im.height)
    )
    if not scale:
        raise ValueError("Code too dense for this label")
    return (
        im.resize(
            (im.width * scale, h if design.code == "128" else im.height * scale),
            Image.Resampling.NEAREST,
        ),
        0,
    )


def render(m, d):
    m.check()
    if (
        d.rotation not in (0, 90, 180, 270)
        or d.mode not in ("best", "uniform", "header", "wrap", "custom")
        or not 1 <= d.minimum <= 144
        or not 1 <= d.points <= 144
        or not 10 <= d.header <= 90
    ):
        raise ValueError("Invalid layout settings")
    W, H = (m.height, m.width) if d.rotation % 180 else (m.width, m.height)
    im = Image.new("L", (W, H), 255)
    pen = ImageDraw.Draw(im)
    proof = Proof(im)
    x = y = m.margin
    if d.border not in ("none", "square", "rounded"):
        raise ValueError("Unknown border")
    if d.border != "none":
        pen.rounded_rectangle(
            (x, y, W - x - 1, H - y - 1),
            14 if d.border == "rounded" else 0,
            outline=0,
            width=3,
        )
        x = y = x + 9
    w, h = W - 2 * x, H - 2 * y
    if min(w, h) < 12:
        raise ValueError("Margins leave too little space")
    lines = [line.strip() for line in d.text.splitlines() if line.strip()]
    if len(d.text) > 4096 or len(lines) > 80:
        raise ValueError("Too much text for one label")
    if d.code != "none":
        linear = d.code in ("128", "native128")
        bw, bh = (w, max(24, h // 4)) if linear else (min(h, w // 3), h)
        if not lines and not d.icon:
            bw, bh = w, h
        if bh > h:
            raise ValueError("Insufficient code height")
        code, module = barcode(d, bw, bh)
        cx = x + w - code.width if not linear else x + (w - code.width) // 2
        cy = y + h - code.height if linear else y + (h - code.height) // 2
        im.paste(code, (cx, cy))
        if module:
            if d.rotation:
                raise ValueError("Use raster Code 128 for rotated labels")
            proof.area = (cx, cy, cx + code.width, cy + code.height)
            proof.native = (
                f"^FO{cx+10*module},{cy}^BY{module}^BCN,{bh},N,N,N,N^FD{d.data}^FS"
            )
        if linear:
            h -= bh + 6
        else:
            w -= code.width + 8
    if d.icon:
        size = min(w // 4 if lines else w, h)
        if size < 8:
            raise ValueError("Icon will not fit")
        icon = artwork(d.icon, size, d.dither)
        im.paste(
            icon,
            (x if lines else x + (w - icon.width) // 2, y + (h - icon.height) // 2),
        )
        x += icon.width + 8
        w -= icon.width + 8
    if lines:
        fonts = Path(reportlab.__file__).parent / "fonts"

        def resolve(path, bold):
            if path and Path(path).is_file():
                return path
            if path:
                proof.warning = "Missing font. Using Bitstream Vera."
            return str(fonts / ("VeraBd.ttf" if bold else "Vera.ttf"))

        body = resolve(d.font, d.mode != "header")

        def block(rows, top, height, path, maximum=4096):
            font, strings, boxes, total, gap = fit(
                rows,
                path,
                w,
                height,
                ceil(d.minimum * m.dpi / 72),
                d.mode == "wrap",
                round(d.points * m.dpi / 72) if d.mode == "custom" else None,
                maximum,
            )
            yy = top + (height - total) // 2
            for line, (l, t, r, b) in zip(strings, boxes):
                slack = w - (r - l)
                dx = {"left": 0, "center": slack // 2, "right": slack}[d.align]
                pen.text((x + dx - l, yy - t), line, font=font, fill=0)
                yy += b - t + gap
            return font.size

        if d.mode == "best":
            for i, line in enumerate(lines):
                a, b = i * (h + 5) // len(lines), (i + 1) * (h + 5) // len(lines)
                block([line], y + a, b - a - 5, body)
        elif d.mode == "header":
            split = (h - 6) * d.header // 100 if len(lines) > 1 else h
            title_size = block(lines[:1], y, split, resolve(d.header_font, True))
            if len(lines) > 1:
                block(
                    lines[1:],
                    y + split + 6,
                    h - split - 6,
                    body,
                    max(ceil(d.minimum * m.dpi / 72), int(title_size * 0.8)),
                )
        else:
            block(lines, y, h, body)
    elif not d.icon and d.code == "none":
        raise ValueError("Enter text or choose artwork or a code")
    proof.image = im.rotate(-d.rotation, expand=True).convert(
        "1", dither=Image.Dither.NONE
    )
    return proof
