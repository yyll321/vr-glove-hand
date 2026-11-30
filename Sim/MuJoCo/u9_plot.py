"""Draw the matched steel comparison and the completed rigid three-finger series."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

from u5_plot import INK, MUTED, axes, font, y_axis
from u7_history import json_file
from u7_trials import OUTPUT as U7
from u9_report import FCRIT
from u9_scene import OUTPUT


RIGID = "#596D83"
SOFT = "#285CAF"
QUALIFIED = "#087966"
MEDIA = {"air": "#285CAF", "water": "#087966"}


def point(draw, xy, x, quantity, color, style):
    estimate = quantity["estimate"]
    if estimate is None:
        return
    u, v = xy(x, estimate)
    if quantity["ci95"]:
        low, high = (xy(x, y)[1] for y in quantity["ci95"])
        draw.line((u, low, u, high), fill=color, width=2)
        for cap in (low, high):
            draw.line((u-5, cap, u+5, cap), fill=color, width=2)
    r = 6
    if style == "diamond":
        draw.polygon(((u,v-r),(u+r,v),(u,v+r),(u-r,v)),fill=color)
    else:
        fill = "white" if style == "open" else color
        draw.ellipse((u-r,v-r,u+r,v+r),fill=fill,outline=color,width=2)


def upper_value(quantity):
    ci = quantity["ci95"]
    return ci[1] if ci else quantity["estimate"] or 0


def figure(path, report):
    groups, effects = report["groups"], report["steel_soft_effect"]
    figure = Image.new("RGB", (1360, 690), "white")
    draw = ImageDraw.Draw(figure)
    draw.text((74, 31), "U9 | Steel contact geometry and the rigid ABS completion", fill=INK, font=font(32))
    draw.text((74, 81), "Holding-minimum normal force at the estimated 50% success point", fill=MUTED, font=font(20))
    draw.text((101, 130), "Matched 37 mm steel", fill=INK, font=font(25))
    draw.text((765, 130), "140 mm rigid three-finger series", fill=INK, font=font(25))
    categories = [(f"{g}/steel_cube/{e}", f"{g} / {e}") for g in ("A","B") for e in ("air","water")]
    plan = []
    for i, (key, _) in enumerate(categories, 1):
        plan.extend(((i-.18, effects[key]["rigid_fit"][FCRIT], RIGID, "open"),
                     (i, groups[key]["mechanical_fit"][FCRIT], SOFT, "dot"),
                     (i+.18, groups[key]["multipoint_fit"][FCRIT], QUALIFIED, "diamond")))
    top, tick = y_axis(max(2.1, max(upper_value(q) for _, q, _, _ in plan))*1.12)
    graph = axes(draw, (101, 225, 644, 503), 5, top, [(i,label) for i,(_,label) in enumerate(categories,1)],
                 [(y,f"{y:g}") for y in tick], "Critical total normal force (N)")
    draw.line((graph(0,2),graph(2.45,2)),fill="#C38A5A",width=2)
    draw.text(graph(.09,2), "2 N for A", fill="#925520", anchor="lb", font=font(15))
    for x, val, color, style in plan:
        point(draw,graph,x,val,color,style)
    guide = ((125, RIGID, "Rigid", "open"),(218, SOFT, "Soft mechanical", "dot"),
             (404, QUALIFIED, "Soft + multipoint", "diamond"))
    for x, c, label, style in guide:
        point(draw, lambda _,__: (x,567), 0, {"estimate":1, "ci95":None}, c, style)
        draw.text((x+13,567),label,anchor="lm",fill=INK,font=font(18))
    old = json_file(U7/"rigid"/"report.json")
    weights = old["weight_checks"]
    entries = []
    for material in ("abs_cube","aluminum_cube","steel_cube"):
        for env in ("air","water"):
            key = f"A/{material}/{env}"
            if material=="abs_cube":
                curve = groups[key]
                entries.append((curve["apparent_weight_n"], env, curve["mechanical_fit"][FCRIT]))
            else:
                mass = weights[f"A/{material}"][env][material]["expected_n"]
                entries.append((mass, env, old["groups"][key]["fit"][FCRIT]))
    top, ticks = y_axis(max(upper_value(q) for _, _, q in entries)*1.05)
    xy = axes(draw, (765, 225, 1292, 503), 4.2, top, [(x,f"{x:g}") for x in range(5)],
              [(y,f"{y:g}") for y in ticks], "Critical total normal force (N)")
    for weight, environment, estimate in entries:
        point(draw, xy, weight, estimate, MEDIA[environment], "dot")
    draw.text(((765+1292)/2,545), "Apparent weight (N)", anchor="mt", fill=MUTED, font=font(18))
    for x, env in ((860,"air"),(977,"water")):
        point(draw, lambda _,__: (x,593), 0, {"estimate":1, "ci95":None}, MEDIA[env], "dot")
        draw.text((x+13,593),env.title(),anchor="lm",fill=INK,font=font(18))
    draw.text((74,644), "Bars are paired-start 95% bootstrap intervals. Unbracketed thresholds have no plotted value.",
              fill=MUTED,font=font(17))
    draw.text((74,668), "Pooled holding minima can be zero when some trials fail to retain the block.",
              fill=MUTED,font=font(16))
    figure.save(path, optimize=True, dpi=(160,160))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    output = parser.parse_args().output
    figure(output/"steel_soft_and_abs.png", json_file(output/"report.json"))


if __name__ == "__main__":
    main()
