# How to run the KitaPay Fraud Ops website

The site is three static files (`index.html`, `styles.css`, `app.js`) plus one data file,
`data/kitapay.json` (about 0.6 MB of pre-aggregated counts, no raw transactions). There is
no build step and nothing to install.

## Run it locally

The page loads its data with `fetch`, which browsers block for `file://` pages, so serve the
folder over HTTP. From the repository root:

```bash
python -m http.server 8000 --directory ai-reference/site
```

Then open <http://localhost:8000> in a browser. Stop the server with `Ctrl+C`.

Charts use ECharts 5.5.1 from the jsDelivr CDN, so the first load needs internet access. If
the CDN cannot be reached, the page says so and shows every chart as a table instead; all
filters, the threshold slider and the rule table still work.

## Rebuild the data

`data/kitapay.json` is committed, so you only need this after changing the generator or SQL:

```bash
python ai-reference/run_all.py
```

The last step of that pipeline (`tools/build_site_data.py`) rewrites the JSON and fails if it
would exceed 5 MB.

## Publish it (optional, your call)

This branch does **not** add a GitHub Pages workflow. If you want the site online, the simplest
options are:

- **GitHub Pages from a branch:** copy the contents of `ai-reference/site/` into a folder that
  Pages serves (for example `/docs` on a branch you choose) and turn Pages on under
  *Settings › Pages*. The site uses only relative paths, so it works from any sub-folder.
- **Any static host** (Netlify, Cloudflare Pages, an S3 bucket): upload the `site/` folder as is.

## What to try in a demo

1. Click **Impersonation scam** in *Gross loss by fraud type*: every section re-filters.
2. Click **Nov** in *Loss vs money held or recovered* to focus on the 11.11 campaign month.
3. In **Detection**, drag the threshold from 30 to 35: alerts halve but fraud caught drops from
   ~81% to ~39%.
4. Sort the **Rule scorecard** by precision: R01 velocity sits at the bottom with ~2%.
5. In **Operations**, compare the Day and Night shift bars for September and November.

---
*Synthetic data generated for portfolio purposes. KitaPay is fictional.*
