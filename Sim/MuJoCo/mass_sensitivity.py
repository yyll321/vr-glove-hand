"""Compute unloaded gravity moments at the named WA100 full pose."""

import argparse
import csv
import math
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from verify_wa100 import ACTUATED, HERE, MODEL, read_mesh_assets


MASSES_KG = (0.873, 1.05, 1.248, 1.30)
I_REF_A = 5 / 6
NOMINAL_KT_N = 0.35
COMPARISON_KT_N = 0.10
FIELDS = ("mass_kg", "joint", "group", "tau_g_abs_Nm", "I_idle_est_A", "kt_n")


def sample_gravity(kt_n):
    xml = MODEL.read_text(encoding="utf-8")
    _, assets = read_mesh_assets(ET.fromstring(xml))
    rows = []
    for mass in MASSES_KG:
        model = mj.MjModel.from_xml_string(xml, assets)
        data = mj.MjData(model)
        mj.mj_setTotalmass(model, mass)
        mj.mj_setConst(model, data)
        mj.mj_resetDataKeyframe(model, data, model.key("full").id)
        data.qvel[:] = 0
        mj.mj_forward(model, data)
        if not math.isclose(mj.mj_getTotalmass(model), mass, abs_tol=1e-10):
            raise ValueError("The in-memory model mass does not match its sensitivity point.")
        for i in range(model.njnt):
            name = model.joint(i).name
            moment = abs(float(data.qfrc_bias[model.jnt_dofadr[i]]))
            group = "actuated" if name in ACTUATED else "coupled"
            rows.append(dict(zip(FIELDS, (mass, name, group, moment, moment / kt_n, kt_n), strict=True)))
    return rows


def write_csv(path, rows, kt_n):
    notes = [
        f"kt_n = {kt_n:.2f} N m/A",
        "Manufacturer WA100 specs: https://www.heymanbot.com/wa100.html",
        "Conditional estimate: 10 N x 0.03 m = 0.30 N m. Whole-hand 5 A / 6 motors = 0.8333 A per motor.",
        "0.30 / 0.8333 ~ 0.36 N m/A. Nominal 0.35 x 0.8333 = 0.292 N m, about 9.7 N at 0.03 m.",
        "At 0.10, 0.30 N m needs 3 A per motor or 18 A for six, 3.6 times a 5 A total.",
        "If the manufacturer means 5 A per motor, 0.10 is feasible under this estimate.",
        "In-memory body mass and inertia scaled by the same ratio, with unchanged geometry and relative mass distribution.",
        "Fixed base, full keyframe, zero velocity. Current is a torque-equivalent estimate. Coupled joints have no own motors.",
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        for note in notes:
            stream.write("# " + note + "\n")
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_plot(rows, kt_n):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import ScalarFormatter

    fig, (torque, current) = plt.subplots(2, 1, figsize=(8.8, 7), sharex=True, layout="constrained")
    fig.suptitle(f"WA100 mass sensitivity | kt_n = {kt_n:.2f} N·m/A\n"
                 f"Comparison CSV uses kt_n = {COMPARISON_KT_N:.2f} N·m/A", fontsize=16)
    group_style = (
        ("actuated", "Max actuated joint", "#006a7f", "o", "-"),
        ("coupled", "Max coupled joint", "#a34e17", "s", "--"),
    )
    groups = {}
    for group, label, color, marker, style in group_style:
        peak = [max(row["tau_g_abs_Nm"] for row in rows if row["mass_kg"] == mass and row["group"] == group)
                for mass in MASSES_KG]
        values = np.asarray(peak)
        groups[group] = values
        torque.plot(MASSES_KG, values, linestyle=style, marker=marker, color=color, label=label)
        current.plot(MASSES_KG, values / kt_n, linestyle=style, marker=marker, color=color, label=label)

    current.axhline(I_REF_A, color="#5f6470", linestyle=":", linewidth=1.5,
                    label="Reference 0.83 A (5 A / 6 motors)")
    max_at_1248 = max(values[MASSES_KG.index(1.248)] for values in groups.values()) / kt_n
    if 0 < max_at_1248 < I_REF_A / 4:
        current.set_yscale("log")
        current.yaxis.set_major_formatter(ScalarFormatter())
        current.set_ylabel("Equivalent current (A, log scale)")
    else:
        current.set_ylabel("Equivalent current (A)")
    current.annotate(f"1.248 kg: max {max_at_1248:.3f} A", xy=(1.248, max_at_1248),
                     xytext=(-16, 19), textcoords="offset points", ha="right",
                     arrowprops={"arrowstyle": "->", "color": "#333843"}, color="#262a31")
    torque.set_ylabel("Gravity moment |τg| (N·m)")
    current.set_xlabel("In-memory model mass (kg)")
    current.set_xticks(MASSES_KG, [f"{mass:.3f}" for mass in MASSES_KG])
    for axis in (torque, current):
        axis.grid(alpha=0.24)
        axis.margins(x=0.06)
    torque.legend(loc="upper left", frameon=False)
    current.legend(loc="center left", bbox_to_anchor=(0.01, 0.76), frameon=False)
    destination = HERE / "mass_sensitivity.png"
    fig.savefig(destination, dpi=180)
    plt.close(fig)
    return max_at_1248


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kt-n", type=float, required=True, help="Effective output torque constant in N m/A")
    parser.add_argument("--no-plot", action="store_true", help="Generate only the CSV")
    args = parser.parse_args()
    if not math.isfinite(args.kt_n) or args.kt_n <= 0:
        parser.error("--kt-n must be positive and finite")
    if args.kt_n != NOMINAL_KT_N and not args.no_plot:
        parser.error("the main PNG uses --kt-n 0.35; use --no-plot for a comparison CSV")
    suffix = "" if args.kt_n == NOMINAL_KT_N else "_kt" + (
        "010" if args.kt_n == COMPARISON_KT_N else str(args.kt_n).replace(".", "p"))
    rows = sample_gravity(args.kt_n)
    destination = HERE / f"mass_sensitivity{suffix}.csv"
    write_csv(destination, rows, args.kt_n)
    print(f"Wrote {len(rows)} joint measurements to {destination.name}.")
    if not args.no_plot:
        peak = write_plot(rows, args.kt_n)
        print(f"1.248 kg peak equivalent current: {peak:.6f} A.")


if __name__ == "__main__":
    main()
