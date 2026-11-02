// Agent Receiver validates and normalizes the vendor identity supplied in the questionnaire.
class ReceiverAgent {
  constructor() { this.name = 'Agent Receiver'; }

  run(input) {
    const company = input.company || {};
    const missing = ['name', 'industry', 'website'].filter(key => !String(company[key] || '').trim());
    if (missing.length) return { status: 'incomplete', missing, agent: this.name };

    return {
      status: 'validated',
      agent: this.name,
      company: {
        ...company,
        name: String(company.name).trim(),
        industry: String(company.industry).trim(),
        website: String(company.website).trim()
      },
      survey: { id: `S-${Date.now()}`, answers: {} },
      handoff: { to: 'Agent Evaluator', reason: 'Normalized company name, industry, and website for source research.' }
    };
  }
}
