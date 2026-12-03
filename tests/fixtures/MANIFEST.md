# Parser Fixture Manifest

> **Do not commit any fixture until Open Decision D3 is confirmed against the source terms of use.**

All Phase 0b and Phase 0d fixtures were converted from `utf-16` to `UTF-8` and trimmed to excerpts only.

## Phase 0d Fixtures (Full Section / Footnote / Repeal Excerpts)

| File | Source URL | Date Fetched | Original Encoding | Covers | Trimming Method |
|---|---|---|---|---|---|
| `p0d_act_367_repeals.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-367.html` | 2026-11-29 | `utf-16` | Header + English repeal-clause section (`151. Repeals`) with subsections | Header (`bg-act-section`) + section `151` `div.row.lineremoves` block |
| `p0d_act_1001_bn_repeal.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-1001.html` | 2026-11-29 | `utf-16` | Bangla Act header + 4 consecutive sections including section `4` (`রহিতকরণ`) | Header + first 4 `div.row.lineremoves` blocks |
| `p0d_act_209_repealed_sections.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-209.html` | 2026-11-29 | `utf-16` | `section.bt-act-repealed` Bangla banner + 3 consecutive sections with subsections & inline `span.footnote` | Header + `bt-act-repealed` banner + first 3 `div.row.lineremoves` blocks |
| `p0d_act_430_footnotes.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-430.html` | 2026-11-29 | `utf-16` | Header + 4 consecutive sections with subsections & inline `span.footnote` definitions | Header + first 4 `div.row.lineremoves` blocks |

## Phase 0b Fixtures (Header / Preamble Language-Comparison Excerpts)

| File | Source URL | Date Fetched | Original Encoding | Covers | Trimming Method |
|---|---|---|---|---|---|
| `p0b_act_1_{en,bn}.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-1.html?lang={en,bn}` | 2026-11-29 | `utf-16` | Header, preamble, section 1 `txt-head` + `span.footnote` | First 4,500 chars from `section.bg-act-section` |
| `p0b_act_209_{en,bn}.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-209.html?lang={en,bn}` | 2026-11-29 | `utf-16` | Header, `bt-act-repealed` banner, preamble + `span.footnote` | First 4,500 chars from `section.bg-act-section` |
| `p0b_act_367_{en,bn}.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-367.html?lang={en,bn}` | 2026-11-29 | `utf-16` | Header (empty `h4`/`publish-date`), preamble + `span.footnote` | First 4,500 chars from `section.bg-act-section` |
| `p0b_act_430_{en,bn}.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-430.html?lang={en,bn}` | 2026-11-29 | `utf-16` | Header, preamble + `span.footnote` | First 4,500 chars from `section.bg-act-section` |
| `p0b_act_1001_{en,bn}.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-1001.html?lang={en,bn}` | 2026-11-29 | `utf-16` | Bangla header & preamble (proves `?lang=` only changes chrome) | First 4,500 chars from `section.bg-act-section` |

## Phase 0 Fixtures (Early Excerpts — Mostly Nav-Only)

| File | Source URL | Date Fetched | Original Encoding | Covers | Trimming Method |
|---|---|---|---|---|---|
| `act_1_old.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-1.html` | 2026-11-29 | `utf-16` (decoded via httpx) | **nav-only** (volume dropdown shell) | First 5,000 chars from first `<section>` |
| `act_209_repealed.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-209.html` | 2026-11-29 | `utf-16` (decoded via httpx) | **nav-only** (volume dropdown shell) | First 5,000 chars from first `<section>` |
| `act_367_constitution.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-367.html` | 2026-11-29 | `utf-16` (decoded via httpx) | **nav-only** (volume dropdown shell) | First 5,000 chars from first `<section>` |
| `act_430_sample.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-430.html` | 2026-11-29 | `utf-16` (decoded via httpx) | **nav-only** (volume dropdown shell) | First 5,000 chars from first `<section>` |
| `act_1001_newer.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-1001.html` | 2026-11-29 | `utf-16` (decoded via httpx) | **nav-only** (volume dropdown shell) | First 5,000 chars from first `<section>` |
| `act_details_209_print.excerpt.html` | `http://bdlaws.minlaw.gov.bd/act-details-209.html` | 2026-11-29 | `utf-16` (decoded via httpx) | Header, `bt-act-repealed` banner, preamble + `span.footnote` | First 5,000 chars from first `<section>` |
