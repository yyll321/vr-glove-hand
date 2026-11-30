"""Plot measured holding thresholds against the specified fixed weight law."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

from u5_plot import INK, MUTED, axes, font, legend_item, marker, y_axis
from u7_history import json_file
from u7_scene import ABS_CUBE
from u7_trials import OUTPUT


COLORS = {"A": "#2359A6", "B": "#087A67", "model": "#AA5A23"}


def plot(path, report, history):
    model = report["weight_model"]
    floor, slope, knee = (model[key] for key in ("floor_n", "k_fixed", "fixed_knee_n"))
    points = []
    for name, entry in model["points"].items():
        grasp, block, medium = name.split("/")
        value = entry["hold_minimum_threshold_n"]
        if value["estimate"] is not None:
            points.append((grasp, block, medium, entry["weight_n"], value, False))
    for grasp in ("A", "B"):
        for medium in ("air", "water"):
            key = f"U6/{grasp}/abs_cube/{medium}"
            fit = history["groups"][key]["critical"]["new"]["f_crit_hold_min_n"]
            if fit["estimate"] is not None and not (grasp == "B" and medium == "water"):
                weight = (ABS_CUBE.density_kg_m3 - (1000 if medium == "water" else 0)) * ABS_CUBE.side_m**3 * 9.81
                points.append((grasp, "abs_cube", medium, weight, fit, True))
    im = Image.new("RGB", (1240, 687), "white")
    draw = ImageDraw.Draw(im)
    draw.text((76, 24), "U7 | Holding force and apparent weight", fill=INK, font=font(34))
    draw.text((76, 74), "Minimum sampled force at the fitted 50% success threshold", fill=MUTED, font=font(20))
    legend_item(draw, 76, 111, "A: three points", COLORS["A"])
    legend_item(draw, 277, 111, "B: five fingers", COLORS["B"], square=True)
    legend_item(draw, 482, 111, "Fixed model: max(2.25, 4.81 W)", COLORS["model"])
    draw.text((865, 111), "Open markers: archived 124 mm runs", fill=MUTED, font=font(17))
    for column, (xmax, step, title) in enumerate(((1.25, 0.25, "ABS and aluminum"), (4.22, 1.0, "Full weight range"))):
        left, right = 97+column*588, 550+column*588
        draw.text(((left+right)/2, 168), title, anchor="mt", fill=INK, font=font(24))
        subset = [p for p in points if p[3] <= xmax]
        top = max([slope*xmax, *(p[4]["ci95"][1] if p[4]["ci95"] else p[4]["estimate"] for p in subset)])
        ymax, ticks_y = y_axis(top*1.13)
        ticks_x = [(i*step, f"{i*step:g}") for i in range(int(xmax/step)+1)]
        xy = axes(draw, (left, 223, right, 558), xmax, ymax, ticks_x,
                  [(y, f"{y:g}") for y in ticks_y], "Fcrit using hold minimum (N)")
        draw.line([xy(0, floor), xy(knee, floor), xy(xmax, slope*xmax)], fill=COLORS["model"], width=3)
        x_knee, y_knee = xy(knee, floor)
        draw.ellipse((x_knee-4, y_knee-4, x_knee+4, y_knee+4), fill=COLORS["model"])
        draw.text((x_knee+7, y_knee-7), f"{knee:.3f} N", fill=COLORS["model"], anchor="lb", font=font(16))
        for grasp, block, medium, weight, value, archived in sorted(subset, key=lambda row: row[-1]):
            color = COLORS[grasp]
            x, y = xy(weight, value["estimate"])
            if value["ci95"]:
                _, low = xy(weight, value["ci95"][0])
                _, high = xy(weight, value["ci95"][1])
                draw.line((x, low, x, high), fill=color, width=2)
                for cap in (low, high):
                    draw.line((x-5, cap, x+5, cap), fill=color, width=2)
            if archived:
                rectangle = (x-5, y-5, x+5, y+5)
                shape = draw.ellipse if grasp == "A" else draw.rectangle
                shape(rectangle, fill="white", outline=color, width=2)
            else:
                marker(draw, (x, y), color, square=grasp=="B", radius=5)
        draw.text(((left+right)/2, 594), "Apparent weight (N)", anchor="mt", fill=MUTED, font=font(18))
    draw.text((76, 655), "Vertical bars show paired-start 95% intervals. Thresholds outside the tested levels are omitted.",
              fill=MUTED, font=font(17))
    im.save(path, optimize=True, dpi=(160, 160))


def contacts_plot(path, report):
    names = ("Thumb", "Index", "Middle", "Ring", "Little")
    groups = report["groups"]
    image = Image.new("RGB", (1240, 573), "white")
    draw = ImageDraw.Draw(image)
    draw.text((66, 28), "U7 | ABS underwater contact coverage", fill=INK, font=font(34))
    draw.text((66, 77), "Median of 20 trial medians during the 3.3 s hold", fill=MUTED, font=font(20))
    for col, (grasp, title) in enumerate((("B", "Rigid five-finger control"), ("soft", "Aligned compliant layer"))):
        left = 154 + col*610
        levels = groups[f"{grasp}/abs_cube/water"]["levels"]
        draw.text((left, 141), title, fill=INK, font=font(24))
        for i, level in enumerate(levels):
            draw.text((left+52*i+24, 190), f"L{i+1}", anchor="mt", fill=MUTED, font=font(17))
            for j, value in enumerate(level["hold_point_trial_medians"]):
                x, y = left+52*i, 222+42*j
                color = "#CBE9E1" if value >= 3 else "#F2F5F8"
                draw.rounded_rectangle((x,y,x+48,y+36), radius=5, fill=color)
                draw.text((x+24,y+18), f"{value:g}", anchor="mm", fill=INK, font=font(19))
            draw.text((left+52*i+24, 465), f"{level['points_qualified']:g}", anchor="mt", fill=INK, font=font(19))
        for j, name in enumerate(names):
            draw.text((left-12, 240+42*j), name, anchor="rm", fill=MUTED, font=font(18))
        draw.text((left-12, 474), "Qualified / 20", anchor="rm", fill=MUTED, font=font(16))
    draw.text((66, 527), "Green cells reach 3 points. Qualified starts meet the target on every finger.",
              fill=MUTED, font=font(17))
    image.save(path, optimize=True, dpi=(160, 160))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    report = json_file(args.output / "report.json")
    plot(args.output / "k_vs_weight.png", report, json_file(args.output / "history.json"))
    if report["abs_soft_comparison"]["status"] == "complete":
        contacts_plot(args.output / "abs_points_by_level.png", report)


if __name__ == "__main__":
    main()
