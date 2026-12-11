// Agent Sender persists the evidence-based research report and vendor score.
class SenderAgent {
  constructor() { this.name = 'Agent Sender'; }

  async run(evaluatorState, allVendors) {
    const vendor = allVendors.find(item => item.id === evaluatorState.company.id);
    const ranked = [...allVendors]
      .filter(item => typeof item.grade === 'number')
      .sort((a, b) => b.grade - a.grade);
    const prior = ranked.find(item => item.id === evaluatorState.company.id);
    const report = {
      id: `VG-${Date.now().toString(36).toUpperCase()}`,
      companyId: evaluatorState.company.id,
      vendorId: evaluatorState.company.id,
      surveyId: evaluatorState.survey.id,
      complianceStatus: evaluatorState.risk === 'High' ? 'Action needed' : 'Human review required',
      score: evaluatorState.score,
      grade: evaluatorState.grade,
      findings: evaluatorState.findings,
      toolsCalled: evaluatorState.toolsCalled,
      comparison: prior ? `Previous VendorGuard score: ${prior.grade}/100` : 'No previous VendorGuard score',
      createdAt: new Date().toISOString()
    };

    await reportDatabase.save(report);
    savedReports = [report, ...savedReports.filter(existing => existing.id !== report.id)];
    if (vendor) {
      vendor.grade = evaluatorState.score;
      vendor.risk = evaluatorState.risk;
      if (!['Approved', 'Denied'].includes(vendor.status)) {
        vendor.status = evaluatorState.risk === 'High' ? 'Action needed' : 'In review';
      }
      vendor.reviewed = 'Today';
    }
    return {
      ...evaluatorState,
      status: 'complete',
      agent: this.name,
      state: 'report_saved',
      report,
      ranking: ranked.slice(0, 5).map(item => ({ name: item.name, grade: item.grade })),
      handoff: { to: 'User', reason: 'Research saved to SQLite. Score is preliminary and requires human review.' }
    };
  }
}
