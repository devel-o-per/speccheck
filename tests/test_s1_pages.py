"""The page judge (S1_JUDGE=pages): page scoring, ORDER pages, the missing safety step, the quote check and the
hand-over to _decide. Invented pages and a fake model only: no AI call, no cache."""
import pytest

from speccheck import s1_compliance as S
from speccheck import s1_pages as P
from speccheck.pdf_reader import Page
from speccheck.schemas import Citation, Requirement, SpecExtraction, SubmittalExtraction


def page(n, text):
    return Page(doc_id="sub.pdf", page=n, text=text, raw_text=text)


def req(param="battery charger output current", op=">=", value=10.0, unit="A", quote="Provide a 10 A battery charger.",
        rid="R1", value_text=None):
    return Requirement(req_id=rid, parameter=param, operator=op, value=value, unit=unit, value_text=value_text,
                       citation=Citation(doc_id="spec.pdf", page=4, quote=quote))


PAGES = [page(1, "Cover letter\nThank you for the opportunity."),
         page(2, "BILL OF MATERIAL\nA12 Battery charger 10 A, float and equalize 1\nB07 Remote annunciator 1"),
         page(3, "Product catalog\nBattery charger available: 6 A or 10 A (option)\nEnclosure: sound attenuated"),
         page(4, "Engine data\nDisplacement 6.7 L\nGovernor electronic isochronous"),
         page(5, "Quotation No. 55\nTotal price 120,000"),
         page(6, "Alternator data\nInsulation class H\nBattery charger output current 10 A (standard)")]
KINDS = {1: "OTHER", 2: "ORDER", 3: "CATALOG", 4: "DATASHEET", 5: "ORDER", 6: "DATASHEET"}
WORDS = {p.page: P._words(p.text) for p in PAGES}


class FakeLLM:
    """Answers by schema; records every prompt; never touches a cache or the network."""

    def __init__(self, answers=()):
        self.answers, self.prompts = list(answers), []

    def extract(self, prompt, schema):
        self.prompts.append((schema.__name__, prompt))
        if schema is P._PageKinds:
            return P._PageKinds(pages=[P._PageKind(page=n, kind=k) for n, k in KINDS.items()] +
                                [P._PageKind(page=99, kind="ORDER")])   # a page not shown: ignored
        if schema is P._PageAnswer:
            return self.answers.pop(0)
        raise AssertionError(f"unexpected schema {schema.__name__}")


def test_number_printed_with_its_unit():
    assert P.number_printed(req(value=1500, unit="kW"), "Standby 1,500 kW at 0.8 pf")
    assert P.number_printed(req(), "charger 10A float")
    assert not P.number_printed(req(), "charger 100 A") and not P.number_printed(req(), "10 Amp hours")


def test_pages_with_the_requirement_words_and_number_rank_first_and_order_pages_are_added_once():
    scores = P.score_pages(req(), PAGES, WORDS)
    assert scores[6] > scores[3] > scores[4] and scores[1] == 0
    nums = P.candidates(scores, KINDS)
    assert nums[0] == 6 and 2 in nums and 5 in nums and 1 not in nums   # quote page 5 is ORDER: added
    assert len(nums) == len(set(nums)) and len(nums) <= P.TOP_PAGES + P.ORDER_PAGES


def test_at_most_three_order_pages_highest_score_first():
    pages = [page(n, f"BILL OF MATERIAL sheet {n}" + (" battery charger" if n == 7 else "")) for n in range(1, 9)]
    kinds = {p.page: "ORDER" for p in pages}
    nums = P.candidates(P.score_pages(req(), pages, {p.page: P._words(p.text) for p in pages}), kinds)
    assert nums[0] == 7 and len(nums) == 1 + P.ORDER_PAGES


def test_long_page_is_trimmed_around_its_best_line():
    text = "\n".join([f"filler line {i} about nothing much" for i in range(300)] + ["Battery charger output 10 A"] +
                     [f"more filler {i}" for i in range(300)])
    out = P.trim(text, P._words("battery charger output current"))
    assert "Battery charger output 10 A" in out and len(out) <= P.PAGE_CHARS + 20 and out.startswith("[...]")


def test_page_kinds_in_batches_of_15_and_unlabelled_pages_are_other():
    pages = [page(n, f"page {n}") for n in range(1, 21)]
    llm = FakeLLM()
    kinds = P.page_kinds(llm, pages, "sub.pdf")
    assert [s for s, _ in llm.prompts] == ["_PageKinds", "_PageKinds"]
    assert kinds[2] == "ORDER" and kinds[20] == "OTHER" and 99 not in kinds


def test_judge_prompt_holds_requirement_spec_sentence_and_marked_pages():
    pr = P.judge_prompt(req(), [PAGES[1], PAGES[5]], KINDS, "Submitted product: model=X")
    assert "REQUIREMENT: R1 | battery charger output current | >= | 10 A" in pr
    assert 'SPEC SENTENCE (spec page 4): "Provide a 10 A battery charger."' in pr
    assert "--- PAGE 2 (ORDER) ---" in pr and "--- PAGE 6 (DATASHEET) ---" in pr


def _spare_pages():
    pages = PAGES + [page(n, f"Spare sheet {n}\nbattery charger mounting bracket") for n in range(7, 12)]
    return pages, {p.page: P._words(p.text) for p in pages}, {**KINDS, **{n: "CATALOG" for n in range(7, 12)}}


def test_missing_twice_stays_missing_after_one_more_look():
    pages, words, kinds = _spare_pages()
    miss = P._PageAnswer(reason="Not on these pages.", judgement="missing")
    llm = FakeLLM([miss, miss.model_copy()])
    ans, shown = P.judge_one(llm, req(), pages, words, kinds, "h")
    assert len(llm.prompts) == 2 and ans.judgement == "missing"   # no review only because words appear elsewhere
    assert len(shown) == len(set(shown)) and set(shown) & set(range(7, 12))   # the second look saw other pages


def test_the_second_look_answer_stands_when_it_finds_the_item():
    pages, words, kinds = _spare_pages()
    found = P._PageAnswer(reason="On the spare sheet.", judgement="unclear", page=7,
                          quote="battery charger mounting bracket")
    llm = FakeLLM([P._PageAnswer(reason="Not here.", judgement="missing"), found])
    ans, _ = P.judge_one(llm, req(), pages, words, kinds, "h")
    assert ans.judgement == "unclear" and ans.page == 7


def test_missing_stands_when_no_other_page_holds_the_words(monkeypatch):
    monkeypatch.setattr(P, "SHOW_ALL", 3)   # a longer submittal: only the matched pages are shown
    r = req(param="seismic certification", op="present", value=None, unit=None,
            quote="Unit shall be seismically certified to IBC 2018.", value_text="IBC 2018")
    llm = FakeLLM([P._PageAnswer(reason="Nothing about seismic.", judgement="missing")])
    ans, shown = P.judge_one(llm, r, PAGES, WORDS, KINDS, "h")
    assert ans.judgement == "missing" and shown == [2, 5] and len(llm.prompts) == 1   # only the ORDER pages shown


def test_no_word_and_no_order_page_means_missing_without_a_call(monkeypatch):
    monkeypatch.setattr(P, "SHOW_ALL", 3)
    r = req(param="seismic certification", op="present", value=None, unit=None,
            quote="Unit shall be seismically certified to IBC 2018.", value_text="IBC 2018")
    llm = FakeLLM()
    ans, shown = P.judge_one(llm, r, PAGES, WORDS, {n: "DATASHEET" for n in KINDS}, "h")
    assert ans.judgement == "missing" and shown == [] and llm.prompts == []


def test_hand_over_complies_goes_through_decide_and_numeric_check():
    ans = P._PageAnswer(reason="The order lists a 10 A charger.", judgement="complies", page=2,
                        quote="A12 Battery charger 10 A, float and equalize 1", product_value=10, product_unit="A")
    fact, m = P.hand_over(req(), ans, "sub.pdf", PAGES, [2, 6], 0)
    assert m.fact_ids == [0] and fact.parameter == "battery charger output current"
    f = S._decide(req(), m, [fact], [Page(doc_id="spec.pdf", page=4, text="Provide a 10 A battery charger.",
                                          raw_text="Provide a 10 A battery charger.")], PAGES)
    assert f.verdict == "complies" and "numeric check by code" in f.gate.reasons


def test_wrong_page_is_corrected_from_the_pages_the_judge_saw_and_a_made_up_quote_goes_to_review():
    spec_pages = [Page(doc_id="spec.pdf", page=4, text="Provide a 10 A battery charger.",
                       raw_text="Provide a 10 A battery charger.")]
    ans = P._PageAnswer(reason="10 A standard.", judgement="complies", page=3,
                        quote="Battery charger output current 10 A (standard)", product_value=10, product_unit="A")
    fact, m = P.hand_over(req(), ans, "sub.pdf", PAGES, [3, 6], 0)
    assert fact.citation.page == 6
    bad = ans.model_copy(update={"quote": "Battery charger 25 A heavy duty", "product_value": 25})
    fact2, m2 = P.hand_over(req(), bad, "sub.pdf", PAGES, [3, 6], 0)
    assert S._decide(req(), m2, [fact2], spec_pages, PAGES).verdict == "needs_review"


def test_missing_and_unclear_without_quote_hand_over_no_fact():
    for j in ("missing", "unclear"):
        fact, m = P.hand_over(req(), P._PageAnswer(reason="x", judgement=j), "sub.pdf", PAGES, [2], 0)
        assert fact is None and m.fact_ids == [] and m.judgement == j


def _run_pair(monkeypatch, judge_on: bool):
    spec_pg = [Page(doc_id="spec.pdf", page=4, text="Provide a 10 A battery charger.",
                    raw_text="Provide a 10 A battery charger.")]
    monkeypatch.setattr(S, "read_pdf", lambda p: spec_pg if "spec" in str(p) else PAGES)
    monkeypatch.setattr(S, "_load", lambda p, *a, **k: spec_pg if "spec" in str(p) else PAGES)
    if judge_on:
        monkeypatch.setenv("S1_JUDGE", "pages")
    else:
        monkeypatch.delenv("S1_JUDGE", raising=False)
    asked = []

    class Fake(FakeLLM):
        meta = S.LLM().meta

        def extract(self, prompt, schema):
            asked.append(schema.__name__)
            if schema is SpecExtraction:
                return SpecExtraction(equipment_type="generator", spec_style="US",
                                      requirements=[] if "SECOND LOOK" in prompt else [req()])
            if schema is SubmittalExtraction:
                return SubmittalExtraction(equipment_type="generator", facts=[])
            if schema is S._MatchPlan:
                return S._MatchPlan(matches=[])
            return super().extract(prompt, schema)
    llm = Fake([P._PageAnswer(reason="The order lists a 10 A charger.", judgement="complies", page=2,
                              quote="A12 Battery charger 10 A, float and equalize 1", product_value=10,
                              product_unit="A")])
    return S.check_submittal("spec.pdf", "sub.pdf", "X-1", llm), asked


def test_check_submittal_with_the_switch_off_never_asks_the_page_judge(monkeypatch):
    rep, asked = _run_pair(monkeypatch, judge_on=False)
    assert "_PageAnswer" not in asked and "_PageKinds" not in asked and "_MatchPlan" in asked


def test_check_submittal_with_the_page_judge_hands_its_answer_to_the_existing_rules(monkeypatch):
    rep, asked = _run_pair(monkeypatch, judge_on=True)
    assert "_MatchPlan" not in asked and asked.count("_PageAnswer") == 1
    f = next(x for x in rep.findings if x.requirement.parameter == "battery charger output current")
    assert f.verdict == "complies" and f.product_fact.citation.page == 2 and f.gate.citations_verified
