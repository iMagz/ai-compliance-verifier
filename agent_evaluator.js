// Agent Evaluator collects evidence and runs the local model through the local API.
const AGENT_TOOLS = ['Company website and submitted security materials', 'Broader internet search (DuckDuckGo)', 'CISA Known Exploited Vulnerabilities', 'NIST NVD CVE database', 'VendorGuard SQLite history', 'Local model'];

class EvaluatorAgent {
  constructor() { this.name = 'Agent Evaluator'; }

  async run(receiverState) {
    const apiBase = window.location.protocol === 'file:' ||
      (['localhost', '127.0.0.1'].includes(window.location.hostname) && window.location.port !== '4173')
      ? 'http://127.0.0.1:4173'
      : '';
    const response = await fetch(`${apiBase}/api/research`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        company: receiverState.company.name,
        industry: receiverState.company.industry,
        website: receiverState.company.website,
        vendorId: receiverState.company.id
      })
    });
    const research = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 404) {
        throw new Error('The local VendorGuard server is out of date or the wrong server is running: /api/research returned 404. Stop the existing server on port 4173, restart server.py from this project, then retry.');
      }
      throw new Error(research.error || `Research API returned ${response.status}`);
    }

    const toolsCalled = research.sources.map(source => ({
      tool: source.name,
      status: source.status,
      result: source.message || (['complete', 'partial'].includes(source.status)
        ? `${source.matches ?? 0} result(s)${source.pagesChecked ? `; ${source.pagesChecked} pages opened` : ''}${source.attachmentsRead ? `; ${source.attachmentsRead} files read` : ''}${source.status === 'partial' ? `; partial results (${(source.errors || []).join('; ')})` : ''}`
        : 'Source unavailable')
    }));

    return {
      ...receiverState,
      status: 'evaluated',
      agent: this.name,
      state: 'public_sources_checked',
      toolsCalled,
      sources: research.sources,
      findings: research.findings,
      model: research.model,
      score: research.score,
      grade: research.grade,
      risk: research.risk,
      confidence: research.confidence,
      handoff: { to: 'Agent Sender', reason: 'Source results, preliminary risk signal score, and citations are ready for human review.' }
    };
  }
}
