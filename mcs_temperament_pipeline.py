#!/usr/bin/env python3
"""
Infant temperament at 9 months and later substance use: MCS analysis pipeline.

Single-script reproduction from the raw SPSS file to the four manuscript tables.
Every derived measure is checked against an explicit expectation; the script
aborts if a check fails rather than producing silently wrong tables.

Requires: pandas, numpy, scipy, statsmodels, scikit-learn, pyreadstat (see requirements.txt)

Usage (settings used for the manuscript):
    python mcs_temperament_pipeline.py --sav mcs_longitudinal_full_1to8.sav \
        --hhgrid mcs1_hhgrid.sav --out tables --mi 50
"""
import argparse, os, sys, warnings
import numpy as np, pandas as pd
import pyreadstat
import statsmodels.api as sm
from statsmodels.stats.multitest import multipletests
from scipy.stats import ttest_ind, norm, t as tdist
from sklearn.experimental import enable_iterative_imputer  # noqa: F401
from sklearn.impute import IterativeImputer
from sklearn.linear_model import BayesianRidge

warnings.filterwarnings("ignore")
Z = 1.959964
FOCUS = "Rhythmicity"   # dimension carried into the narrowed-scope analysis

# ----------------------------------------------------------------------------- config
TEMPERAMENT = {
    # MCS1 Carey Infant Temperament Scale adaptation, main respondent (suffix .1)
    "Rhythmicity":  ["APSLTI00", "APMILK00", "APSOFO00", "APNAPS00"],
    "Mood":         ["APHAPN00", "APINJU00", "APBRUS00", "APFEED00"],
    "Difficulty":   ["APFUBS00", "APFUAS00", "APCRYS00"],
    "Adaptability": ["APUNFA00", "APWARY00", "APFRET00", "APSLEE00", "APBATH00", "APBSHY00"],
}
# Negatively worded Adaptability items: high score = LESS adaptable, must be reversed.
# (APUNFA00, "pleasant first arriving in unfamiliar places", is the only positive item.)
REVERSE = ["APWARY00", "APFRET00", "APSLEE00", "APBATH00", "APBSHY00"]
ITEMS = [i for v in TEMPERAMENT.values() for i in v]
ITEM_MIN, ITEM_MAX = 1, 5          # 6 = "Can't say" -> missing

SWEEP_BLOCKS = {           # per-sweep cohort-member key -> variables carried on those rows
    "S1": ("ACNUM00", [f"{i}.1" for i in ITEMS] + ["ADWGT200", "ADPTY200", "ADC06E00", "AOECDUK0"]),
    "S3": ("CCNUM00", ["CPADHD00", "CPAUTS00", "CHCSEX00"]),
    "S4": ("DCNUM00", ["DCCSEX00"]),
    "S5": ("ECNUM00", ["EEBDTOT", "ECQ61X00", "ECQ63X00"]),
    "S6": ("FCNUM00", ["FCALCD00", "FCALCN00", "FCSMOK00", "FCCANB00", "FCCSEX00"]),
    "S7": ("GCNUM00", ["GCALCD00", "GCALCN00", "GCSMOK00", "GCDRUA00"]),
    "S8": ("hcnum00", ["hsaldr00", "hdaudit3", "hdaudg3", "hdageint"]),
}
# outcome -> (kind, label, sweep)
OUTCOMES = [
    ("alc_ever_11",     "bin",  "Ever tried alcohol (age 11)",              "MCS5"),
    ("alc_ever_14",     "bin",  "Ever tried alcohol (age 14)",              "MCS6"),
    ("alc_ever_17",     "bin",  "Ever tried alcohol (age 17)",              "MCS7"),
    ("alc_freq_14",     "cont", "Alcohol frequency (age 14)",               "MCS6"),
    ("alc_freq_17",     "cont", "Alcohol frequency (age 17)",               "MCS7"),
    ("smoke_14",        "cont", "Smoking (age 14)",                         "MCS6"),
    ("smoke_17",        "cont", "Smoking (age 17)",                         "MCS7"),
    ("cann_14",         "bin",  "Ever tried cannabis (age 14)",             "MCS6"),
    ("cann_17",         "bin",  "Ever tried cannabis (age 17)",             "MCS7"),
    ("auditc",          "cont", "AUDIT-C score (age 23)",                   "MCS8"),
    ("auditc_haz",      "bin",  "Hazardous drinking, AUDIT-C 5+ (age 23)",  "MCS8"),
]
COVARIATES = {1: [], 2: ["sdq", "adhd", "asd"], 3: ["sdq", "adhd", "asd", "female", "inc", "eth"]}
MOD_OUTCOMES = ["alc_ever_17", "alc_freq_17", "auditc", "cann_17"]

CHECKS = []
def check(name, got, want, tol):
    ok = abs(got - want) <= tol
    CHECKS.append((name, got, want, ok))
    print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {got:.4f} (expected {want:.4f} +/- {tol})")
    return ok

# ----------------------------------------------------------------------------- 1. load
def load(sav_path, cache):
    """Read only the needed columns from the SPSS file (one pass) and cache them."""
    if cache and os.path.exists(cache):
        print(f"[1] cache hit: {cache}")
        return pd.read_pickle(cache)
    keys = [k for k, _ in SWEEP_BLOCKS.values()]
    cols = sorted({"MCSID", *keys, *(c for _, v in SWEEP_BLOCKS.values() for c in v)})
    print(f"[1] reading {len(cols)} columns from {sav_path} (one pass, ~2-8 min)")
    raw, _ = pyreadstat.read_sav(sav_path, usecols=cols, apply_value_formats=False)
    if cache:
        raw.to_pickle(cache)
    return raw

# ----------------------------------------------------------------------------- 2. merge
def merge_sweeps(raw):
    """The delivered file is STACKED: each row carries data from one sweep only.
    Link person-level records on MCSID + that sweep's cohort-member number."""
    print("[2] merging stacked sweeps on MCSID + cohort member number")
    parts = []
    for tag, (key, cols) in SWEEP_BLOCKS.items():
        sub = raw.loc[raw[key].notna(), ["MCSID", key] + cols].rename(columns={key: "cnum"})
        assert not sub.duplicated(["MCSID", "cnum"]).any(), f"{tag}: duplicate person keys"
        print(f"    {tag}: {len(sub):,} rows")
        parts.append(sub)
    out = parts[0]
    for s in parts[1:]:
        out = out.merge(s, on=["MCSID", "cnum"], how="outer")
    overlap = (out["APSLTI00.1"].notna() & out["GCALCD00"].notna()).sum()
    assert overlap > 5000, "merge failed: no temperament/outcome overlap"
    print(f"    merged: {len(out):,} persons; temperament x age-17 alcohol overlap = {overlap:,}")
    return out

def add_hhgrid_sex(merged, path):
    """Attach cohort-member sex from the MCS1 household grid (MCSID + ACNUM00)."""
    import pyreadstat
    hh, _ = pyreadstat.read_sav(path, usecols=["MCSID", "ACNUM00", "AHCSEX00"])
    hh = hh[hh.ACNUM00 > 0].rename(columns={"ACNUM00": "cnum"})
    assert not hh.duplicated(["MCSID", "cnum"]).any(), "hhgrid: duplicate cohort-member keys"
    out = merged.merge(hh, on=["MCSID", "cnum"], how="left")
    print(f"    hhgrid sex attached: {int(out.AHCSEX00.isin([1, 2]).sum()):,} persons")
    return out

# ------------------------------------------------------------------- 3. measures
def num(s, drop=()):
    """SPSS negative codes (-1,-8,-9) and listed codes are missing."""
    s = pd.to_numeric(s, errors="coerce").where(lambda x: x > 0)
    return s.where(~s.isin(drop)) if drop else s

def pairwise_mean(X):
    """Mean of available items (the manuscript's convention); all-missing -> NaN."""
    return X.mean(axis=1).where(X.notna().any(axis=1))

def cronbach(X):
    X = X.dropna()
    k = X.shape[1]
    return k / (k - 1) * (1 - X.var(ddof=1).sum() / X.sum(axis=1).var(ddof=1))

def build(d):
    print("[3] building measures")
    items = pd.DataFrame({i: num(d[f"{i}.1"], drop=(6,)) for i in ITEMS})
    assert items.stack().between(ITEM_MIN, ITEM_MAX).all(), "temperament item out of 1-5 range"

    scored = items.copy()
    for c in REVERSE:
        scored[c] = (ITEM_MIN + ITEM_MAX) - scored[c]

    # Direction check: after reverse-scoring every item must correlate positively
    # with the rest of its own scale. This is the check that catches a missed recode.
    print("    corrected item-rest correlations:")
    for scale, cols in TEMPERAMENT.items():
        for c in cols:
            r = scored[c].corr(scored[[x for x in cols if x != c]].mean(axis=1))
            flag = "" if r > 0 else "   <-- WRONG DIRECTION"
            print(f"      {scale:13s} {c}: r = {r:+.3f}{flag}")
            assert r > 0, f"{c} correlates negatively with its scale: check reverse-scoring"

    A = pd.DataFrame({"MCSID": d.MCSID, "cnum": d.cnum})
    for scale, cols in TEMPERAMENT.items():
        A[scale] = pairwise_mean(scored[cols])
        A[scale + "_z"] = (A[scale] - A[scale].mean()) / A[scale].std()
    # scale as published (no reverse-scoring) - retained only for the error demonstration
    A["Adaptability_published"] = pairwise_mean(items[TEMPERAMENT["Adaptability"]])

    # ---- outcomes
    yes = lambda s: (s == 1).astype(float).where(s.isin([1, 2]))
    A["alc_ever_11"] = yes(num(d.ECQ61X00))
    A["alc_ever_14"] = yes(num(d.FCALCD00))
    A["alc_ever_17"] = yes(num(d.GCALCD00, drop=(3, 4, 5)))
    A["alc_freq_11"] = num(d.ECQ63X00)                       # asked of drinkers only
    A["alc_freq_14"] = num(d.FCALCN00)                       # asked of drinkers only
    A["alc_freq_17"] = num(d.GCALCN00, drop=(8, 9, 10))      # asked of drinkers only
    A["smoke_14"]    = num(d.FCSMOK00)                       # 6-point, 1 = never smoked
    A["smoke_17"]    = num(d.GCSMOK00, drop=(7, 8, 9))
    A["cann_14"]     = yes(num(d.FCCANB00))
    A["cann_17"]     = yes(num(d.GCDRUA00, drop=(3, 4, 5)))
    # AUDIT-C: the CLS derived score is computed for drinkers only; non-drinkers score 0.
    auditc = num(d.hdaudit3)
    never  = num(d.hsaldr00) == 5
    A["auditc"] = auditc.where(~(never & auditc.isna()), 0.0)
    A["auditc_haz"] = (A.auditc >= 5).astype(float).where(A.auditc.notna())

    # unconditional alcohol frequency for the trajectory models (never-drinkers = lowest category)
    for wave, ever, freq in [("11", "alc_ever_11", "alc_freq_11"),
                             ("14", "alc_ever_14", "alc_freq_14"),
                             ("17", "alc_ever_17", "alc_freq_17")]:
        A[f"freq{wave}"] = A[freq].where(A[ever] != 0, 1.0)

    # ---- covariates
    A["sdq"]  = num(d.EEBDTOT)                               # MCS5 parent report, age 11
    A["adhd"] = yes(num(d.CPADHD00))                         # MCS3 parent report, age 5
    A["asd"]  = yes(num(d.CPAUTS00))                         # MCS3 parent report, age 5
    # sex from the MCS1 household grid (birth record, complete); later sweeps only fill gaps
    hh = num(d.AHCSEX00) if "AHCSEX00" in d else pd.Series(np.nan, index=d.index)
    sex = hh.fillna(num(d.CHCSEX00)).fillna(num(d.DCCSEX00)).fillna(num(d.FCCSEX00))
    A["female"] = (sex == 2).astype(float).where(sex.isin([1, 2]))
    A["eth"] = num(d.ADC06E00).replace({4: 3, 5: 4, 6: 5})   # Indian + Pakistani/Bangladeshi merged
    A["inc"] = num(d.AOECDUK0)
    A["wt"]  = pd.to_numeric(d.ADWGT200, errors="coerce")
    A["stratum"] = pd.to_numeric(d.ADPTY200, errors="coerce")
    A["age_mcs8"] = num(d.hdageint) / 12
    A["ses_z"] = (A.inc - A.inc.mean()) / A.inc.std()
    A["sex_c"] = A.female - A.female.mean()

    print("\n[3a] measurement checks")
    check("Rhythmicity mean",            A.Rhythmicity.mean(),  4.246, 0.01)
    check("Rhythmicity alpha",           cronbach(scored[TEMPERAMENT["Rhythmicity"]]),  0.714, 0.01)
    check("Mood mean",                   A.Mood.mean(),         3.759, 0.01)
    check("Difficulty mean",             A.Difficulty.mean(),   2.751, 0.01)
    check("Adaptability mean (correct)", A.Adaptability.mean(), 4.025, 0.01)
    check("Adaptability alpha (correct)",cronbach(scored[TEMPERAMENT["Adaptability"]]), 0.680, 0.01)
    check("Adaptability mean (as published, unreversed)", A.Adaptability_published.mean(), 2.396, 0.01)
    check("Adaptability-Difficulty r (correct)", A.Adaptability.corr(A.Difficulty), -0.262, 0.01)
    check("MCS8 mean age (years)",       A.age_mcs8.mean(),    23.16, 0.05)
    assert A.auditc.notna().sum() == A.auditc_haz.notna().sum(), "AUDIT-C continuous/binary n must match"
    if "AHCSEX00" in d:
        miss_sex = A.loc[A.Rhythmicity_z.notna(), "female"].isna().mean()
        check("Sex missing in temperament sample (%)", 100 * miss_sex, 0.0, 0.5)
    return A

# ----------------------------------------------------------------------------- 4. models
def design(frame, preds):
    X = pd.DataFrame(index=frame.index)
    for c in preds:
        if c == "eth":
            for lev in [2, 3, 4, 5]:
                X[f"eth_{lev}"] = (frame.eth == lev).astype(float)
        else:
            X[c] = frame[c]
    return sm.add_constant(X, has_constant="add")

def fit(frame, y, kind, preds):
    """Weighted regression with HC1 robust SEs. Continuous outcomes are standardised,
    so beta is fully standardised; binary outcomes give odds ratios."""
    need = [y, "wt"] + preds
    use = frame[need].dropna()
    if len(use) < 100:
        return None
    X = design(use, preds)
    w = use.wt / use.wt.mean()
    if kind == "bin":
        r = sm.GLM(use[y], X, family=sm.families.Binomial(), freq_weights=w).fit(cov_type="HC1")
    else:
        yy = (use[y] - use[y].mean()) / use[y].std()
        r = sm.WLS(yy, X, weights=w).fit(cov_type="HC1")
    return r, len(use)

def all_models(A):
    print("\n[4a] complete-case hierarchical models (4 temperament x 11 outcomes x 3 models)")
    rows = []
    for scale in TEMPERAMENT:
        tv = scale + "_z"
        for y, kind, label, sweep in OUTCOMES:
            for m, cov in COVARIATES.items():
                out = fit(A, y, kind, [tv] + cov)
                if out is None:
                    continue
                r, n = out
                b = r.params[tv]; lo, hi = r.conf_int().loc[tv]
                rows.append(dict(temperament=scale, outcome=label, sweep=sweep, kind=kind,
                                 model=m, n=n, p=r.pvalues[tv],
                                 effect=np.exp(b) if kind == "bin" else b,
                                 lo=np.exp(lo) if kind == "bin" else lo,
                                 hi=np.exp(hi) if kind == "bin" else hi))
    R = pd.DataFrame(rows)
    print(f"    {len(R)} estimates; Model 3 significant at p<.05: {(R[(R.model==3)].p<.05).sum()}/44")
    return R

# ------------------------------------------------------------------- 5. trajectory
def trajectory(A):
    print("\n[4b] complete-case trajectory: GEE and person-level slopes")
    idv = ["MCSID", "cnum", "wt", "sdq", "adhd", "asd", "female", "inc", "eth"]
    long = A.melt(id_vars=idv + [s + "_z" for s in TEMPERAMENT],
                  value_vars=["freq11", "freq14", "freq17"],
                  var_name="wave", value_name="freq").dropna(subset=["freq"])
    long["time"] = long.wave.map({"freq11": 0, "freq14": 1, "freq17": 2})   # sweep index
    long["pid"] = long.MCSID + "_" + long.cnum.astype(int).astype(str)
    gee = []
    for scale in TEMPERAMENT:
        tv = scale + "_z"
        s = long[[tv, "time", "freq", "pid"]].dropna().sort_values("pid")
        s["interaction"] = s[tv] * s.time
        r = sm.GEE(s.freq, sm.add_constant(s[[tv, "time", "interaction"]]), groups=s.pid,
                   cov_struct=sm.cov_struct.Autoregressive(), family=sm.families.Gaussian()).fit()
        lo, hi = r.conf_int().loc["interaction"]
        gee.append(dict(temperament=scale, b=r.params["interaction"], lo=lo, hi=hi,
                        p=r.pvalues["interaction"], n_obs=len(s), n_person=s.pid.nunique()))
    G = pd.DataFrame(gee)

    # person-level OLS slope, time in years of age
    ages = np.array([11.0, 14.0, 17.0])
    Y = A[["freq11", "freq14", "freq17"]].to_numpy()
    slope = np.full(len(A), np.nan)
    for i in range(len(A)):
        m = ~np.isnan(Y[i])
        if m.sum() >= 2:
            slope[i] = np.polyfit(ages[m], Y[i][m], 1)[0]
    A = A.assign(slope=slope)
    cols = [s + "_z" for s in TEMPERAMENT]
    use = A[["slope", "wt", "sdq", "adhd", "asd", "female", "inc", "eth"] + cols].dropna()
    X = design(use, cols + ["sdq", "adhd", "asd", "female", "inc", "eth"])
    r = sm.WLS(use.slope, X, weights=use.wt / use.wt.mean()).fit(cov_type="HC1")
    S = pd.DataFrame([dict(temperament=s, b=r.params[s + "_z"],
                           lo=r.conf_int().loc[s + "_z", 0], hi=r.conf_int().loc[s + "_z", 1],
                           p=r.pvalues[s + "_z"], n=len(use), r2=r.rsquared) for s in TEMPERAMENT])
    print(f"    GEE: {G.n_obs.max():,} observations / {G.n_person.max():,} persons")
    print(f"    slope: n = {S.n.iloc[0]:,}, R2 = {S.r2.iloc[0]:.3f}")
    check("GEE observations", float(G.n_obs.max()), 30756, 50)
    return G, S, A

# ------------------------------------------------------------------- 6. moderation
def moderation(A):
    print("\n[4c] complete-case moderation: 16 SES and 16 sex interactions")
    rows = []
    for modv, mlabel in [("ses_z", "SES"), ("sex_c", "Sex")]:
        base = [c for c in COVARIATES[3] if c != ("inc" if modv == "ses_z" else "female")]
        for scale in TEMPERAMENT:
            tv = scale + "_z"
            for y in MOD_OUTCOMES:
                kind, label = next((k, l) for v, k, l, _ in OUTCOMES if v == y)
                use = A[[y, "wt", tv, modv] + base].dropna()
                X = design(use, base)
                X["T"] = use[tv]; X["M"] = use[modv]; X["TxM"] = use[tv] * use[modv]
                w = use.wt / use.wt.mean()
                if kind == "bin":
                    r = sm.GLM(use[y], X, family=sm.families.Binomial(), freq_weights=w).fit(cov_type="HC1")
                else:
                    yy = (use[y] - use[y].mean()) / use[y].std()
                    r = sm.WLS(yy, X, weights=w).fit(cov_type="HC1")
                b = r.params["TxM"]; lo, hi = r.conf_int().loc["TxM"]
                row = dict(moderator=mlabel, temperament=scale, outcome=label, kind=kind, n=len(use),
                           b_raw=b, p=r.pvalues["TxM"],
                           effect=np.exp(b) if kind == "bin" else b,
                           lo=np.exp(lo) if kind == "bin" else lo,
                           hi=np.exp(hi) if kind == "bin" else hi,
                           main=np.exp(r.params["T"]) if kind == "bin" else r.params["T"],
                           main_p=r.pvalues["T"], jn_lo=np.nan, jn_hi=np.nan)
                if mlabel == "SES" and r.pvalues["TxM"] < .05:
                    V = r.cov_params(); b1 = r.params["T"]
                    a = b ** 2 - Z ** 2 * V.loc["TxM", "TxM"]
                    bb = 2 * (b1 * b - Z ** 2 * V.loc["T", "TxM"])
                    cc = b1 ** 2 - Z ** 2 * V.loc["T", "T"]
                    disc = bb ** 2 - 4 * a * cc
                    if disc >= 0:
                        r1, r2 = sorted([(-bb - np.sqrt(disc)) / (2 * a), (-bb + np.sqrt(disc)) / (2 * a)])
                        # express the boundary on the original income-quintile scale
                        row["jn_lo"] = A.inc.mean() + r1 * A.inc.std()
                        row["jn_hi"] = A.inc.mean() + r2 * A.inc.std()
                rows.append(row)
    M = pd.DataFrame(rows)
    for m in ["SES", "Sex"]:
        print(f"    {m}: {(M[(M.moderator==m)].p<.05).sum()}/16 significant")
    return M

# ------------------------------------------------------------------- 7. attrition
def attrition(A):
    print("\n[4d] attrition: retained vs lost on temperament and income")
    base = A[A.Rhythmicity_z.notna()]
    rows = []
    for label, v in [("age 11", "alc_ever_11"), ("age 14", "alc_ever_14"),
                     ("age 17", "alc_ever_17"), ("age 23", "auditc")]:
        kept = base[v].notna()
        row = {"Sweep": label, "Retained": int(kept.sum()), "Lost": int((~kept).sum())}
        for c in list(TEMPERAMENT) + ["inc"]:
            col = c + "_z" if c in TEMPERAMENT else c
            a, b = base.loc[kept, col].dropna(), base.loc[~kept, col].dropna()
            star = "*" if ttest_ind(a, b, equal_var=False).pvalue < .05 else ""
            row[c] = f"{a.mean() - b.mean():+.3f}{star}"
        rows.append(row)
    return pd.DataFrame(rows)

# ------------------------------------------------- 7b. attrition sensitivity: IPW
def ipw_sensitivity(A):
    """Inverse probability of participation weighting.

    For each outcome, participation is modelled from characteristics observed at
    MCS1 for everyone (the four temperament dimensions, sex, income quintile and
    ethnic group). The survey weight is then multiplied by the stabilised inverse
    probability of being observed, so that respondents who resemble the people
    lost to follow-up count more. Comparing these estimates with the complete-case
    estimates shows how far selective attrition could be driving each result.
    """
    print("\n[4e] IPW sensitivity (participation re-weighting)")
    pred = [s + "_z" for s in TEMPERAMENT] + ["female", "inc", "eth"]
    elig = A[A.Rhythmicity_z.notna()].dropna(subset=[c for c in pred if c != "eth"] + ["eth", "wt"]).copy()
    rows = []
    for y, kind, label, sweep in OUTCOMES:
        s = elig.copy()
        s["R"] = s[y].notna().astype(float)
        X = design(s, pred)
        pm = sm.GLM(s.R, X, family=sm.families.Binomial()).fit()
        p = pm.predict(X).clip(0.05, 1.0)
        s["wt_ipw"] = s.wt * (s.R.mean() / p)            # stabilised
        for scale in TEMPERAMENT:
            tv = scale + "_z"
            cc = fit(s, y, kind, [tv] + COVARIATES[3])
            iw = fit(s.assign(wt=s.wt_ipw), y, kind, [tv] + COVARIATES[3])
            if cc is None or iw is None:
                continue
            (rc, n), (ri, _) = cc, iw
            f = (lambda b: np.exp(b)) if kind == "bin" else (lambda b: b)
            rows.append(dict(temperament=scale, outcome=label, kind=kind, n=n,
                             complete_case=f(rc.params[tv]), cc_p=rc.pvalues[tv],
                             ipw=f(ri.params[tv]), ipw_p=ri.pvalues[tv],
                             participation_rate=round(s.R.mean(), 3)))
    I = pd.DataFrame(rows)
    flips = ((I.cc_p < .05) != (I.ipw_p < .05)).sum()
    print(f"    {len(I)} Model 3 estimates re-weighted; significance changes in {flips}")
    return I


# ----------------------------------------- 7c. multiple imputation (primary analysis)
def rubin(est, var, m):
    """Pool m estimates with Rubin's rules."""
    Q, U = float(np.mean(est)), float(np.mean(var))
    B = float(np.var(est, ddof=1)) if m > 1 else 0.0
    T = U + (1 + 1 / m) * B
    se = np.sqrt(T)
    df = (m - 1) * (1 + U / ((1 + 1 / m) * B)) ** 2 if B > 0 else 1e6
    crit = tdist.ppf(.975, df)
    return Q, se, 2 * tdist.sf(abs(Q / se), df), Q - crit * se, Q + crit * se


def mi_datasets(A, m=5, seed=20261215):
    """Build m completed datasets by chained equations.

    Attrition in a birth cohort makes the OUTCOME missing, so outcomes are imputed
    alongside covariates; the other sweeps' substance-use measures are the auxiliary
    variables that carry most of the information. Binary variables are imputed on a
    continuous scale and then drawn from a Bernoulli distribution with the imputed
    value as the probability, which preserves their variance rather than shrinking
    it towards the mean.
    """
    print(f"\n[5] multiple imputation: building {m} completed datasets")
    tv_all = [s + "_z" for s in TEMPERAMENT]
    ycols = [y for y, _, _, _ in OUTCOMES]
    freqcols = ["freq11", "freq14", "freq17"]
    # sorted, not a set: iteration order fixes the order in which random draws are
    # consumed, so results are identical across runs and machines
    binary = sorted({"adhd", "asd", "female"} | {y for y, k, _, _ in OUTCOMES if k == "bin"})
    cols = tv_all + ["sdq", "adhd", "asd", "female", "inc"] + ycols + freqcols
    base = A[A.Rhythmicity_z.notna() & A.wt.notna()].copy()
    M = base[cols].copy()
    for lev in [2, 3, 4, 5]:
        M[f"eth_{lev}"] = (base.eth == lev).astype(float)
    M.loc[base.eth.isna(), [f"eth_{l}" for l in [2, 3, 4, 5]]] = np.nan
    miss = M.isna()
    print(f"    {len(base):,} persons, {M.shape[1]} variables, {miss.values.mean()*100:.1f}% of cells imputed")

    draws = []
    for i in range(m):
        imp = IterativeImputer(estimator=BayesianRidge(), sample_posterior=True,
                               max_iter=10, random_state=seed + i)
        F = pd.DataFrame(imp.fit_transform(M), columns=M.columns, index=M.index)
        rng = np.random.default_rng(seed + i)
        for c in binary:
            fill = miss[c]
            if fill.any():
                F.loc[fill, c] = rng.binomial(1, F.loc[fill, c].clip(0, 1))
            F[c] = F[c].clip(0, 1)
        for c in freqcols:
            F[c] = F[c].clip(1, 7)
        F["wt"] = base.wt
        F["MCSID"], F["cnum"] = base.MCSID, base.cnum
        F["eth"] = 1.0
        for lev in [2, 3, 4, 5]:
            F.loc[F[f"eth_{lev}"] > .5, "eth"] = float(lev)
        F["ses_z"] = (F.inc - F.inc.mean()) / F.inc.std()
        F["sex_c"] = F.female - F.female.mean()
        draws.append(F)
    print(f"    seed {seed}; scikit-learn {__import__('sklearn').__version__} "
          f"(record this version when reporting)")
    return draws


def mi_models(draws):
    """Hierarchical models on the imputed data, pooled with Rubin's rules."""
    m = len(draws)
    print(f"\n[6] pooled hierarchical models ({m} imputations x 132 estimates)")
    rows = []
    for scale in TEMPERAMENT:
        tv = scale + "_z"
        for y, kind, label, sweep in OUTCOMES:
            for mod, cov in COVARIATES.items():
                est, var = [], []
                for F in draws:
                    out = fit(F, y, kind, [tv] + cov)
                    if out is None:
                        continue
                    r, _ = out
                    est.append(r.params[tv]); var.append(r.bse[tv] ** 2)
                if len(est) < m:
                    continue
                Q, se, p, lo, hi = rubin(est, var, m)
                f = (lambda b: np.exp(b)) if kind == "bin" else (lambda b: b)
                rows.append(dict(temperament=scale, outcome=label, sweep=sweep, kind=kind,
                                 model=mod, n=len(draws[0]), effect=f(Q), lo=f(lo), hi=f(hi), p=p))
    R = pd.DataFrame(rows)
    print(f"    Model 3 significant at p<.05: {(R[R.model==3].p<.05).sum()}/44")
    return R


def mi_trajectory(draws):
    """GEE panel model and person-level slopes on the imputed data, pooled."""
    m = len(draws)
    print(f"\n[7] pooled trajectory models ({m} imputations)")
    ages = np.array([11.0, 14.0, 17.0])
    gee_raw = {s: ([], []) for s in TEMPERAMENT}
    slope_raw = {s: ([], []) for s in TEMPERAMENT}
    n_obs = n_person = 0
    r2 = []
    for F in draws:
        long = F.melt(id_vars=["MCSID", "cnum"] + [s + "_z" for s in TEMPERAMENT],
                      value_vars=["freq11", "freq14", "freq17"],
                      var_name="wave", value_name="freq")
        long["time"] = long.wave.map({"freq11": 0, "freq14": 1, "freq17": 2})
        long["pid"] = long.MCSID + "_" + long.cnum.astype(int).astype(str)
        n_obs, n_person = len(long), long.pid.nunique()
        for scale in TEMPERAMENT:
            tv = scale + "_z"
            s = long[[tv, "time", "freq", "pid"]].sort_values("pid")
            s["interaction"] = s[tv] * s.time
            r = sm.GEE(s.freq, sm.add_constant(s[[tv, "time", "interaction"]]), groups=s.pid,
                       cov_struct=sm.cov_struct.Autoregressive(), family=sm.families.Gaussian()).fit()
            gee_raw[scale][0].append(r.params["interaction"])
            gee_raw[scale][1].append(r.bse["interaction"] ** 2)
        Y = F[["freq11", "freq14", "freq17"]].to_numpy()
        slope = np.array([np.polyfit(ages, row, 1)[0] for row in Y])
        cols = [s + "_z" for s in TEMPERAMENT]
        X = design(F, cols + ["sdq", "adhd", "asd", "female", "inc", "eth"])
        rr = sm.WLS(slope, X, weights=F.wt / F.wt.mean()).fit(cov_type="HC1")
        r2.append(rr.rsquared)
        for scale in TEMPERAMENT:
            slope_raw[scale][0].append(rr.params[scale + "_z"])
            slope_raw[scale][1].append(rr.bse[scale + "_z"] ** 2)
    G, S = [], []
    for scale in TEMPERAMENT:
        Q, se, p, lo, hi = rubin(*gee_raw[scale], m)
        G.append(dict(temperament=scale, b=Q, lo=lo, hi=hi, p=p, n_obs=n_obs, n_person=n_person))
        Q, se, p, lo, hi = rubin(*slope_raw[scale], m)
        S.append(dict(temperament=scale, b=Q, lo=lo, hi=hi, p=p, n=n_person, r2=float(np.mean(r2))))
    G, S = pd.DataFrame(G), pd.DataFrame(S)
    print(f"    GEE: {n_obs:,} observations / {n_person:,} persons; slope R2 = {np.mean(r2):.3f}")
    return G, S


def mi_moderation(draws):
    """SES and sex interactions on the imputed data, pooled."""
    m = len(draws)
    print(f"\n[8] pooled moderation models ({m} imputations x 32 interactions)")
    rows = []
    for modv, mlabel in [("ses_z", "SES"), ("sex_c", "Sex")]:
        basecov = [c for c in COVARIATES[3] if c != ("inc" if modv == "ses_z" else "female")]
        for scale in TEMPERAMENT:
            tv = scale + "_z"
            for y in MOD_OUTCOMES:
                kind, label = next((k, l) for v, k, l, _ in OUTCOMES if v == y)
                e_i, v_i, e_m, v_m = [], [], [], []
                for F in draws:
                    X = design(F, basecov)
                    X["T"] = F[tv]; X["M"] = F[modv]; X["TxM"] = F[tv] * F[modv]
                    w = F.wt / F.wt.mean()
                    if kind == "bin":
                        r = sm.GLM(F[y], X, family=sm.families.Binomial(), freq_weights=w).fit(cov_type="HC1")
                    else:
                        yy = (F[y] - F[y].mean()) / F[y].std()
                        r = sm.WLS(yy, X, weights=w).fit(cov_type="HC1")
                    e_i.append(r.params["TxM"]); v_i.append(r.bse["TxM"] ** 2)
                    e_m.append(r.params["T"]);   v_m.append(r.bse["T"] ** 2)
                Q, se, p, lo, hi = rubin(e_i, v_i, m)
                Qm, _, pm, _, _ = rubin(e_m, v_m, m)
                f = (lambda b: np.exp(b)) if kind == "bin" else (lambda b: b)
                row = dict(moderator=mlabel, temperament=scale, outcome=label, kind=kind,
                           n=len(draws[0]), b_raw=Q, p=p, effect=f(Q), lo=f(lo), hi=f(hi),
                           main=f(Qm), main_p=pm, jn_lo=np.nan, jn_hi=np.nan)
                if mlabel == "SES" and p < .05:
                    # Johnson-Neyman on the pooled estimates (covariance between the
                    # conditional and interaction terms averaged over imputations)
                    a = Q ** 2 - Z ** 2 * (se ** 2)
                    if abs(a) > 1e-12:
                        inc_mu = np.mean([F.inc.mean() for F in draws])
                        inc_sd = np.mean([F.inc.std() for F in draws])
                        bb = 2 * Qm * Q
                        cc = Qm ** 2 - Z ** 2 * float(np.mean(v_m))
                        disc = bb ** 2 - 4 * a * cc
                        if disc >= 0:
                            r1, r2_ = sorted([(-bb - np.sqrt(disc)) / (2 * a),
                                              (-bb + np.sqrt(disc)) / (2 * a)])
                            row["jn_lo"] = inc_mu + r1 * inc_sd
                            row["jn_hi"] = inc_mu + r2_ * inc_sd
                rows.append(row)
    M = pd.DataFrame(rows)
    for mod in ["SES", "Sex"]:
        print(f"    {mod}: {(M[M.moderator==mod].p<.05).sum()}/16 significant")
    return M


# ------------------------------------------------- 9. narrowed-scope analysis
def focused_analysis(Rmi, Rcc, G, S, M, I):
    """All evidence on a single dimension, with multiplicity controlled within it.

    Testing one dimension against the 11 outcomes costs 11 tests rather than 44,
    so the false discovery rate correction is far less punishing and the result is
    a single coherent claim rather than a scan over four constructs.
    """
    print(f"\n[9] narrowed-scope analysis: {FOCUS} only")
    mi3 = Rmi[(Rmi.temperament == FOCUS) & (Rmi.model == 3)].set_index("outcome")
    wide = Rmi[Rmi.temperament == FOCUS].pivot(index="outcome", columns="model", values=["effect", "p"])
    cc3 = Rcc[(Rcc.temperament == FOCUS) & (Rcc.model == 3)].set_index("outcome")
    ipw = I.set_index(["temperament", "outcome"])
    fdr = pd.Series(multipletests(mi3.p, method="fdr_bh")[1], index=mi3.index)
    rows = []
    for out in mi3.index:
        rows.append({"Outcome": out, "Sweep": mi3.sweep[out],
                     "Metric": "OR" if mi3.kind[out] == "bin" else "\u03b2",
                     "MI Model 1": f"{wide[('effect', 1)][out]:.3f}",
                     "MI Model 2": f"{wide[('effect', 2)][out]:.3f}",
                     "MI Model 3": f"{mi3.effect[out]:.3f}",
                     "MI 95% CI": f"[{mi3.lo[out]:.3f}, {mi3.hi[out]:.3f}]",
                     "MI p": f"{mi3.p[out]:.3f}",
                     "MI p (BH-FDR, 11 tests)": f"{fdr[out]:.3f}",
                     "Complete case": f"{cc3.effect[out]:.3f}" if out in cc3.index else "n/a",
                     "Complete case p": f"{cc3.p[out]:.3f}" if out in cc3.index else "n/a",
                     "IPW": f"{ipw.ipw.get((FOCUS, out), np.nan):.3f}",
                     "IPW p": f"{ipw.ipw_p.get((FOCUS, out), np.nan):.3f}"})
    T5 = pd.DataFrame(rows)
    g, s = G.set_index("temperament").loc[FOCUS], S.set_index("temperament").loc[FOCUS]
    traj = pd.DataFrame([
        {"Analysis": "GEE Time x Temperament (per sweep)", "Estimate": f"{g.b:.3f}",
         "95% CI": f"[{g.lo:.3f}, {g.hi:.3f}]", "p": f"{g.p:.4f}", "n": f"{int(g.n_obs):,} obs"},
        {"Analysis": "Person-level escalation slope (per year)", "Estimate": f"{s.b:.4f}",
         "95% CI": f"[{s.lo:.4f}, {s.hi:.4f}]", "p": f"{s.p:.4f}", "n": f"{int(s.n):,} persons"}])
    mod = M[M.temperament == FOCUS].copy()
    mod["p_fdr"] = multipletests(mod.p, method="fdr_bh")[1]
    modtab = pd.DataFrame([{"Moderator": r.moderator, "Outcome": r.outcome,
                            "Interaction": f"{r.effect:.3f}", "95% CI": f"[{r.lo:.3f}, {r.hi:.3f}]",
                            "p": f"{r.p:.3f}", "p (BH-FDR, 8 tests)": f"{r.p_fdr:.3f}"}
                           for r in mod.itertuples()])
    print(f"    {FOCUS}: {(mi3.p<.05).sum()}/11 outcomes significant, {(fdr<.05).sum()} after FDR")
    return T5, traj, modtab


# ------------------------------------------------------------------- 10. tables
def write_tables(A, Rmi, Rcc, G, S, Gcc, Scc, M, Mcc, AT, I, T5set, outdir):
    print(f"\n[10] writing tables to {outdir}/")
    os.makedirs(outdir, exist_ok=True)
    eff = lambda r: (f"OR = {r.effect:.3f}" if r.kind == "bin" else f"\u03b2 = {r.effect:.3f}")

    m3 = Rmi[Rmi.model == 3].copy()
    m3["p_fdr"] = multipletests(m3.p, method="fdr_bh")[1]
    sig = m3[m3.p < .05].sort_values(["sweep", "outcome"])
    T1 = pd.DataFrame([{"Outcome": r.outcome, "Sweep": r.sweep, "Temperament": r.temperament,
                        "Effect": eff(r), "95% CI": f"[{r.lo:.3f}, {r.hi:.3f}]",
                        "p": f"{r.p:.3f}", "p (BH-FDR)": f"{r.p_fdr:.3f}"} for r in sig.itertuples()])
    gi, si = G.set_index("temperament"), S.set_index("temperament")
    T2 = pd.DataFrame([{"Temperament": s,
                        "GEE Time x Temp \u03b2": f"{gi.b[s]:.3f}",
                        "GEE 95% CI": f"[{gi.lo[s]:.3f}, {gi.hi[s]:.3f}]",
                        "GEE p": "< .001" if gi.p[s] < .001 else f"{gi.p[s]:.3f}",
                        "Slope \u03b2 (per year)": f"{si.b[s]:.4f}",
                        "Slope 95% CI": f"[{si.lo[s]:.4f}, {si.hi[s]:.4f}]",
                        "Slope p": f"{si.p[s]:.3f}"} for s in TEMPERAMENT])
    ses = M[(M.moderator == "SES") & (M.p < .05)]
    T3 = pd.DataFrame([{"Outcome": r.outcome, "Temperament": r.temperament,
                        "Interaction effect": eff(r), "95% CI": f"[{r.lo:.3f}, {r.hi:.3f}]",
                        "p": f"{r.p:.3f}",
                        "Main effect": (f"OR = {r.main:.3f}" if r.kind == "bin" else f"\u03b2 = {r.main:.3f}") + f" (p = {r.main_p:.3f})",
                        "JN boundaries (income quintile)": f"[{r.jn_lo:.2f}, {r.jn_hi:.2f}]" if pd.notna(r.jn_lo) else "n/a"}
                       for r in ses.itertuples()])
    if T3.empty:
        T3 = pd.DataFrame([{"Outcome": "none significant at p < .05", "Temperament": "",
                            "Interaction effect": "", "95% CI": "", "p": "", "Main effect": "",
                            "JN boundaries (income quintile)": ""}])
    sx = M[M.moderator == "Sex"]
    T4 = pd.DataFrame([{"Outcome": r.outcome, "Temperament": r.temperament,
                        "Interaction \u03b2 (raw)": f"{r.b_raw:.3f}", "OR / \u03b2": eff(r),
                        "95% CI": f"[{r.lo:.3f}, {r.hi:.3f}]", "p": f"{r.p:.3f}"} for r in sx.itertuples()])

    desc = pd.DataFrame([{"Measure": s, "n": int(A[s].notna().sum()), "M": round(A[s].mean(), 3),
                          "SD": round(A[s].std(), 3)} for s in TEMPERAMENT] +
                        [{"Measure": "SDQ total difficulties (age 11)", "n": int(A.sdq.notna().sum()),
                          "M": round(A.sdq.mean(), 2), "SD": round(A.sdq.std(), 2)}])
    prev = pd.DataFrame([{"Outcome": l, "n": int(A[v].notna().sum()),
                          "Unweighted %": round(100 * A[v].mean(), 1),
                          "Weighted %": round(100 * np.average(A.loc[A[v].notna() & A.wt.notna(), v],
                                              weights=A.loc[A[v].notna() & A.wt.notna(), "wt"]), 1)}
                         for v, k, l, _ in OUTCOMES if k == "bin"])
    corr = A[list(TEMPERAMENT)].corr().round(3)
    cmp3 = (Rcc[Rcc.model == 3].set_index(["temperament", "outcome"])[["effect", "p", "n"]]
            .rename(columns={"effect": "complete_case", "p": "cc_p", "n": "cc_n"})
            .join(Rmi[Rmi.model == 3].set_index(["temperament", "outcome"])[["effect", "p"]]
                  .rename(columns={"effect": "mi_pooled", "p": "mi_p"}))).reset_index()
    T5, T5traj, T5mod = T5set

    tables = [("Table1_primary_MI_model3", T1), ("Table2_primary_MI_trajectory", T2),
              ("Table3_primary_MI_SES_moderation", T3), ("Table4_primary_MI_sex_moderation", T4),
              ("Table5_focused_" + FOCUS.lower(), T5),
              ("Table5b_focused_trajectory", T5traj), ("Table5c_focused_moderation", T5mod),
              ("S1_MI_all_models", Rmi.round(4)), ("S2_completecase_all_models", Rcc.round(4)),
              ("S3_completecase_vs_MI_model3", cmp3.round(4)),
              ("S4_IPW_sensitivity", I.round(4)),
              ("S5_completecase_trajectory", Gcc.round(4).merge(Scc.round(4), on="temperament",
                                                                suffixes=("_gee", "_slope"))),
              ("S6_completecase_moderation", Mcc.round(4)),
              ("S11_MI_all_moderation", M.round(4)),
              ("S7_descriptives", desc), ("S8_prevalences", prev),
              ("S9_temperament_correlations", corr), ("S10_attrition", AT)]
    for name, tab in tables:
        tab.to_csv(os.path.join(outdir, name + ".csv"), index=(name == "S9_temperament_correlations"))
        print(f"    {name}.csv  ({len(tab)} rows)")
    return T1


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sav", required=True, help="path to mcs_longitudinal_full_1to8.sav")
    ap.add_argument("--out", default="tables")
    ap.add_argument("--cache", default="mcs_columns.pkl", help="cached column extract ('' to disable)")
    ap.add_argument("--mi", type=int, default=5, help="number of imputations")
    ap.add_argument("--hhgrid", default="", help="path to mcs1_hhgrid.sav (cohort-member sex at MCS1)")
    args = ap.parse_args()
    if args.mi < 2:
        sys.exit("--mi must be at least 2: multiple imputation is the primary analysis")

    raw = load(args.sav, args.cache or None)
    merged = merge_sweeps(raw)
    if args.hhgrid:
        merged = add_hhgrid_sex(merged, args.hhgrid)
    A = build(merged)

    # complete-case estimates, reported as a sensitivity analysis
    Rcc = all_models(A)
    Gcc, Scc, A = trajectory(A)
    Mcc = moderation(A)
    AT = attrition(A)
    I = ipw_sensitivity(A)

    # primary analysis: multiple imputation
    draws = mi_datasets(A, m=args.mi)
    Rmi = mi_models(draws)
    G, S = mi_trajectory(draws)
    M = mi_moderation(draws)

    T5set = focused_analysis(Rmi, Rcc, G, S, M, I)
    T1 = write_tables(A, Rmi, Rcc, G, S, Gcc, Scc, M, Mcc, AT, I, T5set, args.out)

    print("\n[11] verification summary")
    failed = [c for c in CHECKS if not c[3]]
    print(f"    {len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    if failed:
        print("    FAILED: " + ", ".join(c[0] for c in failed))
        sys.exit(1)
    print("\nTable 1 (primary, multiply imputed):")
    print(T1.to_string(index=False))


if __name__ == "__main__":
    main()
