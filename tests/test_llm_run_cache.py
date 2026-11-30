"""LLM_FRESH=1 + LLM_RUN_CACHE=<folder>: a fresh run that was interrupted resumes without paying twice,
and still never reads the old saved answers (Mon Nov 30: the laptop slept during a fresh dev run)."""
import importlib
import threading

from pydantic import BaseModel


class _Form(BaseModel):
    x: int


def _llm(monkeypatch, tmp_path, run_cache: bool):
    monkeypatch.setenv("LLM_FRESH", "1")
    if run_cache:
        monkeypatch.setenv("LLM_RUN_CACHE", str(tmp_path / "run"))
    else:
        monkeypatch.delenv("LLM_RUN_CACHE", raising=False)
    monkeypatch.setenv("LLM_SHARED_CACHE_DIR", str(tmp_path / "shared"))
    import speccheck.llm as L
    L = importlib.reload(L)
    llm = L.LLM.__new__(L.LLM)
    llm._lock = threading.Lock()
    calls = []
    llm._call = lambda p, s: calls.append(p) or '{"x": 7}'
    return L, llm, calls


def test_fresh_run_cache_resumes_and_ignores_old_answers(monkeypatch, tmp_path):
    (tmp_path / "shared").mkdir()
    L, llm, calls = _llm(monkeypatch, tmp_path, run_cache=True)
    key = llm._cache_key("q", _Form)
    (tmp_path / "shared" / f"{key}.json").write_text('{"x": 1}', encoding="utf-8")   # an OLD saved answer
    assert llm.extract("q", _Form).x == 7 and len(calls) == 1      # old answer not used: the AI was asked
    assert llm.extract("q", _Form).x == 7 and len(calls) == 1      # resumed from the run's own folder
    assert (tmp_path / "run" / f"{key}.json").exists()


def test_plain_fresh_run_saves_nothing(monkeypatch, tmp_path):
    L, llm, calls = _llm(monkeypatch, tmp_path, run_cache=False)
    llm.extract("q", _Form)
    llm.extract("q", _Form)
    assert len(calls) == 2 and not L.USE_CACHE
    monkeypatch.delenv("LLM_FRESH")
    importlib.reload(L)
