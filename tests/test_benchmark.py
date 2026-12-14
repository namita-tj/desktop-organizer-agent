"""The extraction benchmark as a regression gate (needs the real table-rag package)."""

import json

import pytest

from benchmark.run import compare_fields, same

pytestmark = pytest.mark.filterwarnings("ignore::FutureWarning")


class TestScoring:
    def test_same(self):
        assert same(1428.0, 1428.004) and not same(1428.0, 1429.0)
        assert same(0.19, 0.19) and not same(0.19, 0.07)
        assert same("Nordlicht GmbH", "nordlicht  gmbh.")
        assert same("DE89 3704 0044 0532 0130 00", "DE89370400440532013000")

    def test_compare_fields(self):
        truth = {"a": 1.0, "b": "x", "c": None, "d": 5.0, "e": None}
        got = {"a": 1.0, "b": "y", "c": "z", "d": None}
        assert compare_fields(truth, got) == {"a": "correct", "b": "wrong", "c": "spurious", "d": "missed",
                                              "e": "absent"}


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    pytest.importorskip("tablerag.ingest.structured", reason="table-rag is not installed")
    from benchmark.generate import build_corpus
    from benchmark.run import evaluate

    corpus = tmp_path_factory.mktemp("corpus")
    build_corpus(corpus, n=6, seed=11, error_rate=0.35)
    return evaluate(corpus, exclude_formats=("pdf_borderless",))


def test_every_document_type_is_recognised(result):
    assert result["overall"]["classification_accuracy"] == 1.0


def test_field_accuracy_on_ruled_tables(result):
    assert result["overall"]["fields"]["accuracy"] >= 0.97
    assert result["overall"]["fields"]["precision"] >= 0.98


def test_every_injected_error_is_caught(result):
    assert result["overall"]["injected_errors_detected"] == 1.0


def test_clean_documents_are_not_sent_to_review(result):
    assert result["overall"]["review_precision"] >= 0.9


def test_tables_beat_text_only(result):
    overall = result["overall"]
    assert overall["fields"]["accuracy"] - overall["baseline_text_only"]["accuracy"] >= 0.3


def test_each_type_has_results(result):
    assert set(result["slices"]["doc_type"]) == {"invoice", "receipt", "bank_statement", "payslip"}


def test_cli_writes_reports_and_gates(tmp_path):
    pytest.importorskip("tablerag.ingest.structured", reason="table-rag is not installed")
    from benchmark.run import main

    out = tmp_path / "results"
    assert main(["--n", "2", "--seed", "3", "--out", str(out), "--exclude-format", "pdf_borderless"]) == 0
    assert json.loads((out / "latest.json").read_text())["overall"]["documents"] == 8
    assert "# Extraction benchmark" in (out / "latest.md").read_text()
    assert main(["--n", "2", "--seed", "3", "--out", str(out), "--min-field-accuracy", "1.01"]) == 1
