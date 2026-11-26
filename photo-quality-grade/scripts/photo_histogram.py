"""Measure and repair the luminance distribution of an 8-bit SDR photograph."""

import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image

from photo_grade import CLIP_COUNT_SIZE, INTENTS, LUMA, RULES, clip_counts, clip_failures, fractions, save_png
from photo_pixels import linear_to_srgb, load_photo, parse_box, pixel_bounds, srgb_to_linear, to_uint8, valid_mask


CONFIG = RULES["histogram"]
LEVELS = np.arange(256, dtype=np.float32) / 255.0


def quantiles(histogram, percentages):
    """Interpolate adjacent order statistics as in a linear NumPy percentile."""
    cumulative = np.cumsum(histogram)
    rank = (int(cumulative[-1]) - 1) * np.asarray(percentages, dtype=np.float64) / 100
    lower = np.searchsorted(cumulative, np.floor(rank), side="right")
    upper = np.searchsorted(cumulative, np.ceil(rank), side="right")
    return ((lower + (rank % 1) * (upper - lower)) / 255).tolist()


def histogram(codes):
    return np.bincount(codes.ravel(), minlength=256)


def entropy(counts):
    prob = counts[counts > 0] / counts.sum()
    return float(-np.sum(prob * np.log2(prob)))


class Measurements:
    def __init__(self):
        self.luma = np.zeros(256, dtype=np.int64)
        self.rgb = np.zeros((3, 256), dtype=np.int64)
        self.lightness = np.zeros(256, dtype=np.int64)
        self.lightness_sum = 0.0
        self.lightness_squared_sum = 0.0
        self.high_any = self.high_all = self.low_any = self.low_all = 0
        self.hue = np.zeros(20, dtype=np.int64)
        self.joint_rgb = np.zeros(64, dtype=np.int64)
        self.v_sum = self.s_sum = 0.0
        self.opponent_sum = np.zeros(2, dtype=np.float64)
        self.opponent_sq_sum = np.zeros(2, dtype=np.float64)

    def add(self, rgb):
        if not rgb.size:
            return
        luminance = srgb_to_linear(rgb.astype(np.float32) / 255) @ LUMA
        self.luma += histogram(to_uint8(linear_to_srgb(luminance)))
        for ch in range(3):
            self.rgb[ch] += histogram(rgb[:, ch])
        high = rgb >= 254
        self.high_any += np.count_nonzero(np.any(high, axis=1))
        self.high_all += np.count_nonzero(np.all(high, axis=1))
        self.low_all += np.count_nonzero(np.all(rgb <= 1, axis=1))
        self.low_any += np.count_nonzero(np.any(rgb <= 1, axis=1))
        # HSV of display-encoded sRGB; hue has no meaning near grayscale or extremes.
        values = rgb.astype(np.float32) / 255.0
        r, g, b = values.T
        v, minimum = values.max(axis=1), values.min(axis=1)
        delta = v - minimum
        saturation = np.divide(delta, v, out=np.zeros_like(v), where=v > 0)
        self.v_sum += np.sum(v, dtype=np.float64)
        self.s_sum += np.sum(saturation, dtype=np.float64)
        eligible = (v >= .15) & (v <= .95) & (saturation > .2)
        if np.any(eligible):
            rv, gv, bv, vv, d = r[eligible], g[eligible], b[eligible], v[eligible], delta[eligible]
            hue = np.where(vv == rv, (gv - bv) / d,
                           np.where(vv == gv, (bv - rv) / d + 2, (rv - gv) / d + 4))
            bins = np.floor(np.mod(hue / 6, 1) * 20).astype(np.intp).clip(0, 19)
            self.hue += np.bincount(bins, minlength=20)
        # Compact joint histogram inspired by Datta et al.; 4 bins per RGB axis.
        q = (rgb // 64).astype(np.intp)
        self.joint_rgb += np.bincount(16*q[:,0] + 4*q[:,1] + q[:,2], minlength=64)
        # Hasler–Süsstrunk opponent-channel formula, in original 8-bit code units.
        opponent = np.stack((r - g, (r + g) * .5 - b), axis=1).astype(np.float64) * 255
        self.opponent_sum += opponent.sum(axis=0)
        self.opponent_sq_sum += (opponent ** 2).sum(axis=0)
        lightness = np.where(luminance > 216 / 24389,
                             116 * np.cbrt(luminance) - 16, (24389 / 27) * luminance)
        self.lightness += histogram(to_uint8(lightness / 100))
        self.lightness_sum += np.sum(lightness, dtype=np.float64)
        self.lightness_squared_sum += np.sum(lightness.astype(np.float64) ** 2)

    def summary(self):
        count = int(self.luma.sum())
        if not count:
            return {"count": 0}
        p01, p05, p10, p25, p50, p75, p90, p95, p99 = quantiles(self.luma, [1, 5, 10, 25, 50, 75, 90, 95, 99])
        rgb01, rgb99 = quantiles(self.rgb.sum(axis=0), [1, 99])
        mean = self.lightness_sum / count
        variance = self.lightness_squared_sum / count - mean ** 2
        hue_count = int(self.hue.sum())
        opp_mean = self.opponent_sum / count
        opp_var = np.maximum(self.opponent_sq_sum / count - opp_mean ** 2, 0)
        colorfulness = math.sqrt(float(opp_var.sum())) + .3 * math.sqrt(float((opp_mean ** 2).sum()))
        luma_mean = float(self.luma @ LEVELS / count)
        return {
            "count": count,
            "luma_quantiles": dict(zip(("p01","p05","p10","p25","p50","p75","p90","p95","p99"),
                                       (p01,p05,p10,p25,p50,p75,p90,p95,p99))),
            "luma_mean": luma_mean,
            "luma_rms_encoded": math.sqrt(max(0, float(self.luma @ ((LEVELS-luma_mean)**2) / count))),
            "luma_entropy_bits": entropy(self.luma),
            "luma_span_p01_p99": p99 - p01,
            "luma_span_p05_p95": p95 - p05,
            "luma_occupied_bins": int(np.count_nonzero(self.luma)),
            "luma_shape": {
                "shadow_fraction_y_le_0_16": float(self.luma[:41].sum() / count),
                "highlight_fraction_y_ge_0_90": float(self.luma[230:].sum() / count),
                "lower_mid_spread_p25_p50": p50 - p25,
                "upper_mid_spread_p50_p75": p75 - p50,
            },
            "pooled_rgb_span_p01_p99": rgb99 - rgb01,
            "lab_lightness_rms": math.sqrt(max(variance, 0)),
            "lab_lightness_entropy_bits": entropy(self.lightness),
            "clip_high_any": float(self.high_any / count),
            "clip_high_all": float(self.high_all / count),
            "clip_low_all": float(self.low_all / count),
            "clip_low_any": float(self.low_any / count),
            "color": {
                "hsv_v_mean": float(self.v_sum / count),
                "hsv_s_mean": float(self.s_sum / count),
                "hue_eligible_count": hue_count,
                "hue_eligible_fraction": hue_count / count,
                "hue_histogram_20": self.hue.tolist(),
                "hue_significant_bins": int(np.count_nonzero(self.hue > .05 * self.hue.max())) if hue_count else None,
                "hue_entropy_bits": entropy(self.hue) if hue_count else None,
                "joint_rgb_histogram_64": self.joint_rgb.tolist(),
                "hasler_susstrunk_colorfulness": colorfulness,
            },
            "clip_high_channels": (self.rgb[:, 254:].sum(axis=1) / count).tolist(),
            "clip_low_channels": (self.rgb[:, :2].sum(axis=1) / count).tolist(),
            "histogram_256": {
                "luma": self.luma.tolist(), "red": self.rgb[0].tolist(),
                "green": self.rgb[1].tolist(), "blue": self.rgb[2].tolist(),
            },
        }


def curve_lut(knots):
    """Monotone cubic Hermite interpolation with slopes based on adjacent secants."""
    x, y = np.asarray(knots, dtype=np.float64).T
    step = np.diff(x)
    slope = np.diff(y) / step
    tangent = np.empty_like(x)
    tangent[0], tangent[-1] = slope[0], slope[-1]
    for i in range(1, len(x) - 1):
        left, right = slope[i - 1:i + 1]
        if left <= 0 or right <= 0:
            tangent[i] = 0
        else:
            w1 = 2 * step[i] + step[i - 1]
            w2 = step[i] + 2 * step[i - 1]
            tangent[i] = (w1 + w2) / (w1 / left + w2 / right)
    grid = np.linspace(0, 1, 4097)
    i = np.clip(np.searchsorted(x, grid, side="right") - 1, 0, len(step) - 1)
    t = (grid - x[i]) / step[i]
    t2, t3 = t * t, t * t * t
    lut = ((2*t3-3*t2+1)*y[i] + (t3-2*t2+t)*step[i]*tangent[i]
           + (-2*t3+3*t2)*y[i+1] + (t3-t2)*step[i]*tangent[i+1])
    return lut.astype(np.float32), float(np.max(np.diff(lut)) * (len(grid) - 1))


def goals(stats, intent, issue):
    # A histogram is an observation, not evidence of bad exposure by itself.
    if intent != "natural":
        return {}, "unknown_or_intentional_style_requires_visual_review" if intent == "unknown" else "intentional_style_preserved"
    if issue == "none":
        return {}, "no_confirmed_tonal_problem"
    if stats["count"] < CONFIG["minimum_pixels"]:
        return {}, "insufficient_photo_pixels"
    q = stats["luma_quantiles"]
    low, center, high = (q[name] for name in ("p01", "p50", "p99"))
    if (stats["luma_span_p05_p95"] < CONFIG["minimum_span_p05_p95"]
            or stats["luma_occupied_bins"] < CONFIG["minimum_occupied_bins"]
            or min(center - low, high - center) < CONFIG["minimum_anchor_gap"]):
        return {}, "insufficient_tonal_information"

    black, white = low, high
    if issue in ("auto", "low-contrast") and high - low < CONFIG["narrow_span_p01_p99"]:
        limit = CONFIG["maximum_endpoint_move"]
        if low > CONFIG["shadow_trigger"]:
            black = max(CONFIG["shadow_target"], low - limit)
        if high < CONFIG["highlight_trigger"]:
            white = min(CONFIG["highlight_target"], high + limit)
    # Keep much of the original midtone position while extending the reference range.
    midpoint = center + 0.5 * (black + (center - low) / (high - low) * (white - black) - center)
    band = CONFIG["midtone_band"]
    if issue in ("auto", "underexposure") and center < band[0]:
        midpoint = max(midpoint, band[0])
    elif issue in ("auto", "overexposure") and center > band[1]:
        midpoint = min(midpoint, band[1])
    move = CONFIG["maximum_midpoint_move"]
    midpoint = min(max(midpoint, center - move, black + 0.012), center + move, white - 0.012)
    target = {
        k: value for k, value in zip(("p01","p50","p99"), (black,midpoint,white))
        if 0 < q[k] < 1 and abs(value - q[k]) >= 0.010
    }
    return target, None if target else "tonal_range_within_repair_limits"


def make_knots(stats, target, strength):
    knots = [[0.0, 0.0]]
    for key in ("p01", "p50", "p99"):
        old = stats["luma_quantiles"][key]
        new = old + strength * (target.get(key, old) - old)
        if 0 < old < 1:
            knots.append([old, new])
    return knots + [[1.0, 1.0]]


def render(rgb, lut):
    """Map Y' with a shared linear RGB gain and compress chroma only at the gamut boundary."""
    linear = srgb_to_linear(rgb.astype(np.float32) / 255)
    old_luma = linear @ LUMA
    encoded = np.clip(linear_to_srgb(old_luma), 0, 1)
    position = encoded * (len(lut) - 1)
    i = np.minimum(position.astype(np.int32), len(lut) - 2)
    target = srgb_to_linear(lut[i] + (position - i) * (lut[i + 1] - lut[i]))
    peak = np.max(linear, axis=1)
    ceiling = np.maximum(peak, float(srgb_to_linear(253 / 255)))
    chroma_relative = np.divide(peak - old_luma, old_luma, out=np.zeros_like(target), where=old_luma > 1e-8)
    # If the requested luminance would nearly wash out a saturated color,
    # ease back the highlight lift before attempting hue-preserving compression.
    permitted = ceiling / (1 + CONFIG["minimum_chroma_retention"] * chroma_relative)
    limited = target > permitted + 1e-7
    target = np.minimum(target, permitted)
    gain = np.divide(target, old_luma, out=np.ones_like(target), where=old_luma > 1e-8)
    scaled = linear * gain[:, None]
    chroma = scaled - target[:, None]
    # Keep headroom below code 254 for new highlights. Existing bright pixels
    # retain their original peak as a limit and are still checked pixel by pixel.
    head = np.max(chroma, axis=1)
    factor = np.divide(ceiling - target, head, out=np.ones_like(target), where=head > 1e-8)
    factor = np.clip(factor, 0, 1)
    return to_uint8(linear_to_srgb(target[:, None] + chroma * factor[:, None])), limited | (factor < 0.95)


def scan(rgba, measure_mask, subject_mask, lut=None, output=False):
    statistics = {"image": Measurements()}
    masks = {"image": measure_mask}
    if subject_mask is not None:
        statistics["subject"] = Measurements()
        masks["subject"] = subject_mask
        background = measure_mask & ~subject_mask
        if np.count_nonzero(background) >= RULES["minimum_region_pixels"]:
            statistics["background"] = Measurements()
            masks["background"] = background
    deltas = {name: np.zeros(CLIP_COUNT_SIZE, dtype=np.int64) for name in masks}
    output_codes = np.empty(rgba.shape, dtype=np.uint8) if output else None
    compressed_count = 0
    rows = max(1, min(256, 450_000 // rgba.shape[1]))
    for first in range(0, rgba.shape[0], rows):
        batch = slice(first, first + rows)
        included = measure_mask[batch]
        original = to_uint8(rgba[batch])
        adjusted = original
        if lut is not None:
            adjusted = original.copy()
            if np.any(included):
                adjusted[included, :3], compressed = render(original[included, :3], lut)
                compressed_count += int(compressed.sum())
        if output_codes is not None:
            output_codes[batch] = adjusted
        if output:
            continue
        for name, mask in masks.items():
            used = mask[batch]
            statistics[name].add(adjusted[used, :3])
            if lut is not None:
                deltas[name] += clip_counts(original, adjusted, used)
    if output:
        return output_codes
    stats = {name: item.summary() for name, item in statistics.items()}
    if not stats["image"]["count"]:
        raise ValueError("The photo has no opaque pixels outside the excluded rectangles.")
    if lut is None:
        return stats
    return stats, {name: fractions(delta) for name, delta in deltas.items()}, compressed_count / stats["image"]["count"]


def observed_flags(stats):
    if not stats["count"]:
        return []
    q = stats["luma_quantiles"]
    flags = []
    if q["p99"] - q["p01"] < CONFIG["narrow_span_p01_p99"]:
        flags.append("narrow_percentile_span")
    if q["p50"] < CONFIG["midtone_band"][0]:
        flags.append("median_below_natural_reference")
    if q["p50"] > CONFIG["midtone_band"][1]:
        flags.append("median_above_natural_reference")
    for key in ("clip_high_any", "clip_low_any", "clip_high_all", "clip_low_all"):
        if stats[key] > RULES["guard"]["report_existing_full_clip"]:
            flags.append(key + "_above_review_threshold")
    return flags


def region_relation(stats):
    if "subject" not in stats or "background" not in stats:
        return None
    a, b = stats["subject"], stats["background"]
    va, vb = a["color"]["hsv_v_mean"], b["color"]["hsv_v_mean"]
    return {
        "subject_fraction": a["count"] / stats["image"]["count"],
        "encoded_luma_mean_difference": a["luma_mean"] - b["luma_mean"],
        "encoded_luma_median_difference": a["luma_quantiles"]["p50"] - b["luma_quantiles"]["p50"],
        "hsv_v_log_ratio": math.log(va / vb) if va > 0 and vb > 0 else None,
    }


def repair(rgba, metadata, args):
    included = valid_mask(rgba)
    for box in args.exclude:
        left, top, right, bottom = pixel_bounds(rgba, box)
        included[top:bottom, left:right] = False
    subject = None
    if args.subject_mask:
        with Image.open(args.subject_mask) as im:
            if im.format != "PNG" or im.mode not in ("1", "L") or im.size != (rgba.shape[1], rgba.shape[0]):
                raise ValueError("Subject mask must be a single-channel PNG in displayed photo dimensions.")
            if getattr(im, "n_frames", 1) != 1:
                raise ValueError("Subject mask must be a single still frame.")
            subject = (np.asarray(im.convert("L")) >= 128) & included
    elif args.subject:
        left, top, right, bottom = pixel_bounds(rgba, args.subject)
        subject = np.zeros_like(included)
        subject[top:bottom, left:right] = included[top:bottom, left:right]
    if subject is not None and np.count_nonzero(subject) < RULES["minimum_region_pixels"]:
        raise ValueError("The subject region has too few opaque included pixels.")
    if args.target == "subject" and subject is None:
        raise ValueError("--target subject requires --subject or --subject-mask.")

    before = scan(rgba, included, subject)
    target, reason = goals(before[args.target], args.intent, args.issue)
    relation_before = region_relation(before)
    report = {
        "mode": "histogram_repair",
        "rules_version": RULES["version"],
        "source": metadata,
        "intent": args.intent, "issue": args.issue, "target_region": args.target,
        "region_definition": "confirmed_mask" if args.subject_mask else "rectangle_proxy" if args.subject else None,
        "subject_mask": str(args.subject_mask) if args.subject_mask else None,
        "region_relation_before": relation_before,
        "metrics_are_descriptive_not_aesthetic_scores": True,
        "excluded_rectangles": args.exclude,
        "subject_rectangle": args.subject,
        "excluded_pixel_count": int(np.count_nonzero(valid_mask(rgba) & ~included)),
        "before": before,
        "observational_flags": {name: observed_flags(stats) for name, stats in before.items()},
        "targets": target,
        "evaluations": [],
        "existing_clipping": {
            "high_all": before["image"]["clip_high_all"],
            "low_all": before["image"]["clip_low_all"],
        },
    }
    if args.mode == "analyze":
        report.update(status="analyzed", reason=reason)
        return report, None
    report.update(status="unchanged", reason=reason or "no_safe_improvement", after=before, selected=None, region_relation_after=relation_before)
    if not target or args.strength == 0:
        if args.strength == 0:
            report["reason"] = "strength_zero"
        return report, None

    def distance(stats):
        return sum(abs(stats["luma_quantiles"][name] - value) for name, value in target.items())

    old = before[args.target]
    initial_distance = distance(old)
    possible = []
    for multiplier in CONFIG["candidate_strengths"]:
        strength = multiplier * args.strength
        knots = make_knots(old, target, strength)
        if any(b[1] <= a[1] for a, b in zip(knots, knots[1:])):
            report["evaluations"].append({"strength": strength, "knots": knots, "status": "rejected", "reasons": ["non_monotone_knots"]})
            continue
        lut, slope = curve_lut(knots)
        check = {"strength": strength, "knots": knots, "peak_curve_slope": slope}
        report["evaluations"].append(check)
        if slope > CONFIG["maximum_curve_slope"]:
            check.update(status="rejected", reasons=["curve_too_steep"])
            continue
        after, clipping, compressed = scan(rgba, included, subject, lut)
        improved = initial_distance - distance(after[args.target])
        rejects = clip_failures(clipping)
        if compressed > CONFIG["maximum_gamut_compressed_fraction"]:
            rejects.append("widespread_gamut_compression")
        for region_name, base in before.items():
            current = after[region_name]
            if current["luma_span_p05_p95"] < base["luma_span_p05_p95"] - RULES["guard"]["maximum_target_span_loss"]:
                rejects.append(region_name + ".central_tonal_range_loss")
            if region_name != args.target and region_name != "image":
                if abs(current["luma_quantiles"]["p50"] - base["luma_quantiles"]["p50"]) > CONFIG["max_protected_region_p50_shift"]:
                    rejects.append(region_name + ".protected_midtone_shift")
        relation_after = region_relation(after)
        # Preserve existing meaningful subject/background lightness ordering, not maximize separation.
        if relation_before and relation_after:
            a = relation_before["encoded_luma_mean_difference"]
            b = relation_after["encoded_luma_mean_difference"]
            margin = CONFIG["region_separation_minimum"]
            if abs(a) >= margin and (a*b <= 0 or abs(b) < abs(a) - CONFIG["max_region_separation_loss"]):
                rejects.append("subject_background_separation_loss")
        if improved < CONFIG["minimum_measured_improvement"]:
            rejects.append("insufficient_improvement")
        check.update(status="rejected" if rejects else "eligible", reasons=rejects,
                     target_improvement=improved, luma_quantiles=after[args.target]["luma_quantiles"], region_relation=relation_after,
                     new_clipping=clipping, gamut_compressed_fraction=compressed)
        if not rejects:
            possible.append((improved, strength, check, lut, after))
    if not possible:
        return report, None
    best = max(p[0] for p in possible)
    _, _, choice, lut, after = min((p for p in possible if p[0] >= best - 0.006), key=lambda p: p[1])
    choice["status"] = "selected"
    report.update(status="planned" if args.mode == "plan" else "rendered", reason=None,
                  selected=choice, after=after, region_relation_after=region_relation(after))
    pixels = scan(rgba, included, subject, lut, output=True) if args.mode == "apply" else None
    return report, pixels


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("analyze", "plan", "apply"))
    cli.add_argument("input", type=Path)
    cli.add_argument("--exclude", action="append", type=parse_box, default=[], metavar="X,Y,W,H",
                     help="Exclude an overlay or framing rectangle from measurement and rendering. Repeatable.")
    subject_group = cli.add_mutually_exclusive_group()
    subject_group.add_argument("--subject", type=parse_box, metavar="X,Y,W,H", help="Optional subject rectangle proxy.")
    subject_group.add_argument("--subject-mask", type=Path, help="Single-channel PNG mask at displayed photo size; >=128 is subject.")
    cli.add_argument("--intent", choices=INTENTS, default="unknown",
                     help="Only natural enables automatic tonal repair; unknown and intentional styles are diagnostic.")
    cli.add_argument("--issue", choices=("auto", "none", "low-contrast", "underexposure", "overexposure"), default="auto")
    cli.add_argument("--target", choices=("image", "subject"), default="image",
                     help="Region for curve anchors; rendering stays global and other regions are guarded.")
    cli.add_argument("--strength", type=float, default=CONFIG["default_strength"], metavar="0..1")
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
        report, pixels = repair(rgba, metadata, args)
        if pixels is not None:
            save_png(pixels, args.output)
            report["output"] = str(args.output)
        print(json.dumps(report, ensure_ascii=True, allow_nan=False, indent=2))
    except (ValueError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        print(f"photo-histogram: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
