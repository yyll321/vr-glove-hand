"""Plot the measured U5 thresholds, rotations, and success probabilities."""

import argparse
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from u5_scan import OUTPUT


INK = "#17283A"
MUTED = "#485C70"
GRID = "#DFE7EE"
MATERIAL_COLORS = {"abs_cube": "#2359A6", "steel_cube": "#B34C28"}
MEDIA_COLORS = {"air": "#2359A6", "water": "#087A67"}
MEDIA_SHADES = {"air": "#DCEAFB", "water": "#D9F1E9"}
TITLES = {"abs_cube": "ABS 35 mm", "steel_cube": "Steel 37 mm"}
MEDIA = {"air": "Air", "water": "Still water"}


def font(size):
    return ImageFont.load_default(size=size)


def y_axis(high):
    base = 10 ** math.floor(math.log10(high / 4))
    step = next(x * base for x in (1, 2, 2.5, 5, 10) if x * base >= high / 4)
    top = step * math.ceil(high / step)
    return top, [step * index for index in range(round(top / step) + 1)]


def axes(draw, rect, x_max, y_max, x_ticks, y_ticks, ylabel):
    left, top, right, bottom = rect

    def xy(x, y):
        return left + x / x_max * (right - left), bottom - y / y_max * (bottom - top)

    for value, label in x_ticks:
        x, _ = xy(value, 0)
        draw.line((x, top, x, bottom), fill=GRID, width=1)
        draw.text((x, bottom + 8), label, fill=MUTED, anchor="mt", font=font(17))
    for value, label in y_ticks:
        _, y = xy(0, value)
        draw.line((left, y, right, y), fill=GRID, width=1)
        draw.text((left - 10, y), label, fill=MUTED, anchor="rm", font=font(17))
    draw.line((left, top, left, bottom, right, bottom), fill="#8190A0", width=2)
    draw.text((left, top - 7), ylabel, fill=MUTED, anchor="lb", font=font(17))
    return xy


def marker(draw, xy, color, square=False, radius=5):
    x, y = xy
    rect = (x - radius, y - radius, x + radius, y + radius)
    if square:
        draw.rectangle(rect, fill=color)
    else:
        draw.ellipse(rect, fill=color)


def legend_item(draw, x, y, name, color, square=False):
    draw.line((x, y + 10, x + 36, y + 10), fill=color, width=3)
    marker(draw, (x + 18, y + 10), color, square)
    draw.text((x + 46, y), name, fill=INK, font=font(19))


def figure_critical(path, report):
    groups = report["groups"]
    image = Image.new("RGB", (1200, 740), "white")
    draw = ImageDraw.Draw(image)
    draw.text((86, 25), "E1 | Critical grasp preload by medium", fill=INK, font=font(33))
    draw.text((86, 74), "Sum of three pre-lift normal forces at the first 50% success crossing", fill=MUTED, font=font(20))
    for i, (block, color) in enumerate(MATERIAL_COLORS.items()):
        legend_item(draw, 690 + 204 * i, 110, TITLES[block], color, square=i == 1)
    values = [condition["critical"]["f_crit_n"] for envs in groups.values() for condition in envs.values()]
    ymax, ticks = y_axis(max((x for x in values if x is not None), default=1) * 1.22)
    x_at = {"air": 0.22, "water": 0.78}
    xy = axes(draw, (126, 178, 1118, 525), 1.0, ymax,
              [(value, MEDIA[env]) for env, value in x_at.items()],
              [(value, f"{value:g}") for value in ticks], "Critical preload (N)")
    for block, envs in groups.items():
        color = MATERIAL_COLORS[block]
        points = [xy(x_at[env], row["critical"]["f_crit_n"]) for env, row in envs.items()
                  if row["critical"]["f_crit_n"] is not None]
        if len(points) == 2:
            draw.line(points, fill=color, width=4)
        for (x, y) in points:
            marker(draw, (x, y), color, square=block == "steel_cube", radius=7)

    for i, (block, envs) in enumerate(groups.items()):
        y = 580 + i * 57
        draw.rounded_rectangle((86, y - 7, 1118, y + 34), radius=7, fill="#F1F5FA")
        draw.text((103, y + 1), TITLES[block], fill=MATERIAL_COLORS[block], font=font(20))
        for j, (env, condition) in enumerate(envs.items()):
            crit = condition["critical"]
            force = crit["f_crit_n"]
            if force is not None:
                label = f"{MEDIA[env]}   {force:.3f} N"
            elif crit["status"] == "above_50_at_first_level":
                label = f"{MEDIA[env]}   crossing below tested range"
            else:
                best = crit["best_observed_level"]
                label = f"{MEDIA[env]}   no crossing (best {best['successes']}/{best['n']})"
            draw.text((331 + 394 * j, y + 1), label, fill=INK, font=font(18))
    draw.text((86, 701), "Unobserved thresholds have no plotted force value.", fill=MUTED, font=font(17))
    image.save(path, optimize=True, dpi=(160, 160))


def figure_rotation(path, report):
    image = Image.new("RGB", (1440, 1080), "white")
    draw = ImageDraw.Draw(image)
    draw.text((83, 24), "E1 | Rotation and success across eight command levels", fill=INK, font=font(33))
    draw.text((83, 72), "10 paired starts per level. Rotation measured from closing to release and retreat.", fill=MUTED, font=font(19))
    legend_item(draw, 1079, 71, "Air", MEDIA_COLORS["air"])
    legend_item(draw, 1202, 71, "Still water", MEDIA_COLORS["water"], square=True)

    for column, (block, envs) in enumerate(report["groups"].items()):
        left = 107 + 701 * column
        right = left + 560
        draw.text(((left + right) / 2, 123), TITLES[block], fill=INK, anchor="mt", font=font(27))
        row0 = envs["air"]["levels"]
        x_max = row0[-1]["interference_mm"]
        x_ticks = [(row["interference_mm"], f"{row['interference_mm']:.1f}") for row in row0]
        upper_angle = max(row["max_rotation_deg"]["q3"] for cond in envs.values() for row in cond["levels"])
        ymax, ticks = y_axis(max(2, upper_angle * 1.08))
        rotation = axes(draw, (left, 206, right, 493), x_max, ymax, x_ticks,
                        [(x, f"{x:g}") for x in ticks], "Max rotation (deg) | median and quartiles")
        for env, condition in envs.items():
            levels = condition["levels"]
            lower = [rotation(r["interference_mm"], r["max_rotation_deg"]["q1"]) for r in levels]
            upper = [rotation(r["interference_mm"], r["max_rotation_deg"]["q3"]) for r in reversed(levels)]
            draw.polygon(lower + upper, fill=MEDIA_SHADES[env])
        for env, condition in envs.items():
            points = [rotation(r["interference_mm"], r["max_rotation_deg"]["median"]) for r in condition["levels"]]
            draw.line(points, fill=MEDIA_COLORS[env], width=3)
            for point in points:
                marker(draw, point, MEDIA_COLORS[env], square=env == "water")

        success = axes(draw, (left, 604, right, 935), x_max, 1.0, x_ticks,
                       [(x, f"{x:.0%}") for x in (0, 0.25, 0.5, 0.75, 1)], "Success fraction | Wilson 95% intervals")
        _, half = success(0, 0.5)
        for x in range(left, right, 16):
            draw.line((x, half, min(x + 8, right), half), fill="#A46D42", width=2)
        for env, condition in envs.items():
            levels, color = condition["levels"], MEDIA_COLORS[env]
            shift = -3 if env == "air" else 3
            points = []
            for row in levels:
                x, y = success(row["interference_mm"], row["success_rate"])
                _, bottom = success(0, row["wilson95"][0])
                _, top = success(0, row["wilson95"][1])
                x += shift
                draw.line((x, top, x, bottom), fill=color, width=1)
                draw.line((x - 4, top, x + 4, top), fill=color, width=1)
                draw.line((x - 4, bottom, x + 4, bottom), fill=color, width=1)
                points.append((x, y))
            draw.line(points, fill=color, width=3)
            for point in points:
                marker(draw, point, color, square=env == "water")
            critical = condition["critical"]["d50_mm"]
            if critical is not None:
                x, y = success(critical, 0.5)
                draw.ellipse((x - 7, y - 7, x + 7, y + 7), outline=color, width=2)
        draw.text(((left + right) / 2, 989), "Thumb command interference (mm)", fill=INK, anchor="mt", font=font(20))
    draw.text((83, 1038), "Open rings mark the first 50% crossing. Vertical bars describe success probability at tested levels.", fill=MUTED, font=font(17))
    image.save(path, optimize=True, dpi=(160, 160))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    report = json.loads((args.output / "report.json").read_text(encoding="utf-8"))
    if report["status"] != "complete" or report["trials"] != 320:
        raise ValueError("Expected all 320 registered trials before plotting")
    figure_critical(args.output / "fcrit_vs_medium.png", report)
    figure_rotation(args.output / "angle_vs_interference.png", report)


if __name__ == "__main__":
    main()
