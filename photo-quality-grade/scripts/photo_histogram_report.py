"""Render a before/after report with the luminance and all three RGB histograms."""

import argparse
import json
import math
import os
from pathlib import Path
import sys

from PIL import Image, ImageCms, ImageDraw, ImageFont

from photo_pixels import load_photo, to_uint8


PAPER = "#F4F3EE"
INK = "#182723"
MUTED = "#53615B"
GRID = "#DBDDD5"
BEFORE = "#929B99"
SERIES = (("luma", "亮度 Y′", "#11695B"),
          ("red", "红色 R", "#AB433B"),
          ("green", "绿色 G", "#35703D"),
          ("blue", "蓝色 B", "#394C9A"))


def font_family(directory=None):
    if directory is not None:
        regular = directory / "msyh.ttc"
        bold = directory / "msyhbd.ttc"
        if not regular.is_file() or not bold.is_file():
            raise ValueError("The font directory must contain msyh.ttc and msyhbd.ttc.")
    else:
        regular = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
        bold = regular.with_name("msyhbd.ttc")
    if regular.is_file() and bold.is_file():
        return (lambda size, heavy=False: ImageFont.truetype(str(bold if heavy else regular), size)), True
    return (lambda size, heavy=False: ImageFont.load_default(size=size)), False


def frame(path, dimensions):
    rgba, _ = load_photo(path)
    photo = Image.fromarray(to_uint8(rgba))
    photo.thumbnail(dimensions, Image.Resampling.LANCZOS)
    return photo


def percentage(value):
    return f"{100 * value:.2f}%" if value >= .001 else f"{100 * value:.3f}%"


def histogram_values(stats, channel):
    counts = stats["histogram_256"][channel]
    if len(counts) != 256 or any(not isinstance(i, int) or i < 0 for i in counts):
        raise ValueError("Each histogram must contain 256 nonnegative integer counts.")
    population = stats["count"]
    if population <= 0 or sum(counts) != population:
        raise ValueError("Histogram counts must sum to the number of measured pixels.")
    return [n / population * 100 for n in counts]


def maximum_tick(value):
    # Shares a single rounded-up y scale across the four chart panels.
    scale = 10 ** math.floor(math.log10(value))
    return math.ceil(value / scale * 2) * scale / 2


def render(data, before_path=None, after_path=None, font_dir=None, region="image"):
    before = data["before"][region]
    after = data.get("after", data["before"])[region]
    selected = data.get("selected") or {}
    delta = selected.get("new_clipping", {}).get(region, {})
    old_curves = {key: histogram_values(before, key) for key, _, _ in SERIES}
    new_curves = {key: histogram_values(after, key) for key, _, _ in SERIES}
    max_pct = maximum_tick(max(max(curve) for curve in [*old_curves.values(), *new_curves.values()]))

    f, zh = font_family(font_dir)
    def label(chinese, english):
        return chinese if zh else english

    width, margin, gap = 1584, 42, 28
    column = (width - 2 * margin - gap) // 2
    chart_top = 140
    photos = None
    if before_path and after_path:
        photos = [frame(p, (column, 500)) for p in (before_path, after_path)]
        chart_top = 148 + max(p.height for p in photos) + 35
    panel_height = 260
    graph_height = 134
    canvas = Image.new("RGB", (width, chart_top + 2 * panel_height + 50), PAPER)
    draw = ImageDraw.Draw(canvas)
    region_zh = {"image": "全图", "subject": "主体", "background": "背景"}[region]
    region_en = {"image": "Image", "subject": "Subject", "background": "Background"}[region]
    unchanged = data.get("status") in ("analyzed", "unchanged")
    title = label(f"{region_zh} · 亮度与 RGB", f"{region_en} | Luminance and RGB")
    if unchanged:
        title += label("（未调整）", " (unchanged)")
    draw.text((margin, 23), title, font=f(39, True), fill=INK)
    draw.text((margin, 79), label("四图共用横纵轴  ·  横轴 0–255，纵轴为该区域像素占比",
                                "All charts use code values 0-255 and the same region pixel-percent scale."),
              font=f(19), fill=MUTED)
    for x, text, color in (
        (width - margin - 295, label("原图", "Before"), BEFORE),
        (width - margin - 137, label("修复后", "After"), SERIES[0][2]),
    ):
        draw.line((x, 91, x + 31, 91), fill=color, width=4)
        draw.text((x + 40, 79), text, font=f(19), fill=MUTED)
    if photos:
        for i, photo in enumerate(photos):
            left = margin + (column + gap) * i
            name = label("原图", "Before") if i == 0 else label("直方图修复后", "After tonal repair")
            draw.text((left, 116), name, font=f(21, True), fill=INK)
            canvas.paste(photo, (left + (column - photo.width) // 2, 148), photo.getchannel("A"))

    for i, (key, title, color) in enumerate(SERIES):
        left = margin + (column + gap) * (i % 2)
        top = chart_top + panel_height * (i // 2)
        name = label(title, ("Luminance Y'", "Red R", "Green G", "Blue B")[i])
        draw.line((left, top - 8, left + column, top - 8), fill=GRID, width=2)
        draw.text((left, top + 4), name, font=f(25, True), fill=color)
        x0, x1 = left + 50, left + column - 6
        y0, y1 = top + 54, top + 54 + graph_height
        for fraction in (0, .5, 1):
            y = round(y1 - fraction * graph_height)
            draw.line((x0, y, x1, y), fill=GRID)
            tick = f"{fraction * max_pct:g}%"
            draw.text((x0 - 8, y - 9), tick, anchor="ra", font=f(14), fill=MUTED)
        for tick in (0, 64, 128, 192, 255):
            x = x0 + (x1 - x0) * tick / 255
            draw.text((x, y1 + 9), str(tick), anchor="ma", font=f(15), fill=MUTED)
        for curve, stroke in ((old_curves[key], BEFORE), (new_curves[key], color)):
            points = [(x0 + j / 255 * (x1 - x0), y1 - value / max_pct * graph_height)
                      for j, value in enumerate(curve)]
            draw.line(points, fill=stroke, width=3)
        if i == 0:
            note = label("亮度 P01–P99 跨度", "Luminance P01-P99 span")
            before_span, after_span = (x["luma_span_p01_p99"] for x in (before, after))
            note += f"   {before_span:.3f} {label('→', 'to')} {after_span:.3f}"
        else:
            high, low = (delta.get(f"new_{t}_channels") for t in ("high", "low"))
            if high is not None and low is not None:
                pixels = delta["valid_pixels"]
                note = label("新增亮端／暗端", "New white/black endpoints")
                note += f"   {round(high[i - 1] * pixels):,} / {round(low[i - 1] * pixels):,} " + label("像素", "pixels")
            else:
                note = label("亮端占比 ≥254", "White endpoint share >=254")
                note += f"   {percentage(before['clip_high_channels'][i - 1])} {label('→', 'to')} {percentage(after['clip_high_channels'][i - 1])}"
        draw.text((left, top + 223), note, font=f(17), fill=MUTED)
    return canvas


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("measurements", type=Path, help="JSON written by photo_histogram.py plan or apply")
    cli.add_argument("--output", type=Path, required=True, help="New PNG with the report")
    cli.add_argument("--before-image", type=Path)
    cli.add_argument("--after-image", type=Path)
    cli.add_argument("--region", choices=("image","subject","background"), default="image", help="Region to chart (when available in JSON).")
    cli.add_argument("--font-dir", type=Path, help="Directory containing Microsoft YaHei TTC fonts")
    args = cli.parse_args()
    if bool(args.before_image) != bool(args.after_image):
        cli.error("Provide both photo paths for a before/after photograph comparison.")
    if args.output.suffix.lower() != ".png" or args.output.exists() or args.output.is_symlink():
        cli.error("--output must be a new .png file.")
    try:
        data = json.loads(args.measurements.read_text(encoding="utf-8-sig"))
        image = render(data, args.before_image, args.after_image, args.font_dir, args.region)
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        with args.output.open("xb") as destination:
            image.save(destination, "PNG", icc_profile=profile)
        print(args.output)
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(f"photo-histogram-report: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
