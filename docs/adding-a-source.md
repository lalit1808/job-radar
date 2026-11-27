# Adding a job source

There are two ways to add jobs.

## Option A: an Apify job-board scraper

`src/extract_jobs_malta.py` runs any Apify actor that can (1) list jobs without details and (2) fetch details for a list of URLs. Add an entry to `SOURCES`:

```python
"myboard": {
    "actor": "username~myboard-scraper",
    "queries": ["", "data", "analyst"],
    "listing_input": lambda q: {"searchQuery": q, "maxItems": 200, "daysOld": DAYS_OLD, "fetchDetails": False},
    "detail_input": lambda urls: {"startUrls": [{"url": u} for u in urls], "fetchDetails": True, "maxItems": len(urls)},
},
```

Then list it in `config.yaml`:

```yaml
extract:
  local_boards:
    enabled: true
    sources: [myboard]
locations:
  local_sources: [myboard]   # only if every job on this board is in your top country
```

The script expects items with `url`, `id`, `title`, `company`, a category field, and after the detail pass `descriptionText` and a publish date. If your actor uses other field names, map them in `process_source`.

## Option B: a public API

Copy `src/extract_jobs.py` as a pattern:

1. Fetch the jobs.
2. Build a DataFrame with `job_id`, `title`, `company`, `location`, `tags`, `url`, `created_at`, `description`, `relevance`.
3. Call `write_raw_jobs(df, "mysource")`.
4. Add a task for the script in `dags/job_radar_dag.py`, upstream of `load_jobs`.

Everything after `raw_jobs` (dedupe, embeddings, tiers, scoring, alerts) works for the new source automatically.

Make `job_id` unique across sources, for example by prefixing it with the source name.
