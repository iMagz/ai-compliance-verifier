# VendorGuard AI

VendorGuard AI is a front-end prototype for a vendor compliance and risk assessment workspace. It is based on the project requirements and reference screens from the Module 1, Module 4, and Module 7 assignments.

## Run locally

Install the PDF text-extraction dependency once, then start the local API and web server:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python server.py
```

Then visit `http://localhost:4173`. The database is stored outside the webpage at `data/vendorguard.sqlite3`.

You can inspect reports without opening the app:

```bash
sqlite3 data/vendorguard.sqlite3 "SELECT id, company_id, score, grade, created_at FROM reports;"
curl http://127.0.0.1:4173/api/reports
```

## Included flows

- Dashboard with portfolio health, risk distribution, priority actions, and review queue.
- Vendor portfolio table with search and clickable vendor rows.
- Vendor research workflow that first reads the company website, submitted privacy/security links, and text-readable uploaded files; it then searches the broader web, CISA KEV, NIST NVD, and local SQLite vendor history.
- Reports save source results, citations, and a preliminary evidence/risk signal score to SQLite and update the vendor's dashboard score.
- Vendor history view with latest grade, risk, next review, and assessment status.
- Add-vendor modal that adds a new vendor to the review queue in the current session.
- Vendor invitation flow that generates a questionnaire link; completed questionnaires create vendors in the external SQLite database and appear in the vendor list automatically.
- Separate browser workflow agents in `agent_receiver.js`, `agent_evaluator.js`, and `agent_sender.js`.
- Browser-safe AI token configuration placeholder in `ai_token.js`; real provider keys should remain server-side and should not be committed.
- Broad web search uses DuckDuckGo's HTML results; it is best-effort and not an exhaustive internet crawl. The workflow opens up to six external result pages. PDF, DOCX, and plain-text attachments are text-extracted when supported; image-only or unreadable files remain available for human review but are not analyzed.
- NVD keyword hits, web search matches, and industry-context matches are candidates, not verified vulnerabilities or incidents. Self-reported certification mentions are not independently validated. A high score or no matches is not proof of trustworthiness; human review remains required. The workflow does not verify security controls, ownership, financial health, or legal standing.
- The preliminary score starts at 70/100. It adds up to 31 points for accessible vendor evidence and opened web pages, and subtracts 15 points per possible CISA company/domain match (up to 45), 5 points per separate CVSS 9+ NVD candidate (up to 25), and 10 points per independent web domain with possible incident language (up to 20). Matching local history can cap the score at the previous result. This is a triage heuristic, not a certification or approval decision.
- Empty results or unavailable sources do not stop the workflow. NVD search terms are queried independently; unavailable sources and possible web matches are recorded while the remaining sources continue. A missing match is not a clean bill of health.
- SQLite-backed report database outside the webpage, so generated reports remain available when the webpage is closed.

The webpage uses the local Python API for all report reads and writes. There is no browser-local database fallback; start `server.py` before opening the app.

To invite a vendor, select **Add vendor** and send the generated questionnaire link. The vendor can open the link independently of the risk manager app. After submission, the vendor is written to `data/vendorguard.sqlite3`; the manager app refreshes the list automatically. Keep `server.py` running even when opening `index.html` directly; the app now connects to port 4173 automatically in that case.
