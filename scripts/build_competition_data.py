#!/usr/bin/env python3
"""Convert a competition results.json and its metadata into plotting CSVs.

Without --results, fetch the latest competition run from the suite's main branch.
GitHub Actions runs this before Observable builds; no data is fetched by the plot.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import posixpath
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

REPOSITORY = "SparseArrayProgrammingSuite/SparseArrayProgrammingSuite"
RUN_RESULTS = re.compile(r"competition/run_(\d+)/results\.json")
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


def latest_results_path(tree: dict) -> str:
    if tree.get("truncated"):
        raise ValueError("GitHub returned a truncated file tree; cannot determine the latest run")
    candidates = [
        (int(match[1]), entry["path"])
        for entry in tree["tree"]
        if entry["type"] == "blob" and (match := RUN_RESULTS.fullmatch(entry["path"]))
    ]
    if not candidates:
        raise ValueError("No competition/run_*/results.json found on main")
    return max(candidates)[1]


def read_url(url: str) -> dict:
    headers = {"User-Agent": "SAPS-leaderboard-build"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    with urlopen(request, timeout=300) as response:
        return json.load(response)


def record_tags(record: dict) -> set[str]:
    return {tag for field in ("tags", "suites", "statistics", "topics") for tag in record.get(field) or []}


def metadata_tags(
    metadata: dict,
) -> tuple[dict[tuple[str, str, str], set[str]], dict[tuple[str, str], set[str]], dict[str, set[str]]]:
    by_dataset = {}
    by_generator = {}
    by_benchmark = {}
    for benchmark in metadata["benchmarks"]:
        b_tags = record_tags(benchmark)
        by_benchmark[benchmark["name"]] = b_tags
        for generator in benchmark.get("generators", []):
            g_tags = b_tags | record_tags(generator)
            by_generator[(benchmark["name"], generator["name"])] = g_tags
            for dataset in generator.get("datasets", []):
                key = (benchmark["name"], generator["name"], dataset["name"])
                by_dataset[key] = g_tags | record_tags(dataset)
    return by_dataset, by_generator, by_benchmark


def build_tables(results: dict, metadata: dict) -> tuple[list[dict], list[dict], list[str]]:
    """Preserve successful measurements and describe every problem in the run.

    The shared join key is (benchmark, generator, dataset). Failed measurements
    and missing/nonfinite values are omitted from results, but not descriptions.
    Numeric values retain their original units, including zero and negative values.
    """
    tags, generator_tags, benchmark_tags = metadata_tags(metadata)
    names = {key: framework["name"] for key, framework in results["frameworks"].items()}
    if len(set(names.values())) != len(names):
        raise ValueError("Framework names must be unique within a competition run")
    result_rows = []
    descriptions = {}
    for benchmark in results["benchmarks"]:
        for generator in benchmark.get("generators", []):
            for dataset in generator.get("datasets", []):
                key = (benchmark["name"], generator["name"], dataset["name"])
                if key in tags:
                    inherited_tags = tags[key]
                elif key[:2] in generator_tags:
                    inherited_tags = generator_tags[key[:2]]
                    print(
                        f"Warning: Missing dataset metadata for {key!r}; falling back to generator/benchmark tags",
                        file=sys.stderr,
                    )
                elif key[0] in benchmark_tags:
                    inherited_tags = benchmark_tags[key[0]]
                    print(
                        f"Warning: Missing generator metadata for {key!r}; falling back to benchmark tags",
                        file=sys.stderr,
                    )
                else:
                    raise ValueError(f"Missing tag metadata for {key!r}")
                descriptions.setdefault(key, set()).update(
                    inherited_tags | record_tags(benchmark) | record_tags(generator) | record_tags(dataset)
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


def failure_output(run: dict | None, parameter: str) -> tuple[str, int | None]:
    if not run:
        return "", None
    stderr = run.get("stderr") or ""
    if len(run.get("parameters") or []) <= 1:
        return stderr, run.get("errcode")
    sections: dict[str, list[str]] = {}
    lines: list[str] = []
    for line in stderr.splitlines():
        if line.startswith("For parameters: "):
            lines = sections.setdefault(line.removeprefix("For parameters: "), [])
        else:
            lines.append(line)
    return "\n".join(sections.get(parameter, [])), None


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
                    elif status != "failed":
                        outcome = status
                    elif measurement.get("reason") == "nonfinite":
                        outcome = "nonfinite"
                    else:
                        stderr, errcode = failure_output(
                            diagnostics.get(measurement.get("diagnostics")),
                            parameter,
                        )
                        outcome = classify_failure(stderr, errcode)
                    outcome_rows.append({
                        "problem": problem,
                        "framework": names[measurement["framework"]],
                        "outcome": outcome,
                    })
    outcome_rows.sort(key=lambda row: (row["problem"], row["framework"], row["outcome"]))
    return outcome_rows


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
    parser.add_argument("--metadata-output", type=Path, help="Also save the fetched metadata for Jekyll")
    args = parser.parse_args()
    if args.metadata and not args.results:
        parser.error("--metadata requires --results")

    if args.results:
        results = json.loads(args.results.read_text(encoding="utf-8"))
        metadata_path = args.metadata or args.results.parent / results["metadata"]
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        source = {"resultsUrl": f"https://github.com/{REPOSITORY}/tree/main/competition/{results['run']}"}
    else:
        tree = read_url(f"https://api.github.com/repos/{REPOSITORY}/git/trees/main?recursive=1")
        path = latest_results_path(tree)
        commit = tree["sha"]
        raw = f"https://github.com/{REPOSITORY}/raw/{commit}"
        results = read_url(f"{raw}/{path}")
        metadata_path = posixpath.normpath(posixpath.join(posixpath.dirname(path), results["metadata"]))
        metadata = read_url(f"{raw}/{metadata_path}")
        source = {"commit": commit, "resultsUrl": f"https://github.com/{REPOSITORY}/blob/{commit}/{path}"}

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
        args.metadata_output.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {len(result_rows)} measurements, {len(outcome_rows)} outcomes, "
        f"and {len(benchmark_rows)} problems with {len(tags)} tags to {args.output_dir}"
    )


if __name__ == "__main__":
    main()
