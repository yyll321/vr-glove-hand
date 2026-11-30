"""Plot U6 apparent-weight thresholds and the six logistic fits."""

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

from u5_plot import INK, MEDIA, MUTED, TITLES, axes, font, legend_item, marker, y_axis
from u6_review_u5 import OUTPUT
from u6_stats import sigmoid


GRASP_COLORS = {"A": "#2359A6", "B": "#087A67"}
PANELS = (("A", "abs_cube"), ("B", "abs_cube"), ("B", "steel_cube"))


def weight_figure(path, report):
    image = Image.new("RGB", (1220, 730), "white")
    draw = ImageDraw.Draw(image)
    draw.text((80, 30), "U6 | Critical grasp preload vs. apparent weight", fill=INK, font=font(34))
    draw.text((80, 80), "Sum of pad normal forces before lifting at the fitted 50% success threshold", fill=MUTED, font=font(20))
    legend_item(draw, 80, 118, "A: three-pad grasp", GRASP_COLORS["A"])
    legend_item(draw, 336, 118, "B: five-finger envelope", GRASP_COLORS["B"], square=True)
    weights = report["static_weight_check"]["A"]
    for column, block in enumerate(TITLES):
        left, right = 99 + column * 579, 541 + column * 579
        draw.text(((left + right) / 2, 175), TITLES[block], fill=INK, anchor="mt", font=font(25))
        groups = [(grasp, medium, report["groups"][f"{grasp}/{block}/{medium}"])
                  for grasp, name in PANELS if name == block for medium in MEDIA]
        xs = {medium: weights[medium][block]["expected_n"] for medium in MEDIA}
        values = [entry["fit"]["f_crit_preload_n"] for _, _, entry in groups]
        upper = [row["ci95"][1] if row["ci95"] else row["estimate"] for row in values if row["estimate"] is not None]
        ymax, ticks = y_axis(max(upper, default=1.0) * 1.17)
        xmax = max(xs.values()) * 1.20
        step = 0.1 if block == "abs_cube" else 1.0
        ticks_x = [(i * step, f"{i * step:g}") for i in range(int(xmax / step) + 1)]
        xy = axes(draw, (left, 237, right, 505), xmax, ymax, ticks_x, [(y, f"{y:g}") for y in ticks], "Critical preload (N)")
        draw.text(((left + right) / 2, 543), "Apparent weight (N)", fill=MUTED, anchor="mt", font=font(19))
        for grasp in GRASP_COLORS:
            group = sorted(((xs[medium], item["fit"]["f_crit_preload_n"])
                            for g, medium, item in groups if g == grasp), key=lambda row: row[0])
            plotted = [(x, item) for x, item in group if item["estimate"] is not None]
            color = GRASP_COLORS[grasp]
            if len(plotted) == 2:
                draw.line([xy(x, item["estimate"]) for x, item in plotted], fill=color, width=3)
            for x, item in plotted:
                p = xy(x, item["estimate"])
                if item["ci95"]:
                    _, y0 = xy(x, item["ci95"][0])
                    _, y1 = xy(x, item["ci95"][1])
                    draw.line((p[0], y0, p[0], y1), fill=color, width=2)
                    for y in (y0, y1):
                        draw.line((p[0] - 5, y, p[0] + 5, y), fill=color, width=2)
                marker(draw, p, color, square=grasp == "B", radius=6)
        for i, (grasp, medium, group) in enumerate(groups):
            best = max(level["successes"] for level in group["levels"])
            item = group["fit"]["f_crit_preload_n"]
            msg = f"{item['estimate']:.3f} N" if item["estimate"] is not None else f"unresolved | best {best}/20"
            if item["estimate"] is not None and not item["ci95"]:
                msg += " | 95% CI unresolved"
            draw.text((left, 580 + 25 * i), f"{grasp}  {MEDIA[medium]} ({xs[medium]:.3f} N)   {msg}",
                      fill=GRASP_COLORS[grasp], font=font(17))
    draw.text((80, 697), "Vertical bars show paired-start bootstrap 95% intervals. Each panel has its own scale.",
              fill=MUTED, font=font(17))
    image.save(path, optimize=True, dpi=(160, 160))


def fit_figure(path, report):
    image = Image.new("RGB", (1380, 1100), "white")
    draw = ImageDraw.Draw(image)
    draw.text((78, 27), "U6 | Logistic success fits at eight closure levels", fill=INK, font=font(34))
    draw.text((78, 77), "Per-level observations and Wilson 95% intervals with a Firth logistic curve",
              fill=MUTED, font=font(20))
    for row_number, (grasp, block) in enumerate(PANELS):
        for column, medium in enumerate(MEDIA):
            group = report["groups"][f"{grasp}/{block}/{medium}"]
            levels, fit = group["levels"], group["fit"]
            left, top, right, bottom = 94 + 679 * column, 170 + 297 * row_number, 628 + 679 * column, 345 + 297 * row_number
            start, end = levels[0]["interference_mm"], levels[-1]["interference_mm"]
            span = end - start
            x_ticks = [(x * span, f"{start + x * span:.2f}") for x in (0, 0.25, 0.5, 0.75, 1)]
            d50 = fit["d50_mm"]["estimate"]
            title = f"{grasp} | {TITLES[block]} | {MEDIA[medium]}"
            intercept, slope = fit["logit_intercept"], fit["logit_slope_per_mm"]
            xy = axes(draw, (left, top, right, bottom), span, 1.0, x_ticks,
                      [(y, f"{y:.0%}") for y in (0, 0.5, 1)], title)
            color = GRASP_COLORS[grasp]
            draw.line((xy(0, 0.5), xy(span, 0.5)), fill="#A7B5C2", width=2)
            curve = [span * k / 128 for k in range(129)]
            draw.line([xy(x, sigmoid(intercept + slope * (start + x))) for x in curve], fill=color, width=3)
            for level in levels:
                x = level["interference_mm"] - start
                p = xy(x, level["success_rate"])
                draw.line(tuple(xy(x, y) for y in level["wilson95"]), fill="#8796A6", width=2)
                marker(draw, p, color)
            if d50 is not None:
                x, y = xy(d50 - start, 0.5)
                draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill="white", outline=color, width=2)
            message = f"d50 = {d50:.3f} mm" if d50 is not None else "50% threshold unresolved in scan"
            draw.text((left, bottom + 37), message, fill=INK, font=font(17))
    draw.text((78, 1045), "Horizontal axes show nominal thumb interference (mm). Open rings mark reportable thresholds.",
              fill=MUTED, font=font(18))
    image.save(path, optimize=True, dpi=(160, 160))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    report = json.loads((args.output / "report.json").read_text(encoding="utf-8"))
    if report["status"] != "complete" or report["trials"] != 960:
        raise ValueError("Expected the complete U6 scan")
    weight_figure(args.output / "fcrit_vs_apparent_weight.png", report)
    fit_figure(args.output / "logistic_fits.png", report)


if __name__ == "__main__":
    main()
