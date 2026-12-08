"""Unit tests for English sample description assembly, smart-linkage rules, and Notes."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from app.engine import (
    build_note_paragraphs,
    build_sample_description_lines,
    evaluate_linkage,
    format_clause_result,
    format_sgs_date,
    suggest_bike_type,
)
from app.schema_loader import load_schema


def _reference_sample() -> dict:
    return {
        "max_saddle_height": "1370",
        "bike_type": "adult",
        "min_saddle_height_under_560": False,
        "wheels_same": True,
        "wheel_size": '27.5"x2.125"',
        "wheel_front": "",
        "wheel_rear": "",
        "speed_mode": "multi",
        "speed_count": "7",
        "fork": "Suspension",
        "frame": "Rigid",
        "front_brakes": ["Disc brake"],
        "rear_brakes": ["Disc brake"],
        "stem_type": "threadless",
        "has_hand_lever_extensions": False,
        "has_toe_clips": False,
        "side_reflector_type": "spoke",
        "reflectors": {
            "front": "Colorless",
            "rear": "Red",
            "wheel": "Colorless",
            "pedal": "Yellow",
        },
        "reflector_reports": [
            {"report_no": "1061.22565", "date": "2026-05-15", "issued_by": "ACT lab"},
            {"report_no": "1793.21483.010.a", "date": "2025-11-21", "issued_by": "ACT lab"},
            {"report_no": "531.23553.001", "date": "2026-07-17", "issued_by": "ACT lab"},
        ],
        "others": {
            "qr_seat_post": True,
            "qr_front": False,
            "qr_rear": False,
            "training_wheels": False,
            "horn_or_bell": False,
            "luggage_front": False,
            "luggage_rear": False,
            "custom": "",
        },
        "artwork": {"instructions": False, "labels": False, "package": False},
        "additional_notes": "",
    }


def test_reference_report_description_exact_parity():
    schema = load_schema("cfr_1512")
    lines = build_sample_description_lines(_reference_sample(), schema)
    assert lines == [
        "Maximum saddle height: 1370 mm",
        "Wheels: 27.5\u201dx2.125\u201d wheels",
        "Speed: 7 speeds",
        "Fork: Suspension",
        "Frame: Rigid",
        "Brakes: Disc brakes were equipped on front and rear.",
        "Reflectors: Colorless reflector on front, red reflector on rear, colorless reflectors on wheels, yellow reflectors on pedals",
        "Others: Quick-released device was equipped on seat post.",
    ]


def test_rear_only_brake_omits_no_front_brake():
    sample = _reference_sample()
    sample["front_brakes"] = []
    sample["rear_brakes"] = ["Back pedal brake"]
    lines = build_sample_description_lines(sample)
    brake_line = [l for l in lines if l.startswith("Brakes:")][0]
    assert brake_line == "Brakes: Back pedal brake was equipped on rear."
    assert "front" not in brake_line.lower()


def test_different_front_rear_brakes_and_wheels():
    sample = _reference_sample()
    sample["wheels_same"] = False
    sample["wheel_front"] = '26"x2.125"'
    sample["wheel_rear"] = '24"x2.125"'
    sample["front_brakes"] = ["V-type brake"]
    sample["rear_brakes"] = ["Back pedal brake"]
    lines = build_sample_description_lines(sample)
    assert "Wheels: Front: 26\u201dx2.125\u201d wheel, Rear: 24\u201dx2.125\u201d wheel" in lines
    assert "Brakes: V-type brake was equipped on front, back pedal brake was equipped on rear." in lines


def test_empty_others_is_completely_omitted():
    sample = _reference_sample()
    sample["others"] = {
        "qr_seat_post": False,
        "qr_front": False,
        "qr_rear": False,
        "training_wheels": False,
        "horn_or_bell": False,
        "luggage_front": False,
        "luggage_rear": False,
        "custom": "   ",
    }
    lines = build_sample_description_lines(sample)
    assert not any(l.startswith("Others:") for l in lines)


def test_reference_report_linkage_matches_all_79_clauses():
    schema = load_schema("cfr_1512")
    evaluated = evaluate_linkage(_reference_sample(), schema)

    # Verify exact expected NA / See Note set from CZHL261001774101BC.docx
    expected_na = {
        "5.b.6", "5.b.9",
        "5.c", "5.c.1", "5.c.2", "5.c.3", "5.c.4", "5.d",
        "5.e.1", "5.e.2", "5.e.3",
        "6.a", "7.b", "9.a", "12.b",
        "16.h.1", "16.h.2", "16.h.3", "16.h.4",
        "16.i.1", "16.i.2", "16.i.3",
        "17.b",
    }
    expected_info = {"1", "2", "18", "20"}

    for row in schema["rows"]:
        if row["row_type"] == "group":
            continue
        c = row["clause"]
        res = format_clause_result(evaluated[c])
        if c in expected_info:
            assert res == "-", f"Clause {c} expected '-', got {res}"
        elif c == "16.g":
            assert res == "See Note", f"Clause 16.g expected 'See Note', got {res}"
        elif c in expected_na:
            assert res == "NA", f"Clause {c} expected 'NA', got {res}"
        else:
            assert res == "Pass", f"Clause {c} expected 'Pass', got {res}"


def test_combinable_rating_and_see_note_formatting():
    assert format_clause_result({"result": "Pass", "see_note": False}) == "Pass"
    assert format_clause_result({"result": "Pass", "see_note": True}, note_count=1) == "Pass (See Note)"
    assert format_clause_result({"result": "Fail", "see_note": True}, note_count=1) == "Fail (See Note)"
    assert format_clause_result({"result": "NA", "see_note": True}, note_count=1) == "NA (See Note)"
    assert format_clause_result({"result": "", "see_note": True}, note_count=1) == "See Note"
    assert format_clause_result({"result": "See Note", "see_note": False}, note_count=1) == "See Note"

    # Multi-Note numbering (note_count >= 2)
    assert format_clause_result({"result": "", "see_note": True, "note_ref": 1}, note_count=2) == "See Note 1"
    assert format_clause_result({"result": "Pass", "see_note": True, "note_ref": 2}, note_count=2) == "Pass (See Note 2)"
    assert format_clause_result({"result": "Fail", "see_note": True, "note_ref": 2}, note_count=2) == "Fail (See Note 2)"
    assert format_clause_result({"result": "Pass", "see_note": True, "note_ref": 3}, note_count=3) == "Pass (See Note 3)"


def test_sidewalk_bicycle_and_single_speed_and_front_qr_linkage():
    schema = load_schema("cfr_1512")
    assert suggest_bike_type("600") == "sidewalk"
    assert suggest_bike_type("635") == "sidewalk"
    assert suggest_bike_type("636") == "adult"

    # Sidewalk bike (< 560mm) with rear back-pedal brake only
    sw = _reference_sample()
    sw["max_saddle_height"] = "540"
    sw["bike_type"] = "sidewalk"
    sw["min_saddle_height_under_560"] = True
    sw["speed_mode"] = "single"
    sw["front_brakes"] = []
    sw["rear_brakes"] = ["Back pedal brake"]
    ev = evaluate_linkage(sw, schema)
    assert ev["5.b"]["result"] == "NA"
    assert ev["5.c"]["result"] == "Pass"
    assert ev["5.c.1"]["result"] == "NA"  # sidewalk exempt
    assert ev["5.d"]["result"] == "NA"
    assert ev["5.e.1"]["result"] == "Pass"
    assert ev["5.e.2"]["result"] == "NA"
    assert ev["5.e.3"]["result"] == "Pass"
    assert ev["9.a"]["result"] == "Pass"
    assert ev["9.b"]["result"] == "NA"
    assert ev["13"]["result"] == "NA"
    assert ev["16"]["result"] == "NA"
    assert ev["17.a"]["result"] == "NA"
    assert ev["17.b"]["result"] == "Pass"

    # Adult bike with front QR + V-brake + Quill stem + Tire sidewall reflectors
    adult = _reference_sample()
    adult["front_brakes"] = ["V-type brake"]
    adult["rear_brakes"] = ["V-type brake"]
    adult["stem_type"] = "quill"
    adult["others"]["qr_front"] = True
    adult["side_reflector_type"] = "tire_sidewall"
    adult["reflector_reports"] = []
    ev2 = evaluate_linkage(adult, schema)
    assert ev2["5.b.6"]["result"] == "Pass"
    assert ev2["6.a"]["result"] == "Pass"
    assert ev2["12.b"]["result"] == "Pass"
    assert ev2["12.a.2"]["result"] == "NA"
    assert ev2["12.c"]["result"] == "NA"
    assert ev2["16.f"]["result"] == "NA"
    assert ev2["16.h.1"]["result"] == "Pass"
    assert ev2["16.g"]["result"] == "Pass"


def test_notes_combinations_reflector_and_artwork():
    assert format_sgs_date("2026-05-15") == "MAY. 15, 2026"
    assert format_sgs_date("NOV. 21, 2025") == "NOV. 21, 2025"

    # 1. Reference reflector reports only
    s1 = _reference_sample()
    n1 = build_note_paragraphs(s1)
    assert n1 == [
        "Note: Reflector test reports were submitted by clients at time of testing; ",
        "(Report No.: 1061.22565, Date: MAY. 15, 2026, Issued by: ACT lab; Report No.: 1793.21483.010.a, Date: NOV. 21, 2025, Issued by: ACT lab; Report No.: 531.23553.001, Date: JUL. 17, 2026, Issued by: ACT lab).",
    ]

    # 2. Reflector reports + all 3 artwork checkboxes -> numbered Note 1 & Note 2
    s2 = copy.deepcopy(s1)
    s2["artwork"] = {"instructions": True, "labels": True, "package": True}
    n2 = build_note_paragraphs(s2)
    assert n2 == [
        "Note:",
        "1.\tReflector test reports were submitted by clients at time of testing; ",
        "(Report No.: 1061.22565, Date: MAY. 15, 2026, Issued by: ACT lab; Report No.: 1793.21483.010.a, Date: NOV. 21, 2025, Issued by: ACT lab; Report No.: 531.23553.001, Date: JUL. 17, 2026, Issued by: ACT lab).",
        "2.\tOnly artwork of instructions, labels and package was provided.",
    ]

    # 3. Split artwork combinations (1 item & 2 items, no reflector reports)
    s3 = copy.deepcopy(s1)
    s3["reflector_reports"] = []
    s3["artwork"] = {"instructions": True, "labels": False, "package": False}
    assert build_note_paragraphs(s3) == ["Note: Only artwork of instructions was provided."]

    s3["artwork"] = {"instructions": True, "labels": False, "package": True}
    assert build_note_paragraphs(s3) == ["Note: Only artwork of instructions and package was provided."]

    s3["artwork"] = {"instructions": False, "labels": True, "package": True}
    assert build_note_paragraphs(s3) == ["Note: Only artwork of labels and package was provided."]

    # 4. Neither reflector nor artwork -> empty
    s4 = copy.deepcopy(s1)
    s4["reflector_reports"] = []
    s4["artwork"] = {"instructions": False, "labels": False, "package": False}
    assert build_note_paragraphs(s4) == []
