"""Color-managed SDR input for photo-color-harmony; based on the sibling photo-quality-grade loader."""

import argparse
from io import BytesIO
import math
from pathlib import Path
import warnings

import numpy as np
from PIL import Image, ImageCms, ImageOps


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


def valid_mask(rgba: np.ndarray) -> np.ndarray:
    return rgba[..., 3] >= _ALPHA_MIN


def to_uint8(unit_values: np.ndarray) -> np.ndarray:
    return np.rint(np.clip(unit_values, 0, 1) * 255).astype(np.uint8)


