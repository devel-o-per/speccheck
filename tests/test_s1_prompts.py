"""The S1 prompt texts and the recall windows: fixed wording, invented examples only, no AI calls."""
import re

import pytest

from speccheck import s1_compliance as S
from speccheck.pdf_reader import Page
from speccheck.schemas import Citation, Requirement

# real makers and dev model codes: no prompt example may name one (examples are invented)
REAL = re.compile(r"cummins|kohler|caterpillar|\bcat\b|generac|bobcat|eaton|cooper|siemens|\babb\b|ermco|prolec|"
                  r"\bmtu\b|c60d6|dqfac|dqca|dfek|c150n6|c2250|d200|d500|600reoz|\bP\d\d-\d\d\b", re.I)
PROMPTS = {"spec": S.SPEC_INSTRUCTIONS, "submittal (no model)": S._model_instructions(None),
           "submittal (model)": S._model_instructions("MODEL-A"), "match": S.MATCH_INSTRUCTIONS,
           "second look": S.SECOND_LOOK, "recall": S.RECALL_NOTE, "model list": S.MODEL_LIST_INSTRUCTIONS}


@pytest.mark.parametrize("name", sorted(PROMPTS))
def test_prompt_examples_name_no_real_vendor_model_or_row(name):
    assert not REAL.search(PROMPTS[name]), (name, REAL.search(PROMPTS[name]).group(0))


def test_how_to_judge_block_is_in_the_verdict_prompt_with_its_three_steps_and_reasons():
    m = S.MATCH_INSTRUCTIONS
    assert "HOW TO JUDGE ONE REQUIREMENT AGAINST THE SUBMITTAL" in m
    for step in ("Step 1 - Is the requirement's item mentioned anywhere", "Step 2 - Is there ONE clear statement",
                 "Step 3 - Does the clear statement meet the requirement?"):
        assert step in m
    for letter in "abcdef":
        assert f"({letter}) " in m
    # the block's words map onto the answer schema the code reads
    assert "NEEDS_REVIEW = unclear" in m and "MISSING = missing" in m
    assert set(re.findall(r"judgement: must agree with your reason\. (\w+)", m)) == {"complies"}
    # the earlier rules stay (code guards depend on them)
    assert "only offered as an option" in m and "Use \"missing\" only when NO fact is about the requirement" in m


def test_how_to_judge_comes_after_the_rules_and_before_the_product_facts():
    """The block is fixed text in the instructions: every match prompt carries it, and the requirements and facts
    follow it (one prompt shape for all documents)."""
    assert S.MATCH_INSTRUCTIONS.index("Rules:") < S.MATCH_INSTRUCTIONS.index("HOW TO JUDGE")
    assert S.MATCH_INSTRUCTIONS.rstrip().endswith('e.g. "(c) fuse type not stated").')


def test_recall_note_keeps_standards_listings_and_features():
    assert "standard, a listing or certification" in S.RECALL_NOTE and "required feature" in S.RECALL_NOTE


def _missed(n, page_every=5, length=120):
    return [(1 + i // page_every, f"S{i:03d} " + "x" * (length - 5) + ".") for i in range(n)]


@pytest.mark.parametrize("n", [1, 7, 40, 160])
def test_recall_windows_are_small_keep_every_sentence_once_in_page_order(n):
    missed = _missed(n)
    windows = S.recall_windows(missed, max_chars=1000)
    sent = [s for w in windows for p in w for s in p.text.split("\n")]
    assert sent == [s for _, s in missed]                       # every sentence once, in order
    assert all(sum(len(p.text) for p in w) <= 1000 for w in windows)
    pages = [(p.page, s) for w in windows for p in w for s in p.text.split("\n")]
    assert pages == missed                                      # each sentence keeps its real page number


def test_one_long_sentence_still_gets_its_own_window():
    windows = S.recall_windows([(3, "y" * 3000)], max_chars=1000)
    assert len(windows) == 1 and windows[0][0].page == 3


def test_recall_windows_are_smaller_than_the_first_read_chunks():
    """160 sentences of 120 characters: the first read's 6,000-character chunks would make 4 prompts; the second look
    makes about 8 at the default window, so each prompt holds half as many sentences."""
    assert len(S.recall_windows(_missed(160))) >= 2 * len(S.chunk_pages(S._sentence_pages(_missed(160)), 6000))


def test_recall_counts_per_document():
    text = ("The generator shall be listed to UL 2200. The enclosure shall be weatherproof. "
            "The contractor shall submit shop drawings. Contacts shall be mechanically held.")
    pages = [Page(doc_id="spec.pdf", page=1, text=text, raw_text=text)]

    def req(q):
        return Requirement(req_id="R", parameter="p", operator="present", value_text="v",
                           citation=Citation(doc_id="spec.pdf", page=1, quote=q))
    first = [req("The generator shall be listed to UL 2200.")]
    final = first + [req("Contacts shall be mechanically held.")]
    rc = S.recall_counts(pages, first, final)
    assert rc == {"sentences": 3, "first_read": 1, "after_second_look": 2}   # the contractor duty is not counted
