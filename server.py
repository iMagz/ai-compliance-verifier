#!/usr/bin/env python3
"""VendorGuard local API and static web server.

Reports are stored in data/vendorguard.sqlite3, outside the webpage runtime.
The database can be inspected directly with sqlite3 or queried over HTTP.
"""

import json
import base64
import binascii
import ipaddress
import io
import re
import secrets
import socket
import sqlite3
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "vendorguard.sqlite3"
PORT = 4173
_research_cache = {}
_page_cache = {}


def fetch_json(url, cache_key, ttl=900):
    cached = _research_cache.get(cache_key)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    request = Request(url, headers={"User-Agent": "VendorGuardAI/1.0 (local vendor risk research)"})
    with urlopen(request, timeout=8) as response:
        result = json.loads(response.read().decode("utf-8"))
    _research_cache[cache_key] = (time.monotonic() + ttl, result)
    return result


def validate_public_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only public HTTP/HTTPS pages can be researched.")
    addresses = {item[4][0] for item in socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError("The page host did not resolve to a public address.")
    return parsed


class PublicOnlyRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        validate_public_url(new_url)
        return super().redirect_request(request, response, code, message, headers, new_url)


def fetch_page(url, limit=600_000, ttl=1800):
    cached = _page_cache.get(url)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    validate_public_url(url)
    request = Request(url, headers={"User-Agent": "VendorGuardAI/1.0 (vendor security research)", "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain"})
    with build_opener(PublicOnlyRedirectHandler()).open(request, timeout=7) as response:
        final_url = response.geturl()
        validate_public_url(final_url)
        content_type = response.headers.get_content_type()
        body = response.read(limit + 1)
    if len(body) > limit:
        body = body[:limit]
    result = {"url": final_url, "contentType": content_type, "body": body}
    _page_cache[url] = (time.monotonic() + ttl, result)
    return result


class PageTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer", "header"):
            self.skip_depth += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer", "header") and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if not self.skip_depth and data.strip():
            self.parts.append(data.strip())


def extract_document_text(content_type, body):
    if content_type in ("text/html", "application/xhtml+xml"):
        parser = PageTextParser()
        parser.feed(body.decode("utf-8", errors="replace"))
        return " ".join(parser.parts)
    if content_type == "text/plain":
        return body.decode("utf-8", errors="replace")
    if content_type == "application/pdf" or body.startswith(b"%PDF"):
        try:
            from pypdf import PdfReader
            return " ".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(body)).pages)
        except Exception:
            return ""
    if content_type in ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
            return " ".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml))
        except (KeyError, zipfile.BadZipFile):
            return ""
    return ""


class DuckDuckGoResultsParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = []
        self.current = None
        self.in_snippet = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = attributes.get("class", "").split()
        if tag == "a" and "result__a" in classes:
            self.current = {"title": "", "url": attributes.get("href", ""), "snippet": ""}
        elif self.results and "result__snippet" in classes:
            self.in_snippet = True

    def handle_data(self, data):
        if self.in_snippet:
            self.results[-1]["snippet"] += data.strip() + " "
        elif self.current is not None and self.current.get("url"):
            self.current["title"] += data.strip() + " "

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.current["title"] = self.current["title"].strip()
            self.results.append(self.current)
            self.current = None
        elif self.in_snippet and tag in ("td", "div"):
            self.in_snippet = False


def parse_search_result_url(url):
    parsed = urlparse(url)
    if parsed.hostname and parsed.hostname.endswith("duckduckgo.com"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        return unquote(target) if target else ""
    return url


def search_web(query):
    endpoint = "https://html.duckduckgo.com/html/?" + urlencode({"q": query})
    page = fetch_page(endpoint, limit=1_000_000, ttl=900)
    parser = DuckDuckGoResultsParser()
    parser.feed(page["body"].decode("utf-8", errors="replace"))
    results = []
    for item in parser.results:
        url = parse_search_result_url(item["url"])
        if url.startswith(("https://", "http://")) and item["title"]:
            results.append({**item, "url": url})
    return results


def text_excerpt(text, limit=360):
    cleaned = " ".join(str(text or "").split())
    return cleaned[:limit] + ("…" if len(cleaned) > limit else "")


def vendor_materials(payload):
    vendor_id = str(payload.get("vendorId", "")).strip()
    links = list(payload.get("privacySecurityLinks") or [])
    attachments = list(payload.get("incidentFiles") or [])
    if vendor_id:
        connection = db_connection()
        try:
            row = connection.execute("SELECT privacy_security_links_json, incident_files_json FROM vendors WHERE id = ?", (vendor_id,)).fetchone()
            if row:
                links = json.loads(row["privacy_security_links_json"] or "[]")
                attachments = json.loads(row["incident_files_json"] or "[]")
        finally:
            connection.close()

    pages = []
    failures = []
    website = str(payload.get("website", "")).strip()
    if website:
        pages.append((website if "://" in website else f"https://{website}", "Company website"))
    for link in links[:20]:
        if link and all(link != existing[0] for existing in pages):
            pages.append((str(link), "Vendor-provided security/privacy link"))

    evidence = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(fetch_page, url): (url, label) for url, label in pages}
        for future in as_completed(futures):
            url, label = futures[future]
            try:
                page = future.result()
                text = extract_document_text(page["contentType"], page["body"])
                evidence.append({"kind": label, "title": urlparse(page["url"]).netloc, "url": page["url"], "text": text[:30_000]})
            except Exception as error:
                failures.append({"url": url, "error": str(error)[:140]})

    attachment_count = 0
    unreadable_files = []
    for file in attachments[:5]:
        try:
            content = base64.b64decode(file.get("contentBase64", ""), validate=True)
            text = extract_document_text(file.get("type", ""), content)
            if text.strip():
                evidence.append({"kind": "Vendor-submitted attachment", "title": file.get("name", "Attachment"), "text": text[:30_000]})
                attachment_count += 1
            else:
                unreadable_files.append(file.get("name", "Attachment"))
        except (binascii.Error, ValueError, TypeError):
            unreadable_files.append(file.get("name", "Attachment"))

    status = "complete" if evidence and not failures else "partial" if evidence or failures else "unavailable"
    summary = {"pagesChecked": sum(1 for item in evidence if item.get("url")),
               "attachmentsRead": attachment_count, "unreadableFiles": unreadable_files,
               "failures": failures,
               "evidence": [{key: value for key, value in item.items() if key != "text"} for item in evidence]}
    return {"source": {"name": "Company website and submitted security materials", "status": status,
                       "matches": len(evidence), "pagesChecked": summary["pagesChecked"],
                       "attachmentsRead": attachment_count, "unreadableFiles": unreadable_files,
                       "failures": failures}, "evidence": evidence, "summary": summary}


def internet_research(company, domain_name, industry):
    queries = [f'"{company}" privacy security', f'"{company}" breach OR security incident', f'"{domain_name}" company security privacy', f'"{company}" "{industry}" security']
    errors = []
    completed_queries = 0
    results = []
    seen = set()
    for query in queries:
        try:
            for result in search_web(query):
                if result["url"] not in seen:
                    seen.add(result["url"])
                    result["query"] = query
                    results.append(result)
            completed_queries += 1
        except Exception as error:
            errors.append(str(error)[:160])
    results = results[:12]

    pages = []
    page_errors = []
    for result in results[:6]:
        try:
            page = fetch_page(result["url"], limit=500_000)
            text = extract_document_text(page["contentType"], page["body"])
            result["pageText"] = text[:20_000]
            pages.append(result)
        except Exception as error:
            result["pageText"] = result.get("snippet", "")
            page_errors.append(str(error)[:120])

    all_errors = errors + page_errors
    status = "complete" if completed_queries == len(queries) and not page_errors else "partial" if completed_queries or results else "unavailable"
    source = {"name": "Broader internet search (DuckDuckGo)", "status": status,
              "matches": len(results), "pagesChecked": len(pages),
              "errors": all_errors[:6],
              "records": [{"title": item["title"], "url": item["url"], "snippet": text_excerpt(item.get("snippet", ""), 300)} for item in results]}
    return source, pages


def normalized_text(value):
    return " ".join("".join(char.lower() if char.isalnum() else " " for char in str(value or "")).split())


def research_vendor(payload):
    company = str(payload.get("company", "")).strip()
    industry = str(payload.get("industry", "")).strip()
    website = str(payload.get("website", "")).strip()
    if not company or not industry or not website:
        raise ValueError("Company name, industry, and website are required for research.")

    host = (urlparse(website if "://" in website else f"https://{website}").hostname or "").lower()
    domain_name = host.removeprefix("www.").split(".")[0]
    company_key = normalized_text(company)
    domain_key = normalized_text(domain_name)
    industry_key = normalized_text(industry)
    company_terms = [term for term in (company_key, domain_key) if len(term) >= 4]
    sources = []
    findings = []
    kev_matches = []
    industry_kev_matches = []
    nvd_matches = []

    # Review the vendor's own site, submitted links, and uploaded files first.
    try:
        material_result = vendor_materials({**payload, "website": website})
    except Exception as error:
        material_result = {"source": {"name": "Company website and submitted security materials", "status": "unavailable", "matches": 0, "message": str(error)[:180]}, "evidence": [], "summary": {"pagesChecked": 0, "attachmentsRead": 0}}
    materials = material_result["evidence"]
    sources.append(material_result["source"])
    material_citations = [({"title": item["title"], "url": item["url"]} if item.get("url") else item["title"]) for item in materials]
    if materials:
        findings.append({"severity": "review", "title": "Vendor-provided privacy and security evidence", "detail": f"Reviewed {material_result['summary']['pagesChecked']} company/vendor web page(s) and extracted text from {material_result['summary']['attachmentsRead']} attachment(s). These are vendor-supplied claims and documents, not independently certified controls.", "citations": material_citations})
    if material_result["summary"].get("unreadableFiles"):
        findings.append({"severity": "attention", "title": "Some attachments could not be read as text", "detail": "Image-only or unsupported documents were retained for human review but could not contribute text to this automated research pass: " + ", ".join(material_result["summary"]["unreadableFiles"]), "citations": []})

    # Then search the open web for independent reporting and context.
    web_source, web_pages = internet_research(company, domain_name, industry)
    sources.append(web_source)
    if web_source["records"]:
        findings.append({"severity": "review", "title": "Additional public web information", "detail": f"The web search returned {web_source['matches']} candidate result(s); {web_source['pagesChecked']} result page(s) were opened. Search snippets and name matches can be inaccurate, so verify the cited pages and vendor identity.", "citations": [{"title": result["title"] or result["url"], "url": result["url"]} for result in web_source["records"][:10]]})

    assurance_terms = ("soc 2", "iso 27001", "iso 27701", "fedramp", "hitrust", "pci dss", "csa star")
    material_text = " ".join(item.get("text", "") for item in materials).lower()
    assurance_claims = [term.upper() for term in assurance_terms if term in material_text]
    if assurance_claims:
        findings.append({"severity": "review", "title": "Self-reported assurance references", "detail": "Vendor materials mention " + ", ".join(assurance_claims) + ". These references were not independently validated; request current attestations or certificates during human review.", "citations": material_citations})

    incident_terms = ("data breach", "security breach", "ransomware", "data leak", "cyberattack", "security incident", "customer data exposed", "regulatory fine", "privacy violation")
    external_risk_pages = []
    external_domains = set()
    for result in web_pages:
        title_and_text = normalized_text(" ".join((result.get("title", ""), result.get("snippet", ""), result.get("pageText", ""))))
        identity_matches = company_key in title_and_text or (len(domain_key) >= 4 and domain_key in title_and_text)
        result_host = (urlparse(result["url"]).hostname or "").lower().removeprefix("www.")
        vendor_host = host.removeprefix("www.")
        risk_hits = [term for term in incident_terms if normalized_text(term) in title_and_text]
        if identity_matches and risk_hits and result_host and result_host != vendor_host and not result_host.endswith("." + vendor_host):
            external_risk_pages.append({"title": result["title"], "url": result["url"], "riskTerms": risk_hits})
            external_domains.add(result_host)
    if external_risk_pages:
        findings.append({"severity": "attention", "title": "Possible external incident or enforcement references", "detail": f"Found possible incident-related language on {len(external_domains)} independent web domain(s). These are unverified candidate references—not confirmed incidents—and must be checked for relevance, date, and vendor identity.", "citations": [{"title": item["title"], "url": item["url"]} for item in external_risk_pages[:10]]})

    try:
        kev = fetch_json(
            "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json",
            "cisa-kev", ttl=3600,
        )
        catalog = kev.get("vulnerabilities", [])
        for entry in catalog:
            searchable = normalized_text(" ".join(str(entry.get(key, "")) for key in ("vendorProject", "product", "vulnerabilityName")))
            if any(term in searchable for term in company_terms):
                kev_matches.append({
                    "id": entry.get("cveID", ""), "title": entry.get("vulnerabilityName", ""),
                    "product": f"{entry.get('vendorProject', '')} {entry.get('product', '')}".strip(),
                    "dateAdded": entry.get("dateAdded", ""),
                    "url": f"https://nvd.nist.gov/vuln/detail/{entry.get('cveID', '')}",
                })
            elif industry_key and len(industry_key) >= 5 and industry_key in searchable and len(industry_kev_matches) < 10:
                industry_kev_matches.append({
                    "id": entry.get("cveID", ""), "title": entry.get("vulnerabilityName", ""),
                    "product": f"{entry.get('vendorProject', '')} {entry.get('product', '')}".strip(),
                    "contextOnly": True,
                    "url": f"https://nvd.nist.gov/vuln/detail/{entry.get('cveID', '')}",
                })
        sources.append({"name": "CISA Known Exploited Vulnerabilities", "status": "complete", "recordsChecked": len(catalog), "matches": len(kev_matches), "industryContextMatches": len(industry_kev_matches)})
    except Exception as error:
        sources.append({"name": "CISA Known Exploited Vulnerabilities", "status": "unavailable", "message": str(error)[:180]})

    try:
        query_terms = list(dict.fromkeys(term for term in (company, domain_name, industry) if term))
        found = {}
        completed_terms = []
        query_errors = []
        for term in query_terms:
            try:
                query = urlencode({"keywordSearch": term, "resultsPerPage": 5})
                data = fetch_json(f"https://services.nvd.nist.gov/rest/json/cves/2.0?{query}", f"nvd:{normalized_text(term)}")
                completed_terms.append(term)
                for item in data.get("vulnerabilities", []):
                    cve = item.get("cve", {})
                    cve_id = cve.get("id", "")
                    description = next((row.get("value", "") for row in cve.get("descriptions", []) if row.get("lang") == "en"), "")
                    metrics = cve.get("metrics", {})
                    metric = next(iter(metrics.get("cvssMetricV31", [])), None) or next(iter(metrics.get("cvssMetricV30", [])), None)
                    cvss = metric.get("cvssData", {}).get("baseScore") if metric else None
                    found[cve_id] = {"id": cve_id, "title": description[:240], "cvss": cvss,
                                     "matchedTerm": term, "contextOnly": normalized_text(term) == industry_key,
                                     "url": f"https://nvd.nist.gov/vuln/detail/{cve_id}"}
            except Exception as error:
                query_errors.append(f"{term}: {str(error)[:120]}")
        nvd_matches = list(found.values())
        nvd_status = "complete" if not query_errors else "partial" if completed_terms else "unavailable"
        sources.append({"name": "NIST NVD CVE database", "status": nvd_status, "matches": len(nvd_matches),
                        "searchTerms": query_terms, "searchedTerms": completed_terms, "errors": query_errors})
    except Exception as error:
        sources.append({"name": "NIST NVD CVE database", "status": "unavailable", "message": str(error)[:180]})

    try:
        connection = db_connection()
        try:
            rows = connection.execute("SELECT id, name, industry, website, grade, risk FROM vendors").fetchall()
        finally:
            connection.close()
        existing = []
        for row in rows:
            row_name = normalized_text(row["name"])
            row_host = (urlparse(row["website"] or "").hostname or "").lower().removeprefix("www.")
            if row["id"] and (row_name == company_key or (host and row_host == host)):
                existing.append({"id": row["id"], "name": row["name"], "industry": row["industry"], "grade": row["grade"], "risk": row["risk"]})
        sources.append({"name": "VendorGuard SQLite history", "status": "complete", "matches": len(existing)})
    except Exception as error:
        existing = []
        sources.append({"name": "VendorGuard SQLite history", "status": "unavailable", "message": str(error)[:180]})

    if kev_matches:
        findings.append({"severity": "attention", "title": "Possible known-exploited product matches", "detail": f"{len(kev_matches)} CISA catalog item(s) matched the supplied company or website-domain text. Product ownership and applicability must be confirmed.", "citations": kev_matches})
    if industry_kev_matches:
        findings.append({"severity": "neutral", "title": "Industry context matches (not vendor matches)", "detail": f"{len(industry_kev_matches)} catalog item(s) matched the industry phrase. These results are context only and do not affect the score.", "citations": industry_kev_matches})
    if nvd_matches:
        findings.append({"severity": "review", "title": "NVD keyword results", "detail": f"NIST returned {len(nvd_matches)} keyword result(s). These are candidate references, not confirmed vulnerabilities in this company’s environment.", "citations": nvd_matches})
    if existing:
        findings.append({"severity": "review", "title": "Prior VendorGuard records", "detail": f"Found {len(existing)} matching vendor record(s) in the local database.", "citations": existing})
    # This heuristic reflects evidence coverage and possible public risk signals;
    # it is not a certification or a finding that a vendor is trustworthy.
    kev_ids = {match["id"] for match in kev_matches}
    high_nvd = [match for match in nvd_matches if not match["contextOnly"] and match["id"] not in kev_ids and isinstance(match["cvss"], (int, float)) and match["cvss"] >= 9]
    kev_deduction = min(45, len(kev_matches) * 15)
    nvd_deduction = min(25, len(high_nvd) * 5)
    website_checked = any(item.get("kind") == "Company website" and item.get("url") for item in materials)
    security_pages_checked = min(6, sum(item.get("kind") == "Vendor-provided security/privacy link" and bool(item.get("url")) for item in materials))
    evidence_bonus = (5 if website_checked else 0) + min(6, security_pages_checked * 2)
    evidence_bonus += min(5, material_result["summary"].get("attachmentsRead", 0) * 3)
    evidence_bonus += min(5, web_source.get("pagesChecked", 0))
    evidence_bonus += min(10, len(assurance_claims) * 2)
    external_risk_deduction = min(20, len(external_domains) * 10)
    score = max(0, min(100, 70 + evidence_bonus - kev_deduction - nvd_deduction - external_risk_deduction))
    history_scores = [int(record["grade"]) for record in existing if isinstance(record.get("grade"), (int, float))]
    history_score = min(history_scores) if history_scores else None
    score = min(score, history_score) if history_score is not None else score
    grade = "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D"
    public_sources = [source for source in sources if source["name"] in ("CISA Known Exploited Vulnerabilities", "NIST NVD CVE database")]
    public_available = any(source["status"] in ("complete", "partial") for source in public_sources)
    if not kev_matches and not nvd_matches and public_available:
        findings.append({"severity": "neutral", "title": "No company/domain matches found", "detail": "The public sources that responded returned no company/domain matches. This is not evidence that the vendor is secure or trustworthy.", "citations": []})
    if not public_available:
        findings.append({"severity": "attention", "title": "Public sources unavailable", "detail": "CISA and NIST did not return usable results. The workflow continued with local vendor history or a low-confidence baseline instead of stopping.", "citations": []})
    findings.append({"severity": "neutral", "title": "Preliminary evidence score methodology", "detail": f"Starts at 70. Adds up to 31 points for accessible company/security pages, readable vendor files, opened independent web pages, and self-reported assurance references. Subtracts 15 per possible CISA match (max 45), 5 per separate CVSS 9+ NVD candidate (max 25), and 10 per independent domain with possible incident language (max 20). Current: +{evidence_bonus} evidence coverage; −{kev_deduction} CISA; −{nvd_deduction} NVD; −{external_risk_deduction} possible web risk." + (f" Matching local history caps the result at its previous {history_score}/100." if history_score is not None and history_score < score else ""), "citations": []})
    findings.append({"severity": "neutral", "title": "Research scope and limitations", "detail": f"Reviewed the vendor website and submitted material first, searched the broader web, and checked CISA, NIST NVD, and local VendorGuard history for '{company}' ({industry}; {host}). Search snippets, name matches, self-reported certifications, and uploaded documents are not independently verified. This preliminary grade is a triage signal, not a trust certification or approval; a human must validate the evidence.", "citations": []})
    evidence_summary = f"{material_result['summary']['pagesChecked']} vendor page(s), {material_result['summary']['attachmentsRead']} readable file(s), and {web_source.get('pagesChecked', 0)} broader web page(s) opened"
    return {"company": company, "industry": industry, "website": website, "sources": sources,
            "findings": findings, "kevMatches": kev_matches, "nvdMatches": nvd_matches,
            "priorRecords": existing, "score": score, "grade": grade,
            "risk": "High" if score < 60 else "Moderate" if score < 80 else "Low",
            "confidence": f"Preliminary and unverified; {evidence_summary}. A lack of matches is not a clean bill of health." if public_available else f"Low confidence; public database availability was limited; {evidence_summary}. A lack of matches is not a clean bill of health."}


def db_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS reports (
            id TEXT PRIMARY KEY,
            company_id TEXT NOT NULL,
            survey_id TEXT NOT NULL,
            compliance_status TEXT NOT NULL,
            score INTEGER NOT NULL,
            grade TEXT NOT NULL,
            findings_json TEXT NOT NULL,
            tools_called_json TEXT NOT NULL,
            comparison TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS vendor_invitations (
            token TEXT PRIMARY KEY,
            company_name TEXT NOT NULL,
            industry TEXT NOT NULL,
            website TEXT,
            created_at TEXT NOT NULL,
            submitted_at TEXT
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS vendors (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            industry TEXT NOT NULL,
            website TEXT,
            grade INTEGER,
            risk TEXT NOT NULL,
            status TEXT NOT NULL,
            reviewed TEXT NOT NULL,
            review TEXT NOT NULL,
            invitation_token TEXT UNIQUE,
            created_at TEXT NOT NULL,
            privacy_security_links_json TEXT NOT NULL DEFAULT '[]',
            incident_files_json TEXT NOT NULL DEFAULT '[]'
        )
        """
    )
    vendor_columns = {row[1] for row in connection.execute("PRAGMA table_info(vendors)")}
    if "privacy_security_links_json" not in vendor_columns:
        connection.execute("ALTER TABLE vendors ADD COLUMN privacy_security_links_json TEXT NOT NULL DEFAULT '[]'")
    if "incident_files_json" not in vendor_columns:
        connection.execute("ALTER TABLE vendors ADD COLUMN incident_files_json TEXT NOT NULL DEFAULT '[]'")
    vendor_count = connection.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
    if vendor_count == 0:
        seed_vendors = [
            ("C-001", "Northstar Systems", "Cloud infrastructure", None, 91, "Low", "Approved", "18 Jun 2026", "18 Jun", None),
            ("C-002", "Meridian Labs", "Data analytics", None, 84, "Low", "Approved", "02 Jul 2026", "02 Jul", None),
            ("C-003", "CloudFlow AI", "AI / Machine learning", "https://cloudflow.ai", 72, "Moderate", "In review", "Today", "Today", None),
            ("C-004", "ParcelGrid", "Logistics software", None, 63, "High", "Action needed", "Overdue", "Overdue", None),
            ("C-005", "PeopleCore", "HR technology", None, 88, "Low", "Approved", "24 Jul 2026", "24 Jul", None),
        ]
        connection.executemany(
            "INSERT INTO vendors (id, name, industry, website, grade, risk, status, reviewed, review, invitation_token, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(*vendor, datetime.now(timezone.utc).isoformat()) for vendor in seed_vendors],
        )
    connection.commit()
    return connection


def report_from_row(row):
    report = dict(row)
    report["findings"] = json.loads(report.pop("findings_json"))
    report["toolsCalled"] = json.loads(report.pop("tools_called_json"))
    report["companyId"] = report.pop("company_id")
    report["surveyId"] = report.pop("survey_id")
    report["complianceStatus"] = report.pop("compliance_status")
    report["createdAt"] = report.pop("created_at")
    return report


def vendor_from_row(row):
    vendor = dict(row)
    vendor["createdAt"] = vendor.pop("created_at")
    vendor.pop("invitation_token", None)
    vendor["privacySecurityLinks"] = json.loads(vendor.pop("privacy_security_links_json", "[]") or "[]")
    incident_files = json.loads(vendor.pop("incident_files_json", "[]") or "[]")
    vendor["incidentFiles"] = [{key: file.get(key) for key in ("name", "type", "size")} for file in incident_files]
    return vendor


class VendorGuardHandler(SimpleHTTPRequestHandler):
    def _send_json(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/questionnaire/"):
            self.path = "/questionnaire.html"
            super().do_GET()
            return
        if path.startswith("/api/vendors/") and "/incident-files/" in path:
            parts = path.strip("/").split("/")
            if len(parts) == 5 and parts[0:2] == ["api", "vendors"] and parts[3] == "incident-files":
                try:
                    connection = db_connection()
                    try:
                        row = connection.execute("SELECT incident_files_json FROM vendors WHERE id = ?", (parts[2],)).fetchone()
                    finally:
                        connection.close()
                    files = json.loads(row["incident_files_json"] or "[]") if row else []
                    index = int(parts[4])
                    if index < 0 or index >= len(files):
                        self._send_json({"error": "Attachment not found"}, 404)
                        return
                    file = files[index]
                    body = base64.b64decode(file["contentBase64"], validate=True)
                    self.send_response(200)
                    self.send_header("Content-Type", file.get("type") or "application/octet-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(file.get('name', 'attachment'))}")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(body)
                except (ValueError, binascii.Error):
                    self._send_json({"error": "Attachment could not be read"}, 404)
                return
        if path == "/api/vendors":
            connection = db_connection()
            try:
                rows = connection.execute("SELECT * FROM vendors ORDER BY created_at DESC").fetchall()
                self._send_json([vendor_from_row(row) for row in rows])
            finally:
                connection.close()
            return
        if path.startswith("/api/questionnaires/"):
            token = path.rsplit("/", 1)[-1]
            connection = db_connection()
            try:
                row = connection.execute("SELECT token, company_name, industry, website, created_at, submitted_at FROM vendor_invitations WHERE token = ?", (token,)).fetchone()
                if not row:
                    self._send_json({"error": "Questionnaire not found"}, 404)
                else:
                    invitation = dict(row)
                    invitation["companyName"] = invitation.pop("company_name")
                    invitation["createdAt"] = invitation.pop("created_at")
                    invitation["submittedAt"] = invitation.pop("submitted_at")
                    self._send_json(invitation)
            finally:
                connection.close()
            return
        if path == "/api/reports" or path.startswith("/api/reports/"):
            connection = db_connection()
            try:
                if path == "/api/reports":
                    rows = connection.execute("SELECT * FROM reports ORDER BY created_at DESC").fetchall()
                    self._send_json([report_from_row(row) for row in rows])
                else:
                    report_id = path.rsplit("/", 1)[-1]
                    row = connection.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
                    self._send_json(report_from_row(row) if row else {"error": "Report not found"}, 200 if row else 404)
            finally:
                connection.close()
            return
        super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/research":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                self._send_json(research_vendor(payload))
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"error": str(error)}, 400)
            except RuntimeError as error:
                self._send_json({"error": str(error)}, 503)
            return
        if path.startswith("/api/vendors/") and path.endswith("/assessment"):
            vendor_id = path.split("/")[-2]
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                score = max(0, min(100, int(payload["score"])))
                risk = "High" if score < 60 else "Moderate" if score < 80 else "Low"
                connection = db_connection()
                try:
                    cursor = connection.execute(
                        "UPDATE vendors SET grade = ?, risk = ?, status = ?, reviewed = ?, review = ? WHERE id = ?",
                        (score, risk, "Action needed" if risk == "High" else "In review", "Today", "Today", vendor_id),
                    )
                    connection.commit()
                    row = connection.execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone() if cursor.rowcount else None
                finally:
                    connection.close()
                if not row:
                    self._send_json({"error": "Vendor not found"}, 404)
                else:
                    self._send_json(vendor_from_row(row))
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                self._send_json({"error": str(error)}, 400)
            return
        if path == "/api/invitations":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                company_name = str(payload.get("companyName", "Vendor invitation")).strip() or "Vendor invitation"
                industry = str(payload.get("industry", "Vendor")).strip() or "Vendor"
                token = secrets.token_urlsafe(18)
                created_at = datetime.now(timezone.utc).isoformat()
                connection = db_connection()
                try:
                    connection.execute("INSERT INTO vendor_invitations (token, company_name, industry, website, created_at) VALUES (?, ?, ?, ?, ?)", (token, company_name, industry, payload.get("website"), created_at))
                    connection.commit()
                finally:
                    connection.close()
                self._send_json({"token": token, "url": f"/questionnaire/{token}", "companyName": company_name, "createdAt": created_at}, 201)
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"error": str(error)}, 400)
            return
        if path.startswith("/api/questionnaires/"):
            token = path.rsplit("/", 1)[-1]
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 32 * 1024 * 1024:
                    self._send_json({"error": "Submission is too large. Reduce the number or size of attachments."}, 413)
                    return
                payload = json.loads(self.rfile.read(length))
                links = payload.get("privacySecurityLinks") or []
                files = payload.get("incidentFiles") or []
                if not isinstance(links, list) or len(links) > 20 or not isinstance(files, list) or len(files) > 5:
                    self._send_json({"error": "Submit up to 20 links and five attachments."}, 400)
                    return
                normalized_links = []
                for link in links:
                    link = str(link).strip()
                    if not link:
                        continue
                    parsed_link = urlparse(link)
                    if parsed_link.scheme not in ("http", "https") or not parsed_link.netloc or len(link) > 2048:
                        self._send_json({"error": "Each privacy/security link must be a valid HTTP or HTTPS URL."}, 400)
                        return
                    normalized_links.append(link)
                stored_files = []
                total_file_bytes = 0
                for uploaded in files:
                    if not isinstance(uploaded, dict):
                        self._send_json({"error": "Invalid attachment data."}, 400)
                        return
                    try:
                        content = base64.b64decode(uploaded.get("contentBase64", ""), validate=True)
                    except (binascii.Error, ValueError):
                        self._send_json({"error": "An attachment could not be decoded."}, 400)
                        return
                    if len(content) > 5 * 1024 * 1024:
                        self._send_json({"error": "Each attachment must be 5 MB or smaller."}, 400)
                        return
                    total_file_bytes += len(content)
                    filename = Path(str(uploaded.get("name", "attachment"))).name[:200]
                    content_type = str(uploaded.get("type", "application/octet-stream"))[:150]
                    if not content_type or any(not (char.isalnum() or char in "/.+-_;") for char in content_type):
                        content_type = "application/octet-stream"
                    stored_files.append({
                        "name": filename,
                        "type": content_type,
                        "size": len(content),
                        "contentBase64": base64.b64encode(content).decode("ascii"),
                    })
                if total_file_bytes > 20 * 1024 * 1024:
                    self._send_json({"error": "Combined attachment size must not exceed 20 MB."}, 400)
                    return
                if not normalized_links and not stored_files:
                    self._send_json({"error": "Provide either at least one privacy/security link or at least one supporting file. You do not need both."}, 400)
                    return
                connection = db_connection()
                try:
                    invitation = connection.execute("SELECT * FROM vendor_invitations WHERE token = ?", (token,)).fetchone()
                    if not invitation:
                        self._send_json({"error": "Questionnaire not found"}, 404)
                        return
                    if invitation["submitted_at"]:
                        self._send_json({"error": "Questionnaire has already been submitted"}, 409)
                        return
                    vendor_id = f"C-{uuid.uuid4().hex[:8].upper()}"
                    submitted_at = datetime.now(timezone.utc).isoformat()
                    vendor_name = str(payload.get("companyName", "")).strip() or invitation["company_name"]
                    vendor_industry = str(payload.get("industry", "")).strip() or invitation["industry"]
                    vendor_website = str(payload.get("website", "")).strip() or invitation["website"]
                    connection.execute("INSERT INTO vendors (id, name, industry, website, grade, risk, status, reviewed, review, invitation_token, created_at, privacy_security_links_json, incident_files_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (vendor_id, vendor_name, vendor_industry, vendor_website, None, "Pending", "In review", "Just now", "Pending", token, submitted_at, json.dumps(normalized_links), json.dumps(stored_files)))
                    connection.execute("UPDATE vendor_invitations SET submitted_at = ? WHERE token = ?", (submitted_at, token))
                    connection.commit()
                    vendor = connection.execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone()
                finally:
                    connection.close()
                self._send_json(vendor_from_row(vendor), 201)
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"error": str(error)}, 400)
            return
        if path != "/api/reports":
            self._send_json({"error": "Not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            report = json.loads(self.rfile.read(length))
            required = ["id", "companyId", "surveyId", "complianceStatus", "score", "grade", "findings", "toolsCalled", "createdAt"]
            missing = [field for field in required if field not in report]
            if missing:
                self._send_json({"error": "Missing fields", "fields": missing}, 400)
                return
            connection = db_connection()
            try:
                connection.execute(
                    """
                    INSERT INTO reports (id, company_id, survey_id, compliance_status, score, grade, findings_json, tools_called_json, comparison, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        compliance_status = excluded.compliance_status,
                        score = excluded.score,
                        grade = excluded.grade,
                        findings_json = excluded.findings_json,
                        tools_called_json = excluded.tools_called_json,
                        comparison = excluded.comparison,
                        created_at = excluded.created_at
                    """,
                    (report["id"], report["companyId"], report["surveyId"], report["complianceStatus"], report["score"], report["grade"], json.dumps(report["findings"]), json.dumps(report["toolsCalled"]), report.get("comparison"), report["createdAt"] or datetime.now(timezone.utc).isoformat()),
                )
                if report.get("vendorId"):
                    score = max(0, min(100, int(report["score"])))
                    risk = "High" if score < 60 else "Moderate" if score < 80 else "Low"
                    connection.execute(
                        "UPDATE vendors SET grade = ?, risk = ?, status = ?, reviewed = ?, review = ? WHERE id = ?",
                        (score, risk, "Action needed" if risk == "High" else "In review", "Today", "Today", report["vendorId"]),
                    )
                connection.commit()
            finally:
                connection.close()
            self._send_json(report, 201)
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json({"error": str(error)}, 400)


if __name__ == "__main__":
    db_connection().close()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), VendorGuardHandler)
    print(f"VendorGuard running at http://127.0.0.1:{PORT}")
    print(f"Database: {DB_PATH}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\\nVendorGuard stopped")
    finally:
        server.server_close()
