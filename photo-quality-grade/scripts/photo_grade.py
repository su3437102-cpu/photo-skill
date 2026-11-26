"""Analyze an SDR photo and test bounded, reproducible grading candidates."""

import argparse
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import sys
import tempfile

import numpy as np
from PIL import Image, ImageCms

from photo_pixels import (
    linear_to_srgb,
    load_photo,
    metrics,
    parse_box,
    pixel_bounds,
    region,
    sample_photo,
    srgb_to_linear,
    to_uint8,
    valid_mask,
)


RULES = json.loads((Path(__file__).resolve().parents[1] / "references" / "rules.json").read_text(encoding="utf-8"))
IDENTITY = {"exposure_ev": 0.0, "rgb_gain_ev": [0.0, 0.0, 0.0], "contrast": 0.0}
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
INTENTS = ("unknown", "natural", "low-key", "high-key", "silhouette", "haze", "night", "stylized")
CLIP_COUNT_SIZE = 11


def grade_codes(rgba, settings):
    """Return quantized RGBA in the same grid, with a shared RGB gamut scale."""
    if settings == IDENTITY:
        return to_uint8(rgba)
    rgb = srgb_to_linear(rgba[..., :3])
    gains = np.exp2(np.asarray(settings["rgb_gain_ev"], dtype=np.float32) + settings["exposure_ev"])
    rgb *= gains
    if settings["contrast"]:
        old_luma = rgb @ LUMA
        y = np.clip(linear_to_srgb(old_luma), 0, 1)
        # S-curve anchored at 0, .5, and 1 in sRGB-encoded luminance.
        target = y + 4 * settings["contrast"] * y * (1 - y) * (y - 0.5)
        scale = np.divide(srgb_to_linear(target), old_luma, out=np.ones_like(y), where=(old_luma > 0) & (old_luma <= 1))
        rgb *= scale[..., None]
    # Use one scale for all channels so only knocking a bright channel against
    # the ceiling cannot introduce hue changes. Newly flattened pixels are
    # checked after quantization and can still cause rejection.
    rgb /= np.maximum(np.max(rgb, axis=-1, keepdims=True), 1)
    out = to_uint8(rgba)
    out[..., :3] = np.where(valid_mask(rgba)[..., None], to_uint8(linear_to_srgb(rgb)), out[..., :3])
    return out


def preview(regions, settings):
    return {
        label: grade_codes(pixels, settings).astype(np.float32) / 255.0
        for label, pixels in regions.items()
    }


def measure_regions(regions):
    measurements = {label: metrics(pixels) for label, pixels in regions.items()}
    for label in ("image", "subject"):
        if label in measurements:
            measurements[label].pop("neutral_deviation")
    return measurements


def clip_counts(original_codes, candidate_codes, keep):
    old_rgb = original_codes[..., :3]
    new_rgb = candidate_codes[..., :3]
    old_high, new_high = old_rgb >= 254, new_rgb >= 254
    old_low, new_low = old_rgb <= 1, new_rgb <= 1
    new_high_channels = new_high & ~old_high
    new_low_channels = new_low & ~old_low
    high_all = np.all(new_high, axis=-1) & ~np.all(old_high, axis=-1)
    low_all = np.all(new_low, axis=-1) & ~np.all(old_low, axis=-1)
    # A newly clipped channel counts even where another channel already clipped.
    return np.array([
        np.count_nonzero(keep),
        np.count_nonzero(np.any(new_high_channels, axis=-1) & keep),
        np.count_nonzero(high_all & keep),
        np.count_nonzero(low_all & keep),
        *np.count_nonzero(new_high_channels & keep[..., None], axis=(0, 1)),
        np.count_nonzero(np.any(new_low_channels, axis=-1) & keep),
        *np.count_nonzero(new_low_channels & keep[..., None], axis=(0, 1)),
    ], dtype=np.int64)


def fractions(counts):
    total = max(int(counts[0]), 1)
    return {
        "valid_pixels": int(counts[0]),
        "new_high_any": float(counts[1] / total),
        "new_high_all": float(counts[2] / total),
        "new_low_all": float(counts[3] / total),
        "new_high_channels": (counts[4:7] / total).tolist(),
        "new_low_any": float(counts[7] / total),
        "new_low_channels": (counts[8:11] / total).tolist(),
    }


def clip_failures(clipping):
    limits = RULES["guard"]
    return [
        f"{label}.{key}"
        for label, data in clipping.items()
        for key in ("new_high_any", "new_high_all", "new_low_any", "new_low_all")
        if data[key] > limits[f"{label if label in ('image', 'subject') else 'image'}_{key}"]
    ]


def preview_clipping(original, adjusted):
    return {
        label: fractions(clip_counts(to_uint8(original[label]), to_uint8(adjusted[label]), valid_mask(original[label])))
        for label in ("image", "subject") if label in original
    }


def validate_full_resolution(rgba, settings, subject, render=False):
    counts = {"image": np.zeros(CLIP_COUNT_SIZE, dtype=np.int64)}
    if subject is not None:
        counts["subject"] = np.zeros(CLIP_COUNT_SIZE, dtype=np.int64)
        left, top, right, bottom = pixel_bounds(rgba, subject)
    canvas = np.empty(rgba.shape, dtype=np.uint8) if render else None
    rows = max(1, min(256, 600_000 // rgba.shape[1]))
    for start in range(0, rgba.shape[0], rows):
        chunk = rgba[start:start + rows]
        base = to_uint8(chunk)
        changed = grade_codes(chunk, settings)
        opaque = valid_mask(chunk)
        counts["image"] += clip_counts(base, changed, opaque)
        if "subject" in counts:
            a, b = max(start, top) - start, min(start + len(chunk), bottom) - start
            if a < b:
                crop = np.s_[a:b, left:right]
                counts["subject"] += clip_counts(base[crop], changed[crop], opaque[crop])
        if canvas is not None:
            canvas[start:start + len(chunk)] = changed
    return {label: fractions(value) for label, value in counts.items()}, canvas


def gap(value, band):
    return max(band[0] - value, value - band[1], 0.0)


def median(measurement):
    return measurement["luma_quantiles"]["p50"]


def propose(rule, current, baseline, target, args):
    count_min = RULES["minimum_region_pixels"]
    strength = args.strength
    if strength == 0:
        return [], "strength_zero"
    limits = RULES[rule]
    main = current[target]
    if main["count"] < count_min:
        return [], "target_region_too_small"
    if rule == "neutral":
        if "neutral" not in current:
            return [], "confirmed_neutral_patch_required"
        patch = current["neutral"]
        cast = patch["neutral_deviation"]
        if patch["count"] < count_min or cast is None:
            return [], "neutral_patch_too_dark_or_small"
        if not limits["min_luma"] <= median(patch) <= limits["max_luma"] or patch["clip_high_any"] > limits["max_clip_fraction"]:
            return [], "neutral_patch_brightness_or_clipping"
        if cast > limits["max_cast_ev"]:
            return [], "neutral_patch_has_strong_cast_confirm_surface"
        if cast < limits["min_cast_ev"]:
            return [], "neutral_patch_already_balanced"
        logged = np.log2(patch["median_linear_rgb"])
        gains = np.clip(np.mean(logged) - logged, -limits["max_gain_ev"], limits["max_gain_ev"])
        return [(gains * strength * scale).tolist() for scale in RULES["candidate_scales"]], None

    if rule == "tone":
        if args.intent != "natural":
            return [], "natural_exposure_intent_required"
        span = main["luma_span_p05_p95"]
        if span < limits["minimum_robust_span"] or max(
            baseline[target]["clip_high_all"], baseline[target]["clip_low_all"]
        ) > limits["maximum_original_full_clip"]:
            return [], "flat_or_clipped_target_requires_review"
        band = limits[f"{target}_p50_band"]
        p50 = median(main)
        if not gap(p50, band):
            return [], "p50_within_intent_band"
        edge = min(max(p50, band[0]), band[1])
        gain = math.log2(float(srgb_to_linear(edge)) / max(float(srgb_to_linear(p50)), 0.001))
        gain = float(np.clip(gain, -limits["max_ev"], limits["max_ev"]))
        return [gain * strength * scale for scale in RULES["candidate_scales"]], None

    if not args.contrast or args.intent != "natural":
        return [], "explicit_contrast_and_natural_intent_required"
    span = main["luma_span_p05_p95"]
    if not limits["minimum_robust_span"] <= span < limits["low_span"]:
        return [], "robust_span_outside_adjustment_range"
    return [limits["max_amount"] * strength * scale for scale in RULES["candidate_scales"]], None


def change_for(rule, settings, value):
    result = deepcopy(settings)
    key = {"neutral": "rgb_gain_ev", "tone": "exposure_ev", "contrast": "contrast"}[rule]
    result[key] = [round(item, 6) for item in value] if isinstance(value, list) else round(value, 6)
    return result


def assess(rule, adjusted, previous, original, target):
    current, before = adjusted[target], previous[target]
    reasons = []
    span_difference = current["luma_span_p05_p95"] - original[target]["luma_span_p05_p95"]
    if span_difference < -RULES["guard"]["maximum_target_span_loss"]:
        reasons.append("target_tonal_span_loss")
    if "neutral" in previous and previous["neutral"]["neutral_deviation"] is not None and rule != "neutral":
        new_cast = adjusted["neutral"]["neutral_deviation"]
        if new_cast is None or new_cast > previous["neutral"]["neutral_deviation"] + 0.08:
            reasons.append("neutrality_regression")

    if rule == "neutral":
        a, b = previous["neutral"]["neutral_deviation"], adjusted["neutral"]["neutral_deviation"]
        improvement = a - b if b is not None else 0.0
        minimum = RULES[rule]["min_improvement_ev"]
    elif rule == "tone":
        band = RULES[rule][f"{target}_p50_band"]
        improvement = gap(median(before), band) - gap(median(current), band)
        minimum = RULES[rule]["min_improvement"]
    else:
        improvement = current["luma_span_p05_p95"] - before["luma_span_p05_p95"]
        minimum = RULES[rule]["min_span_improvement"]
        shift = abs(median(current) - median(before))
        if shift > RULES[rule]["max_subject_median_shift"]:
            reasons.append("contrast_changed_midtone_too_much")
    if improvement < minimum:
        reasons.append("insufficient_measured_improvement")
    # Prefer the smallest edit once the relevant target is met.
    return improvement, reasons


def evaluate(rgba, source, args):
    regions = {"image": sample_photo(rgba, RULES["preview_long_edge"])}
    if args.subject is not None:
        regions["subject"] = sample_photo(region(rgba, args.subject), RULES["preview_long_edge"])
    if args.neutral is not None:
        regions["neutral"] = sample_photo(region(rgba, args.neutral), RULES["preview_long_edge"])
    target = "subject" if "subject" in regions else "image"
    baseline = measure_regions(regions)
    if not baseline["image"]["count"]:
        raise ValueError("No sufficiently opaque pixels are available for measurement.")
    report = {
        "rules_version": RULES["version"],
        "source": source,
        "intent": args.intent,
        "target": target,
        "boxes": {"subject": args.subject, "neutral": args.neutral},
        "sample_sizes": {label: [p.shape[1], p.shape[0]] for label, p in regions.items()},
        "before": baseline,
        "evaluations": [],
        "reviews": [],
    }
    for label in ("image", "subject"):
        if label not in baseline or not baseline[label]["count"]:
            continue
        b = baseline[label]
        limit = RULES["guard"]["report_existing_full_clip"]
        if b["clip_high_all"] > limit or b["clip_low_all"] > limit:
            report["reviews"].append({
                "region": label,
                "issue": "existing_full_channel_clipping",
                "check": "Inspect clipped subject detail separately from solid backgrounds and light sources. A rendered copy cannot reconstruct missing values.",
            })
    if args.mode == "analyze":
        report["status"] = "analyzed"
        return report, None

    settings, current = deepcopy(IDENTITY), baseline
    # Store usable checkpoints so a rare detail missed at preview scale can
    # reject the last operation at full resolution while retaining earlier work.
    checkpoints = [(settings, current, [])]
    for rule in ("neutral", "tone", "contrast"):
        values, skip = propose(rule, current, baseline, target, args)
        if skip:
            report["evaluations"].append({"rule": rule, "status": "skipped", "reason": skip})
            continue
        accepted = []
        for value in values:
            candidate = change_for(rule, settings, value)
            changed_pixels = preview(regions, candidate)
            after = measure_regions(changed_pixels)
            improvement, reasons = assess(rule, after, current, baseline, target)
            clipping = preview_clipping(regions, changed_pixels)
            reasons.extend(clip_failures(clipping))
            record = {
                "rule": rule, "settings": candidate, "improvement": round(improvement, 6),
                "new_clipping": clipping, "reject_reasons": reasons,
                "status": "rejected" if reasons else "eligible",
            }
            report["evaluations"].append(record)
            if not reasons:
                amount = sum(abs(item) for item in value) if isinstance(value, list) else abs(value)
                accepted.append((round(improvement, 3), -amount, len(report["evaluations"]) - 1, candidate, after))
        if accepted:
            parent = checkpoints[-1][2]
            for _, _, index, candidate, after in sorted(accepted, key=lambda item: (item[0], item[1])):
                checkpoints.append((candidate, after, parent + [index]))
            settings, current, _ = checkpoints[-1]

    report["status"] = "unchanged"
    result = None
    full_check = None
    chosen = []
    for settings, current, indices in reversed(checkpoints):
        if not indices:
            break
        clipping, _ = validate_full_resolution(rgba, settings, args.subject)
        failures = clip_failures(clipping)
        if not failures:
            full_check, chosen = clipping, indices
            report["status"] = "planned" if args.mode == "plan" else "rendered"
            if args.mode == "apply":
                _, result = validate_full_resolution(rgba, settings, args.subject, render=True)
            break
        report["reviews"].append({"issue": "candidate_rejected_at_full_resolution", "settings": settings, "failed_guards": failures, "new_clipping": clipping})
    for index in chosen:
        report["evaluations"][index]["status"] = "selected"
    report.update(selected=settings, selected_rules=[report["evaluations"][i]["rule"] for i in chosen],
                  after=current, full_resolution_new_clipping=full_check)
    return report, result


def save_png(codes, output):
    target = Path(output)
    if target.suffix.lower() != ".png":
        raise ValueError("Use a new .png file for lossless output.")
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Output already exists: {target}")
    fd, temporary = tempfile.mkstemp(prefix=".photo-grade-", suffix=".png", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            pixels = codes[..., :3] if np.all(codes[..., 3] == 255) else codes
            Image.fromarray(pixels).save(stream, format="PNG", icc_profile=srgb)
        # Publish a complete file without replacing an existing path.
        if os.name == "nt":
            os.rename(temporary, target)
        else:
            os.link(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("analyze", "plan", "apply"))
    cli.add_argument("input", type=Path)
    cli.add_argument("--intent", choices=INTENTS, default="unknown")
    cli.add_argument("--subject", type=parse_box, metavar="X,Y,W,H", help="Confirmed subject rectangle after EXIF orientation")
    cli.add_argument("--neutral", type=parse_box, metavar="X,Y,W,H", help="Confirmed evenly lit neutral gray patch after EXIF orientation")
    cli.add_argument("--contrast", action="store_true", help="Allow a modest contrast trial with natural intent")
    cli.add_argument("--strength", type=float, default=1.0, metavar="0..1")
    cli.add_argument("--output", type=Path, help="New lossless PNG path for apply")
    args = cli.parse_args()
    if not math.isfinite(args.strength) or not 0 <= args.strength <= 1:
        cli.error("--strength must be between 0 and 1.")
    if (args.mode == "apply") != (args.output is not None):
        cli.error("--output is required for apply and only valid in apply mode.")
    if args.output and (args.output.exists() or args.output.is_symlink() or args.output.suffix.lower() != ".png"):
        cli.error("--output must be a new .png file.")
    try:
        rgba, metadata = load_photo(args.input)
        report, pixels = evaluate(rgba, metadata, args)
        if pixels is not None:
            save_png(pixels, args.output)
            report["output"] = str(args.output)
        print(json.dumps(report, ensure_ascii=True, allow_nan=False, indent=2))
    except (ValueError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        print(f"photo-grade: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
