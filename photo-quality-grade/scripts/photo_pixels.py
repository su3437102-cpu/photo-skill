"""Color-managed SDR input and measurements for photo-quality-grade."""

import argparse
from io import BytesIO
import math
from pathlib import Path
import warnings

import numpy as np
from PIL import Image, ImageCms, ImageOps


_QUANTILES = [1, 5, 10, 25, 50, 75, 90, 95, 99]
_HISTOGRAM_BINS = 64
_ALPHA_MIN = 0.95
_ALLOWED_FORMATS = {"JPEG", "PNG", "TIFF", "WEBP", "BMP"}
_RAW_SUFFIXES = {
    ".3fr", ".ari", ".arw", ".bay", ".cr2", ".cr3", ".crw", ".dcr", ".dng",
    ".erf", ".fff", ".gpr", ".iiq", ".k25", ".kdc", ".mef", ".mos", ".mrw",
    ".nef", ".nrw", ".orf", ".pef", ".raf", ".raw", ".rw2", ".rwl", ".sr2",
    ".srf", ".srw", ".x3f",
}
_GRAYSCALE = {"1", "L", "LA"}
_RGB = _GRAYSCALE | {"P", "PA", "RGB", "RGBA", "RGBX", "YCbCr"}


def _check_png(photo_path: Path) -> None:
    # Pillow can decode 16-bit RGB PNG straight to 8-bit RGB. Read the source
    # IHDR precision and cICP before that lossy conversion can go unnoticed.
    with photo_path.open("rb") as stream:
        header = stream.read(33)
        if len(header) < 33 or header[12:16] != b"IHDR":
            raise ValueError("Invalid PNG header.")
        if header[24] > 8:
            raise ValueError("Export an 8-bit SDR copy of the 16-bit PNG for this tool.")
        while chunk := stream.read(8):
            if len(chunk) < 8:
                raise ValueError("Invalid PNG chunk.")
            kind = chunk[4:8]
            if kind in {b"IDAT", b"IEND"}:
                return
            length = int.from_bytes(chunk[:4], "big")
            if kind == b"cICP":
                if length != 4 or stream.read(4) != b"\x01\x0d\x00\x01":
                    raise ValueError("Unsupported PNG color signaling. Export an 8-bit sRGB SDR copy.")
                stream.seek(4, 1)
            else:
                stream.seek(length + 4, 1)


def _check_tiff(image: Image.Image) -> None:
    tags = image.tag_v2
    if 50706 in tags or tags.get(262) in {32803, 34892}:
        raise ValueError("RAW input requires a RAW developer and an 8-bit SDR export.")
    bits = tags.get(258, (1,))
    if isinstance(bits, int):
        bits = (bits,)
    sample_types = tags.get(339, (1,))
    if isinstance(sample_types, int):
        sample_types = (sample_types,)
    if any(bit > 8 for bit in bits) or any(kind != 1 for kind in sample_types):
        raise ValueError("Export an 8-bit SDR copy of this high-bit or non-integer TIFF.")


def _convert_color(image: Image.Image, embedded: bytes | None) -> tuple[Image.Image, str]:
    if embedded is None:
        if image.mode not in _RGB:
            raise ValueError(f"The {image.mode} source needs a supported embedded color profile.")
        return image.convert("RGB"), "assumed_srgb_without_icc"
    try:
        source = ImageCms.ImageCmsProfile(BytesIO(embedded))
        space = source.profile.xcolor_space.strip()
        if space == "RGB" and image.mode in _RGB:
            channels = image.convert("RGB")
        elif space == "GRAY" and image.mode in _GRAYSCALE:
            channels = image.convert("L")
        elif space == "CMYK" and image.mode == "CMYK":
            channels = image
        else:
            raise ValueError(f"Source mode {image.mode} is incompatible with its {space} ICC profile.")
        display = ImageCms.createProfile("sRGB")
        return ImageCms.profileToProfile(channels, source, display, outputMode="RGB"), "icc_converted_to_srgb"
    except (OSError, TypeError, ImageCms.PyCMSError) as error:
        raise ValueError("The embedded ICC profile could not be converted to sRGB.") from error


def load_photo(path: str | Path) -> tuple[np.ndarray, dict]:
    """Decode one static SDR 8-bit photo as straight sRGB RGBA, applying EXIF rotation."""
    photo_path = Path(path)
    if photo_path.suffix.lower() in _RAW_SUFFIXES:
        raise ValueError("RAW input requires a RAW developer and an 8-bit SDR export.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(photo_path) as source:
            if source.format not in _ALLOWED_FORMATS:
                raise ValueError("Use an 8-bit SDR JPEG, PNG, TIFF, WebP, or BMP copy.")
            if getattr(source, "n_frames", 1) != 1:
                raise ValueError("Choose a single still frame before grading a multi-frame source.")
            if source.format == "PNG":
                _check_png(photo_path)
            elif source.format == "TIFF":
                _check_tiff(source)
            if source.mode in {"I", "F"} or source.mode.startswith("I;16"):
                raise ValueError("Export a high-bit or floating-point image as an 8-bit SDR copy.")
            embedded = source.info.get("icc_profile")
            if "icc_profile" in source.info and not embedded:
                raise ValueError("The embedded ICC profile is empty or unreadable.")

            original_size = (
                [int(source.tag_v2[256]), int(source.tag_v2[257])]
                if source.format == "TIFF" else list(source.size)
            )
            orientation = source.getexif().get(274, 1)
            oriented = ImageOps.exif_transpose(source)
            rgb, color_handling = _convert_color(oriented, embedded)
            rgba = np.asarray(rgb.convert("RGBA"), dtype=np.float32).copy()
            if "A" in oriented.getbands() or "transparency" in oriented.info:
                rgba[..., 3] = np.asarray(oriented.convert("RGBA").getchannel("A"))
            rgba /= np.float32(255)
            notes = []
            if not embedded and source.format == "PNG" and "srgb" not in source.info:
                if "gamma" in source.info or "chromaticity" in source.info:
                    notes.append("PNG gamma/chromaticities without ICC were approximated as sRGB.")
            return rgba, {
                "format": source.format,
                "original_size": original_size,
                "analysis_size": list(oriented.size),
                "source_mode": source.mode,
                "color_handling": color_handling,
                "working_space": "8-bit SDR sRGB",
                "exif_orientation": orientation if isinstance(orientation, int) else 1,
                "notes": notes,
            }


def sample_photo(rgba: np.ndarray, max_edge: int = 1024) -> np.ndarray:
    """Take deterministic cell-center samples so nearest RGB extremes are not averaged away."""
    if not isinstance(max_edge, int) or max_edge < 1:
        raise ValueError("The sample edge must be a positive integer.")
    height, width = rgba.shape[:2]
    scale = max_edge / max(width, height)
    if scale >= 1:
        return rgba
    sample_width = max(1, round(width * scale))
    sample_height = max(1, round(height * scale))
    columns = ((np.arange(sample_width) + 0.5) * width / sample_width).astype(np.intp)
    rows = ((np.arange(sample_height) + 0.5) * height / sample_height).astype(np.intp)
    return rgba[rows[:, None], columns]


def parse_box(value: str) -> tuple[float, float, float, float]:
    """Read x,y,width,height as normalized displayed-image coordinates."""
    try:
        x, y, width, height = (float(item) for item in value.split(","))
    except (ValueError, TypeError, AttributeError) as error:
        raise argparse.ArgumentTypeError("Use x,y,width,height, each normalized to [0,1].") from error
    if (not all(math.isfinite(item) for item in (x, y, width, height)) or
            not (0 <= x < 1 and 0 <= y < 1 and 0 < width <= 1 and 0 < height <= 1) or
            x + width > 1.000000000001 or y + height > 1.000000000001):
        raise argparse.ArgumentTypeError("The normalized rectangle must lie inside the image and have positive area.")
    return x, y, width, height


def pixel_bounds(rgba: np.ndarray, box: tuple[float, float, float, float] | None = None) -> tuple[int, int, int, int]:
    rows, columns = rgba.shape[:2]
    if box is None:
        return 0, 0, columns, rows
    x, y, width, height = box
    left = min(columns - 1, math.floor(x * columns + 1e-10))
    top = min(rows - 1, math.floor(y * rows + 1e-10))
    right = min(columns, math.ceil((x + width) * columns - 1e-10))
    bottom = min(rows, math.ceil((y + height) * rows - 1e-10))
    return left, top, max(left + 1, right), max(top + 1, bottom)


def region(rgba: np.ndarray, box: tuple[float, float, float, float] | None = None) -> np.ndarray:
    left, top, right, bottom = pixel_bounds(rgba, box)
    return rgba[top:bottom, left:right]


def srgb_to_linear(value: np.ndarray) -> np.ndarray:
    value = np.asarray(value, dtype=np.float32)
    return np.where(value <= 0.04045, value / 12.92, ((np.maximum(value, 0) + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(value: np.ndarray) -> np.ndarray:
    value = np.asarray(value, dtype=np.float32)
    return np.where(value <= 0.0031308, 12.92 * value, 1.055 * np.maximum(value, 0) ** (1 / 2.4) - 0.055)


def _luma_from_linear(rgb: np.ndarray) -> np.ndarray:
    luminance = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    return np.clip(linear_to_srgb(luminance), 0, 1)


def srgb_luma(rgba: np.ndarray) -> np.ndarray:
    """Rec.709 linear luminance encoded through the sRGB transfer function."""
    return _luma_from_linear(srgb_to_linear(rgba[..., :3]))


def valid_mask(rgba: np.ndarray) -> np.ndarray:
    return rgba[..., 3] >= _ALPHA_MIN


def to_uint8(unit_values: np.ndarray) -> np.ndarray:
    return np.rint(np.clip(unit_values, 0, 1) * 255).astype(np.uint8)


def _histogram(values: np.ndarray) -> list[int]:
    return np.bincount(values // 4, minlength=_HISTOGRAM_BINS).tolist()


def _edge_proxy(luma: np.ndarray, visible: np.ndarray) -> float | None:
    """Report the 90th percentile adjacent-pixel difference at this sampling scale."""
    horizontal = np.abs(np.diff(luma, axis=1))[visible[:, 1:] & visible[:, :-1]]
    vertical = np.abs(np.diff(luma, axis=0))[visible[1:, :] & visible[:-1, :]]
    differences = np.concatenate((horizontal, vertical))
    return float(np.percentile(differences, 90)) if differences.size else None


def metrics(rgba: np.ndarray) -> dict:
    """Measure rendered-code values at one scale. Fractions range from 0 to 1."""
    visible = valid_mask(rgba)
    count = int(np.count_nonzero(visible))
    if not count:
        return {
            "count": 0,
            "luma_quantiles": {f"p{q:02d}": None for q in _QUANTILES},
            "luma_span_p05_p95": None,
            "clip_high_all": None,
            "clip_high_any": None,
            "clip_low_all": None,
            "clip_low_any": None,
            "clip_high_channels": [None] * 3,
            "clip_low_channels": [None] * 3,
            "shadow_fraction": None,
            "highlight_fraction": None,
            "hsv_saturation_p50": None,
            "median_linear_rgb": [None] * 3,
            "neutral_deviation": None,
            "neighbor_luma_difference_p90": None,
            "histograms": {name: [0] * _HISTOGRAM_BINS for name in ("luma", "red", "green", "blue")},
        }

    rgb_codes = to_uint8(rgba[..., :3])
    channels = rgb_codes[visible]
    rgb = rgb_codes.astype(np.float32) / 255
    linear = srgb_to_linear(rgb)
    full_luma = _luma_from_linear(linear)
    luma = full_luma[visible]
    q = np.percentile(luma, _QUANTILES)
    low = channels <= 1
    high = channels >= 254
    peak = np.max(rgb[visible], axis=-1)
    floor = np.min(rgb[visible], axis=-1)
    saturation = np.divide(peak - floor, peak, out=np.zeros_like(peak), where=peak > 0)
    medians = np.median(linear[visible], axis=0)
    neutral = float(np.ptp(np.log2(medians))) if np.min(medians) >= 0.005 else None
    histograms = {"luma": _histogram(to_uint8(luma))}
    histograms.update({name: _histogram(channels[:, i]) for i, name in enumerate(("red", "green", "blue"))})
    return {
        "count": count,
        "luma_quantiles": {f"p{level:02d}": float(value) for level, value in zip(_QUANTILES, q)},
        "luma_span_p05_p95": float(q[7] - q[1]),
        "clip_high_all": float(np.mean(np.all(high, axis=-1))),
        "clip_high_any": float(np.mean(np.any(high, axis=-1))),
        "clip_low_all": float(np.mean(np.all(low, axis=-1))),
        "clip_low_any": float(np.mean(np.any(low, axis=-1))),
        "clip_high_channels": np.mean(high, axis=0).tolist(),
        "clip_low_channels": np.mean(low, axis=0).tolist(),
        "shadow_fraction": float(np.mean(luma <= 0.16)),
        "highlight_fraction": float(np.mean(luma >= 0.9)),
        "hsv_saturation_p50": float(np.median(saturation)),
        "median_linear_rgb": medians.tolist(),
        "neutral_deviation": neutral,
        "neighbor_luma_difference_p90": _edge_proxy(full_luma, visible),
        "histograms": histograms,
    }
