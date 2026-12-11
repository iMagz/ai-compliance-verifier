# VendorGuard AI

VendorGuard AI is a front-end prototype for a vendor compliance and risk assessment workspace. It is based on the project requirements and reference screens from the Module 1, Module 4, and Module 7 assignments.

## Run locally

Install and launch Ollama, then pull the default model. Keep Ollama running while VendorGuard runs. [Ollama installation guide](https://docs.ollama.com/macos)

```bash
ollama pull qwen3:4b-instruct
ollama list
curl --fail http://127.0.0.1:11434/api/tags
```

Install the Python dependency and start VendorGuard from the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python server.py
```

Open [VendorGuard](http://localhost:4173/), select a vendor, and click **Grade Vendor**. Reports and vendor decisions are stored in `data/vendorguard.sqlite3`.

## Local model implementation

1. The browser sends the vendor details to `POST /api/research`. The Python server verifies the configured model through Ollama's local `/api/show` endpoint, gathers the available evidence, and assigns an ID to each selected excerpt.
2. `ollama_model.py` calls `POST http://127.0.0.1:11434/api/chat` with the assessment instructions and evidence. It passes a JSON schema in the `format` field for the score, summary, and findings with evidence IDs. The request uses a bounded response length. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)
3. The Python server validates the response, resolves IDs against the original sources, and derives the letter grade and risk label. The browser saves the assessment to SQLite through the local API. Approve and deny decisions are made separately in the vendor assessment.
4. Websites and public catalogs are retrieved over the network. Evidence is sent to the Ollama service on this computer for inference. If Ollama is unavailable or returns an invalid assessment, VendorGuard displays the error and stops before saving a report.

To try another local model, pull a model that supports chat and structured JSON, then restart VendorGuard with its exact tag. For example, after pulling `qwen3:8b` you can run the server as follows.

```bash
VENDORGUARD_OLLAMA_MODEL=qwen3:8b python server.py
```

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
- Broad web search uses DuckDuckGo's HTML results; it is best-effort and not an exhaustive internet crawl. The workflow opens up to six external result pages. PDF, DOCX, and plain-text attachments are text-extracted when supported; image-only or unreadable files remain available for human review but are not analyzed.
- NVD keyword hits, web search matches, and industry-context matches are candidates, not verified vulnerabilities or incidents. Self-reported certification mentions are not independently validated. A high score or no matches is not proof of trustworthiness; human review remains required. The workflow does not verify security controls, ownership, financial health, or legal standing.
- The configured local model generates the preliminary score, rationale, and findings from selected evidence excerpts and source coverage.
- Collection continues when public sources return empty results or are unavailable. NVD search terms are queried independently; unavailable sources and possible web matches are recorded while the remaining sources continue. A missing match is not a clean bill of health.
- SQLite-backed report database outside the webpage, so generated reports remain available when the webpage is closed.

The webpage uses the local Python API for all report reads and writes. There is no browser-local database fallback; start `server.py` before opening the app.

To invite a vendor, select **Add vendor** and send the generated questionnaire link. The vendor can open the link independently of the risk manager app. After submission, the vendor is written to `data/vendorguard.sqlite3`; the manager app refreshes the list automatically. Keep `server.py` running even when opening `index.html` directly; the app now connects to port 4173 automatically in that case.
