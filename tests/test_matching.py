import pytest
from conftest import make_po, make_shipment

from erptmsbridge.matching import match_shipments, normalize_po_number, within_one_edit


@pytest.mark.parametrize("raw", ["PO-10001", "po10001", "PO 10001", "PO#10001", "10001", "PO-010001", "P.O. 10001", " po-10001 "])
def test_normalize_po_number_variants(raw):
    assert normalize_po_number(raw) == "10001"


def test_normalize_handles_empty_values():
    assert normalize_po_number(None) is None and normalize_po_number("  ") is None


@pytest.mark.parametrize("a, b, expected", [("10001", "10001", True), ("10001", "10011", True), ("10001", "1001", True),
                                             ("10001", "100011", True), ("10001", "10110", False), ("10001", "101", False)])
def test_within_one_edit(a, b, expected):
    assert within_one_edit(a, b) is expected


def one(pos, shipment, cfg, **kwargs):
    return match_shipments(pos, [shipment], cfg, **kwargs)[0]


def test_exact_match(cfg):
    m = one([make_po()], make_shipment(), cfg)
    assert (m.po_number, m.method, m.confidence) == ("PO-10001", "exact", 1.0)


def test_normalized_match_has_lower_confidence_and_a_reason(cfg):
    m = one([make_po()], make_shipment(ref="po 010001"), cfg)
    assert (m.po_number, m.method, m.confidence) == ("PO-10001", "normalized", 0.9) and "normalized" in m.reason


def test_fuzzy_match_without_reference_uses_item_quantity_and_date(cfg):
    pos = [make_po("PO-10001", **{"SKU-0001": 100}), make_po("PO-10002", **{"SKU-0002": 100}),
           make_po("PO-10003", order_date="2026-01-01", promised="2026-02-01", **{"SKU-0001": 100})]
    m = one(pos, make_shipment(ref=None), cfg)
    assert (m.po_number, m.method) == ("PO-10001", "fuzzy") and cfg.fuzzy_min_score <= m.confidence <= 0.89


def test_fuzzy_match_is_rejected_when_quantity_is_far_off(cfg):
    m = one([make_po(**{"SKU-0001": 100})], make_shipment(ref=None, **{"SKU-0001": 480}), cfg)
    assert m.po_number is None and m.method == "unmatched"


def test_ambiguous_candidates_are_left_unmatched(cfg):
    pos = [make_po("PO-10001"), make_po("PO-10002")]
    m = one(pos, make_shipment(ref=None), cfg)
    assert m.po_number is None and "ambiguous" in m.reason and "PO-10002" in m.reason


def test_typo_in_reference_is_recovered_when_lines_agree(cfg):
    pos = [make_po("PO-10001", **{"SKU-0001": 100}), make_po("PO-10091", **{"SKU-0009": 50})]
    m = one(pos, make_shipment(ref="PO-10011"), cfg)   # one wrong digit, line items and quantity agree
    assert (m.po_number, m.method) == ("PO-10001", "fuzzy")
    m = one(pos, make_shipment(ref="PO-10321"), cfg)   # two wrong digits: too far to be called a typo
    assert m.po_number is None
    m = one(pos, make_shipment(ref="PO-10011", **{"SKU-0001": 60}), cfg)  # typo AND quantity 40 % off: not enough evidence
    assert m.po_number is None


def test_reference_to_nonexistent_po_is_not_repointed_to_an_unrelated_order(cfg):
    pos = [make_po("PO-20000", **{"SKU-0001": 100})]
    m = one(pos, make_shipment(ref="PO-10001"), cfg)
    assert m.po_number is None and "not found in ERP" in m.reason


def test_reference_that_conflicts_with_line_items_is_not_trusted(cfg):
    pos = [make_po("PO-10001", **{"SKU-0005": 70}), make_po("PO-10002", **{"SKU-0001": 100})]
    m = one(pos, make_shipment(ref="PO-10001", **{"SKU-0001": 100}), cfg)  # typo collided with a real PO number
    assert (m.po_number, m.method) == ("PO-10002", "fuzzy") and "line items disagree" in m.reason


def test_split_shipment_without_reference_matches_the_remaining_open_quantity(cfg):
    pos = [make_po("PO-10001", **{"SKU-0001": 100}), make_po("PO-10002", **{"SKU-0001": 100})]
    shipments = [make_shipment("SHP-000001", "PO-10001", **{"SKU-0001": 60}),
                 make_shipment("SHP-000002", "PO-10002", **{"SKU-0001": 100}),
                 make_shipment("SHP-000003", None, **{"SKU-0001": 40})]
    by_id = {m.shipment_id: m for m in match_shipments(pos, shipments, cfg)}
    assert by_id["SHP-000003"].po_number == "PO-10001" and by_id["SHP-000003"].method == "fuzzy"


def test_duplicates_inherit_the_match_without_consuming_quantity(cfg):
    shipments = [make_shipment("SHP-000001"), make_shipment("SHP-000002")]
    matches = match_shipments([make_po()], shipments, cfg, duplicate_of={"SHP-000002": "SHP-000001"})
    assert [m.po_number for m in matches] == ["PO-10001", "PO-10001"] and "duplicate of SHP-000001" in matches[1].reason
