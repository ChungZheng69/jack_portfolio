# How to open the KitaPay Fraud Ops report in Power BI Desktop

The report is saved as a **Power BI Project (PBIP)**: plain-text files instead of one binary
`.pbix`. The model is written in **TMDL** and the report in **PBIR**. That makes every measure
and every visual readable and reviewable on GitHub. It also means you need a recent
Power BI Desktop and one refresh before you see numbers: no data is stored in the project.

Allow about 15 minutes the first time.

## 1. What you need

- Windows with **Power BI Desktop**, updated to a 2025 release or later (Microsoft Store
  version updates itself).
- Python 3.10+ with `pandas`, `numpy` and `duckdb`, to build the data:
  ```
  pip install pandas numpy duckdb
  ```

## 2. Build the data (about 30 seconds)

From the repository root:

```
python ai-reference/run_all.py
```

This writes the star-schema CSVs to `ai-reference/data/model/` (about 75 MB, not committed).
The run ends by printing row counts and integrity checks; all should say OK.

## 3. Turn on the project-format preview features (if your version lists them)

In Power BI Desktop: **File › Options and settings › Options › Preview features**. Tick
whichever of these appear, then restart Desktop:

- Power BI Project (.pbip) save option
- Store semantic model using TMDL format
- Store reports using enhanced metadata format (PBIR)

Newer versions have made some of these standard, so they may not be listed. That is fine.

## 4. Point the model at your data folder

The model loads every table through one text parameter, `DataFolder`. Its saved value is a
placeholder: `C:\KitaPay\ai-reference\data\model\`.

Either copy the repository so that path exists, **or** change it:

1. Open `ai-reference/powerbi/KitaPayFraudOps.pbip` (double-click).
2. If Desktop shows refresh errors, close them.
3. **Home › Transform data › Edit parameters** › set `DataFolder` to the full path of your
   `ai-reference\data\model\` folder. **Keep the trailing backslash.**
4. Click **Apply changes** (or **Home › Refresh**).

(Alternatively, edit the path in `KitaPayFraudOps.SemanticModel/definition/expressions.tmdl`
before opening.)

## 5. Check the numbers

With no filters, page **1 Overview** should show values close to these (they come from the
same seeded data, so they should match exactly after a full refresh):

| Check | Expected |
|---|---|
| Transactions (`[Total Txn]`) | 313,265 |
| Payment value | RM38,669,578 |
| Fraud transactions / rate | 1,553 / 49.6 bps |
| Gross fraud loss | RM2,248,662 |
| Net loss | RM1,221,373 |
| Alerts / precision | 9,857 / 12.7% |
| SLA breach (all cases) | 6.6% |
| Avg handle time | 16.6 min |

If these match, the model, relationships and measures are working.

## 6. If something does not open cleanly

| Symptom | Fix |
|---|---|
| "Unable to open" naming a file under `KitaPayFraudOps.Report/definition/pages/...` | That visual's JSON is not accepted by your Desktop version. Delete that one visual's folder and reopen; rebuild it by hand from `REPORT_SPEC.md`. |
| Colours look like the default theme | **View › Themes › Browse for themes** › `powerbi/theme/kitapay-command-center.json`. |
| Weekly trend chart on page 1 is empty or ignores the metric slicer | Field parameters are the most fragile part of hand-written PBIR. Remove the measure from the chart's Y axis and drag in `Trend Metric › Trend Metric` instead. |
| Every table shows a refresh error | `DataFolder` is wrong or the CSVs were not built (steps 2 and 4). |
| Precision bars are not red/amber/teal | **Format › Bars › Colour › fx › Field value › `[Rule Precision Color]`**. |

## 7. Validate without Desktop (optional)

```
python ai-reference/tools/validate_pbir.py
```

This checks that every field the report uses exists in the model, that every DAX
reference resolves, and that TMDL is tab-indented. To also check every file against
Microsoft's published JSON schemas, clone `github.com/microsoft/json-schemas`, then:

```
pip install jsonschema
python ai-reference/tools/validate_pbir.py --schemas path/to/json-schemas
```

To check the model files with Microsoft's own Tabular Object Model (the library Power BI
tools use to read TMDL), install the .NET 8 SDK and run:

```
dotnet run --project ai-reference/tools/tmdl_check -- ai-reference/powerbi/KitaPayFraudOps.SemanticModel/definition
```

It loads every table, column, measure and relationship, writes the model back out and reads
it again. Last result: 17 tables, 154 columns, 90 measures, 30 relationships, round-trip
identical apart from whitespace. It does **not** evaluate DAX (that needs the Power BI
engine), so step 5 above is still the final test.

## 8. Rebuilding the report files

The report folder is generated: edit the spec in `tools/build_report.py`, then run

```
python ai-reference/tools/build_report.py
```

It rewrites `KitaPayFraudOps.Report/definition/` and `REPORT_SPEC.md`. If you change the
report in Desktop instead, save there and stop using the generator, or your Desktop edits
will be overwritten on the next run.

---
*Synthetic data generated for portfolio purposes. KitaPay is fictional.*
