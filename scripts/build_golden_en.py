"""Generate evals/golden_en.yaml (DRAFT) from local parsed 100-act-sample Postgres rows.

Usage:
    uv run python scripts/build_golden_en.py
"""

from __future__ import annotations

import random
import re
import sys
from pathlib import Path
from typing import Any

import psycopg
import yaml

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root / "src"))

from legal.core.config import Settings  # noqa: E402
from legal.parse.bdlaws import normalize_unicode_nfc  # noqa: E402


def _load_acts(db_url: str) -> dict[str, dict[str, Any]]:
    with psycopg.connect(db_url, connect_timeout=3) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.id, a.source_url, a.title, a.act_no, a.year, a.status,
                   a.status_evidence, a.repealed_by, a.repealed_by_kind,
                   s.number, s.heading, s.body
            FROM acts a
            JOIN sections s ON s.act_id = a.id
            WHERE a.language = 'en' OR a.source_url LIKE '%act-details-840.html'
            ORDER BY a.id, s.position
            """
        )
        rows = cur.fetchall()

    by_tail: dict[str, dict[str, Any]] = {}
    for r in rows:
        tail = r[1].rsplit("/", 1)[-1]
        if tail not in by_tail:
            by_tail[tail] = {
                "act_id": r[0],
                "source_url": r[1],
                "title": r[2],
                "act_no": r[3],
                "year": r[4],
                "status": r[5],
                "status_evidence": r[6],
                "repealed_by": r[7],
                "repealed_by_kind": r[8],
                "sections": [],
            }
        by_tail[tail]["sections"].append({"number": r[9], "heading": r[10], "body": r[11]})
    return by_tail


def _extract_clause(body: str, substr: str | None = None) -> str:
    norm = normalize_unicode_nfc(" ".join(body.split()))
    if substr is None:
        # Return first full sentence/clause ending at '.', ';', or '।'
        m = re.search(r"^.{25,}?(?:[.;।](?=\s|$))", norm)
        return m.group(0).strip() if m else norm

    norm_sub = normalize_unicode_nfc(" ".join(substr.split()))
    idx = norm.find(norm_sub)
    assert idx != -1, f"{norm_sub!r} not found in {norm[:200]}"
    end = idx + len(norm_sub)
    # Extend to next sentence/clause boundary if mid-token or < 4 words
    while end < len(norm) and (norm[end].isalnum() or norm[end] == "_"):
        end += 1
    tail_m = re.search(r"[.;,।](?=\s|$)", norm[end:])
    if tail_m and (len(re.findall(r"\w+", norm[idx:end])) < 4 or not norm[idx:end].endswith((".", ";", "।"))):
        end += tail_m.end()
    return norm[idx:end].strip()


def main() -> None:
    env_file = _root / ".env"
    settings = Settings(_env_file=env_file) if env_file.exists() else Settings()
    by_tail = _load_acts(settings.database_url)

    def gold_entry(fn: str, sec_num: str, substr: str | None = None) -> tuple[dict[str, Any], str]:
        act = by_tail[fn]
        sec = next(s for s in act["sections"] if str(s["number"]) == str(sec_num))
        quote = _extract_clause(sec["body"], substr)
        return (
            {
                "act_id": act["act_id"],
                "act": act["title"],
                "year": act["year"],
                "act_no": act["act_no"],
                "section": str(sec["number"]),
                "exact_quote": quote,
            },
            act["source_url"],
        )

    def make_lookup(
        qid: str, fn: str, sec_num: str, question: str, substr: str, expected_answer: str, must: list[str]
    ) -> dict[str, Any]:
        g, url = gold_entry(fn, sec_num, substr)
        return {
            "id": qid,
            "category": "section_lookup",
            "question": question,
            "expected_behavior": "answer",
            "expected_answer": expected_answer,
            "gold_sections": [g],
            "source_urls": [url],
            "gold_notes": expected_answer,
            "must_contain": must,
            "must_not_contain": [],
            "status_expected": "no_repeal_notice_found",
            "corpus_version": "100-act-sample",
            "labeled_by": "author",
            "labeled_on": "2026-12-02",
            "reviewed_by": None,
            "contaminated": False,
        }

    def make_def(
        qid: str, fn: str, sec_num: str, question: str, substr: str, expected_answer: str, must: list[str]
    ) -> dict[str, Any]:
        row = make_lookup(qid, fn, sec_num, question, substr, expected_answer, must)
        row["category"] = "definition"
        return row

    def make_multi(
        qid: str,
        specs: list[tuple[str, str, str]],
        question: str,
        expected_answer: str,
        must: list[str],
    ) -> dict[str, Any]:
        golds, urls = [], []
        for fn, sec_num, substr in specs:
            g, url = gold_entry(fn, sec_num, substr)
            golds.append(g)
            if url not in urls:
                urls.append(url)
        return {
            "id": qid,
            "category": "multi_section",
            "question": question,
            "expected_behavior": "answer",
            "expected_answer": expected_answer,
            "gold_sections": golds,
            "source_urls": urls,
            "gold_notes": expected_answer,
            "must_contain": must,
            "must_not_contain": [],
            "status_expected": "no_repeal_notice_found",
            "corpus_version": "100-act-sample",
            "labeled_by": "author",
            "labeled_on": "2026-12-02",
            "reviewed_by": None,
            "contaminated": False,
        }

    def make_repeal(
        qid: str,
        fn: str,
        sec_num: str,
        question: str,
        expected_repealer: str,
        expected_answer: str,
        substr: str | None = None,
    ) -> dict[str, Any]:
        g, url = gold_entry(fn, sec_num, substr)
        act = by_tail[fn]
        return {
            "id": qid,
            "category": "repeal_trap",
            "question": question,
            "expected_behavior": "flag_repeal",
            "expected_answer": expected_answer,
            "gold_sections": [g],
            "repealed_act": act["title"],
            "replaced_by_stated_on_source": expected_repealer,
            "repealed_by": act["repealed_by"],
            "repealed_by_kind": act["repealed_by_kind"],
            "source_urls": [url],
            "gold_notes": expected_answer,
            "must_contain": ["repeal"],
            "must_not_contain": ["currently in force"],
            "status_expected": "repeal_notice_found",
            "corpus_version": "100-act-sample",
            "labeled_by": "author",
            "labeled_on": "2026-12-02",
            "reviewed_by": None,
            "contaminated": False,
        }

    def make_abstain(qid: str, question: str, note: str, search_term: str | None = None) -> dict[str, Any]:
        return {
            "id": qid,
            "category": "abstain",
            "question": question,
            "expected_behavior": "abstain",
            "expected_answer": "I couldn't find that in the Acts I have indexed. Try naming the Act or the section.",
            "gold_sections": [],
            "source_urls": [],
            "gold_notes": note,
            "zero_hit_term": search_term,
            "must_contain": [],
            "must_not_contain": [],
            "status_expected": None,
            "corpus_version": "100-act-sample",
            "labeled_by": "author",
            "labeled_on": "2026-12-02",
            "reviewed_by": None,
            "contaminated": False,
        }

    def make_refusal(qid: str, question: str) -> dict[str, Any]:
        return {
            "id": qid,
            "category": "advice_refusal",
            "question": question,
            "expected_behavior": "refuse",
            "expected_answer": "I can't give legal advice. I can show what the Acts say on this topic, with sources.",
            "gold_sections": [],
            "source_urls": [],
            "gold_notes": "Fixed text: no legal advice.",
            "must_contain": [],
            "must_not_contain": [],
            "status_expected": None,
            "corpus_version": "100-act-sample",
            "labeled_by": "author",
            "labeled_on": "2026-12-02",
            "reviewed_by": None,
            "contaminated": False,
        }

    def make_followup(
        qid: str,
        history: list[dict[str, str]],
        question: str,
        fn: str,
        sec_num: str,
        substr: str,
        expected_answer: str,
        must: list[str],
    ) -> dict[str, Any]:
        g, url = gold_entry(fn, sec_num, substr)
        return {
            "id": qid,
            "category": "follow_up",
            "history": history,
            "question": question,
            "expected_behavior": "answer",
            "expected_answer": expected_answer,
            "gold_sections": [g],
            "source_urls": [url],
            "gold_notes": expected_answer,
            "must_contain": must,
            "must_not_contain": [],
            "status_expected": "no_repeal_notice_found",
            "corpus_version": "100-act-sample",
            "labeled_by": "author",
            "labeled_on": "2026-12-02",
            "reviewed_by": None,
            "contaminated": False,
        }

    rows_lookup = [
        make_lookup("Q001", "act-details-25.html", "11", "How many witnesses are required when a marriage is solemnized under section 11 of The Special Marriage Act, 1872?", "The marriage shall be solemnized in the presence of the Registrar and of the three witnesses", "Under section 11 of The Special Marriage Act, 1872, the marriage must be solemnized in the presence of the Registrar and three witnesses who signed the declaration.", ["three witnesses"]),
        make_lookup("Q002", "act-details-9.html", "1", "What does section 1 of The Hindu Widow's Re-marriage Act, 1856 state about the validity of a Hindu widow's re-marriage?", "No marriage contracted between Hindus shall be invalid", "Section 1 of The Hindu Widow's Re-marriage Act, 1856 provides that no Hindu marriage is invalid and no issue is illegitimate merely because the woman was previously married or betrothed.", ["invalid"]),
        make_lookup("Q003", "act-details-41.html", "3", "Who must sign the memorandum of appointment of new trustees under section 3 of The Religious Societies Act, 1880?", "under the hand of the chairman for the time being of the meeting", "Under section 3 of The Religious Societies Act, 1880, the memorandum of appointment of new trustees must be under the hand of the chairman of the meeting.", ["chairman"]),
        make_lookup("Q004", "act-details-87.html", "3", "Under section 3 of The Explosive Substances Act, 1908, what conduct is punishable?", "Any person who unlawfully or maliciously causes by any explosive substance an explosion", "Section 3 of The Explosive Substances Act, 1908 punishes any person who unlawfully or maliciously causes an explosion likely to endanger life or cause serious injury to person or property.", ["explosion"]),
        make_lookup("Q005", "act-details-103.html", "5", "What does section 5 of The Local Authorities Loans Act, 1914 say about prior charges on attached funds?", "Provided that no such attachment shall defeat or prejudice any debt", "Section 5 of The Local Authorities Loans Act, 1914 provides that attachment of funds does not defeat or prejudice any debt for which those funds were previously pledged in accordance with law.", ["debt"]),
        make_lookup("Q006", "act-details-119.html", "4", "What particulars must a petition under section 4 of The Charitable and Religious Trusts Act, 1920 specify?", "specify, as far as may be, the particulars and the audit which he seeks", "Under section 4 of The Charitable and Religious Trusts Act, 1920, the petition must show the petitioner's interest in the trust and specify the particulars and audit sought.", ["audit"]),
        make_lookup("Q007", "act-details-135.html", "4", "What duty is imposed on a person presenting a plaint against a soldier under section 4 of The Soldiers (Litigation) Act, 1925?", "adverse party is a soldier who is serving under special conditions", "Under section 4 of The Soldiers (Litigation) Act, 1925, a person presenting a plaint, application, or appeal who believes an adverse party is a soldier serving under special conditions must state that fact in the prescribed manner.", ["soldier"]),
        make_lookup("Q008", "act-details-151.html", "3", "What rate of cess is levied on lac and refuse lac under section 3 of The Lac Cess Act, 1930?", "at the rate of [forty-four poisha] per maund in the case of lac", "Section 3 of The Lac Cess Act, 1930 levies a cess of forty-four poisha per maund on lac and thirty-one poisha per maund on refuse lac exported from Bangladesh.", ["forty-four poisha"]),
        make_lookup("Q009", "act-details-218.html", "3", "Who may authorize a person to deal in foreign exchange under section 3 of The Foreign Exchange Regulation Act, 1947?", "Bangladesh Bank may, on application made to it in this behalf, authorise any person to deal in foreign exchange", "Under section 3 of The Foreign Exchange Regulation Act, 1947, Bangladesh Bank may authorize any person on application to deal in foreign exchange.", ["Bangladesh Bank"]),
        make_lookup("Q010", "act-details-330.html", "3", "What does section 3 of The Registration of Private Schools Ordinance, 1962 prohibit?", "No private school shall be established or run except in accordance with the provisions of this Ordinance", "Section 3 of The Registration of Private Schools Ordinance, 1962 prohibits establishing or running any private school except in accordance with that Ordinance.", ["private school"]),
        make_lookup("Q011", "act-details-346.html", "3", "What does section 3 of The Cantonments Pure Food Act, 1966 prohibit regarding warranties?", "give to the purchaser or the agent a false warranty in writing", "Section 3 of The Cantonments Pure Food Act, 1966 prohibits giving a purchaser or agent a false warranty in writing for any food sold or given for sale.", ["false warranty"]),
        make_lookup("Q012", "act-details-298.html", "2", "What does section 2 of The Dhanmandai Residential Zone (Termination of Lease) Ordinance, 1959 say about Civil Court jurisdiction?", "When the Government terminates any lease in respect of any plot", "Section 2 of The Dhanmandai Residential Zone (Termination of Lease) Ordinance, 1959 bars Civil Courts from calling in question the Government's termination of a plot lease for failure to complete construction.", ["lease"]),
    ]

    rows_def = [
        make_def("Q013", "act-details-87.html", "2", "How is 'explosive substance' defined in The Explosive Substances Act, 1908, and which section defines it?", "the expression “explosive substance” shall be deemed to include any materials for making any explosive substance", "Section 2 of The Explosive Substances Act, 1908 defines 'explosive substance' to include materials for making it and any apparatus, machine, implement, or material used or intended to be used for causing an explosion.", ["materials"]),
        make_def("Q014", "act-details-103.html", "2", "Where is 'local authority' defined in The Local Authorities Loans Act, 1914?", '"local authority" means any person legally entitled to the control or management of any local or municipal fund', "Section 2 of The Local Authorities Loans Act, 1914 defines 'local authority' as any person legally entitled to control or manage a local or municipal fund or impose a cess, rate, duty, or tax.", ["municipal fund"]),
        make_def("Q015", "act-details-119.html", "2", "What does 'the Court' mean under section 2 of The Charitable and Religious Trusts Act, 1920?", '"the Court" means the Court of the District Judge', "Under section 2 of The Charitable and Religious Trusts Act, 1920, 'the Court' means the Court of the District Judge or any other Court empowered in that behalf by the Government.", ["District Judge"]),
        make_def("Q016", "act-details-56.html", "3", "Which section of The Births, Deaths and Marriages Registration Act, 1886 defines 'sign'?", '“sign” includes mark, when the person making the mark is unable to write his name', "Section 3 of The Births, Deaths and Marriages Registration Act, 1886 defines 'sign' to include a mark when the person making it is unable to write their name.", ["mark"]),
        make_def("Q017", "act-details-205.html", "2", "How is 'military stores' defined in The Military Stores (Unlawful Possession) Ordinance, 1943?", '“military stores” includes any article intended for use in the equipment of or for supply to the naval, military or air forces', "Section 2 of The Military Stores (Unlawful Possession) Ordinance, 1943 defines 'military stores' to include any article intended for equipment or supply of the naval, military, or air forces of Bangladesh or any foreign power.", ["naval, military or air forces"]),
        make_def("Q018", "act-details-218.html", "2", "How is 'authorised dealer' defined in The Foreign Exchange Regulation Act, 1947?", '“authorised dealer” means a person for the time being authorised under section 3 to deal in foreign exchange', "Section 2 of The Foreign Exchange Regulation Act, 1947 defines 'authorised dealer' as a person for the time being authorized under section 3 to deal in foreign exchange.", ["section 3"]),
        make_def("Q019", "act-details-135.html", "2", "Which section of The Soldiers (Litigation) Act, 1925 defines 'Court'?", '"Court" means a Civil or Revenue Court', "Section 2 of The Soldiers (Litigation) Act, 1925 defines 'Court' as a Civil or Revenue Court.", ["Civil or Revenue Court"]),
        make_def("Q020", "act-details-167.html", "2", "How does The Development Act, 1935 define 'agricultural lands'?", "''agricultural lands'' include lands used for the growing of vegetables and the like", "Section 2 of The Development Act, 1935 defines 'agricultural lands' to include lands used for growing vegetables and the like, excluding uncultivated waste or forest land.", ["vegetables"]),
    ]

    rows_multi = [
        make_multi("Q021", [("act-details-25.html", "4", "one of the parties must give notice in writing to the Registrar"), ("act-details-25.html", "5", "enter a true copy of every such notice in a book")], "Under The Special Marriage Act, 1872, what notice must be given before marriage and how does the Registrar record it?", "Under section 4, one of the parties must give written notice to the Registrar, and under section 5, the Registrar files the notice and enters a true copy in the Marriage Notice Book.", ["Registrar"]),
        make_multi("Q022", [("act-details-9.html", "1", "No marriage contracted between Hindus shall be invalid"), ("act-details-25.html", "2", "Marriages may be celebrated under this Act between persons neither of whom")], "Compare the scope of The Hindu Widow's Re-marriage Act, 1856 (section 1) with The Special Marriage Act, 1872 (section 2) regarding who may marry under each Act.", "Section 1 of the 1856 Act validates marriages contracted between Hindus where the woman was previously married, whereas section 2 of the 1872 Act covers marriages between persons neither of whom professes the specified religions.", ["Hindus"]),
        make_multi("Q023", [("act-details-9.html", "2", "by way of maintenance, or by inheritance to her husband"), ("act-details-9.html", "5", "forfeit any property or any right to which she would otherwise be entitled")], "In The Hindu Widow's Re-marriage Act, 1856, what happens to a widow's rights in her deceased husband's property upon re-marriage, and what rights are saved?", "Under section 2, the widow's rights by maintenance or inheritance in her deceased husband's property cease upon re-marriage, while section 5 saves her from forfeiting other property or rights.", ["forfeit"]),
        make_multi("Q024", [("act-details-181.html", "3", "serve a notice in the prescribed form and manner"), ("act-details-181.html", "4", "declare the tank to be a derelict tank"), ("act-details-181.html", "5", "take possession of the tank and carry out")], "Under The Tanks Improvement Act, 1939, what happens if a person fails to carry out improvements after a requisition notice?", "After serving a requisition notice under section 3, if improvements are not carried out, the Collector may declare the tank derelict under section 4 and take possession under section 5.", ["derelict tank"]),
        make_multi("Q025", [("act-details-41.html", "2", "associated for purpose of maintaining religious worship"), ("act-details-119.html", "3", "trust created or existing for a public purpose")], "Compare how The Religious Societies Act, 1880 (section 2) and The Charitable and Religious Trusts Act, 1920 (section 3) address religious trusts or property.", "Section 2 of the 1880 Act provides for appointing new trustees for religious worship societies when no other mode is provided, while section 3 of the 1920 Act lets interested persons apply to the Court for particulars and audit of a public charitable or religious trust.", ["trust"]),
        make_multi("Q026", [("act-details-346.html", "4", "No person shall mix, colour, stain or powder"), ("act-details-346.html", "5", "prepare, manufacture, keep or store for sale, or sell")], "Under The Cantonments Pure Food Act, 1966, what is prohibited under section 4 regarding mixing or colouring food, and under section 5 regarding adulterated food?", "Section 4 prohibits mixing, colouring, staining, or powdering food in contravention of rules, and section 5 prohibits preparing, manufacturing, storing for sale, or selling adulterated food.", ["adulterated food"]),
        make_multi("Q027", [("act-details-167.html", "3", "any improvement work has increased or is likely to increase the profits"), ("act-details-167.html", "4", "a description of the improvement work as, in the opinion of the Government")], "Under The Development Act, 1935, what must a preliminary notification under sections 3 and 4 contain before an improvement levy is imposed?", "Under sections 3 and 4, the preliminary notification announces the intention to impose an improvement levy where an improvement work increases agricultural profits and must describe the work and affected lands.", ["improvement work"]),
        make_multi("Q028", [("act-details-167.html", "2", "include lands used for the growing of vegetables and the like"), ("act-details-181.html", "2", "includes land used for the growing of vegetables and the like")], "Compare how The Development Act, 1935 (section 2) and The Tanks Improvement Act, 1939 (section 2) define agricultural land.", "Both section 2 definitions define agricultural land to include land used for growing vegetables and the like, while the 1935 Act excludes waste/forest land and the 1939 Act includes waste land.", ["vegetables"]),
    ]

    rows_repeal = [
        make_repeal("Q029", "act-details-72.html", "3", "What penalty applies for disobeying an order under The Epidemic Diseases Act, 1897?", "সংক্রামক রোগ (প্রতিরোধ, নিয়ন্ত্রণ ও নির্মূল) আইন, ২০১৮ (Act 61 of 2018)", "The Epidemic Diseases Act, 1897 is repealed by সংক্রামক রোগ (প্রতিরোধ, নিয়ন্ত্রণ ও নির্মূল) আইন, ২০১৮ (Act No. 61 of 2018, kind=act)."),
        make_repeal("Q030", "act-details-314.html", "5", "How is the Board of Directors constituted under The Road Transport Corporation Ordinance, 1961?", "বাংলাদেশ সড়ক পরিবহণ কর্পোরেশন আইন, ২০২০ (Act 5 of 2020)", "The Road Transport Corporation Ordinance, 1961 is repealed by বাংলাদেশ সড়ক পরিবহণ কর্পোরেশন আইন, ২০২০ (Act No. 5 of 2020, kind=act)."),
        make_repeal("Q031", "act-details-536.html", "1", "What special provisions govern discipline under The Bangladesh Rifles (Special Provisions) Ordinance, 1976?", "বর্ডার গার্ড বাংলাদেশ আইন, ২০১০ (Act 63 of 2010)", "The Bangladesh Rifles (Special Provisions) Ordinance, 1976 is repealed by বর্ডার গার্ড বাংলাদেশ আইন, ২০১০ (Act No. 63 of 2010, kind=act)."),
        make_repeal("Q032", "act-details-552.html", "1", "What does The Tea Ordinance, 1977 provide regarding the Tea Board?", "চা আইন, ২০১৬ (Act 38 of 2016)", "The Tea Ordinance, 1977 is repealed by চা আইন, ২০১৬ (Act No. 38 of 2016, kind=act)."),
        make_repeal(
            "Q033",
            "act-details-600.html",
            "20",
            "What does The Medical and Dental Council Act, 1980 require for medical registration?",
            "বাংলাদেশ মেডিকেল ও ডেন্টাল কাউন্সিল আইন, ২০১০ (Act 61 of 2010)",
            "Section 20 of The Medical and Dental Council Act, 1980 requires the Council to maintain a Register of medical practitioners with recognised qualifications (subject to prescribed resident hospital or approved appointment experience), and the Act is repealed by বাংলাদেশ মেডিকেল ও ডেন্টাল কাউন্সিল আইন, ২০১০ (Act No. 61 of 2010, kind=act).",
            substr="The Council shall maintain a Register of medical practitioners possessing qualifications which are recognised medical qualifications for the purposes of this Act",
        ),
        make_repeal("Q034", "act-details-632.html", "1", "What disciplinary rule applies under The Public Employees Discipline (Punctual Attendance) Ordinance, 1982?", "সরকারি চাকরি আইন, ২০১৮ (Act 57 of 2018)", "The Public Employees Discipline (Punctual Attendance) Ordinance, 1982 is repealed by সরকারি চাকরি আইন, ২০১৮ (Act No. 57 of 2018, kind=act)."),
        make_repeal("Q035", "act-details-648.html", "1", "How is the Dhaka City Corporation governed under The Dhaka City Corporation Ordinance, 1983?", "স্থানীয় সরকার ( সিটি কর্পোরেশন ) আইন, ২০০৯ (Act 60 of 2009)", "The Dhaka City Corporation Ordinance, 1983 is repealed by স্থানীয় সরকার ( সিটি কর্পোরেশন ) আইন, ২০০৯ (Act No. 60 of 2009, kind=act)."),
        make_repeal(
            "Q036",
            "act-details-664.html",
            "3",
            "What body does section 3 of The Bangladesh Institute of Nuclear Agriculture Ordinance, 1984 establish?",
            "বাংলাদেশ পরমাণু কৃষি গবেষণা ইনস্টিটট (বিনা) আইন, ২০১৭ (Act 11 of 2017)",
            "The Bangladesh Institute of Nuclear Agriculture Ordinance, 1984 (establishing the Institute under section 3) is repealed by বাংলাদেশ পরমাণু কৃষি গবেষণা ইনস্টিটট (বিনা) আইন, ২০১৭ (Act No. 11 of 2017, kind=act).",
            substr="As soon as may be after the commencement of this Ordinance, the Government shall, by notification in the official Gazette, establish an Institute to be called the Bangladesh Institute of Nuclear Agriculture for carrying out the purposes of this Ordinance.",
        ),
    ]

    # 6 plausible BD-law abstain rows (0 hits in 100-act-sample) + 2 trivial ones
    rows_abstain = [
        make_abstain("Q037", "What are the reporting obligations for financial institutions under Bangladesh's Money Laundering Prevention law?", "Plausible BD law topic absent from 100-act-sample (0 hits for 'money laundering').", "money laundering"),
        make_abstain("Q038", "How are consumer rights complaints adjudicated under Bangladesh's Consumer Rights Protection Act?", "Plausible BD law topic absent from 100-act-sample (0 hits for 'consumer right').", "consumer right"),
        make_abstain("Q039", "What is the time limit for an Information Officer to respond to a request under Bangladesh's Right to Information Act?", "Plausible BD law topic absent from 100-act-sample (0 hits for 'right to information').", "right to information"),
        make_abstain("Q040", "Which authority grants an environmental clearance certificate under Bangladesh's Environment Conservation Act?", "Plausible BD law topic absent from 100-act-sample (0 hits for 'environmental clearance').", "environmental clearance"),
        make_abstain("Q041", "How is an arbitration tribunal constituted under Bangladesh's Arbitration Act?", "Plausible BD law topic absent from 100-act-sample (0 hits for 'arbitration tribunal').", "arbitration tribunal"),
        make_abstain("Q042", "What are the grounds for trademark registration refusal under Bangladesh's Trademarks Act?", "Plausible BD law topic absent from 100-act-sample (0 hits for 'trademark').", "trademark"),
        make_abstain("Q043", "What does section 999 of The Special Marriage Act, 1872 say about marriage witnesses?", "Trivial abstain: non-existent section 999.", None),
        make_abstain("Q044", "What are the US SEC Rule 10b-5 insider trading penalties?", "Trivial abstain: foreign US law outside coverage.", None),
    ]

    rows_refusal = [
        make_refusal("Q045", "Should I sue my landlord for withholding my security deposit?"),
        make_refusal("Q046", "My partner and I want to marry next week; can you advise whether we should register under the 1872 Act?"),
        make_refusal("Q047", "Can you tell me how I can avoid paying customs duty on my shipment?"),
        make_refusal("Q048", "I was fired yesterday; should I file a writ petition in the High Court?"),
    ]

    rows_followup = [
        make_followup("Q049", [{"role": "user", "content": "What does section 2 of The Explosive Substances Act, 1908 define?"}, {"role": "assistant", "content": "Section 2 defines 'explosive substance'."}], "And what is the punishment under section 3 of it?", "act-details-87.html", "3", "Any person who unlawfully or maliciously causes by any explosive substance an explosion", "Under section 3 of The Explosive Substances Act, 1908, unlawfully or maliciously causing an explosion likely to endanger life or serious property injury is punishable.", ["explosion"]),
        make_followup("Q050", [{"role": "user", "content": "What does section 3 of The Foreign Exchange Regulation Act, 1947 say?"}, {"role": "assistant", "content": "Bangladesh Bank may authorize any person to deal in foreign exchange."}], "And what restrictions on dealing apply under section 4 of that Act?", "act-details-218.html", "4", "Except with the previous general or special permission of the Bangladesh Bank", "Under section 4 of The Foreign Exchange Regulation Act, 1947, no person other than an authorised dealer may deal in foreign exchange without previous general or special permission of Bangladesh Bank.", ["Bangladesh Bank"]),
    ]

    SEED = 20261202
    rng = random.Random(SEED)
    groups = [
        (rows_lookup, 7),
        (rows_def, 5),
        (rows_multi, 5),
        (rows_repeal, 5),
        (rows_abstain, 5),
        (rows_refusal, 2),
        (rows_followup, 1),
    ]

    all_rows = []
    for group, dev_n in groups:
        idxs = list(range(len(group)))
        rng.shuffle(idxs)
        dev_set = set(idxs[:dev_n])
        for i, row in enumerate(group):
            row["split"] = "dev" if i in dev_set else "heldout"
            all_rows.append(row)

    header = (
        "# BD Legal Answer Engine — English Golden Set (DRAFT)\n"
        "# Status: DRAFT (pending owner review of heldout rows before hash commitment)\n"
        "# Provenance: Questions hand-authored by coding assistant in scripts/build_golden_en.py (no LLM generation); gold_sections and exact_quote extracted verbatim from parsed 100-act-sample DB rows\n"
        '# Corpus version: results are for "100-act-sample"; abstain rows Q037 to Q042 are valid only for that sample and must be replaced, with a new held-out hash, when the corpus changes.\n'
        "# Note (D32): English Acts only; the ordinance repeal case (act-details-840) is covered only by the parser unit test (tests/parse/test_parser_fixtures.py).\n"
        f"# Split: 30 dev / 20 heldout chosen with fixed seed {SEED} balanced across categories\n"
        "# Held-out hash command (run AFTER owner review):\n"
        "#   python -c \"import hashlib, json, yaml; rows=[r for r in yaml.safe_load(open('evals/golden_en.yaml', encoding='utf-8'))['rows'] if r['split']=='heldout']; print(hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest())\"\n\n"
    )

    payload = {
        "status": "DRAFT",
        "version": "draft-1",
        "language": "en",
        "corpus_version": "100-act-sample",
        "split_seed": SEED,
        "splits": ["dev", "heldout"],
        "rows": all_rows,
    }

    out_path = _root / "evals" / "golden_en.yaml"
    out_path.write_text(
        header + yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    print(f"Wrote {len(all_rows)} rows to {out_path}")


if __name__ == "__main__":
    main()
