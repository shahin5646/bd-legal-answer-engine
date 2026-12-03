# Crawl policy

Binding on every line of code that makes a network request. Values marked "proposed" are `ASSUMED (confirm)` until the owner signs them off after Phase 0.

## Rules

| Topic | Rule |
|---|---|
| Permission | Read each site's `robots.txt` and terms before the first crawl request. If automated access is forbidden, stop and report. Record the decision and the date in `source-inventory.md`. bdlaws.minlaw.gov.bd: `robots.txt` allows all; no terms of use found on the site (owner checked 2026-11-29). Courtesy email to the division before the full crawl and before any public demo. |
| Identity | The User-Agent names the bot and a contact address: `BDLegalEngineBot/0.1 (+contact: <email>)`. Never imitate a browser. |
| Rate | At least 2.2 seconds between requests to the same domain (D2, 2026-11-29). Honour a larger `Crawl-delay`. One request in flight per domain. |
| Scope | Only URLs listed in the seed set and the links the parser extracts from them, inside the allow-listed domains. No other domains. |
| Conditional requests | Send `If-None-Match` and `If-Modified-Since` when the page was fetched before. A 304 costs no re-parse. |
| Errors | Exponential backoff on 429 and 5xx, capped. After 5 consecutive failures, pause that domain for 15 minutes (proposed). On 403 or a block page, stop the domain and report. Never retry in a tight loop. |
| Kill switch | `CRAWL_KILL_SWITCH=true` stops every worker within one request. It is tested. |
| Volume | Daily cap: none for the one-off first crawl of the listed Acts; revisit before scheduled re-crawls. (2026-11-29) |
| Storage | Raw pages go to a gitignored folder or object store. Never commit them. |
| Attribution | Every answer links to the original page and shows the crawl date. Show section excerpts, not bulk copies of the source. Terms are confirmed in W0 (open decision D3). |
| Logging | Log URL, status, delay applied, bytes, worker id and decision (fetched, skipped by robots, skipped as seen, backed off). Never log page bodies. |
| Tests | Use fixtures and the mock site farm. No test touches a real site. |

Observed 2026-11-29: `ETag` and `Last-Modified` headers were absent (`None`) on all 4 sampled `bdlaws.minlaw.gov.bd` Act pages (`act-details-367`, `1001`, `209`, `430`). Freshness uses `content_hash` where these headers are absent.

## Phase 0 preflight (at most 10 real requests)

Use the identifying User-Agent and wait 2 seconds between requests.

1. `robots.txt` for each source (2 requests). Record the rules and any `Crawl-delay`.
2. The chronological index page. Count the Acts and note the pagination.
3. Up to 6 act pages that cover: a recent Act, an old Act, a long Act with many footnotes, a repealed Act, and the same Act in print view. Save trimmed excerpts as parser fixtures (D3).
4. Check the raw HTML for server rendering and for garbled characters.
5. Write the findings into `source-inventory.md` with dates. If anything blocks automated access, stop.

## Mock site farm

`mockweb/` serves about 50 synthetic domains with generated pages, robots rules, slow responses, 429s, 5xx errors, redirects and duplicates. All tests and load tests run against it. It uses invented domain names only, and never the names of real sites.

Signed off by the owner on 2026-11-29 (by instruction).

## What the crawler never does

- Log in, submit forms or bypass a CAPTCHA.
- Ignore `robots.txt`, or a block, because the data would be useful.
- Hide its identity or rotate addresses.
- Run unattended against a real site before the owner has signed this policy.
