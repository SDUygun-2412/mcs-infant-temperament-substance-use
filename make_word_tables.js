const fs = require('fs');
const path = require('path');
const D = require('docx');
const { Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, WidthType, BorderStyle,
  AlignmentType, PageOrientation, VerticalAlign, PageNumber, Header, TableLayoutType } = D;

const OUT = process.argv[2];
const DIR = process.argv[3];
const M_IMP = process.argv[4];
const SKV = process.argv[5];

// ---------- CSV ----------
function parseCSV(txt) {
  const rows = []; let row = [], cur = '', q = false;
  for (let i = 0; i < txt.length; i++) {
    const c = txt[i];
    if (q) { if (c === '"') { if (txt[i + 1] === '"') { cur += '"'; i++; } else q = false; } else cur += c; }
    else if (c === '"') q = true;
    else if (c === ',') { row.push(cur); cur = ''; }
    else if (c === '\n' || c === '\r') { if (c === '\r' && txt[i + 1] === '\n') i++; row.push(cur); cur = ''; if (row.some(x => x !== '')) rows.push(row); row = []; }
    else cur += c;
  }
  if (cur !== '' || row.length) { row.push(cur); rows.push(row); }
  const h = rows[0];
  return rows.slice(1).map(r => Object.fromEntries(h.map((k, i) => [k, r[i]])));
}
const read = f => parseCSV(fs.readFileSync(path.join(DIR, f), 'utf8'));

// ---------- formatting ----------
const MINUS = '−';
const neg = s => String(s).replace(/^-/, MINUS).replace(/(\[|, )-/g, `$1${MINUS}`);
const num = (x, d = 3) => neg(Number(x).toFixed(d));
const noLead = s => s.replace(/^0\./, '.').replace(new RegExp(`^${MINUS}0\\.`), `${MINUS}.`);
function fp(p) {
  if (typeof p === 'string' && p.includes('<')) return '< .001';
  const v = Number(p);
  if (v < 0.001) return '< .001';
  return noLead(v.toFixed(3));
}
const ci = (lo, hi, d = 3) => `[${num(lo, d)}, ${num(hi, d)}]`;
const fixCI = s => neg(s.replace(/\[-/g, '[-')).replace(/, -/g, `, ${MINUS}`);
const fmtInt = n => Number(n).toLocaleString('en-US');
const metric = kind => (kind === 'bin' ? 'OR' : 'β');

// ---------- layout ----------
const FONT = 'Times New Roman';
const PORT_W = 9026;  // A4 portrait, 1" margins
const LAND_W = 13958; // A4 landscape, 1" margins
const TS = 20;        // table text 10 pt
const rule = { style: BorderStyle.SINGLE, size: 6, color: '000000' };
const none = { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' };

function run(text, o = {}) { return new TextRun({ text, font: FONT, size: o.size || TS, bold: o.bold, italics: o.italics }); }
function runsFrom(t, o) {
  // support *italic* segments for statistical symbols
  return String(t).split(/(\*[^*]+\*)/).filter(Boolean).map(seg =>
    seg.startsWith('*') && seg.endsWith('*') && seg.length > 2 ? run(seg.slice(1, -1), { ...o, italics: true }) : run(seg, o));
}
function cell(t, width, { align = AlignmentType.CENTER, top = false, bottom = false, span = 1, italics = false, bold = false } = {}) {
  return new TableCell({
    width: { size: width, type: WidthType.DXA }, columnSpan: span, verticalAlign: VerticalAlign.BOTTOM,
    margins: { top: 40, bottom: 40, left: 70, right: 70 },
    borders: { top: top ? rule : none, bottom: bottom ? rule : none, left: none, right: none },
    children: [new Paragraph({ alignment: align, spacing: { before: 0, after: 0, line: 240 }, keepNext: true,
      children: runsFrom(t, { italics, bold }) })],
  });
}
// cols: [{w, a}] ; head: array of header rows, each [{t, span, rule}] ; body rows: array of strings or {group}
function apaTable(cols, head, body) {
  const W = cols.reduce((s, c) => s + c.w, 0);
  const rows = [];
  head.forEach((hr, hi) => {
    let ci_ = 0;
    const cells = hr.map(h => {
      const span = h.span || 1; const w = cols.slice(ci_, ci_ + span).reduce((s, c) => s + c.w, 0);
      const align = span === 1 && (ci_ === 0 || cols[ci_].a === AlignmentType.LEFT) ? AlignmentType.LEFT : AlignmentType.CENTER;
      ci_ += span;
      return cell(h.t, w, { align, span, top: hi === 0, bottom: hi === head.length - 1 || h.rule });
    });
    rows.push(new TableRow({ tableHeader: true, cantSplit: true, children: cells }));
  });
  body.forEach((r, ri) => {
    const last = ri === body.length - 1;
    if (r.group !== undefined) {
      rows.push(new TableRow({ cantSplit: true, children: [cell(r.group, W, { align: AlignmentType.LEFT, span: cols.length, italics: true, bottom: last })] }));
    } else {
      rows.push(new TableRow({ cantSplit: true, children: r.map((t, i) =>
        cell(typeof t === 'object' ? t.t : t, cols[i].w, { align: cols[i].a || (i === 0 ? AlignmentType.LEFT : AlignmentType.CENTER), bottom: last, bold: typeof t === 'object' && t.bold })) }));
    }
  });
  return new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: cols.map(c => c.w), layout: TableLayoutType.FIXED, rows,
    borders: { top: none, bottom: none, left: none, right: none, insideHorizontal: none, insideVertical: none } });
}
function caption(label, title) {
  return [
    new Paragraph({ keepNext: true, spacing: { before: 0, after: 0, line: 480 }, children: [run(label, { size: 24, bold: true })] }),
    new Paragraph({ keepNext: true, spacing: { before: 0, after: 240, line: 480 }, children: [run(title, { size: 24, italics: true })] }),
  ];
}
function note(text) {
  return new Paragraph({ spacing: { before: 120, after: 0, line: 240 }, children: [run('Note. ', { size: TS, italics: true }), ...runsFrom(text, {})] });
}
function block(label, title, table, notes, { pageBreak = true } = {}) {
  const c = caption(label, title);
  if (pageBreak) c[0] = new Paragraph({ pageBreakBefore: true, keepNext: true, spacing: { before: 0, after: 0, line: 480 }, children: [run(label, { size: 24, bold: true })] });
  const out = [...c, table];
  notes.forEach((n, i) => out.push(i === 0 ? note(n) : new Paragraph({ spacing: { before: 60, after: 0, line: 240 }, children: runsFrom(n, {}) })));
  return out;
}
function heading(t, pageBreak) {
  return new Paragraph({ pageBreakBefore: pageBreak, alignment: AlignmentType.CENTER, spacing: { before: 0, after: 240, line: 480 }, children: [run(t, { size: 24, bold: true })] });
}

// shared note text
const SWEEPS = 'MCS5 = age 11, MCS6 = age 14, MCS7 = age 17, MCS8 = age 23.';
const MODEL3 = 'Model 3 adjusts for SDQ total difficulties (age 11), parent-reported ADHD and autism diagnosis (age 5), sex, family income quintile (9 months) and ethnic group (dummy coded).';
const EST = 'Temperament dimensions are standardised (*z* scores). For binary outcomes, estimates are odds ratios (OR) per 1 *SD* of temperament; for continuous outcomes, estimates are fully standardised coefficients (β). Models are weighted with the MCS1 survey weight and use heteroscedasticity-robust (HC1) standard errors.';
const MI = `Missing data were handled by multiple imputation by chained equations (*m* = ${M_IMP}; seed = 20261215; scikit-learn ${SKV}), with estimates pooled using Rubin’s rules; *N* = 17,547.`;

// ---------- data ----------
const S1 = read('S1_MI_all_models.csv');
const T2traj = read('Table2_primary_MI_trajectory.csv');
const T5 = read('Table5_focused_rhythmicity.csv');
const Scc = read('S3_completecase_vs_MI_model3.csv');
const Sipw = read('S4_IPW_sensitivity.csv');
const SccTraj = read('S5_completecase_trajectory.csv');
const Sint = read('S6_completecase_moderation.csv');
const Smi = read('S11_MI_all_moderation.csv');
const Scor = read('S9_temperament_correlations.csv');
const Satt = read('S10_attrition.csv');
const Xdemo = read('X1_sample_characteristics.csv');
const Xpart = read('X2_participation.csv');
const Xmiss = read('X3_missingness.csv');
const Xmeas = read('X4_measures_in_sample.csv');

const L = AlignmentType.LEFT;
const sections = [];
const addSection = (children, land) => sections.push({ land, children });
const DIMS = ['Rhythmicity', 'Mood', 'Difficulty', 'Adaptability'];
const nSig = (rows, k = 'p') => rows.filter(r => Number(r[k]) < 0.05).length;
const pct = v => (v === '' || v === undefined || isNaN(Number(v)) ? '' : Number(v).toFixed(1));

// Benjamini-Hochberg over the 44 Model 3 MI tests (primary multiplicity family)
const mi3 = S1.filter(r => r.model === '3');
const bh = (ps) => {
  const n = ps.length, idx = ps.map((p, i) => [Number(p), i]).sort((a, b) => a[0] - b[0]);
  const out = new Array(n); let prev = 1;
  for (let k = n - 1; k >= 0; k--) { const [p, i] = idx[k]; prev = Math.min(prev, p * n / (k + 1)); out[i] = prev; }
  return out;
};
const fdr44 = bh(mi3.map(r => r.p));
mi3.forEach((r, i) => { r.fdr = fdr44[i]; });
// the pipeline's own BH values (from unrounded p) take precedence where it reports them
read('Table1_primary_MI_model3.csv').forEach(t => {
  const r = mi3.find(x => x.temperament === t.Temperament && x.outcome === t.Outcome);
  if (r) r.fdr = Number(t['p (BH-FDR)']);
});
const key = (t, o) => `${t}|${o}`;
const M3 = Object.fromEntries(mi3.map(r => [key(r.temperament, r.outcome), r]));
const OUTS = [...new Set(mi3.map(r => r.outcome))];
const nSig3 = mi3.filter(r => Number(r.p) < 0.05).length, nFdr3 = mi3.filter(r => r.fdr < 0.05).length;
const WORDS = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve'];
const N = fmtInt(Xmeas.find(r => r.label === 'Rhythmicity').n);
const lc = o => (/^[A-Z][a-z]/.test(o) ? o[0].toLowerCase() + o.slice(1) : o).replace(/ \(age (\d+)\)$/, ', age $1');
const sweepOf = o => (o.match(/age (\d+)/) || [])[1];

// ===== Table 1: sample characteristics =====
{
  const cols = [{ w: 4626, a: L }, { w: 1400 }, { w: 1500 }, { w: 1500 }];
  const body = [];
  let cur = '';
  body.push({ group: `Sociodemographic characteristics (analytic sample, N = ${N})` });
  Xdemo.forEach(r => {
    if (r.Category === 'Missing') return;
    if (r.Characteristic !== cur) { cur = r.Characteristic; if (cur !== 'Parent-reported diagnosis') body.push(['   ' + cur, '', '', '']); }
    const lab = cur === 'Parent-reported diagnosis' ? '   ' + r.Category : '      ' + r.Category;
    body.push([lab, fmtInt(r.n), pct(r.pct), pct(r.wpct)]);
  });
  body.push({ group: 'Temperament (9 months) and psychopathology' });
  Xmeas.filter(r => r.block !== 'Outcome').forEach(r => body.push(['   ' + r.label, fmtInt(r.n), `${num(r.v1, 2)}`, `${num(r.v2, 2)}`]));
  body.push({ group: 'Substance use outcomes' });
  Xmeas.filter(r => r.block === 'Outcome').forEach(r => body.push(['   ' + r.label, fmtInt(r.n), r.kind === 'bin' ? pct(r.v1) : num(r.v1, 2), r.kind === 'bin' ? pct(r.v2) : num(r.v2, 2)]));
  body.push({ group: 'Participation in analytic sample' });
  Xpart.forEach(r => body.push(['   ' + r.Sweep, fmtInt(r.n), pct(r.pct), '']));
  const miss = k => fmtInt(Xdemo.find(r => r.Characteristic === k && r.Category === 'Missing')?.n || 0);
  const age = Xpart[0];
  addSection([heading('Tables', false), ...block('Table 1', 'Sample Characteristics, Temperament, Covariates and Substance Use Outcomes',
    apaTable(cols, [[{ t: 'Characteristic' }, { t: '*n*' }, { t: '% or *M*' }, { t: 'Weighted % or *SD*' }]], body),
    [`Analytic sample = Millennium Cohort Study cohort members with valid temperament data at 9 months (MCS1) and a survey weight (17,321 families; includes 226 second-born twins or triplets). Categorical variables: *n*, unweighted % of those with data and % weighted with the MCS1 survey weight. Continuous variables: *n*, *M* and *SD* (unweighted). Sex was taken from the MCS1 household grid. Missing values: ${[['Sex', 'sex'], ['Ethnic group', 'ethnic group'], ['Family income quintile (9 months)', 'income']].filter(([k]) => miss(k) !== '0').map(([k, l]) => l + ' *n* = ' + miss(k)).join(', ')}; full missing-data rates are in Table S2. Indian, Pakistani and Bangladeshi groups were combined. Adaptability items were reverse-scored so that higher scores indicate greater adaptability. Alcohol frequency was asked only of those who had ever drunk alcohol. Smoking is a 6-point frequency scale (1 = never). AUDIT-C (age 23) includes non-drinkers scored 0. Participation = cohort members with the main outcome observed at that sweep; mean age at MCS8 = ${num(age.age23_M, 2)} years (*SD* = ${num(age.age23_SD, 2)}). ${SWEEPS}`], { pageBreak: false })], false);
}

// ===== Table 2: full 11 x 4 grid, Model 3, MI =====
{
  const cols = [{ w: 3600, a: L }, { w: 800 }];
  DIMS.forEach(() => cols.push({ w: 900 }, { w: 1527 }));
  cols[0].w += LAND_W - cols.reduce((s, c) => s + c.w, 0);
  const body = OUTS.map(o => {
    const row = [o, metric(M3[key(DIMS[0], o)].kind)];
    DIMS.forEach(d => {
      const r = M3[key(d, o)]; const sig = Number(r.p) < 0.05;
      row.push({ t: num(r.effect) + (r.fdr < 0.05 ? '†' : ''), bold: sig }, ci(r.lo, r.hi));
    });
    return row;
  });
  const fdrList = mi3.filter(r => r.fdr < 0.05).map(r => `${r.temperament} → ${lc(r.outcome)}: *p* ${fp(r.p).startsWith('<') ? fp(r.p) : '= ' + fp(r.p)}, *p*FDR = ${fp(r.fdr)}`).join('; ');
  addSection(block('Table 2', 'Infant Temperament and Later Substance Use: All Model 3 Associations (Multiple Imputation)',
    apaTable(cols, [
      [{ t: '' }, { t: '' }, ...DIMS.map(d => ({ t: d, span: 2, rule: true }))],
      [{ t: 'Outcome' }, { t: 'Metric' }, ...DIMS.flatMap(() => [{ t: 'Est.' }, { t: '95% CI' }])]], body),
    [`${EST} ${MODEL3} Each temperament dimension was entered in a separate model. Estimates in bold: *p* < .05; † = also significant after Benjamini–Hochberg false discovery rate correction across all 44 tests (4 dimensions × 11 outcomes). ${WORDS[nSig3]} of 44 associations reached *p* < .05 and ${WORDS[nFdr3].toLowerCase()} survived FDR correction${nFdr3 ? ' (' + fdrList + ')' : ''}. Exact *p* values and Models 1–2 are given in Table S4. ${MI} ${SWEEPS}`]), true);
}

// ===== Table 3: Rhythmicity robustness =====
{
  const cols = [{ w: 3300, a: L }, { w: 700 }, { w: 820 }, { w: 820 }, { w: 820 }, { w: 1450 }, { w: 760 }, { w: 820 }, { w: 820 }, { w: 760 }, { w: 820 }, { w: 760 }];
  cols[0].w += LAND_W - cols.reduce((s, c) => s + c.w, 0);
  const body = T5.map(r => {
    const m = M3[key('Rhythmicity', r.Outcome)];
    return [r.Outcome, r.Metric === 'β' ? 'β' : 'OR', num(r['MI Model 1']), num(r['MI Model 2']), num(r['MI Model 3']), fixCI(r['MI 95% CI']),
      fp(r['MI p']), fp(m.fdr), num(r['Complete case']), fp(r['Complete case p']), num(r.IPW), fp(r['IPW p'])];
  });
  addSection(block('Table 3', 'Infant Rhythmicity and Later Substance Use: Covariate Adjustment and Sensitivity to Missing Data',
    apaTable(cols, [
      [{ t: '' }, { t: '' }, { t: 'Multiple imputation (primary)', span: 6, rule: true }, { t: 'Complete case', span: 2, rule: true }, { t: 'IPW', span: 2, rule: true }],
      [{ t: 'Outcome' }, { t: 'Metric' }, { t: 'Model 1' }, { t: 'Model 2' }, { t: 'Model 3' }, { t: '95% CI (M3)' }, { t: '*p*' }, { t: '*p*FDR' }, { t: 'Model 3' }, { t: '*p*' }, { t: 'Model 3' }, { t: '*p*' }]], body),
    [`Model 1 = unadjusted; Model 2 = + SDQ total difficulties, ADHD and autism diagnosis; Model 3 = Model 2 + sex, income quintile and ethnic group. *p*FDR = Benjamini–Hochberg adjustment across all 44 Model 3 tests (as in Table 2). Complete case = Model 3 on participants with the outcome observed (*n* = ${fmtInt(Math.min(...Scc.map(r => Number(r.cc_n))))}–${fmtInt(Math.max(...Scc.map(r => Number(r.cc_n))))}). IPW = complete-case Model 3 re-weighted by the stabilised inverse probability of participation, modelled from the four temperament dimensions, sex, income quintile and ethnic group. The same comparisons for all four dimensions are in Tables S6 and S7. ${EST} ${MI} ${SWEEPS}`]), true);
}

// ===== Table 4: trajectory =====
{
  const cols = [{ w: 1300, a: L }, { w: 900 }, { w: 1700 }, { w: 800 }, { w: 1000 }, { w: 1926 }, { w: 1400 }];
  const body = T2traj.map(r => [r.Temperament, num(r['GEE Time x Temp β']), fixCI(r['GEE 95% CI']), fp(r['GEE p']),
    num(r['Slope β (per year)'], 4), fixCI(r['Slope 95% CI']), fp(r['Slope p'])]);
  addSection(block('Table 4', 'Infant Temperament and the Trajectory of Alcohol Frequency From Age 11 to 17 (Multiple Imputation)',
    apaTable(cols, [
      [{ t: '' }, { t: 'GEE: Temperament × Time', span: 3, rule: true }, { t: 'Person-level slope (per year)', span: 3, rule: true }],
      [{ t: 'Temperament' }, { t: '*B*' }, { t: '95% CI' }, { t: '*p*' }, { t: '*B*' }, { t: '95% CI' }, { t: '*p*' }]], body),
    [`The outcome is alcohol frequency at ages 11, 14 and 17, with participants who had never drunk alcohol coded at the lowest category. GEE = generalised estimating equations (AR(1) working correlation, Gaussian link), fitted separately for each standardised temperament dimension with time coded by sweep (0 = age 11, 1 = age 14, 2 = age 17) and no covariates; coefficients are the change in alcohol frequency per sweep per 1 *SD* of temperament. Person-level slope = each participant’s OLS slope of alcohol frequency on age in years, regressed jointly on the four temperament dimensions and the Model 3 covariates (weighted, HC1 standard errors); coefficients are the change in slope (frequency units per year) per 1 *SD* of temperament. The GEE models are unadjusted and use every available observation, whereas the slope models are covariate-adjusted, so the two need not agree. Complete-case estimates are in Table S9. 52,641 person-observations from ${N} participants. ${MI}`]), false);
}

// ===================== Supplementary =====================
// S1 correlations
{
  const cols = [{ w: 2826, a: L }, { w: 1550 }, { w: 1550 }, { w: 1550 }, { w: 1550 }];
  const body = DIMS.map((n, i) => [`${i + 1}. ${n}`, ...DIMS.map((m, j) => (j < i ? noLead(num(Scor[i][m], 2)) : (j === i ? '—' : '')))]);
  const maxr = Math.max(...DIMS.flatMap((n, i) => DIMS.slice(0, i).map(m => Math.abs(Number(Scor[i][m])))));
  addSection([heading('Supplementary Tables', true), ...block('Table S1', 'Intercorrelations Among the Four Infant Temperament Dimensions',
    apaTable(cols, [[{ t: 'Dimension' }, { t: '1' }, { t: '2' }, { t: '3' }, { t: '4' }]], body),
    [`Pearson correlations among the temperament dimensions at 9 months, with Adaptability reverse-scored. All |*r*| ≤ ${noLead(maxr.toFixed(2))}, so the four dimensions were modelled separately without concern for collinearity.`], { pageBreak: false })], false);
}
// S2 missingness
{
  const cols = [{ w: 4400, a: L }, { w: 1300, a: L }, { w: 1100 }, { w: 1100 }, { w: 1126 }];
  const body = Xmiss.map(r => [r.Variable, r.role, fmtInt(r.observed), fmtInt(r.missing), pct(r.pct_missing)]);
  addSection(block('Table S2', 'Missing Data in the Analytic Sample and Variables in the Imputation Model',
    apaTable(cols, [[{ t: 'Variable' }, { t: 'Role' }, { t: 'Observed' }, { t: 'Missing' }, { t: '% missing' }]], body),
    [`*N* = ${N}. All variables listed were included in the imputation model; ethnic group entered as four indicator variables. Auxiliary variables are alcohol frequency coded for all participants (never-drinkers at the lowest category), used to carry information across sweeps. Imputation used chained equations with Bayesian ridge regression and posterior draws (scikit-learn IterativeImputer, 10 iterations); binary variables were imputed on a continuous scale and drawn from a Bernoulli distribution. Alcohol frequency at ages 14 and 17 was asked only of drinkers, so its missingness is partly structural. ${MI}`]), false);
}
// S3 attrition
{
  const cols = [{ w: 1400, a: L }, { w: 1100 }, { w: 1100 }, { w: 1100 }, { w: 1000 }, { w: 1100 }, { w: 1200 }, { w: 1026 }];
  const body = Satt.map(r => [r.Sweep.replace('age', 'Age'), fmtInt(r.Retained), fmtInt(r.Lost), r.Rhythmicity, r.Mood, r.Difficulty, r.Adaptability, r.inc].map(s => String(s).replace(/^-/, MINUS)));
  addSection(block('Table S3', 'Selective Attrition: Differences Between Retained and Lost Participants at Each Sweep',
    apaTable(cols, [
      [{ t: '' }, { t: '' }, { t: '' }, { t: 'Difference (retained − lost)', span: 5, rule: true }],
      [{ t: 'Sweep' }, { t: 'Retained' }, { t: 'Lost' }, { t: 'Rhythm.' }, { t: 'Mood' }, { t: 'Difficulty' }, { t: 'Adapt.' }, { t: 'Income' }]], body),
    [`Retained = cohort members in the analytic sample (*N* = ${N}) with the main outcome observed at that sweep; lost = those without. Temperament differences are in *SD* units; income differences are in income quintiles (MCS1). Age 23 retention is defined by the AUDIT-C outcome, which includes non-drinkers.`, 'Asterisks mark differences significant at *p* < .05 (Welch *t* test).']), false);
}
// S4 all 132 MI
{
  const cols = [{ w: 3250, a: L }, { w: 700 }];
  for (let k = 0; k < 3; k++) cols.push({ w: 820 }, { w: 1550 }, { w: 966 });
  const body = [];
  DIMS.forEach(t => {
    body.push({ group: t });
    OUTS.forEach(o => {
      const rr = [1, 2, 3].map(m => S1.find(r => r.temperament === t && r.outcome === o && r.model === String(m)));
      const row = ['   ' + o, metric(rr[0].kind)];
      rr.forEach(r => row.push(num(r.effect), ci(r.lo, r.hi), fp(r.p)));
      body.push(row);
    });
  });
  addSection(block('Table S4', 'All 132 Hierarchical Model Estimates: Four Temperament Dimensions × 11 Outcomes × 3 Models (Multiple Imputation)',
    apaTable(cols, [
      [{ t: '' }, { t: '' }, { t: 'Model 1', span: 3, rule: true }, { t: 'Model 2', span: 3, rule: true }, { t: 'Model 3', span: 3, rule: true }],
      [{ t: 'Temperament and outcome' }, { t: 'Metric' }, { t: 'Est.' }, { t: '95% CI' }, { t: '*p*' }, { t: 'Est.' }, { t: '95% CI' }, { t: '*p*' }, { t: 'Est.' }, { t: '95% CI' }, { t: '*p*' }]], body),
    [`Model 1 = temperament dimension only; Model 2 = + SDQ total difficulties (age 11), ADHD and autism diagnosis (age 5); Model 3 = Model 2 + sex, income quintile and ethnic group. Each temperament dimension was entered in a separate model. ${EST} ${MI} ${SWEEPS}`]), true);
}
// S5 all 32 MI interactions
{
  const body = [];
  let cur = '';
  Smi.forEach(r => {
    if (r.moderator !== cur) { cur = r.moderator; body.push({ group: cur === 'SES' ? 'Moderator: SES (family income quintile, z-standardised)' : 'Moderator: Sex (female = 1, mean-centred)' }); }
    const jn = r.jn_lo ? ci(r.jn_lo, r.jn_hi, 2) : '—';
    body.push([r.temperament, r.outcome, metric(r.kind), num(r.effect), ci(r.lo, r.hi), fp(r.p), `${num(r.main)} (${fp(r.main_p)})`, jn]);
  });
  const cols = [{ w: 1300, a: L }, { w: 3000, a: L }, { w: 750 }, { w: 1100 }, { w: 1700 }, { w: 800 }, { w: 1500 }, { w: 1300 }];
  cols[1].w += LAND_W - cols.reduce((s, c) => s + c.w, 0);
  const sig = Smi.filter(r => Number(r.p) < 0.05);
  const sesSig = sig.filter(r => r.moderator === 'SES').length, sexSig = sig.filter(r => r.moderator === 'Sex').length;
  const sesBH = bh(Smi.filter(r => r.moderator === 'SES').map(r => r.p)), sexBH = bh(Smi.filter(r => r.moderator === 'Sex').map(r => r.p));
  const anyFdr = [...sesBH, ...sexBH].some(p => p < 0.05);
  addSection(block('Table S5', 'Temperament × SES and Temperament × Sex Interactions: All 32 Tests (Multiple Imputation)',
    apaTable(cols, [[{ t: 'Temperament' }, { t: 'Outcome' }, { t: 'Metric' }, { t: 'Interaction' }, { t: '95% CI' }, { t: '*p*' }, { t: 'Main effect (*p*)' }, { t: 'J–N bounds' }]], body),
    [`Moderation was tested for four outcomes (ever tried alcohol, alcohol frequency and ever tried cannabis at age 17; AUDIT-C score at age 23). Binary-outcome interactions are ratios of odds ratios and main effects are ORs; continuous-outcome interactions and main effects are standardised β. Main effect = the temperament coefficient at the mean of the moderator. J–N bounds = Johnson–Neyman boundaries of the region where the temperament slope is significant, on the income-quintile scale (observed range 1–5); a bound beyond 5 lies outside the observed data. Covariates as in Model 3, with the moderator not entered twice. Interactions at *p* < .05: SES ${sesSig}/16, sex ${sexSig}/16; ${anyFdr ? 'some' : 'none'} survived Benjamini–Hochberg correction within each set of 16. Complete-case estimates are in Table S8. ${MI}`]), true);
}
// S6 complete case vs MI
{
  const cols = [{ w: 4300, a: L }, { w: 800 }, { w: 1100 }, { w: 1300 }, { w: 1000 }, { w: 1300 }, { w: 1000 }];
  cols[0].w += LAND_W - cols.reduce((s, c) => s + c.w, 0);
  const body = [];
  DIMS.forEach(t => {
    body.push({ group: t });
    Scc.filter(r => r.temperament === t).forEach(r => {
      const bin = /Ever|Hazard/.test(r.outcome);
      body.push(['   ' + r.outcome, bin ? 'OR' : 'β', fmtInt(r.cc_n), num(r.complete_case), fp(r.cc_p), num(r.mi_pooled), fp(r.mi_p)]);
    });
  });
  addSection(block('Table S6', 'Model 3 Estimates: Complete-Case Versus Multiple-Imputation Analysis',
    apaTable(cols, [
      [{ t: '' }, { t: '' }, { t: 'Complete case', span: 3, rule: true }, { t: 'Multiple imputation', span: 2, rule: true }],
      [{ t: 'Temperament and outcome' }, { t: 'Metric' }, { t: '*n*' }, { t: 'Est.' }, { t: '*p*' }, { t: 'Est.' }, { t: '*p*' }]], body),
    [`${MODEL3} ${EST} Complete-case analysis: ${nSig(Scc, 'cc_p')} of 44 estimates at *p* < .05; multiple imputation: ${nSig(Scc, 'mi_p')} of 44 (*N* = ${N}). 95% CIs for the multiple-imputation estimates are in Table S4.`]), true);
}
// S7 IPW
{
  const cols = [{ w: 4300, a: L }, { w: 800 }, { w: 1100 }, { w: 1100 }, { w: 1300 }, { w: 1000 }, { w: 1300 }, { w: 1000 }];
  cols[0].w += LAND_W - cols.reduce((s, c) => s + c.w, 0);
  const body = [];
  DIMS.forEach(t => {
    body.push({ group: t });
    Sipw.filter(r => r.temperament === t).forEach(r => body.push(['   ' + r.outcome, metric(r.kind), fmtInt(r.n), noLead(num(r.participation_rate, 2)), num(r.complete_case), fp(r.cc_p), num(r.ipw), fp(r.ipw_p)]));
  });
  addSection(block('Table S7', 'Model 3 Estimates With Inverse Probability of Participation Weighting',
    apaTable(cols, [
      [{ t: '' }, { t: '' }, { t: '' }, { t: '' }, { t: 'Complete case', span: 2, rule: true }, { t: 'IPW', span: 2, rule: true }],
      [{ t: 'Temperament and outcome' }, { t: 'Metric' }, { t: '*n*' }, { t: 'Participation' }, { t: 'Est.' }, { t: '*p*' }, { t: 'Est.' }, { t: '*p*' }]], body),
    [`IPW = inverse probability weighting: for each outcome, participation was modelled from characteristics observed at 9 months for all cohort members (four temperament dimensions, sex, income quintile, ethnic group), and the survey weight was multiplied by the stabilised inverse probability of participation. Participation = proportion of the analytic sample with the outcome observed. Complete-case *n*s differ slightly from Table S6 because participants missing a participation-model predictor were excluded. ${MODEL3} ${EST}`]), true);
}
// S8 complete-case interactions
{
  const body = [];
  let cur = '';
  Sint.forEach(r => {
    if (r.moderator !== cur) { cur = r.moderator; body.push({ group: cur === 'SES' ? 'Moderator: SES (family income quintile, z-standardised)' : 'Moderator: Sex (female = 1, mean-centred)' }); }
    const jn = r.jn_lo ? ci(r.jn_lo, r.jn_hi, 2) : '—';
    body.push([r.temperament, r.outcome, fmtInt(r.n), metric(r.kind), num(r.effect), ci(r.lo, r.hi), fp(r.p), `${num(r.main)} (${fp(r.main_p)})`, jn]);
  });
  const cols = [{ w: 1300, a: L }, { w: 3000, a: L }, { w: 800 }, { w: 750 }, { w: 1100 }, { w: 1700 }, { w: 800 }, { w: 1500 }, { w: 1300 }];
  cols[1].w += LAND_W - cols.reduce((s, c) => s + c.w, 0);
  const cs = Sint.filter(r => Number(r.p) < 0.05).map(r => `${r.moderator} × ${r.temperament} (${lc(r.outcome)})`);
  addSection(block('Table S8', 'Temperament × SES and Temperament × Sex Interactions: All 32 Tests (Complete-Case Analysis)',
    apaTable(cols, [[{ t: 'Temperament' }, { t: 'Outcome' }, { t: '*n*' }, { t: 'Metric' }, { t: 'Interaction' }, { t: '95% CI' }, { t: '*p*' }, { t: 'Main effect (*p*)' }, { t: 'J–N bounds' }]], body),
    [`Complete-case sensitivity analysis for Table S5; definitions as there. ${WORDS[cs.length]} interactions reach *p* < .05 here: ${cs.join('; ')}. After multiple imputation, ${Smi.filter(r => Number(r.p) < 0.05).map(r => `${r.moderator} × ${r.temperament} (${lc(r.outcome)})`).join('; ') || 'none'} remains at *p* < .05 (Table S5).`]), true);
}
// S9 complete-case trajectory
{
  const cols = [{ w: 1300, a: L }, { w: 900 }, { w: 1700 }, { w: 800 }, { w: 1000 }, { w: 1926 }, { w: 1400 }];
  const body = SccTraj.map(r => [r.temperament, num(r.b_gee), ci(r.lo_gee, r.hi_gee), fp(r.p_gee), num(r.b_slope, 4), ci(r.lo_slope, r.hi_slope, 4), fp(r.p_slope)]);
  const r0 = SccTraj[0];
  addSection(block('Table S9', 'Infant Temperament and the Trajectory of Alcohol Frequency: Complete-Case Analysis',
    apaTable(cols, [
      [{ t: '' }, { t: 'GEE: Temperament × Time', span: 3, rule: true }, { t: 'Person-level slope (per year)', span: 3, rule: true }],
      [{ t: 'Temperament' }, { t: '*B*' }, { t: '95% CI' }, { t: '*p*' }, { t: '*B*' }, { t: '95% CI' }, { t: '*p*' }]], body),
    [`Complete-case sensitivity analysis for Table 4; model definitions as there. GEE: ${fmtInt(Math.min(...SccTraj.map(r => Number(r.n_obs))))}–${fmtInt(Math.max(...SccTraj.map(r => Number(r.n_obs))))} person-observations from up to ${fmtInt(Math.max(...SccTraj.map(r => Number(r.n_person))))} participants with alcohol frequency observed at one or more sweeps. Slope: *n* = ${fmtInt(r0.n)} participants with alcohol frequency observed at two or more sweeps and complete covariates.`]), false);
}

// S10 decomposition of Rhythmicity attenuation
{
  const Dec = read('S12_rhythmicity_attenuation.csv');
  const order = ['M2 (psychopathology)', 'M2 + sex', 'M2 + ethnicity', 'M2 + income', 'M3 without sex', 'M3 without ethnicity', 'M3 without income', 'M3 (full)'];
  const label = { 'M2 (psychopathology)': 'Model 2 (psychopathology)', 'M2 + sex': '   Model 2 + sex', 'M2 + ethnicity': '   Model 2 + ethnicity', 'M2 + income': '   Model 2 + income',
    'M3 without sex': '   Model 3 without sex', 'M3 without ethnicity': '   Model 3 without ethnicity', 'M3 without income': '   Model 3 without income', 'M3 (full)': 'Model 3 (full)' };
  const cols = [{ w: 3000, a: L }, { w: 900 }, { w: 1550 }, { w: 800 }, { w: 1000 }, { w: 900 }, { w: 876 }];
  const body = [];
  [...new Set(Dec.map(r => r.outcome))].forEach(o => {
    body.push({ group: o });
    order.forEach(sp => {
      const r = Dec.find(x => x.outcome === o && x.spec === sp);
      const pc = v => (sp.startsWith('M2 (') ? '—' : Math.round(Number(v)).toString());
      body.push([label[sp], num(r.mi_b), ci(r.mi_lo, r.mi_hi), fp(r.mi_p), pc(r.mi_pct_of_M2_to_M3_drop), num(r.cc_b), pc(r.cc_pct_of_M2_to_M3_drop)]);
    });
  });
  addSection(block('Table S10', 'Attenuation of the Rhythmicity–Alcohol Associations by Sociodemographic Covariates',
    apaTable(cols, [
      [{ t: '' }, { t: 'Multiple imputation', span: 4, rule: true }, { t: 'Complete case', span: 2, rule: true }],
      [{ t: 'Specification' }, { t: 'β' }, { t: '95% CI' }, { t: '*p*' }, { t: '% of drop' }, { t: 'β' }, { t: '% of drop' }]], body),
    [`Standardised coefficients for Rhythmicity under alternative covariate sets. Model 2 adjusts for SDQ total difficulties, ADHD and autism; Model 3 additionally adjusts for sex, ethnicity and income. % of drop = the reduction in the coefficient relative to Model 2, as a percentage of the total reduction from Model 2 to Model 3. Because ethnicity and income are correlated, the percentages for single covariates are not additive. Complete-case *n* = 6,203–6,216 (alcohol frequency) and 6,864–6,881 (AUDIT-C). ${EST} ${MI}`]), false);
}
// ---------- assemble ----------
const PAGE_PORT = { size: { width: 11906, height: 16838 }, margin: { top: 1440, bottom: 1440, left: 1440, right: 1440 } };
const PAGE_LAND = { size: { width: 11906, height: 16838, orientation: PageOrientation.LANDSCAPE }, margin: { top: 1440, bottom: 1440, left: 1440, right: 1440 } };
const header = new Header({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 24 })] })] });

// merge consecutive same-orientation blocks into one section (page breaks inside); a new section starts a new page anyway
const merged = [];
sections.forEach(s => {
  const last = merged[merged.length - 1];
  if (last && last.land === s.land) last.children.push(...s.children);
  else {
    // first paragraph of a new section shouldn't also force a page break (section break already does)
    merged.push({ land: s.land, children: [...s.children] });
  }
});

const doc = new Document({
  styles: { default: { document: { run: { font: FONT, size: 24 } } } },
  sections: merged.map(s => ({ properties: { page: s.land ? PAGE_LAND : PAGE_PORT }, headers: { default: header }, children: s.children })),
});
Packer.toBuffer(doc).then(b => { fs.writeFileSync(OUT, b); console.log('written', OUT); });
