"""
Project Helix synthetic data files: verify planted details are present and
extractable (Rule 7), only fictional company names appear, and the shared
sub-supplier is exactly Bharatiya-Controls in the two submittal documents.
"""
import re
from pathlib import Path

import pytest

DATA = Path(__file__).parent.parent / "data" / "helix"

# file -> exact strings the fact-extraction engine must be able to find (Rule 7)
PLANTED = {
    "submittal_B_hvac.txt": [
        "Bharatiya-Controls",
        "projects@bharatclimate.invalid",
    ],
    "submittal_D_bms.txt": [
        "Bharatiya-Controls",
        "bms@luminatech.invalid",
    ],
    "quote_A_lifts.txt": [
        "INR 8,50,00,000",
        "Delivery date: 15 March 2027",
        "Payment terms: Net-30 from invoice date",
        "90 days from date of quotation",
        "Indus-Pumps",
    ],
    "quote_E_electrical.txt": [
        "INR 14,80,00,000",
        "Delivery date: 1 April 2027",
        "Prices are subject to revision if copper prices move by more than 8%",
        "National-Coatings",
    ],
    "warranty_C_genset.txt": [
        "Warranty period: 24 months from date of commissioning",
        "Delivery to site: 15 December 2026",
        "stored for more than 6 months after delivery to site",
        "30 days before the 6-month storage limit is reached",
    ],
    "email_F_reply.txt": [
        "contracts@nexuscivil.invalid",
        "delayed by approximately 3 weeks from the programme dates",
        "APPROVED",
    ],
}

SUB_SUPPLIERS = {"Bharatiya-Controls", "Indus-Pumps", "National-Coatings", "Rajputana-Steel"}


def test_exactly_the_six_files_exist():
    assert sorted(p.name for p in DATA.iterdir()) == sorted(PLANTED)


@pytest.mark.parametrize("name", PLANTED)
def test_planted_details_are_extractable(name):
    text = (DATA / name).read_text(encoding="utf-8")
    for phrase in PLANTED[name]:
        assert phrase in text, f"'{phrase}' not found in {name}"


def test_no_real_domains_only_invalid():
    for name in PLANTED:
        for domain in re.findall(r"@([\w.-]+\w)", (DATA / name).read_text(encoding="utf-8")):
            assert domain.endswith(".invalid"), f"real domain {domain!r} in {name}"


def test_bharatiya_controls_is_the_only_shared_sub_supplier():
    users: dict = {}
    pat = "|".join(re.escape(s) for s in SUB_SUPPLIERS)
    for name in PLANTED:
        for sub in set(re.findall(pat, (DATA / name).read_text(encoding="utf-8"))):
            users.setdefault(sub, set()).add(name)
    shared = {sub: files for sub, files in users.items() if len(files) > 1}
    assert shared == {
        "Bharatiya-Controls": {"submittal_B_hvac.txt", "submittal_D_bms.txt"}
    }


def test_no_obsolete_project_alpha_references():
    for name in PLANTED:
        text = (DATA / name).read_text(encoding="utf-8")
        assert "Project Alpha" not in text
        assert "project_alpha" not in text
