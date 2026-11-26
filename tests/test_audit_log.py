"""Tests for speccheck/audit_log.py (Person B). Run: pytest -q tests/test_audit_log.py"""
import json
import threading

from speccheck.audit_log import log_call, read_log, summarize_output
from speccheck.schemas import (Citation, ComplianceReport, Finding, GateResult,
                               Requirement, RunMeta)


def _report():
    req = Requirement(req_id="R1", parameter="rated frequency", operator="==", value=60, unit="Hz",
                      citation=Citation(doc_id="spec.pdf", page=4, quote="60Hz", verified=True))
    f = Finding(requirement=req, verdict="complies", explanation="ok",
                gate=GateResult(citations_verified=True, confidence=0.9, passed=True))
    return ComplianceReport(spec_doc="spec.pdf", submittal_doc="sheet.pdf", model_number="C60D6C",
                            findings=[f], counts={"complies": 1, "citations_blocked": 0})


def test_writes_one_line_per_call(tmp_path):
    log = tmp_path / "audit.jsonl"
    log_call("check_submittal", {"spec_path": "a.pdf"}, _report(), seconds=1.234, path=log)
    log_call("level_bids", {"bid_paths": ["x.pdf"]}, [], seconds=0.5, path=log)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["tool"] == "check_submittal" and first["status"] == "ok"
    assert first["seconds"] == 1.23
    assert first["output"]["type"] == "ComplianceReport"
    assert first["output"]["findings"] == 1
    assert first["output"]["counts"]["complies"] == 1


def test_secrets_hidden_and_long_text_shortened(tmp_path):
    log = tmp_path / "audit.jsonl"
    e = log_call("t", {"api_key": "abc123", "note": "x" * 1000}, None, path=log)
    assert e["inputs"]["api_key"] == "***"
    assert len(e["inputs"]["note"]) < 400
    assert "abc123" not in log.read_text(encoding="utf-8")


def test_error_entry(tmp_path):
    log = tmp_path / "audit.jsonl"
    e = log_call("check_submittal", {"spec_path": "missing.pdf"}, error=FileNotFoundError("missing.pdf"), path=log)
    assert e["status"] == "error" and e["output"] is None
    assert e["error"].startswith("FileNotFoundError")


def test_meta_fills_model_tokens_cost(tmp_path):
    meta = RunMeta(model="gemini-flash-lite", llm_calls=3, input_tokens=1000, output_tokens=200,
                   cost_usd=0.01, seconds=12.0)
    e = log_call("review_package", {}, {"package_name": "vregen", "bids": []}, meta=meta,
                 path=tmp_path / "a.jsonl")
    assert e["model"] == "gemini-flash-lite" and e["llm_calls"] == 3
    assert e["input_tokens"] == 1000 and e["cost_usd"] == 0.01 and e["seconds"] == 12.0
    assert e["output"]["type"] == "PackageReport"


def test_read_log_skips_broken_lines(tmp_path):
    log = tmp_path / "audit.jsonl"
    log_call("a", {}, None, path=log)
    with open(log, "a", encoding="utf-8") as f:
        f.write("{broken line\n")
    log_call("b", {}, None, path=log)
    entries = read_log(log)
    assert [e["tool"] for e in entries] == ["a", "b"]
    assert [e["tool"] for e in read_log(log, last=1)] == ["b"]


def test_env_path_and_unwritable_path(tmp_path, monkeypatch):
    target = tmp_path / "sub" / "env.jsonl"
    monkeypatch.setenv("AUDIT_LOG_PATH", str(target))
    log_call("a", {}, None)
    assert target.exists()
    # a folder where the file should be: logging must not crash the tool
    bad = tmp_path / "is_a_folder"
    bad.mkdir()
    log_call("a", {}, None, path=bad)


def test_parallel_calls_keep_lines_whole(tmp_path):
    log = tmp_path / "audit.jsonl"
    threads = [threading.Thread(target=log_call, args=("t", {"i": i}, {"k": i}), kwargs={"path": log})
               for i in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(read_log(log)) == 40


def test_summarize_list_of_bids():
    s = summarize_output([{"vendor": "Vendor A (synthetic)"}, {"vendor": "Vendor B (synthetic)"}])
    assert s["items"] == 2 and s["vendors"] == ["Vendor A (synthetic)", "Vendor B (synthetic)"]
