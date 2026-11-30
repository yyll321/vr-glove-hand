"""Draw one comparable-threshold figure with observed instability regions."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

from u5_plot import GRID, INK, MUTED, axes, font, y_axis
from u7_history import json_file
from u8_review import OBSERVED_EVENTS, OUTPUT, critical_rows


MEDIA = {"air": "#275DA8", "water": "#087A67"}
EVENTS = {"rotated_out": "Rotated out", "slipped": "Slid down", "floated_up": "Floated up"}
PAPER = "#FFFFFF"
XMAX = 4.2


def glyph(draw, x, y, color, *, hollow=False, diamond=False, size=6):
    fill = PAPER if hollow else color
    if diamond:
        draw.polygon(((x, y-size), (x+size, y), (x, y+size), (x-size, y)), fill=fill, outline=color)
    else:
        draw.ellipse((x-size, y-size, x+size, y+size), fill=fill, outline=color, width=2)


def selectable_thresholds(report):
    rows = [r for r in critical_rows(report["groups"]) if r["force_subset"] == "all" and r["f_crit_hold_min_n"] is not None]
    primary = [r for r in rows if r["primary_140mm"]]
    main_cells = {(r["grasp"], r["block"], r["environment"], r["pad_type"]) for r in primary}
    secondary = {}
    for row in rows:
        cell = row["grasp"], row["block"], row["environment"], row["pad_type"]
        if not row["primary_140mm"] and cell not in main_cells:
            secondary[cell] = row  # Later archives supersede earlier repeats for this figure.
    return primary + list(secondary.values())


def figure(path, report):
    points = selectable_thresholds(report)
    top_force = max(r["f_crit_hold_min_n_ci95_high"] or r["f_crit_hold_min_n"] for r in points)
    ymax, y_ticks = y_axis(top_force*1.05)
    image = Image.new("RGB", (1390, 875), PAPER)
    draw = ImageDraw.Draw(image)
    draw.text((80, 29), "U8 | Critical grasp force and apparent weight", fill=INK, font=font(35))
    draw.text((80, 82), "Holding minimum at the fitted 50% kinematic success point", fill=MUTED, font=font(21))
    for x, medium in ((90, "air"), (185, "water")):
        glyph(draw, x, 132, MEDIA[medium])
        draw.text((x+14, 132), medium.title(), anchor="lm", fill=INK, font=font(18))
    for x, label, hollow, diamond in ((305, "140 mm rigid", False, False),
                                     (493, "124 mm archive", True, False),
                                     (696, "140 mm compliant", True, True)):
        glyph(draw, x, 132, MUTED, hollow=hollow, diamond=diamond)
        draw.text((x+14, 132), label, anchor="lm", fill=INK, font=font(18))

    for index, grasp in enumerate(("A", "B")):
        left, right = 142 + 668*index, 644 + 668*index
        title = "Three-finger grasp" if grasp == "A" else "Five-finger grasp"
        draw.text(((left+right)/2, 184), title, fill=INK, anchor="mt", font=font(25))
        xy = axes(draw, (left, 251, right, 544), XMAX, ymax, [(v,f"{v:g}") for v in (0,1,2,3,4)],
                  [(v, f"{v:g}") for v in y_ticks], "Fcrit, holding-minimum force (N)")
        selected = [r for r in points if r["grasp"] == grasp]
        chain = sorted((r for r in selected if r["primary_140mm"] and r["pad_type"] == "rigid"),
                       key=lambda r: r["approx_apparent_weight_n"])
        if len(chain) >= 2:
            draw.line([xy(r["approx_apparent_weight_n"], r["f_crit_hold_min_n"]) for r in chain],
                      fill="#B3BCC8", width=2)
        for record in sorted(selected, key=lambda r: r["pad_type"] != "compliant"):
            value = record["f_crit_hold_min_n"]
            w = record["approx_apparent_weight_n"]
            c = MEDIA[record["environment"]]
            x, y = xy(w, value)
            ci = record["f_crit_hold_min_n_ci95_low"], record["f_crit_hold_min_n_ci95_high"]
            if None not in ci:
                _, low = xy(w, ci[0])
                _, high = xy(w, ci[1])
                draw.line((x, low, x, high), fill=c, width=2)
                for limit in (low, high):
                    draw.line((x-4, limit, x+4, limit), fill=c, width=2)
            # ABS in water has nearly equal rigid and compliant points. Outline the latter.
            compliant = record["pad_type"] == "compliant"
            glyph(draw, x, y, c, hollow=compliant or not record["primary_140mm"], diamond=compliant, size=10 if compliant else 6)

        minimum = report["observed_minima_140mm_rigid"][grasp]["lowest_observed"]
        if minimum:
            w, value = minimum["approx_apparent_weight_n"], minimum["f_crit_hold_min_n"]
            x, y = xy(w, value)
            draw.line((x+5, y-6, x+29, y-44), fill=MUTED, width=1)
            label = f"Lowest 140 mm rigid point  {value:.3f} N"
            position = x+34, y-47
            size = font(17)
            rect = draw.textbbox(position, label, anchor="lm", font=size)
            draw.rectangle((rect[0]-3, rect[1]-2, rect[2]+3, rect[3]+2), fill=PAPER)
            draw.text(position, label, fill=MUTED, anchor="lm", font=size)
        draw.text(((left+right)/2, 585), "Apparent weight (N)", fill=MUTED, anchor="mt", font=font(18))
        draw.text((left, 628), "Observed events by weight", fill=INK, font=font(20))
        regions = [r for r in report["mode_regions"] if r["grasp"] == grasp]
        for row_index, event in enumerate(OBSERVED_EVENTS):
            y0 = 670+43*row_index
            draw.text((left-13, y0), EVENTS[event], fill=MUTED, anchor="rm", font=font(17))
            draw.line((left, y0, right, y0), fill=GRID, width=1)
            identified = [r for r in regions if r["mode"] == event]
            for row in identified:
                x, _ = xy(row["apparent_weight_n"], 0)
                old = row["actual_lift_command_mm"] != 140
                glyph(draw, x, y0+(5 if old else -4), MEDIA[row["environment"]], hollow=old,
                      diamond=row["pad_type"] == "compliant", size=5)
            if not identified:
                draw.rectangle((left+10,y0-10,left+182,y0+10), fill=PAPER)
                draw.text((left+15,y0), "None confirmed", fill=MUTED, anchor="lm", font=font(16))
    has_interior = any(stats["interior_local_minimum_groups"] for stats in report["observed_minima_140mm_rigid"].values())
    note = ("Interior candidate among the sampled points." if has_interior else
            "No interior minimum among the comparable rigid 140 mm points.")
    draw.text((80, 818), "Bars show 95% paired-start intervals. " + note, fill=MUTED, font=font(17))
    draw.text((80, 844), "Event rows share the weight axis. Missing launch poses limit detection of unsupported upward motion.",
              fill=MUTED, font=font(17))
    image.save(path, optimize=True, dpi=(170, 170))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    figure(args.output/"fcrit_weight_and_modes.png", json_file(args.output/"report.json"))


if __name__ == "__main__":
    main()
