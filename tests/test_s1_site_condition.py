"""Site-condition guard: an ambient / altitude check may only use a value from a line that names the requirement's
item. Real lines from submittals; no AI calls."""
from speccheck.s1_compliance import _site_item_not_named
from speccheck.schemas import Citation, ProductFact, Requirement


def _req(param, value=105.0, unit="degrees F"):
    return Requirement(req_id="R1", parameter=param, operator="<=", value=value, unit=unit,
                       citation=Citation(doc_id="spec.pdf", page=1, quote="x"))


def _fact(quote, param="ambient"):
    return ProductFact(parameter=param, value_text=quote, citation=Citation(doc_id="sub.pdf", page=2, quote=quote))


RISE_BASIS = "Generator temperature rise is based on a 40° C ambient per NEMA MG1-32."      # a catalog sheet
RADIATOR_BOM = "E074-2 Engine Cooling-Radiator, 50C Ambient"                               # a bill-of-material line


def test_a_line_about_another_item_does_not_fire_the_site_check():
    """The radiator's ambient rating is not proved by the alternator's temperature-rise basis."""
    assert _site_item_not_named(_req("radiator sizing ambient temperature"), [_fact(RISE_BASIS)]) == "radiator"


def test_a_line_naming_the_item_fires_the_site_check():
    assert _site_item_not_named(_req("radiator sizing ambient temperature"), [_fact(RADIATOR_BOM)]) is None


def test_another_name_for_the_item_counts():
    assert _site_item_not_named(_req("cooling system ambient rating"), [_fact(RADIATOR_BOM)]) is None


def test_a_requirement_about_the_whole_unit_names_no_item_and_is_not_blocked():
    for param in ("ambient temperature", "maximum ambient temperature", "generator set altitude",
                  "site elevation above sea level"):
        assert _site_item_not_named(_req(param), [_fact(RISE_BASIS)]) is None, param
