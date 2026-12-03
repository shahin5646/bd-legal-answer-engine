# Source inventory

What is known, and not known, about the official sources. Initial observations were made on 2026-11-27, and **Phase 0 preflight verification** (9 polite HTTP requests with `BDLegalEngineBot/0.1 (+contact: shahinsmnok99@gmail.com)`, 2.2s delay) was completed on **2026-11-29**.

## 1. bdlaws.minlaw.gov.bd (statutes)

| Topic | Observed | Status |
|---|---|---|
| `robots.txt` | `User-agent: *` / `Allow: /` (HTTP 200, 23 bytes, no `Disallow`, no `Crawl-delay`) | **Verified 2026-11-29** |
| Terms of use | No terms of use found on the site; the footer shows only the copyright line. Owner checked in a browser on 2026-11-29. Terms are silent; copyright status of statute text is unresolved. See D1 and D3 in `open-decisions.md` | **Owner confirmed 2026-11-29** |
| Listing pages | `laws-of-bangladesh-chronological-index.html` is a single ~2.62 MB server-rendered HTML page (no pagination) listing **1,688 unique `/act-<n>.html` links** | **Verified 2026-11-29** |
| Act page URL patterns | `act-<n>.html` is the Act TOC/navigation page (with volume dropdown & link to `/act-details-<n>.html`); `act-details-<n>.html` ("view-full-law-button" / print view) holds the **entire Act text + inline footnotes** on one page | **Verified 2026-11-29** (`act-209` vs `act-details-209`) |
| Language | Mixed in the index: older/pre-1987 Acts are in English (e.g. `act-1`, `act-209`, `act-367`, `act-430`), while many newer Acts are Bangla-only (e.g. `act-1001.html`: `নির্দিষ্টকরণ (২০০৭-০৮ অর্থ বৎসর) আইন, ২০০৯`) | **Verified 2026-11-29** |
| Server rendering & encoding | Fully server-rendered HTML (`text/html;charset=UTF-16`), 0 `U+FFFD` replacement characters across all 6 sampled pages | **Verified 2026-11-29** |
| HTTP caching & speed | `ETag` and `Last-Modified` are **not sent** (`None` on all 6 sampled pages); response times were `0.12s–0.67s` for `act-<n>.html` and `2.39s` for `act-details-209.html` (181 KB) | **Verified 2026-11-29** (freshness must use `content_hash`) |
| Older site | A link to `http://old.bdlaws.minlaw.gov.bd/` exists | seen; a possible source of duplicate pages |
| Coverage | The page description says the collection holds acts, ordinances and President's Orders, and leaves out regulations and purely amending laws | seen; the product must state this |
| Repeal notice | On `act-209.html` and `act-details-209.html` (The Public Debt Act, 1944), repeal appears prominently above the preamble inside `<section class="bt-act-repealed ...">` + `<strong class="text-danger ...">` in Bangla (`এই আইন সরকারি ঋণ আইন, ২০২২ (২০২২ সনের ১৭ নং আইন) দ্বারা রহিত করা হইয়াছে।`), and the body section carries class `repealed` | **Verified 2026-11-29** |
| Page structure (`act-details`) | `<h3>` title, `<h4>` Act number, `p.publish-date` enactment date, `section.bt-act-repealed` banner (if repealed), preamble, numbered sections, and inline `<span class='footnote' title='...'>` amendment notes | **Verified 2026-11-29** (trimmed excerpts saved in `tests/fixtures/`) |
| Copyright line | "Copyright (c) 2019, Legislative and Parliamentary Affairs Division, Ministry of Law, Justice and Parliamentary Affairs" | seen; terms of use not found on the pages read |

## 2. supremecourt.gov.bd (judgments; stretch goal)

| Topic | Observed | Status |
|---|---|---|
| `robots.txt` | HTTP 404 (no `robots.txt` file present) | **Verified 2026-11-29** |
| Bulletin PDFs | `https://supremecourt.gov.bd/resources/bulletin/<n>_SCOB_<year>.pdf` (examples `1_SCOB_2015.pdf` to `19_SCOB_2024.pdf`) | seen in search results |
| Size | The 2024 volume is about 500,000 characters | reported by the fetch tool |
| Text | English text is extractable. Some Bangla passages show garbled Latin-looking characters, likely a legacy font encoding | reported; confirm |
| Structure | Front matter and judge list; case index by division; summary tables with citation, key words and "Key Ratio" with paragraph references; full judgments with citation, bench, case number, dates, numbered paragraphs | reported |
| Citation format | Example "19 SCOB [2024] AD 1"; judgments cite other reports such as DLR and BLC | reported |

## 3. Other sources named in the earlier research assistant (not examined)

`lawjusticediv.gov.bd` (gazettes and orders), `barcouncil.gov.bd`, and a newspaper law section. Not checked for crawlability or terms. Out of scope until Phase 0 says otherwise.

## 4. Remaining items to verify in W1/W2

- Exact count of English-language vs. Bangla-only Acts among the 1,688 listed Acts (determined during W1 index parse / W2 coverage report).
- Whether `bdlaws` uses any additional English repeal-banner wording on other repealed Acts beyond `<section class="bt-act-repealed">` / Bangla notice.
- How to distinguish consolidated vs. unamended Acts cleanly from footnotes.

## 5. Third-party limits that shape the plan

| Service | Limit | Source (checked 2026-11-27) |
|---|---|---|
| Supabase free plan | A project is paused after inactivity (a 7-day window with too little database activity). A paused project can be restored for up to one year | https://supabase.com/docs/guides/platform/free-project-pausing |
| Cohere trial keys | Rerank: 10 requests per minute. 1,000 API calls per month. Described as evaluation keys; production keys are the paid option | https://docs.cohere.com/docs/rate-limits |

## Phase 0b (checked 2026-11-29)

10 polite HTTP requests (`2.2s` delay, `BDLegalEngineBot/0.1 (+contact: shahinsmnok99@gmail.com)`) against `act-details-<n>.html?lang=en` and `?lang=bn` for 5 Acts (`209`, `1`, `367`, `430`, `1001`). Sample size `N = 5` is too small for rates; counts are reported as `n of N`.

- **Explicit encoding:** All `10 of 10` responses decoded cleanly with explicit `utf-16` (HTTP `200`).
- **Effect of `?lang=en` vs `?lang=bn`:** On all `5 of 5` sampled Acts, `?lang=en` and `?lang=bn` only changed the site navigation/chrome (~300 Bangla chars vs ~400 English chars), **not** the statute text itself. `4 of 5` (`209`, `1`, `367`, `430`) had English titles and bodies in both `?lang=en` and `?lang=bn`; `1 of 5` (`1001`) had Bangla title, Act number, date, and body in both `?lang=en` and `?lang=bn`.
- **Section & footnote parity:** `5 of 5` Acts had identical section counts (`29`, `1`, `170`, `8`, `4`) and footnote counts (`11`, `3`, `106`, `12`, `0`) across `?lang=en` and `?lang=bn`.
- **Metadata presence:** `5 of 5` had a title; `4 of 5` (`209`, `1`, `430`, `1001`) had Act number, year, and date, while `1 of 5` (`367`, The Constitution) had empty `<h4>` and empty `p.publish-date` (`act_no`, `year`, `enacted_on` must remain nullable).
- **Repeal banner (`section.bt-act-repealed`):** Present on `1 of 5` (`209` — The Public Debt Act, 1944) in both `?lang=en` and `?lang=bn`, identical Bangla text naming the repealing Act (`সরকারি ঋণ আইন, ২০২২ (২০২২ সনের ১৭ নং আইন)`), with **no `<a href>` link** inside the banner.
- **Chronological index & Government Debt Act 2022:** Not saved during Phase 0, so offline count of `?lang=` links, per-language Act split across all 1,688 Acts, and whether Government Debt Act 2022 is listed remain `TBD: owner?` until the W1 index crawl. Trimmed UTF-8 excerpts saved in `tests/fixtures/p0b_*.excerpt.html`.
- **Phase 0c fixture audit & totals (checked 2026-11-29, 0 requests):**
  - **Total real requests used so far:** `19` (`9` in Phase 0 + `10` in Phase 0b).
  - **Fixture completeness:** All 16 saved excerpts (`6` Phase 0 + `10` Phase 0b) are too thin to build a full parser from: the 5 `act_<n>` excerpts are nav-only, and the 11 `act-details-<n>` excerpts are header/preamble-only (`0 of 16` contain subsections or repeal-clause sections; only `p0b_act_1_{en,bn}` reached a `txt-head`). Fixing this requires 4–5 additional approved requests.
  - **Observed URL forms linking to the same Act (from saved pages):** `/act-<n>.html`, `/act-details-<n>.html`, `/act-details-<n>.html?lang=en`, `/act-details-<n>.html?lang=bn` (5,064 vs 1,688 index link ratio: `TBD: owner?` because index HTML was not saved).
  - **Terms of use (`bdlaws`):** Not checked (no terms-of-use link appeared in the chronological index HTML on 2026-11-29; dedicated terms page was never fetched).
  - **Open facts (`TBD: owner?`):** language split of all 1,688 Acts, banner rate on all repealed Acts, and whether the Act that repealed the Public Debt Act 1944 (Government Debt Act 2022) is listed and in which language.

## Phase 0d (checked 2026-11-29)

4 polite HTTP requests (`2.2s` delay, `BDLegalEngineBot/0.1 (+contact: shahinsmnok99@gmail.com)`) to `act-details-{367,1001,209,430}.html` without `?lang=`, saved raw `utf-16` bytes to `data/raw/` (gitignored), and cut trimmed UTF-8 fixtures in `tests/fixtures/` (`MANIFEST.md`).

- **Total real requests used:** `23` (`9` Phase 0 + `10` Phase 0b + `4` Phase 0d).
- **HTTP caching headers (`ETag` / `Last-Modified`):** Absent (`None`) on `4 of 4` sampled `bdlaws` Act pages (`367`, `1001`, `209`, `430`). Freshness re-crawls must use `content_hash`.
- **Verified DOM selectors on `act-details-<n>.html`:**
  - **Section block:** `div.row.lineremoves` (carries extra `repealed` class on repealed Acts, e.g. `act-details-209`).
  - **Section heading:** `div.txt-head` inside `div.row.lineremoves`.
  - **Section body & subsections:** `div.txt-details` inside `div.row.lineremoves`.
  - **Footnotes:** Inline `<span class='footnote' title='...'>` inside headings/preamble/section bodies.
  - **Repeal banner:** `section.bt-act-repealed` (`<strong class="text-danger text-center text-style-repealed">`) above the preamble.
  - **Repeal-clause sections:** Standard `div.row.lineremoves` blocks (e.g. `151. Repeals` in `act-details-367`, section `৪। রহিতকরণ` in `act-details-1001`).
