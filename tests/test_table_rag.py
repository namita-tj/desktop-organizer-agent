import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.table_rag import (
    TableRagError,
    ask_pdf,
    index_pdfs,
    write_table_rag_audit,
)


class TestTableRagAdapter:
    def test_index_pdfs_builds_command_and_parses_success(self, tmp_path):
        completed = type("Completed", (), {"returncode": 0, "stdout": "added 1", "stderr": ""})()
        with patch("src.table_rag.subprocess.run", return_value=completed) as run:
            result = index_pdfs([tmp_path / "report.pdf"], db=tmp_path / "index.db", command="tablerag")

        assert result["status"] == "indexed"
        assert str(tmp_path / "index.db") in result["db"]
        assert run.call_args.args[0][0:2] == ["tablerag", "index"]

    def test_index_error_is_reported(self, tmp_path):
        completed = type("Completed", (), {"returncode": 1, "stdout": "", "stderr": "failed"})()
        with patch("src.table_rag.subprocess.run", return_value=completed):
            with pytest.raises(TableRagError, match="failed"):
                index_pdfs([tmp_path / "report.pdf"], db=tmp_path / "index.db")

    def test_ask_pdf_requires_a_pdf(self, tmp_path):
        missing = tmp_path / "missing.pdf"
        with pytest.raises(TableRagError, match="PDF not found"):
            ask_pdf("What is the total?", missing)

    def test_ask_pdf_parses_json(self, tmp_path):
        pdf = tmp_path / "report.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        payload = {
            "question": "What is the total?",
            "answer": "42",
            "how": "structured",
            "source": [{"document": "report", "page": 3, "table": "Summary", "row": "report:t1:r2", "cells": {"Total": "42"}}],
        }
        completed = type("Completed", (), {"returncode": 0, "stdout": json.dumps(payload), "stderr": ""})()

        with patch("src.table_rag.subprocess.run", return_value=completed) as run:
            result = ask_pdf("What is the total?", pdf, db=tmp_path / "index.db")

        assert result["answer"] == "42"
        assert result["source"][0]["page"] == 3
        assert "--json" in run.call_args.args[0]

    def test_ask_pdf_rejects_invalid_json(self, tmp_path):
        pdf = tmp_path / "report.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        completed = type("Completed", (), {"returncode": 0, "stdout": "not json", "stderr": ""})()

        with patch("src.table_rag.subprocess.run", return_value=completed):
            with pytest.raises(TableRagError, match="not valid JSON"):
                ask_pdf("What is the total?", pdf)

    def test_missing_executable_is_reported(self, tmp_path):
        pdf = tmp_path / "report.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        with patch("src.table_rag.subprocess.run", side_effect=FileNotFoundError):
            with pytest.raises(TableRagError, match="executable was not found"):
                ask_pdf("What is the total?", pdf)

    def test_audit_writes_json_lines(self, tmp_path):
        log = tmp_path / "table-rag.log"
        write_table_rag_audit({"action": "ask", "answer": "42"}, log_path=log)

        lines = log.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        record = json.loads(lines[0])
        assert record["action"] == "ask"
        assert record["answer"] == "42"
        assert "timestamp" in record
