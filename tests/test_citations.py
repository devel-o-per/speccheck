"""Citation checker tests on the real VRE spec (data/specs/spec_generator_us_vre.pdf)."""
from pathlib import Path

import pytest

from speccheck.citations import check_quote
from speccheck.pdf_reader import read_pdf

PDF = Path("data/specs/spec_generator_us_vre.pdf")
pytestmark = pytest.mark.skipif(not PDF.exists(), reason="VRE spec not in data/specs")


@pytest.fixture(scope="module")
def pages():
    return read_pdf(PDF)


@pytest.mark.parametrize("quote,page,expected", [
    ("5. 60kW, 208/120V, 3-phase, 4-wire, 60Hz.", 4, "exact"),
    ("conform to NEMA MG 1 specification", 6, "exact"),          # line break inside the phrase
    ("conform to NEMA MG1 specification", 6, "nospace"),         # glued words
    ("Minimum: 0 degrees F. Maximum: 100 degrees F.", 3, "fragments"),
    ("Standards: UL 2200.", 6, "relocated"),                     # wrong page -> corrected to 4
    ("conform to NEMA MG 1 spesification", 6, "fuzzy"),          # small typo
    ("5. 75kW, 208/120V, 3-phase, 4-wire, 60Hz.", 4, "blocked"), # changed number never passes
    ("Generator shall be rated 75 kW prime power", 4, "blocked"),# invented
])
def test_check_quote(pages, quote, page, expected):
    assert check_quote(quote, page, pages).method == expected


CUMMINS = Path("data/submittals/ds_generator_cummins_c60d6c_60hz.pdf")


@pytest.mark.skipif(not CUMMINS.exists(), reason="Cummins C60D6C sheet not in data/submittals")
@pytest.mark.parametrize("quote,page,expected", [
    # two-column page: sentence continues in the left column under other text
    ("Suitable for operation in ambienet temperatures from -40°C to +70°C and altitudes to 13,000 feet", 3, "exact"),
    ("The generator set is available Listed to UL 2200, Stationary Engine Generator Assemblies.", 5, "exact"),
    # label column printed in front of the text
    ("The generator set is certified to International Building Code (IBC) 2012.", 5, "words"),
    # table header above values
    ("3-phase 120/208 120/240 277/480 347/600 127/220", 2, "words"),
    # invented value never passes
    ("The generator set is certified to International Building Code (IBC) 2018.", 5, "blocked"),
])
def test_two_column_datasheet(quote, page, expected):
    assert check_quote(quote, page, read_pdf(CUMMINS)).method == expected


def test_relocated_page_is_corrected(pages):
    assert check_quote("Standards: UL 2200.", 6, pages).page == 4