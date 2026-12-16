#!/usr/bin/env python3
"""
Additional tables for the manuscript that are not written by mcs_temperament_pipeline.py:

  X1_sample_characteristics.csv   Table 1 (sociodemographics)
  X2_participation.csv            Table 1 (participation by sweep, age at MCS8)
  X3_missingness.csv              Table S2 (missing data in the imputation model)
  X4_measures_in_sample.csv       Table 1 (temperament, SDQ and outcome descriptives)
  S12_rhythmicity_attenuation.csv Table S10 (which covariates attenuate Rhythmicity)

It reuses the functions of the main pipeline, so the analytic sample, measures and
imputations (same seeds) are identical to those behind the other tables.

Usage:
  python supplementary_tables.py --sav mcs_longitudinal_full_1to8.sav \
      --hhgrid mcs1_hhgrid.sav --out tables --cache mcs_columns.pkl --mi 50
"""
import argparse, contextlib, importlib.util, io, os
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("pipe", os.path.join(HERE, "mcs_temperament_pipeline.py"))
pipe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipe)


def descriptives(A, out):
    base = A[A.Rhythmicity_z.notna() & A.wt.notna()].copy()
    w = base.wt

    def dist(var, labels, title):
        rows, obs = [], base[var].notna()
        for k, lab in labels.items():
            m = base[var] == k
            rows.append(dict(Characteristic=title, Category=lab, n=int(m.sum()),
                             pct=100 * m.sum() / obs.sum(), wpct=100 * w[m].sum() / w[obs].sum()))
        if (~obs).sum():
            rows.append(dict(Characteristic=title, Category="Missing", n=int((~obs).sum()), pct=np.nan, wpct=np.nan))
        return rows

    rows = dist("female", {0.0: "Male", 1.0: "Female"}, "Sex")
    rows += dist("eth", {1.0: "White", 2.0: "Mixed", 3.0: "Indian, Pakistani or Bangladeshi",
                         4.0: "Black or Black British", 5.0: "Other (incl. Chinese)"}, "Ethnic group")
    rows += dist("inc", {float(i): q for i, q in enumerate(["Lowest", "Second", "Third", "Fourth", "Highest"], 1)},
                 "Family income quintile (9 months)")
    rows += dist("adhd", {1.0: "ADHD diagnosis (age 5)"}, "Parent-reported diagnosis")
    rows += dist("asd", {1.0: "Autism diagnosis (age 5)"}, "Parent-reported diagnosis")
    X1 = pd.DataFrame(rows)

    age23 = base.age_mcs8.dropna()
    X2 = pd.DataFrame([dict(Sweep=l, n=int(base[v].notna().sum()), pct=100 * base[v].notna().mean())
                       for l, v in [("Age 11 (MCS5)", "alc_ever_11"), ("Age 14 (MCS6)", "alc_ever_14"),
                                    ("Age 17 (MCS7)", "alc_ever_17"), ("Age 23 (MCS8)", "auditc")]])
    X2["age23_M"], X2["age23_SD"] = round(age23.mean(), 2), round(age23.std(), 2)

    ys = [y for y, _, _, _ in pipe.OUTCOMES]
    labels = {"Rhythmicity_z": "Rhythmicity", "Mood_z": "Mood", "Difficulty_z": "Difficulty",
              "Adaptability_z": "Adaptability", "sdq": "SDQ total difficulties (age 11)",
              "adhd": "ADHD diagnosis (age 5)", "asd": "Autism diagnosis (age 5)", "female": "Sex",
              "inc": "Family income quintile (9 months)", "eth": "Ethnic group (9 months)",
              "freq11": "Alcohol frequency, all participants (age 11)",
              "freq14": "Alcohol frequency, all participants (age 14)",
              "freq17": "Alcohol frequency, all participants (age 17)"}
    for y, k, l, s in pipe.OUTCOMES:
        labels[y] = l
    order = (["Rhythmicity_z", "Mood_z", "Difficulty_z", "Adaptability_z", "female", "eth", "inc", "adhd", "asd", "sdq"]
             + ys + ["freq11", "freq14", "freq17"])
    covs = ["female", "eth", "inc", "adhd", "asd", "sdq"]
    role = lambda c: ("Temperament" if c.endswith("_z") else "Covariate" if c in covs
                      else "Outcome" if c in ys else "Auxiliary")
    X3 = pd.DataFrame([dict(Variable=labels[c], role=role(c), observed=int(base[c].notna().sum()),
                            missing=int(base[c].isna().sum()), pct_missing=100 * base[c].isna().mean())
                       for c in order])

    def wmean(x):
        m = x.notna() & w.notna()
        return np.average(x[m], weights=w[m])

    r4 = [dict(block="Temperament (9 months), item mean 1–5", label=s, kind="cont", n=int(base[s].notna().sum()),
               v1=base[s].mean(), v2=base[s].std()) for s in ["Rhythmicity", "Mood", "Difficulty", "Adaptability"]]
    r4.append(dict(block="Covariate", label="SDQ total difficulties (age 11)", kind="cont",
                   n=int(base.sdq.notna().sum()), v1=base.sdq.mean(), v2=base.sdq.std()))
    for y, k, l, s in pipe.OUTCOMES:
        x = base[y]
        r4.append(dict(block="Outcome", label=l, kind=k, n=int(x.notna().sum()),
                       v1=(100 * x.mean() if k == "bin" else x.mean()),
                       v2=(100 * wmean(x) if k == "bin" else x.std())))
    X4 = pd.DataFrame(r4)
    for name, d in [("X1_sample_characteristics", X1), ("X2_participation", X2),
                    ("X3_missingness", X3), ("X4_measures_in_sample", X4)]:
        d.round(3).to_csv(os.path.join(out, name + ".csv"), index=False)
        print(f"    {name}.csv ({len(d)} rows)")


def attenuation(A, out, m):
    """Add Model 3 covariates to Model 2 one at a time, and drop them from Model 3 one at a time."""
    with contextlib.redirect_stdout(io.StringIO()):
        draws = pipe.mi_datasets(A, m=m)            # same seeds as the main pipeline
    b = ["sdq", "adhd", "asd"]
    specs = {"M2 (psychopathology)": b, "M2 + sex": b + ["female"], "M2 + ethnicity": b + ["eth"],
             "M2 + income": b + ["inc"], "M3 without sex": b + ["inc", "eth"],
             "M3 without ethnicity": b + ["female", "inc"], "M3 without income": b + ["female", "eth"],
             "M3 (full)": b + ["female", "inc", "eth"]}
    tv, rows = "Rhythmicity_z", []
    for y, lab in [("alc_freq_17", "Alcohol frequency (age 17)"), ("auditc", "AUDIT-C score (age 23)")]:
        for name, cov in specs.items():
            est, var = [], []
            for F in draws:
                r, _ = pipe.fit(F, y, "cont", [tv] + cov)
                est.append(r.params[tv]); var.append(r.bse[tv] ** 2)
            Q, se, p, lo, hi = pipe.rubin(est, var, len(draws))
            rc, ncc = pipe.fit(A, y, "cont", [tv] + cov)
            rows.append(dict(outcome=lab, spec=name, mi_b=Q, mi_lo=lo, mi_hi=hi, mi_p=p,
                             cc_b=rc.params[tv], cc_p=rc.pvalues[tv], cc_n=ncc))
    D = pd.DataFrame(rows)
    for lab in D.outcome.unique():
        s = D.outcome == lab
        for k in ["mi_b", "cc_b"]:
            b2 = D.loc[s & (D.spec == "M2 (psychopathology)"), k].item()
            b3 = D.loc[s & (D.spec == "M3 (full)"), k].item()
            D.loc[s, k.replace("_b", "_pct_of_M2_to_M3_drop")] = 100 * (b2 - D.loc[s, k]) / (b2 - b3)
    D.round(4).to_csv(os.path.join(out, "S12_rhythmicity_attenuation.csv"), index=False)
    print(f"    S12_rhythmicity_attenuation.csv ({len(D)} rows)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sav", required=True)
    ap.add_argument("--hhgrid", required=True)
    ap.add_argument("--out", default="tables")
    ap.add_argument("--cache", default="mcs_columns.pkl")
    ap.add_argument("--mi", type=int, default=50)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    with contextlib.redirect_stdout(io.StringIO()):
        raw = pipe.load(a.sav, a.cache or None)
        A = pipe.build(pipe.add_hhgrid_sex(pipe.merge_sweeps(raw), a.hhgrid))
    print("[S] descriptive tables"); descriptives(A, a.out)
    print("[S] attenuation decomposition"); attenuation(A, a.out, a.mi)


if __name__ == "__main__":
    main()
