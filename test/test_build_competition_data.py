import copy
import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.build_competition_data import (
    DATASET_COLUMNS,
    RESULT_COLUMNS,
    build_tables,
    catalog_metadata,
    download_verified,
    latest_run,
    latex_to_markdown,
    load_results,
    results_url,
    run_commit,
    write_csv,
)


def measurement(framework, value, status="ok", metric="time"):
    return {"framework": framework, "result": value, "status": status, "metric": metric}


class TablesTest(unittest.TestCase):
    def setUp(self):
        self.results = {
            "run": "run_10",
            "frameworks": {"a": {"name": "Alpha"}, "b": {"name": "Beta"}},
            "benchmarks": [{"name": "A", "generators": [{"name": "g", "datasets": [
                {"name": "first", "results": [measurement("a", 4), measurement("b", 2)]},
                {"name": "failed", "results": [measurement("a", None, "failed")]},
            ]}]}],
        }
        self.metadata = copy.deepcopy(self.results)
        benchmark = self.metadata["benchmarks"][0]
        benchmark["tags"] = ["benchmark-tag"]
        benchmark["generators"][0]["topics"] = ["generator-tag"]
        benchmark["generators"][0]["datasets"][0]["tags"] = ["dense", "benchmark-tag"]

    def test_measurements_and_inherited_boolean_tag_columns(self):
        rows, benchmarks, tags = build_tables(self.results, self.metadata)
        self.assertEqual(len(rows), 2)
        self.assertEqual(tags, ["benchmark-tag", "dense", "generator-tag"])
        first = next(row for row in benchmarks if row["dataset"] == "first")
        failed = next(row for row in benchmarks if row["dataset"] == "failed")
        self.assertEqual(first, {"benchmark": "A", "generator": "g", "dataset": "first",
                                 "benchmark-tag": True, "dense": True, "generator-tag": True})
        self.assertFalse(failed["dense"])
        self.assertEqual(rows[0]["framework"], "Alpha")
        self.assertEqual(rows[0]["value"], 4)
        self.assertTrue(all(row["dataset"] == "first" for row in rows))
        self.assertNotIn("status", rows[0])

    def test_all_metrics_and_repeated_measurements_are_preserved(self):
        measurements = self.results["benchmarks"][0]["generators"][0]["datasets"][0]["results"]
        measurements += [measurement("a", 8), measurement("a", 1024, metric="memory")]
        rows, _, _ = build_tables(self.results, self.metadata)
        self.assertEqual(len(rows), 4)
        self.assertEqual([r["value"] for r in rows if r["metric"] == "memory"], [1024])
        self.assertEqual([r["value"] for r in rows if r["dataset"] == "first" and r["framework"] == "Alpha" and r["metric"] == "time"], [4, 8])

    def test_invalid_values_and_failed_status_are_omitted(self):
        measurements = self.results["benchmarks"][0]["generators"][0]["datasets"][0]["results"]
        measurements[:] = [measurement("a", value) for value in [None, True, "2", float("nan"), float("inf"), 0, -1]]
        measurements.append(measurement("a", 4, "failed"))
        rows, _, _ = build_tables(self.results, self.metadata)
        first = [row for row in rows if row["dataset"] == "first"]
        self.assertEqual([row["value"] for row in first], [0, -1])

    def test_all_failed_run_still_describes_every_dataset(self):
        for dataset in self.results["benchmarks"][0]["generators"][0]["datasets"]:
            dataset["results"] = [measurement("a", None, "failed")]
        rows, benchmarks, _ = build_tables(self.results, self.metadata)
        self.assertEqual(rows, [])
        self.assertEqual(len(benchmarks), 2)

    def test_same_dataset_name_in_different_generators_has_distinct_join_keys(self):
        other = copy.deepcopy(self.results["benchmarks"][0]["generators"][0])
        other["name"] = "other"
        self.results["benchmarks"][0]["generators"].append(other)
        self.metadata["benchmarks"][0]["generators"].append(copy.deepcopy(other))
        _, benchmarks, _ = build_tables(self.results, self.metadata)
        self.assertEqual(len(benchmarks), 4)
        self.assertEqual(len({tuple(row[column] for column in DATASET_COLUMNS) for row in benchmarks}), 4)

    def test_csv_round_trip_escapes_names_and_uses_explicit_true_false(self):
        self.results["benchmarks"][0]["name"] = self.metadata["benchmarks"][0]["name"] = 'A, "quoted"\nname'
        rows, benchmarks, tags = build_tables(self.results, self.metadata)
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "results.csv"
            description_path = Path(directory) / "benchmarks.csv"
            write_csv(result_path, RESULT_COLUMNS, rows)
            write_csv(description_path, DATASET_COLUMNS + tags, benchmarks)
            with result_path.open(newline="") as handle:
                saved = list(csv.DictReader(handle))
            with description_path.open(newline="") as handle:
                saved_benchmarks = list(csv.DictReader(handle))
        self.assertEqual(saved[0]["benchmark"], 'A, "quoted"\nname')
        self.assertEqual({row["dense"] for row in saved_benchmarks}, {"true", "false"})
        self.assertEqual(saved[0]["value"], "4")
        self.assertNotIn("status", saved[0])

    def test_missing_dataset_or_generator_fails_loudly_with_all_keys(self):
        self.results["benchmarks"][0]["generators"][0]["datasets"].append(
            {"name": "removed_dataset", "results": [measurement("a", 5)]}
        )
        self.results["benchmarks"][0]["generators"].append(
            {"name": "removed_gen", "datasets": [{"name": "d", "results": [measurement("b", 3)]}]}
        )
        with self.assertRaises(ValueError) as ctx:
            build_tables(self.results, self.metadata)
        message = str(ctx.exception)
        self.assertIn("Missing tag metadata for 2 dataset(s)", message)
        self.assertIn("('A', 'g', 'removed_dataset')", message)
        self.assertIn("('A', 'removed_gen', 'd')", message)

    def test_missing_metadata_and_empty_results_fail_visibly(self):
        with self.assertRaisesRegex(ValueError, "Missing tag metadata"):
            build_tables(self.results, {"benchmarks": []})
        self.results["benchmarks"] = []
        with self.assertRaisesRegex(ValueError, "no datasets"):
            build_tables(self.results, self.metadata)


class LatestRunTest(unittest.TestCase):
    def test_numeric_order_and_only_numbered_runs(self):
        history = {"run_9": {}, "run_10": {}, "run_local": {}}
        self.assertEqual(latest_run(history), "run_10")

    def test_empty_history_fails(self):
        with self.assertRaisesRegex(ValueError, "no competition runs"):
            latest_run({"run_local": {}})

    def test_results_are_addressed_by_digest(self):
        self.assertEqual(
            results_url("run_10", {"sha256": "abc", "size": 1}),
            "https://sparse-array-programming-suite.s3.amazonaws.com/competition/run_10/abc/results.json",
        )

    def test_run_commit_is_the_most_common_source_commit(self):
        sources = {"a": {"commit_hash": "old"}, "b": {"commit_hash": "new"}, "c": {"commit_hash": "new"}}
        self.assertEqual(run_commit({"sources": sources}), "new")
        with self.assertRaisesRegex(ValueError, "no source commit"):
            run_commit({"sources": {}})


class CatalogTest(unittest.TestCase):
    def test_latex_prose_becomes_plain_text_and_math_becomes_kramdown_math(self):
        self.assertEqual(
            latex_to_markdown(r"error of $3dD^2\epsilon$~\cite[(2.6)]{higham}, ``active'' Lax--Friedrichs, 5\% \texttt{x}"),
            "error of $$3dD^2\\epsilon$$, \u201cactive\u201d Lax\u2013Friedrichs, 5% `x`",
        )

    def test_math_keeps_its_markup(self):
        self.assertEqual(latex_to_markdown(r"$\|b - Ax\|$ and $C_{ik}$~x"), r"$$\|b - Ax\|$$ and $$C_{ik}$$" + "\u00a0x")

    def test_catalog_converts_benchmark_and_generator_text_only(self):
        metadata = {"benchmarks": [{
            "name": "a~b", "correctness": "x~\\cite{k}", "notes": "",
            "generators": [{"name": "g", "notes": "``n''", "datasets": [{"description": "a~b"}]}],
        }]}
        catalog = catalog_metadata(metadata)
        benchmark = catalog["benchmarks"][0]
        self.assertEqual((benchmark["name"], benchmark["correctness"]), ("a~b", "x"))
        self.assertEqual(benchmark["generators"][0]["notes"], "\u201cn\u201d")
        self.assertEqual(benchmark["generators"][0]["datasets"][0]["description"], "a~b")
        self.assertEqual(metadata["benchmarks"][0]["correctness"], "x~\\cite{k}")


class LoadResultsTest(unittest.TestCase):
    def test_diagnostics_keep_only_the_failures_categories(self):
        failed = {"framework": "a", "status": "failed", "metric": "time", "result": None, "diagnostics": "d1"}
        results = {
            "run": "run_10",
            "frameworks": {"a": {"name": "Alpha"}},
            "diagnostics": {
                "d1": {"parameters": [["g.x"], ["g.y"]], "errcode": 1,
                       "stderr": "For parameters: g.x\nMemoryError\nFor parameters: g.y\nTypeError"},
                "d2": {"parameters": [["g.z"]], "errcode": 1, "stderr": "huge output of a run that passed"},
            },
            "benchmarks": [{"name": "A", "generators": [{"name": "g", "datasets": [
                {"name": "x", "results": [failed]},
                {"name": "y", "results": [failed]},
                {"name": "z", "results": [{**failed, "status": "ok", "result": 1.5, "diagnostics": "d2"}]},
            ]}]}],
            "metadata": "../../metadata.json",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.json"
            path.write_text(json.dumps(results))
            loaded = load_results(path)
        self.assertEqual(loaded["diagnostics"], {"d1": {"outcomes": {"g.x": "oom", "g.y": "type_error"}}})
        self.assertEqual(loaded["benchmarks"], results["benchmarks"])
        self.assertEqual((loaded["run"], loaded["metadata"]), ("run_10", "../../metadata.json"))


class DownloadTest(unittest.TestCase):
    def test_download_checks_the_recorded_digest_and_size(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Path(directory) / "remote.json"
            remote.write_bytes(b'{"run": "run_10"}')
            entry = {"sha256": hashlib.sha256(remote.read_bytes()).hexdigest(), "size": remote.stat().st_size}
            local = Path(directory) / "results.json"
            download_verified(remote.as_uri(), entry, local)
            self.assertEqual(local.read_bytes(), remote.read_bytes())
            with self.assertRaisesRegex(ValueError, "does not match"):
                download_verified(remote.as_uri(), {**entry, "sha256": "0" * 64}, local)


if __name__ == "__main__":
    unittest.main()
