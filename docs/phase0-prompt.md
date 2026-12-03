# Phase 0 prompt

Paste this as the first message to the coding agent. Phase 0 is plan-only. It makes at most 10 requests to real sites and changes no code.

```
Project: BD Legal Answer Engine (own crawler, own index, cited answers over
Bangladesh statutes). Read AGENTS.md first, then the files it names.

Phase 0 is PLAN ONLY. Do not create code or crawl beyond the preflight below.

Preflight (at most 10 real requests, identifying User-Agent, 2 seconds between
requests, no page bodies in logs):
1. Fetch robots.txt for bdlaws.minlaw.gov.bd and supremecourt.gov.bd. Report the
   rules and any Crawl-delay. Look for terms of use. If either forbids automated
   access, stop and report. Do not look for a workaround.
2. Fetch the chronological index page. Count the Acts and describe pagination.
3. Fetch up to 6 act pages: a recent one, an old one, one with many footnotes,
   a repealed one, and the print view of one of them. Save trimmed excerpts as
   fixtures (open decision D3). Do not commit raw pages.
4. In the raw HTML, check whether the text is server-rendered and whether any
   characters are garbled. Say how the repeal notice appears, in English and in
   Bangla, and where on the page.
5. Update docs/source-inventory.md with verified facts and dates.

Then write a plan with:
A. Findings: what is confirmed, what is not, and what changed from the docs.
B. Repo layout and the first Alembic migration sketch, following
   docs/data-model.md. Flag anything in the docs that looks wrong.
C. Estimated number of Acts, sections and chunks, and the embedding cost, with
   your assumptions stated.
D. W1 to W5 as steps. Each step has a verify command and an expected result.
E. Open decisions from docs/open-decisions.md that you need answered, as short
   questions with your recommendation.
F. What you would cut, and why.

Then STOP and wait for my reply "approved". No secrets in output, no push, no
paid API calls, no dependency added without asking, short human comments.
```
