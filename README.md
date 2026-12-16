# Infant temperament and later substance use in the UK Millennium Cohort Study

Analysis code for:

> Uygun, S. D., Menteşe-Babayiğit, T., Temeltürk, R. D., Açıkel, S. B., Çıkılı-Uytun, M., Yürümez, E., Uyaroğlu, A., & Öztop, D. B. *Infant temperament at 9 months and substance use from early adolescence to young adulthood: Evidence from the UK Millennium Cohort Study.* [Journal, year, DOI — to be added]

The code reproduces every table in the manuscript and supplement from the Millennium Cohort Study (MCS) data files. **No data are included in this repository.**

## Data

The MCS data are available to registered users from the UK Data Service under an End User Licence (Millennium Cohort Study series, SN 2000031, https://doi.org/10.5255/UKDA-Series-2000031). They cannot be redistributed, so you must obtain them yourself.

The scripts expect two SPSS files:

1. **`mcs_longitudinal_full_1to8.sav`.** A file assembled by the authors from the sweep-specific MCS files. Records from the different sweeps are stacked, each row carrying one sweep's data. Each row is keyed by `MCSID` plus that sweep's cohort-member number. The pipeline links the sweeps itself and checks the linkage. The file must contain:

   | Sweep (age) | Cohort-member key | Variables |
   |---|---|---|
   | MCS1 (9 months) | `ACNUM00` | 17 temperament items with the main-respondent suffix `.1` (`APSLTI00.1`, `APMILK00.1`, `APSOFO00.1`, `APNAPS00.1`, `APHAPN00.1`, `APINJU00.1`, `APBRUS00.1`, `APFEED00.1`, `APFUBS00.1`, `APFUAS00.1`, `APCRYS00.1`, `APUNFA00.1`, `APWARY00.1`, `APFRET00.1`, `APSLEE00.1`, `APBATH00.1`, `APBSHY00.1`); `ADWGT200`, `ADPTY200`, `ADC06E00`, `AOECDUK0` |
   | MCS3 (5) | `CCNUM00` | `CPADHD00`, `CPAUTS00`, `CHCSEX00` |
   | MCS4 (7) | `DCNUM00` | `DCCSEX00` |
   | MCS5 (11) | `ECNUM00` | `EEBDTOT`, `ECQ61X00`, `ECQ63X00` |
   | MCS6 (14) | `FCNUM00` | `FCALCD00`, `FCALCN00`, `FCSMOK00`, `FCCANB00`, `FCCSEX00` |
   | MCS7 (17) | `GCNUM00` | `GCALCD00`, `GCALCN00`, `GCSMOK00`, `GCDRUA00` |
   | MCS8 (23) | `hcnum00` | `hsaldr00`, `hdaudit3`, `hdaudg3`, `hdageint` |

   Sweep-specific files with the same variables can be stacked into this form. Each row needs `MCSID`, its own sweep's cohort-member key, and that sweep's variables.

2. **`mcs1_hhgrid.sav`.** The MCS1 household grid, used for cohort-member sex (`MCSID`, `ACNUM00`, `AHCSEX00`).

## Requirements

- Python 3.10 with the packages in `requirements.txt`:
  ```
  pip install -r requirements.txt
  ```
- Node.js 18 or later, only for building the Word tables:
  ```
  npm install
  ```

Multiple-imputation results depend slightly on the scikit-learn version. The published tables were produced with the versions pinned in `requirements.txt` (scikit-learn 1.7.2) and with 50 imputations.

## Running the analysis

```
# 1. Main analysis: all regression, trajectory, moderation, attrition, IPW and MI tables (about 20 minutes)
python mcs_temperament_pipeline.py --sav mcs_longitudinal_full_1to8.sav \
    --hhgrid mcs1_hhgrid.sav --out tables --mi 50

# 2. Descriptive tables and the attenuation decomposition (a few minutes)
python supplementary_tables.py --sav mcs_longitudinal_full_1to8.sav \
    --hhgrid mcs1_hhgrid.sav --out tables --mi 50

# 3. APA-formatted Word file with all tables
node make_word_tables.js MCS_Tables.docx tables 50 1.7.2
```

The first run reads the 49 needed columns from the SPSS file and caches them in `mcs_columns.pkl`. That cache holds individual-level data and is excluded from version control. Later runs use it.

The main script runs automated checks and stops with an error if any fails. The checks cover:

- the direction of every temperament item after reverse-scoring;
- the scale means and reliabilities;
- the GEE sample size;
- the age at MCS8;
- the completeness of sex.

The settings used for the manuscript print `11/11 checks passed`.

## Output and manuscript tables

| Manuscript | File(s) in `tables/` |
|---|---|
| Table 1 | `X1_sample_characteristics.csv`, `X2_participation.csv`, `X4_measures_in_sample.csv` |
| Table 2 | `S1_MI_all_models.csv` (Model 3), with FDR from `Table1_primary_MI_model3.csv` |
| Table 3 | `Table5_focused_rhythmicity.csv` |
| Table 4 | `Table2_primary_MI_trajectory.csv` |
| Table S1 | `S9_temperament_correlations.csv` |
| Table S2 | `X3_missingness.csv` |
| Table S3 | `S10_attrition.csv` |
| Table S4 | `S1_MI_all_models.csv` |
| Table S5 | `S11_MI_all_moderation.csv` |
| Table S6 | `S3_completecase_vs_MI_model3.csv` |
| Table S7 | `S4_IPW_sensitivity.csv` |
| Table S8 | `S6_completecase_moderation.csv` |
| Table S9 | `S5_completecase_trajectory.csv` |
| Table S10 | `S12_rhythmicity_attenuation.csv` |

The remaining files written by the pipeline (`S2_completecase_all_models.csv`, `S7_descriptives.csv`, `S8_prevalences.csv`, `Table3_*`, `Table4_*`, `Table5b_*`, `Table5c_*`) are intermediate or alternative summaries and are not reported separately.

## Licence

Code: MIT (see `LICENSE`). The MCS data are subject to the UK Data Service End User Licence.
