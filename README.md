# SAPS website

The leaderboard uses the existing Observable performance profile in
[`docs/index.md`](docs/index.md), embedded in the Jekyll leaderboard page.

## Preview the plot

With Node.js 22 and Python 3.12 installed:

```sh
npm ci
python3 -m pip install -r requirements.txt
npm run data
npm run dev
```

`npm run data` takes the highest numbered run that `history.json` lists on the
suite repository's `main` branch, and downloads its `results.json` from the
suite's S3 bucket, checking the SHA-256 that `history.json` records. The run's
tags come from `metadata.json` at the suite commit that measured it (falling back
to `main`'s if that commit is gone), and the CSVs below are written to
`docs/data/`. Observable reads those files. Run `npm run data` again to refresh
the snapshot. The latest `results.json` is several gigabytes, and the build streams
it, keeping only each failure's category, so memory stays small.

To use previously downloaded inputs:

```sh
python3 scripts/build_competition_data.py --results /path/to/results.json --metadata /path/to/metadata.json
```

`--metadata` is optional when the metadata path referenced by `results.json` exists
relative to that file. Use `--output-dir` to write the CSVs elsewhere.

## CSV schema

| File | Columns | Rows |
| --- | --- | --- |
| `results.csv` | `framework,benchmark,generator,dataset,metric,value` | One row per successful, finite numeric measurement; all metrics and repeated measurements are preserved. |
| `benchmarks.csv` | `benchmark,generator,dataset,<one column per tag>` | One row per dataset in the run, including datasets whose measurements all failed. Tag cells are `true` or `false`. |

Join the tables on **benchmark, generator, and dataset** together; dataset names
can repeat between generators or benchmarks. Values retain the source units.
Failed or invalid measurements are omitted from `results.csv`, so it needs no
status column. Tags combine the benchmark, generator, and dataset metadata.
A small `run.json` records the source commit, run, and framework names, including
frameworks with no successes.

The profile uses successful, finite, positive `time` results, normalized to the
best runtime per benchmark–generator–dataset problem. Repeated successful
measurements for one framework use their median. Failed problems remain in the
denominator, including problems where every framework failed. Each benchmark
has equal weight, split over its selected datasets, as in the original plot.
The controls list only tags attached to problems in the selected run.

## Build the website

```sh
npm test
npm run build
bundle exec jekyll build
```

`npm run build` automatically fetches the latest competition run, generates both
CSVs, and writes `main`'s `metadata.json` to `_data/metadata.json` before building
Observable. The benchmarks page lists from that file, so it tracks `main` rather
than the run. Its text fields are written in LaTeX for the paper; the build
drops citations, converts prose markup to plain characters, and keeps inline
`$math$`, which MathJax typesets on the page. No separate
`npm run data` step is needed for a site build. Observable writes to
`assets/leaderboard/`, which Jekyll copies to the site.
The GitHub Actions workflow uses the same build command before building Jekyll.
Generated CSVs and chart assets are ignored
by Git. A new suite run appears on the next website build; use the workflow's
manual trigger to refresh without changing this repository.

The embedding follows [Observable Framework's iframe embedding support](https://observablehq.github.io/framework/embeds).
