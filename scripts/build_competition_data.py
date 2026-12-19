#!/usr/bin/env python3
"""Convert a competition results.json and its metadata into plotting CSVs.

Without --results, fetch the latest competition run listed in history.json on the
suite's main branch. history.json gives each run's results.json by SHA-256; the
file itself is in the suite's S3 bucket. The run's tags come from metadata.json at
the suite commit the run measured, and the benchmark catalog from main's.
GitHub Actions runs this before Observable builds; no data is fetched by the plot.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import os
import posixpath
import re
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import ijson

# ijson copies a string that spans its read buffer once per buffer, so its default
# 64 KB buffer makes the 100 MB stderr of some diagnostics take quadratic time.
STREAM_BUFFER = 64 << 20

REPOSITORY = "SparseArrayProgrammingSuite/SparseArrayProgrammingSuite"
RESULTS_BUCKET = "https://sparse-array-programming-suite.s3.amazonaws.com"
RUN_NAME = re.compile(r"run_(\d+)")
RESULT_COLUMNS = ["framework", "benchmark", "generator", "dataset", "metric", "value"]
DATASET_COLUMNS = ["benchmark", "generator", "dataset"]
OUTCOME_COLUMNS = ["problem", "framework", "outcome"]

STDERR_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("timeout", re.compile(r"asv:\s*benchmark timed out|TimeoutError|\btimed?\s*out\b", re.I)),
    (
        "oom",
        re.compile(
            r"MemoryError|_ArrayMemoryError|Cannot allocate memory|bad_alloc|out of memory|\boom\b",
            re.I,
        ),
    ),
    ("not_implemented", re.compile(r"\bNotImplementedError\b")),
    ("type_error", re.compile(r"\bTypeError\b")),
    ("attribute_error", re.compile(r"\bAttributeError\b")),
    ("value_error", re.compile(r"\bValueError\b")),
    ("runtime_error", re.compile(r"\bRuntimeError\b")),
    ("assertion", re.compile(r"\bAssertionError\b")),
    ("import_error", re.compile(r"\b(?:ImportError|ModuleNotFoundError)\b")),
]

# When stderr has no exception line, fall back to process exit / signal.
ERRCODE_FALLBACK = {
    "-256": "timeout",  # ASV timeout kill
    "-9": "killed_sigkill",  # SIGKILL
    "-15": "killed_sigterm",
}


def latest_run(history: dict) -> str:
    """The highest numbered run that history.json lists."""
    runs = [(int(match[1]), run) for run in history if (match := RUN_NAME.fullmatch(run))]
    if not runs:
        raise ValueError("history.json lists no competition runs")
    return max(runs)[1]


def results_url(run: str, entry: dict) -> str:
    return f"{RESULTS_BUCKET}/competition/{run}/{entry['sha256']}/results.json"


def run_commit(results: dict) -> str:
    """The suite commit that measured most of the run's results."""
    commits = collections.Counter(
        source["commit_hash"] for source in (results.get("sources") or {}).values() if source.get("commit_hash")
    )
    if not commits:
        raise ValueError("The competition run records no source commit")
    return commits.most_common(1)[0][0]


def _request(url: str) -> Request:
    headers = {"User-Agent": "SAPS-leaderboard-build"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    return Request(url, headers=headers)


def read_url(url: str) -> dict:
    with urlopen(_request(url), timeout=300) as response:
        return json.load(response)


def download_verified(url: str, entry: dict, path: Path) -> None:
    """Save url to path, checking the SHA-256 and size history.json records."""
    digest = hashlib.sha256()
    with urlopen(_request(url), timeout=300) as response, path.open("wb") as handle:
        while chunk := response.read(1 << 24):
            digest.update(chunk)
            handle.write(chunk)
    if digest.hexdigest() != entry["sha256"] or path.stat().st_size != entry["size"]:
        raise ValueError(f"{url} does not match its SHA-256 and size in history.json")


def record_tags(record: dict) -> set[str]:
    return {tag for field in ("tags", "suites", "statistics", "topics") for tag in record.get(field) or []}


def dataset_tags(metadata: dict) -> dict[tuple[str, str, str], set[str]]:
    tags = {}
    for benchmark in metadata["benchmarks"]:
        b_tags = record_tags(benchmark)
        for generator in benchmark.get("generators", []):
            g_tags = b_tags | record_tags(generator)
            for dataset in generator.get("datasets", []):
                key = (benchmark["name"], generator["name"], dataset["name"])
                tags[key] = g_tags | record_tags(dataset)
    return tags


def build_tables(results: dict, metadata: dict) -> tuple[list[dict], list[dict], list[str]]:
    """Preserve successful measurements and describe every problem in the run.

    The shared join key is (benchmark, generator, dataset). Failed measurements
    and missing/nonfinite values are omitted from results, but not descriptions.
    Numeric values retain their original units, including zero and negative values.
    """
    tags = dataset_tags(metadata)
    names = {key: framework["name"] for key, framework in results["frameworks"].items()}
    if len(set(names.values())) != len(names):
        raise ValueError("Framework names must be unique within a competition run")
    result_rows = []
    descriptions = {}
    missing: set[tuple[str, str, str]] = set()
    for benchmark in results["benchmarks"]:
        for generator in benchmark.get("generators", []):
            for dataset in generator.get("datasets", []):
                key = (benchmark["name"], generator["name"], dataset["name"])
                if key not in tags:
                    missing.add(key)
                    continue
                descriptions.setdefault(key, set()).update(
                    tags[key] | record_tags(benchmark) | record_tags(generator) | record_tags(dataset)
                )
                for measurement in dataset.get("results", []):
                    value = measurement.get("result")
                    if measurement["status"] != "ok" or type(value) not in (int, float) or not math.isfinite(value):
                        continue
                    result_rows.append({
                        "framework": names[measurement["framework"]],
                        **dict(zip(DATASET_COLUMNS, key)),
                        "metric": measurement["metric"],
                        "value": value,
                    })
    if missing:
        listed = "\n".join(f"  - {key!r}" for key in sorted(missing))
        raise ValueError(f"Missing tag metadata for {len(missing)} dataset(s):\n{listed}")
    if not descriptions:
        raise ValueError("The competition run contains no datasets")
    tag_names = sorted({tag for problem_tags in descriptions.values() for tag in problem_tags})
    if set(tag_names) & set(DATASET_COLUMNS):
        raise ValueError("Tag names must not collide with benchmark, generator, or dataset columns")
    benchmark_rows = [
        dict(zip(DATASET_COLUMNS, key)) | {tag: tag in problem_tags for tag in tag_names}
        for key, problem_tags in sorted(descriptions.items())
    ]
    result_rows.sort(key=lambda row: tuple(row[column] for column in [*DATASET_COLUMNS, "framework", "metric"]))
    return result_rows, benchmark_rows, tag_names


def failure_time(results: dict) -> float | None:
    """The run's SAPS_MEASUREMENT_TIMEOUT, if every source agrees on one."""
    timeouts = {
        (source.get("env_vars") or {}).get("SAPS_MEASUREMENT_TIMEOUT")
        for source in (results.get("sources") or {}).values()
    }
    timeout = timeouts.pop() if len(timeouts) == 1 else None
    if not timeout:
        return None
    value = float(timeout)
    return value if math.isfinite(value) and value > 0 else None


def needs_classification(measurement: dict) -> bool:
    """Whether a measurement's outcome comes from its diagnostic's stderr."""
    return measurement["status"] == "failed" and measurement.get("reason") != "nonfinite"


def diagnostic_outcomes(run: dict, parameters: set[str]) -> dict:
    """A diagnostic's failure category for the given parameters, without its stderr.

    A diagnostic covering one parameter is classified from all its stderr and
    its exit code. One covering several splits its stderr at ASV's "For
    parameters:" lines, and classifies each parameter's section alone.
    """
    stderr = run.get("stderr") or ""
    if len(run.get("parameters") or []) <= 1:
        return {"outcome": classify_failure(stderr, run.get("errcode"))}
    sections: dict[str, list[str]] = {}
    lines: list[str] = []
    for line in stderr.splitlines():
        if line.startswith("For parameters: "):
            lines = sections.setdefault(line.removeprefix("For parameters: "), [])
        else:
            lines.append(line)
    return {"outcomes": {parameter: classify_failure("\n".join(sections.get(parameter, [])), None) for parameter in parameters}}


def failure_outcome(outcomes: dict | None, parameter: str) -> str:
    if outcomes and "outcome" in outcomes:
        return outcomes["outcome"]
    return (outcomes or {}).get("outcomes", {}).get(parameter) or classify_failure("", None)


def _top_level_except(handle, skipped: str):
    """Yield results.json's top-level items, without building `skipped`."""
    key = builder = None
    depth = 0
    for prefix, event, value in ijson.parse(handle, buf_size=STREAM_BUFFER, use_float=True):
        if not prefix:
            if event == "map_key":
                key = value
            continue
        if key == skipped:
            continue
        if builder is None:
            builder = ijson.ObjectBuilder()
        builder.event(event, value)
        depth += event in ("start_map", "start_array")
        depth -= event in ("end_map", "end_array")
        if depth == 0:
            yield key, builder.value
            builder = None


def load_results(path: Path) -> dict:
    """Read results.json, keeping only the failure categories of its diagnostics.

    Diagnostics' stderr is nearly all of the file, which can be gigabytes, so the
    file is streamed twice: once for everything else, which says which failed
    measurements need a category, then once to classify just those diagnostics.
    """
    with path.open("rb") as handle:
        results = dict(_top_level_except(handle, "diagnostics"))
    needed: dict[str, set[str]] = {}
    for benchmark in results.get("benchmarks", []):
        for generator in benchmark.get("generators", []):
            for dataset in generator.get("datasets", []):
                for measurement in dataset.get("results", []):
                    if needs_classification(measurement) and measurement.get("diagnostics"):
                        needed.setdefault(measurement["diagnostics"], set()).add(f"{generator['name']}.{dataset['name']}")
    results["diagnostics"] = {}
    with path.open("rb") as handle:
        for diagnostic, run in ijson.kvitems(handle, "diagnostics", buf_size=STREAM_BUFFER, use_float=True):
            if diagnostic in needed:
                results["diagnostics"][diagnostic] = diagnostic_outcomes(run, needed[diagnostic])
    return results


def classify_failure(stderr: str | None, errcode) -> str:
    text = stderr or ""
    for name, pattern in STDERR_RULES:
        if pattern.search(text):
            return name
    if not text.strip():
        return ERRCODE_FALLBACK.get(str(errcode), "empty_stderr")
    if re.search(r"^INFO |^For parameters:", text, re.M) and not re.search(r"Error|Exception", text):
        return ERRCODE_FALLBACK.get(str(errcode), "log_only_then_fail")
    return ERRCODE_FALLBACK.get(str(errcode), "other")


def build_outcomes(results: dict, benchmark_rows: list[dict]) -> list[dict]:
    """Classify every measurement in results.json using the same rules as the paper."""
    diagnostics = results.get("diagnostics") or {}
    names = {key: framework["name"] for key, framework in results["frameworks"].items()}
    indices = {
        tuple(row[column] for column in DATASET_COLUMNS): index
        for index, row in enumerate(benchmark_rows)
    }
    outcome_rows = []
    for benchmark in results["benchmarks"]:
        for generator in benchmark.get("generators", []):
            for dataset in generator.get("datasets", []):
                key = (benchmark["name"], generator["name"], dataset["name"])
                problem = indices.get(key)
                if problem is None:
                    raise ValueError(f"Missing benchmark row for {key!r}")
                parameter = f"{generator['name']}.{dataset['name']}"
                for measurement in dataset.get("results", []):
                    status = measurement["status"]
                    if status.endswith("_timeout"):
                        outcome = "timeout"
                    elif needs_classification(measurement):
                        outcome = failure_outcome(diagnostics.get(measurement.get("diagnostics")), parameter)
                    elif status == "failed":
                        outcome = "nonfinite"
                    else:
                        outcome = status
                    outcome_rows.append({
                        "problem": problem,
                        "framework": names[measurement["framework"]],
                        "outcome": outcome,
                    })
    outcome_rows.sort(key=lambda row: (row["problem"], row["framework"], row["outcome"]))
    return outcome_rows


CATALOG_TEXT_FIELDS = ("description", "notes", "correctness", "ai_disclosure")
MATH = re.compile(r"(\$[^$]+\$)")
PROSE_MARKUP = [
    # Citation keys refer to the paper's bibliography, which the site lacks.
    (re.compile(r"~?\\cite(?:\[[^\]]*\])?\{[^}]*\}"), ""),
    (re.compile(r"\\texttt\{([^}]*)\}"), r"`\1`"),
    (re.compile(r"\\%"), "%"),
    (re.compile(r"``"), "\u201c"),
    (re.compile(r"''"), "\u201d"),
    (re.compile(r"---"), "\u2014"),
    (re.compile(r"--"), "\u2013"),
    (re.compile(r"~"), "\u00a0"),
]


def latex_to_markdown(text: str) -> str:
    """Make the suite's LaTeX-flavored text readable as kramdown.

    Inline $math$ becomes kramdown's $$math$$, which the benchmarks page
    typesets with MathJax; prose markup becomes plain characters.
    """
    pieces = MATH.split(text)
    for index, piece in enumerate(pieces):
        if index % 2:
            pieces[index] = f"${piece}$"
        else:
            for pattern, replacement in PROSE_MARKUP:
                piece = pattern.sub(replacement, piece)
            pieces[index] = piece
    return "".join(pieces)


def catalog_metadata(metadata: dict) -> dict:
    """The metadata the benchmarks page lists, with its text made web-ready."""
    catalog = json.loads(json.dumps(metadata))
    for benchmark in catalog["benchmarks"]:
        for record in [benchmark, *benchmark.get("generators", [])]:
            for field in CATALOG_TEXT_FIELDS:
                if isinstance(record.get(field), str):
                    record[field] = latex_to_markdown(record[field])
    return catalog


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: str(value).lower() if isinstance(value, bool) else value for key, value in row.items()})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, help="Use a local results.json instead of fetching main")
    parser.add_argument("--metadata", type=Path, help="Local metadata (defaults to the path referenced by --results)")
    parser.add_argument("--output-dir", type=Path, default=Path("docs/data"))
    parser.add_argument("--metadata-output", type=Path, help="Also save the benchmark catalog metadata for Jekyll")
    args = parser.parse_args()
    if args.metadata and not args.results:
        parser.error("--metadata requires --results")

    if args.results:
        results = load_results(args.results)
        metadata_path = args.metadata or args.results.parent / results["metadata"]
        metadata = catalog = json.loads(metadata_path.read_text(encoding="utf-8"))
        source = {"resultsUrl": f"https://github.com/{REPOSITORY}/blob/main/history.json"}
    else:
        main_commit = read_url(f"https://api.github.com/repos/{REPOSITORY}/commits/main")["sha"]
        main_raw = f"https://github.com/{REPOSITORY}/raw/{main_commit}"
        history = read_url(f"{main_raw}/history.json")
        run = latest_run(history)
        url = results_url(run, history[run]["results.json"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            download_verified(url, history[run]["results.json"], path)
            results = load_results(path)
        catalog = read_url(f"{main_raw}/metadata.json")
        # results["metadata"] is relative to the run directory, competition/<run>.
        metadata_path = posixpath.normpath(posixpath.join(f"competition/{run}", results["metadata"]))
        commit = run_commit(results)
        try:
            metadata = read_url(f"https://github.com/{REPOSITORY}/raw/{commit}/{metadata_path}")
        except HTTPError as error:
            print(f"warning: no {metadata_path} at the run's commit {commit} ({error}); using main's", file=sys.stderr)
            metadata = catalog
        source = {"commit": commit, "resultsUrl": url}

    result_rows, benchmark_rows, tags = build_tables(results, metadata)
    outcome_rows = build_outcomes(results, benchmark_rows)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.output_dir / "results.csv", RESULT_COLUMNS, result_rows)
    write_csv(args.output_dir / "benchmarks.csv", DATASET_COLUMNS + tags, benchmark_rows)
    write_csv(args.output_dir / "outcomes.csv", OUTCOME_COLUMNS, outcome_rows)
    # Small provenance record for the plot's source link; all plotting data is CSV.
    run = {"run": results["run"], "frameworks": sorted(f["name"] for f in results["frameworks"].values()), **source}
    if (timeout := failure_time(results)) is not None:
        run["timeout"] = timeout
    (args.output_dir / "run.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    if args.metadata_output:
        args.metadata_output.parent.mkdir(parents=True, exist_ok=True)
        args.metadata_output.write_text(json.dumps(catalog_metadata(catalog), indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {len(result_rows)} measurements, {len(outcome_rows)} outcomes, "
        f"and {len(benchmark_rows)} problems with {len(tags)} tags to {args.output_dir}"
    )


if __name__ == "__main__":
    main()
