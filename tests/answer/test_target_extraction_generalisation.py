"""Generalisation tests for rule-based statutory target extraction (Set A, Set B, and 15 new phrasings)."""

from __future__ import annotations

import random

import pytest

from legal.answer.normalizer import extract_query_targets


def _xf(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


_UNSEEN_22 = [
    pytest.param(
        "standard_of_the",
        "What does section 11 of The Special Marriage Act, 1872 say?",
        {("Special Marriage Act, 1872", "11")},
    ),
    pytest.param(
        "abbrev_s_dot",
        "What does s. 3 of the Lac Cess Act say?",
        {("Lac Cess Act", "3")},
    ),
    pytest.param(
        "comma_act_year_no_comma",
        "Section 3, Lac Cess Act 1930",
        {("Lac Cess Act 1930", "3")},
    ),
    pytest.param(
        "abbrev_sec_no_of",
        "sec 4 Soldiers (Litigation) Act",
        {("Soldiers (Litigation) Act", "4")},
    ),
    pytest.param(
        "act_first_say_in_section",
        "What does the Explosive Substances Act say in section 3?",
        {("Explosive Substances Act", "3")},
    ),
    pytest.param(
        "section_range_to",
        "Explain sections 2 to 4 of the Epidemic Diseases Act, 1897.",
        {
            ("Epidemic Diseases Act, 1897", "2"),
            ("Epidemic Diseases Act, 1897", "3"),
            ("Epidemic Diseases Act, 1897", "4"),
        },
    ),
    pytest.param(
        "alphanumeric_section",
        "What is in section 12A of the Foreign Exchange Regulation Act, 1947?",
        {("Foreign Exchange Regulation Act, 1947", "12A")},
    ),
    pytest.param(
        "abbrev_sec_dot_ordinance",
        "Check sec. 5 of The Tea Ordinance, 1977.",
        {("Tea Ordinance, 1977", "5")},
    ),
    pytest.param(
        "under_act_comma_section",
        "Under the Cantonments Pure Food Act, 1966, section 6, what is barred?",
        {("Cantonments Pure Food Act, 1966", "6")},
    ),
    pytest.param(
        "parenthetical_section",
        "What does The Development Act, 1935 (section 5) provide?",
        {("Development Act, 1935", "5")},
    ),
    pytest.param(
        "two_of_clauses",
        "Compare section 2 of The Tanks Improvement Act, 1939 and section 3 of The Lac Cess Act, 1930.",
        {("Tanks Improvement Act, 1939", "2"), ("Lac Cess Act, 1930", "3")},
    ),
    pytest.param(
        "article_wording",
        "What is under article 27 of the Constitution of Bangladesh?",
        {("Constitution of Bangladesh", "27")},
        marks=_xf("Deferred per owner: article wording stays strict xfail"),
    ),
    pytest.param(
        "rule_wording",
        "What does rule 4 of the High Court Rules say?",
        {("High Court Rules", "4")},
        marks=_xf("Deferred per owner: rule wording stays strict xfail"),
    ),
    pytest.param(
        "bangla_dhara_and_numeral",
        "What is under ধারা ১১ of The Special Marriage Act, 1872?",
        {("Special Marriage Act, 1872", "11")},
        marks=_xf("Deferred per owner: Bangla keyword ধারা stays strict xfail"),
    ),
    pytest.param(
        "english_section_bangla_numeral",
        "What does section ১১ of The Special Marriage Act, 1872 say?",
        {("Special Marriage Act, 1872", "11")},
    ),
    pytest.param(
        "followup_that_act",
        "What does section 2 of The Explosive Substances Act, 1908 define? — And section 5 of that Act?",
        {("Explosive Substances Act, 1908", "5")},
    ),
    pytest.param(
        "followup_of_it",
        "What does section 2 of The Explosive Substances Act, 1908 define? — What about section 4 of it?",
        {("Explosive Substances Act, 1908", "4")},
    ),
    pytest.param(
        "subsection_parens",
        "Look at s 7(2) of The Charitable and Religious Trusts Act, 1920.",
        {("Charitable and Religious Trusts Act, 1920", "7")},
    ),
    pytest.param(
        "presidents_order",
        "Under President's Order No. 12 of 1972, section 3, what applies?",
        {("President's Order", "3")},
        marks=_xf("Deferred per owner: President's Order stays strict xfail"),
    ),
    pytest.param(
        "plural_sections_of",
        "Read sections 3 and 4 of The Development Act, 1935.",
        {("Development Act, 1935", "3"), ("Development Act, 1935", "4")},
    ),
    pytest.param(
        "act_comma_s_dot",
        "See The Medical and Dental Council Act, 1980, s. 20 regarding registration.",
        {("Medical and Dental Council Act, 1980", "20")},
    ),
    pytest.param(
        "act_with_parens_in_title",
        "What is required by section 1 of the Public Servants (Dismissal on Conviction) Ordinance, 1985?",
        {("Public Servants (Dismissal on Conviction) Ordinance, 1985", "1")},
    ),
]

_indices = list(range(len(_UNSEEN_22)))
random.Random(20261203).shuffle(_indices)
_SET_A = [_UNSEEN_22[i] for i in _indices[:11]]
_SET_B = [_UNSEEN_22[i] for i in _indices[11:]]

_NEW_15 = [
    pytest.param("new_01", "Explain s. 12 of The Explosive Substances Act, 1908.", {("Explosive Substances Act, 1908", "12")}),
    pytest.param("new_02", "See sec 9, The Special Marriage Act, 1872.", {("Special Marriage Act, 1872", "9")}),
    pytest.param("new_03", "sec. 6 Charitable and Religious Trusts Act, 1920", {("Charitable and Religious Trusts Act, 1920", "6")}),
    pytest.param("new_04", "What does The Tea Ordinance, 1977 provide in section 8?", {("Tea Ordinance, 1977", "8")}),
    pytest.param("new_05", "Under The Lac Cess Act, 1930, s. 4, who collects the cess?", {("Lac Cess Act, 1930", "4")}),
    pytest.param("new_06", "Read The Soldiers (Litigation) Act, 1925, sec 7.", {("Soldiers (Litigation) Act, 1925", "7")}),
    pytest.param("new_07", "Explain sections 5 to 7 of The Tanks Improvement Act, 1939.", {("Tanks Improvement Act, 1939", "5"), ("Tanks Improvement Act, 1939", "6"), ("Tanks Improvement Act, 1939", "7")}),
    pytest.param("new_08", "Check s 14(1) of The Foreign Exchange Regulation Act, 1947.", {("Foreign Exchange Regulation Act, 1947", "14")}),
    pytest.param("new_09", "Under The Epidemic Diseases Act, 1897 (sec. 2A), what powers exist?", {("Epidemic Diseases Act, 1897", "2A")}),
    pytest.param("new_10", "What is barred under s. ৪ of The Cantonments Pure Food Act, 1966?", {("Cantonments Pure Food Act, 1966", "4")}),
    pytest.param("new_11", "Compare sec. 2 of The Development Act, 1935 and s. 3 of The Tea Ordinance, 1977.", {("Development Act, 1935", "2"), ("Tea Ordinance, 1977", "3")}),
    pytest.param("new_12", "What does section 3 of The Lac Cess Act, 1930 say? — And s. 6 of that Act?", {("Lac Cess Act, 1930", "6")}),
    pytest.param("new_13", "What does section 1 of The Medical and Dental Council Act, 1980 say? — Check sec 20(3) of it.", {("Medical and Dental Council Act, 1980", "20")}),
    pytest.param("new_14", "Read sec. 2(a) of The Bangladesh Institute of Nuclear Agriculture Ordinance, 1984.", {("Bangladesh Institute of Nuclear Agriculture Ordinance, 1984", "2")}),
    pytest.param("new_15", "s 3, Public Employees Discipline (Punctual Attendance) Ordinance, 1982", {("Public Employees Discipline (Punctual Attendance) Ordinance, 1982", "3")}),
]


def _assert_extracted(query: str, expected: set[tuple[str, str]]) -> None:
    got = {(t.act_name or "", t.section_number or "") for t in extract_query_targets(query)}
    for exp_act, exp_sec in expected:
        assert any(
            exp_sec.lower() == g_sec.lower() and exp_act.lower() in g_act.lower()
            for g_act, g_sec in got
        ), f"Expected ({exp_act!r}, {exp_sec!r}), got {got}"


@pytest.mark.parametrize(("case_id", "query", "expected"), _SET_A, ids=[c.values[0] for c in _SET_A])
def test_target_extraction_set_a(case_id: str, query: str, expected: set[tuple[str, str]]) -> None:
    _ = case_id
    _assert_extracted(query, expected)


@pytest.mark.parametrize(("case_id", "query", "expected"), _SET_B, ids=[c.values[0] for c in _SET_B])
def test_target_extraction_set_b(case_id: str, query: str, expected: set[tuple[str, str]]) -> None:
    _ = case_id
    _assert_extracted(query, expected)


@pytest.mark.parametrize(("case_id", "query", "expected"), _NEW_15, ids=[c.values[0] for c in _NEW_15])
def test_target_extraction_new_15(case_id: str, query: str, expected: set[tuple[str, str]]) -> None:
    _ = case_id
    _assert_extracted(query, expected)


def test_target_extraction_fuzzy_title_lookup() -> None:
    targets = extract_query_targets(
        "What does section 5 of the Penal Code say?",
        known_act_titles=["The Penal Code, 1860", "The Evidence Act, 1872"],
    )
    assert [(t.act_name, t.section_number) for t in targets] == [("The Penal Code, 1860", "5")]


def test_target_extraction_negative_control_no_act_or_section() -> None:
    assert extract_query_targets("What are the general rules on legal advice in Bangladesh?") == []
