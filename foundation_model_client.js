// Optional bridge to a native macOS Foundation Models companion service.
// The service should accept POST /evaluate and return { findings } as JSON.
class FoundationModelClient {
  constructor() {
    this.endpoint = window.VENDORGUARD_FOUNDATION_MODEL_URL || 'http://127.0.0.1:8765/evaluate';
  }

  async evaluate(receiverState, controls) {
    const response = await fetch(this.endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ company: receiverState.company, survey: receiverState.survey, controls })
    });
    if (!response.ok) throw new Error(`Foundation Model bridge returned ${response.status}`);
    const result = await response.json();
    if (!Array.isArray(result.findings)) throw new Error('Foundation Model bridge returned an invalid response');
    return result;
  }
}

const foundationModelClient = new FoundationModelClient();
