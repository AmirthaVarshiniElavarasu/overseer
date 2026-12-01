"""P2: the six synthetic Project Alpha files carry their planted details."""
import re
from pathlib import Path

import pdfplumber
import pytest

from scripts.make_project_alpha import build

DATA = Path(__file__).parent.parent / "data" / "project_alpha"

# file -> exact quotes later extractors must be able to find (Rule 7: one line each)
PLANTED = {
    "submittal_B_switchgear.pdf": [
        "TEST-VENDOR-B", "Circuit breaker manufacturer: TEST-SUB-A",
    ],
    "submittal_D_transformer.pdf": [
        "TEST-VENDOR-D", "Transformer core is wound by TEST-SUB-A",
    ],
    "quote_A_cable.pdf": [
        "TEST-VENDOR-A", "Delivery date: 1 June 2027", "Payment terms: net-30",
    ],
    "quote_E_genset.pdf": [
        "TEST-VENDOR-E", "Delivery date: 15 May 2027",
        "Prices may be revised after receipt of purchase order",
    ],
    "warranty_C_generator.pdf": [
        "TEST-VENDOR-C", "Warranty period: 24 months from the date of energization",
        "Delivery to site: 15 December 2026",
        "stored for more than 6 months after delivery",
        "at least 30 days before the 6-month storage limit",
    ],
    "email_F_reply.txt": [
        "TEST-VENDOR-F", "Shipment delayed 3 weeks", "APPROVED",
    ],
}


def text_of(path):
    if path.suffix == ".txt":
        return path.read_text()
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() for page in pdf.pages)


def test_exactly_the_six_files_exist():
    assert sorted(p.name for p in DATA.iterdir()) == sorted(PLANTED)


@pytest.mark.parametrize("name", PLANTED)
def test_planted_details_are_extractable(name):
    text = text_of(DATA / name)
    for quote in PLANTED[name]:
        assert quote in text, quote


def test_only_synthetic_names():
    for name in PLANTED:
        text = text_of(DATA / name)
        for found in re.findall(r"TEST-(?:VENDOR|SUB)-\w+", text):
            assert re.fullmatch(r"TEST-VENDOR-[A-F]|TEST-SUB-[A-D]", found), found
        for domain in re.findall(r"@([\w.-]+\w)", text):
            assert domain.endswith(".invalid"), domain


def test_test_sub_a_is_the_only_shared_sub_supplier():
    users = {}
    for name in PLANTED:
        for sub in set(re.findall(r"TEST-SUB-[A-D]", text_of(DATA / name))):
            users.setdefault(sub, set()).add(name)
    shared = {sub: files for sub, files in users.items() if len(files) > 1}
    assert shared == {
        "TEST-SUB-A": {"submittal_B_switchgear.pdf", "submittal_D_transformer.pdf"}
    }


def test_regeneration_is_byte_identical(tmp_path):
    build(tmp_path)
    for name in PLANTED:
        assert (tmp_path / name).read_bytes() == (DATA / name).read_bytes(), name
