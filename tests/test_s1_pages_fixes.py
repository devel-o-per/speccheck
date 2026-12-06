"""Page judge: the page text it reads (table rows, hyphen breaks, run-together words), which pages it is shown
(short submittals whole, abbreviations, plurals, unit families, the model's page pick), the evidence check on
'complies', the three-read switch and the rules that are off in page mode. Invented pages and a fake model only."""
import pytest

from speccheck import s1_compliance as S
from speccheck import s1_evidence as E
from speccheck import s1_pages as P
from speccheck.pdf_reader import Page, is_table_page, run_together
from speccheck.schemas import Citation, Finding, GateResult, ProductFact, Requirement


def page(n, text, **kw):
    return Page(doc_id="sub.pdf", page=n, text=text, raw_text=kw.pop("raw", text), **kw)


def req(param, op="present", value=None, unit=None, text=None, quote="x", rid="R1"):
    return Requirement(req_id=rid, parameter=param, operator=op, value=value, unit=unit, value_text=text,
                       citation=Citation(doc_id="spec.pdf", page=2, quote=quote))


class FakeLLM:
    def __init__(self, answers=(), picks=()):
        self.answers, self.picks, self.prompts = list(answers), list(picks), []

    def extract(self, prompt, schema):
        self.prompts.append((schema.__name__, prompt))
        if schema is P._PageAnswer:
            return self.answers.pop(0)
        if schema is P._PagePick:
            return P._PagePick(pages=self.picks.pop(0))
        raise AssertionError(schema.__name__)


def answer(j="complies", page=None, quote=None, **kw):
    return P._PageAnswer(reason="r", judgement=j, page=page, quote=quote, **kw)


# --- the page text the judge reads ---------------------------------------------------------------------------------
def _table_page():
    rows = [("Voltage regulation, no load to full load", "± 0.5%"), ("Random voltage variation", "± 0.5%"),
            ("Frequency regulation", "Isochronous"), ("Random frequency variation", "± 0.25%"),
            ("Insulation system", "Class H"), ("Exciter type", "PMG")]
    words, top = [], 60.0
    for label, value in rows:
        x = 93.0
        for w in label.split():
            words.append((w, x, x + 6 * len(w), top))
            x += 6 * len(w) + 4
        x = 309.0
        for w in value.split():
            words.append((w, x, x + 6 * len(w), top))
            x += 6 * len(w) + 4
        top += 14
    split = "\n".join([l for l, _ in rows] + [v for _, v in rows])          # what the column reader printed
    raw = "\n".join(f"{l} {v}" for l, v in rows)                              # rows whole, as printed
    return page(2, split, raw=raw, column_text=split, words=words, size=(612.0, 792.0))


def test_a_label_value_table_split_into_two_columns_is_read_row_by_row():
    p = _table_page()
    assert is_table_page(p)
    view = P.judge_view([p])[0]
    assert "Voltage regulation, no load to full load ± 0.5%" in view.text and view.raw_text == p.raw_text
    prose = page(3, "a b", column_text="a b", words=[("Left", 72, 290, 60), ("column", 72, 290, 74),
                                                     ("Right", 300, 540, 60), ("column", 300, 540, 74)],
                 size=(612.0, 792.0))
    assert not is_table_page(prose)   # columns side by side with a narrow gutter are real columns


def test_hyphen_breaks_are_joined_and_run_together_words_are_split():
    assert P.join_hyphens("shall be pad-\nmounted and loop-\nfeed; 300-\n500 kVA") == \
        "shall be pad-mounted and loop-feed; 300-\n500 kVA"
    assert P.split_camel("14 OneInchUpperFillValve 15 PowerCommand kVA") == "14 One Inch Upper Fill Valve 15 PowerCommand kVA"
    assert len(run_together("Overalltransformercabinetdimensionsshallnotexceed QuotedImpedanceVoltage(IZ) "
                            "https://www.example.com/download/document/0612CT0101/ (cid:54)(cid:68)(cid:79)")) == 2


def test_the_judge_sees_the_whole_spec_sentence():
    spec = [Page(doc_id="spec.pdf", page=2, text="Transformers shall be loop-\nfeed with two bushings. Next.",
                 raw_text="")]
    r = req("feed arrangement", text="loop", quote="Transformers shall be loop-")
    assert P.spec_text(r, P.spec_view(spec)) == "Transformers shall be loop-feed with two bushings."


# --- pages shown ---------------------------------------------------------------------------------------------------
def test_key_words_keep_short_abbreviations_singular_plurals_and_unit_families():
    w = P._words("Tap Changer, 95 kV BIL, Rating: Up to 10 MVA, IP 42, batteries")
    assert {"tap", "bil", "ip", "mva", "battery", "#apparent_kva", "#voltage_v"} <= w
    assert "tap" in P._words("five taps") and "#apparent_kva" in P._words("Capacity KVA 750 KVA")
    assert "no" not in P._words("NO REMOTE ANNUNCIATOR") and "#current_a" not in P._words("a battery")


def test_a_short_submittal_is_shown_whole_and_missing_stands_after_one_call():
    pages = [page(n, f"sheet {n}") for n in range(1, 8)]
    llm = FakeLLM([answer("missing")])
    ans, shown = P.judge_one(llm, req("seismic certification"), pages, {p.page: P._words(p.text) for p in pages},
                             {}, "h", P.page_list(pages, {}), "Seismic certified.")
    assert ans.judgement == "missing" and shown == list(range(1, 8)) and len(llm.prompts) == 1
    assert "PAGES SHOWN: all pages of the submittal." in llm.prompts[0][1]


def _long():
    pages = [page(n, f"Sheet {n}\nGeneral arrangement") for n in range(1, 13)]
    pages[8] = page(9, "Accessories\nSeismic certification to IBC 2018")
    return pages, {p.page: P._words(p.text) for p in pages}


def test_the_model_picks_pages_when_few_pages_name_the_item():
    pages, words = _long()
    llm = FakeLLM([answer("complies", 9, "Seismic certification to IBC 2018")], picks=[[9, 99, 9]])
    r = req("seismic certification", text="IBC 2018")
    ans, shown = P.judge_one(llm, r, pages, words, {}, "h", P.page_list(pages, {}), "Seismic certified.")
    assert [s for s, _ in llm.prompts] == ["_PagePick", "_PageAnswer"] and 9 in shown and 99 not in shown
    assert "PAGES SHOWN: " in llm.prompts[1][1] and "of the submittal's 12 pages" in llm.prompts[1][1]


def test_missing_on_part_of_a_long_submittal_asks_the_page_pick_then_looks_again():
    pages, words = _long()
    for n in (2, 3):   # two pages name the item: no pick before the first look
        pages[n - 1] = page(n, "Seismic certification: see accessories")
    pages[8] = page(9, "Accessories\nBracing kit per IBC 2018")   # found only by the model's page pick
    words = {p.page: P._words(p.text) for p in pages}
    llm = FakeLLM([answer("missing"), answer("unclear", 9, "Bracing kit per IBC 2018")], picks=[[9]])
    ans, shown = P.judge_one(llm, req("seismic certification"), pages, words, {}, "h", P.page_list(pages, {}), "s")
    assert [s for s, _ in llm.prompts] == ["_PageAnswer", "_PagePick", "_PageAnswer"] and ans.page == 9
    assert len(shown) == len(set(shown))


# --- evidence check on 'complies' -----------------------------------------------------------------------------------
def test_a_complies_quote_must_state_the_value():
    rv = req("random frequency variation", "<=", 0.25, "%")
    gap = P.evidence_gap(rv, answer(quote="Random frequency variation"), None)
    assert gap == "the quote prints no number"
    assert P.evidence_gap(rv, answer(quote="Random frequency variation ± 0.25%"), None) is None
    rp = req("primary voltage", "==", 14400, "V")
    assert P.evidence_gap(rp, answer(quote="14400 125"), None) is None              # the required number is printed
    rk = req("kVA rating", ">=", 750, "kVA")
    assert P.evidence_gap(rk, answer(quote="Weight 1250 lb", product_value=800), None) is not None
    assert P.evidence_gap(req("phases", "==", 3), answer(quote="Three-phase pad-mounted"), None) is None


def test_a_feature_complies_names_the_item_or_prints_the_value():
    assert P.evidence_gap(req("integral exhaust system"), answer(quote="Enclosure-Aluminum, w/Exh System"), None) is None
    assert P.evidence_gap(req("compliance standard", text="UL 2200"), answer(quote="UL2200 Listing"), None) is None
    assert P.evidence_gap(req("bus material", text="aluminium"), answer(quote="Tin Plated Aluminum bus"), None) is None
    assert P.evidence_gap(req("engine cooling system", text="cooling system"),
                          answer(quote="Radiator or heat exchanger"), None) is not None
    pg = page(4, "Insulation system\nClass H, 125 C rise")   # the row label is on the line above the quote
    assert P.evidence_gap(req("insulation system class", text="H"), answer(page=4, quote="Class H, 125 C rise"), pg) is None


def test_check_evidence_turns_an_unbacked_complies_into_unclear_and_drops_its_numbers():
    r = req("rated power", ">=", 600, "kW")
    out = P.check_evidence(r, answer(page=1, quote="Nameplate Rating Standby", product_value=600, product_unit="kW"), {})
    assert out.judgement == "unclear" and out.product_value is None and "does not state the value" in out.reason
    keep = answer("deviates", 1, "Nameplate Rating Standby")
    assert P.check_evidence(r, keep, {}) is keep


# --- three reads (switch, off by default) ---------------------------------------------------------------------------
def test_three_reads_unanimous_or_review(monkeypatch):
    pages = [page(1, "Battery charger 10 A")]
    r = req("battery charger", ">=", 10, "A")
    assert P.reads() == 1
    monkeypatch.setenv("S1_JUDGE_READS", "3")
    llm = FakeLLM([answer("complies", 1, "Battery charger 10 A")] * 3)
    ans, _ = P.judge_one(llm, r, pages, {1: P._words(pages[0].text)}, {}, "h")
    assert ans.judgement == "complies" and len(llm.prompts) == 3
    assert len({p for _, p in llm.prompts}) == 3   # three different prompts: three separate saved answers
    llm = FakeLLM([answer("complies", 1, "Battery charger 10 A"), answer("missing"), answer("complies", 1, "x")])
    ans, _ = P.judge_one(llm, r, pages, {1: P._words(pages[0].text)}, {}, "h")
    assert ans.judgement == "unclear" and ans.quote == "Battery charger 10 A" and "disagree" in ans.reason


# --- rules that are off in page mode --------------------------------------------------------------------------------
def _finding(r, verdict="needs_review", conf=0.4):
    return Finding(requirement=r, product_fact=None, verdict=verdict, explanation="AI note",
                   gate=GateResult(citations_verified=True, confidence=conf, passed=verdict != "needs_review",
                                   reasons=["text requirement judged by AI"]))


def test_order_page_and_ai_complies_guard_are_off_in_page_mode(monkeypatch):
    pages = [page(1, "BILL OF MATERIAL (selected options)\nX-SH Shunt trip, main breaker")]
    r = req("main breaker shunt trip")
    called = []
    monkeypatch.setattr(E, "order_page", lambda req, f, lines: called.append("order_page") or f)
    monkeypatch.setattr(E, "ai_complies_guard", lambda req, f, facts: called.append("guard") or f)
    monkeypatch.setattr(E, "stated_term", lambda req, f, related, lines: f)
    args = (r, _finding(r), [], [], pages, E.Lines(pages), [])
    monkeypatch.delenv("S1_JUDGE", raising=False)
    E.apply_evidence_rules(*args)
    assert called == ["guard", "order_page"]
    called.clear()
    monkeypatch.setenv("S1_JUDGE", "pages")
    E.apply_evidence_rules(*args)
    assert called == []
