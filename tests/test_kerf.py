import pytest

from kerfkit import kerf as K


def test_slot_width():
    assert K.slot_width(3.0, 0.15) == 2.85
    assert K.slot_width(3.0, 0.15, 0.05) == 2.9
    with pytest.raises(ValueError):
        K.slot_width(0, 0.1)


def test_verdict():
    assert K.slot_verdict(3.0, 3.0, 0.15).state == "ok"
    assert K.slot_verdict(3.0, 3.0, 0.3).state == "loose"
    assert K.slot_verdict(2.7, 3.0, 0.15).state == "tight"
    assert K.slot_verdict(2.7, 3.0, 0.15).redraw_at_mm == 2.85


def test_kerf_methods():
    assert K.kerf_from_part(20, 19.84) == 0.16
    assert K.kerf_from_hole(20, 20.16) == 0.16
    assert K.kerf_from_square(20.16, 19.84) == 0.16
    assert K.kerf_from_comb(100, 98.5, 10) == 0.15
    assert K.kerf_from_gauge(0.15, 0.05) == 0.1
    with pytest.raises(ValueError):
        K.kerf_from_square(19.8, 20.1)


def test_gauge_rows():
    rows = K.gauge_rows(3.0, 0.15)
    assert [r["drawn_mm"] for r in rows] == [2.75, 2.8, 2.85, 2.9, 2.95]
    assert [r["kerf_if_snug_mm"] for r in rows] == [0.25, 0.2, 0.15, 0.1, 0.05]


def test_gauge_slot_widths_one_scale():
    from kerfkit import gauge_slot_widths
    assert gauge_slot_widths(3, 0.1) == [2.8, 2.85, 2.9, 2.95, 3.0]
    assert gauge_slot_widths(3) == [2.7, 2.75, 2.8, 2.85, 2.9, 2.95, 3.0]
    assert gauge_slot_widths(2.8, 0.12, 0.05) == [2.63, 2.68, 2.73, 2.78, 2.83]
