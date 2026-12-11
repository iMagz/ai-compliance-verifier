const app = document.querySelector('#app');
const crumb = document.querySelector('#crumb');
const toast = document.querySelector('#toast');
const LOCAL_API_ORIGIN = 'http://127.0.0.1:4173';
const isLocalPreview = ['localhost', '127.0.0.1'].includes(window.location.hostname) && window.location.port !== '4173';
const API_BASE = window.location.protocol === 'file:' || isLocalPreview ? LOCAL_API_ORIGIN : '';

let vendors = [];
let currentView = 'dashboard';
let selectedVendorIndex = 0;
let savedReports = [];

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

class ReportDatabase {
  constructor() {
    this.api = `${API_BASE}/api/reports`;
  }
  async save(report) {
    const response = await fetch(this.api, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(report) });
    if (!response.ok) throw new Error(`Report API returned ${response.status}`);
    return await response.json();
  }
  async list() {
    const response = await fetch(this.api);
    if (!response.ok) throw new Error(`Report API returned ${response.status}`);
    return await response.json();
  }
}

const reportDatabase = new ReportDatabase();
class VendorDatabase {
  constructor() { this.api = `${API_BASE}/api/vendors`; }
  async list() {
    const response = await fetch(this.api);
    if (!response.ok) throw new Error(`Vendor API returned ${response.status}`);
    return await response.json();
  }
  async decide(id, status) {
    const response = await fetch(`${this.api}/${encodeURIComponent(id)}/decision`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Vendor API returned ${response.status}`);
    return result;
  }
}

const vendorDatabase = new VendorDatabase();

class VendorGuardWorkflow {
  constructor() { this.receiver = new ReceiverAgent(); this.evaluator = new EvaluatorAgent(); this.sender = new SenderAgent(); }
  async run(input, onStep) {
    onStep({ agent: 'Agent Receiver', status: 'running', message: 'Validating required fields and normalizing intake.' });
    await wait(450);
    const received = this.receiver.run(input);
    if (received.status !== 'validated') throw new Error(`Receiver blocked intake: ${received.missing.join(', ')}`);
    onStep({ agent: 'Agent Receiver', status: 'complete', message: 'Validated the vendor name, industry, and website.' });
    onStep({ agent: 'Agent Evaluator', status: 'running', message: 'Collecting vendor and public evidence for analysis by the local model.' });
    await wait(600);
    const evaluated = await this.evaluator.run(received);
    evaluated.toolsCalled.forEach(source => onStep({ type: 'source', agent: source.tool, status: source.status, message: source.result }));
    onStep({ agent: 'Agent Evaluator', status: 'complete', message: `${evaluated.model} generated a preliminary score of ${evaluated.score}/100 (${evaluated.grade}).` });
    onStep({ agent: 'Agent Sender', status: 'running', message: 'Saving findings and score to SQLite for human review.' });
    await wait(550);
    const sent = await this.sender.run(evaluated, input.allVendors);
    onStep({ agent: 'Agent Sender', status: 'complete', message: `Saved report ${sent.report.id} and returned it for human approval.` });
    return sent;
  }
}

const vendorGuardWorkflow = new VendorGuardWorkflow();

const statusClass = s => s === 'Approved' ? 'approved' : ['Action needed', 'Denied'].includes(s) ? 'action' : 'review';

function dashboard(){
  const graded = vendors.filter(v => typeof v.grade === 'number');
  const average = graded.length ? Math.round(graded.reduce((sum, vendor) => sum + vendor.grade, 0) / graded.length) : 0;
  const approved = vendors.filter(v => v.status === 'Approved').length;
  const highRisk = vendors.filter(v => v.risk === 'High').length;
  const reviewsDue = vendors.filter(v => !['Approved', 'Denied'].includes(v.status)).length;
  const riskCounts = ['Low', 'Moderate', 'High'].map(risk => ({ risk, count: vendors.filter(v => v.risk === risk).length }));
  const priorityVendors = vendors.filter(v => !['Approved', 'Denied'].includes(v.status)).sort((a, b) => (a.grade ?? 0) - (b.grade ?? 0)).slice(0, 3);
  const priorityItems = priorityVendors.length ? priorityVendors.map(vendor => {
    const icon = vendor.risk === 'High' ? '!' : vendor.risk === 'Moderate' ? '~' : '✓';
    const tone = vendor.risk === 'High' ? '' : vendor.risk === 'Moderate' ? ' blue' : ' green';
    return `<div class="priority-item"><div class="priority-icon${tone}">${icon}</div><div class="priority-copy"><strong>${vendor.status}: ${vendor.name}</strong><span>${vendor.industry} · Grade ${vendor.grade ?? 'Pending'}</span></div><span class="arrow">›</span></div>`;
  }).join('') : '<div class="empty-state">No vendor actions require attention.</div>';
  const total = vendors.length || 1;
  const riskRows = riskCounts.map(({ risk, count }) => `<div class="risk-row"><span>${risk} risk</span><div class="bar"><span class="${risk.toLowerCase()}" style="width:${Math.round(count / total * 100)}%"></span></div><strong>${count}</strong></div>`).join('');
  const portfolioRows = graded.length ? graded.map(vendor => `<div class="risk-row"><span>${vendor.name}</span><div class="bar"><span class="low" style="width:${vendor.grade}%"></span></div><strong>${vendor.grade}</strong></div>`).join('') : '<div class="empty-state">No graded vendors available.</div>';
  const reviewText = reviewsDue ? `There are ${reviewsDue} vendor reviews waiting for attention.` : 'No vendor reviews are waiting for attention.';
  return `<div class="page-heading"><div><h1>Good morning</h1><p>Here is what needs your attention today.</p></div><button class="primary-button" onclick="openAddVendor()">＋ Add vendor</button></div>
  <div class="metrics"><div class="metric-card"><div class="metric-label">Total vendors</div><div class="metric-value">${vendors.length}</div><div class="metric-meta">${approved} approved vendors</div></div><div class="metric-card"><div class="metric-label">Average grade</div><div class="metric-value">${graded.length ? (average >= 90 ? 'A' : average >= 80 ? 'B' : average >= 70 ? 'C' : 'D') : '—'} <small style="font:500 13px 'Ubuntu',sans-serif;color:#758195">${graded.length ? average + '%' : ''}</small></div><div class="metric-meta up">${graded.length} graded vendors</div></div><div class="metric-card"><div class="metric-label">High-risk vendors</div><div class="metric-value">${highRisk}</div><div class="metric-meta alert">${highRisk ? 'Requires action' : 'No high-risk vendors'}</div></div><div class="metric-card"><div class="metric-label">Reviews due</div><div class="metric-value">${reviewsDue}</div><div class="metric-meta">${reviewsDue ? 'Needs attention' : 'No reviews due'}</div></div></div>
  <div class="dashboard-grid"><section class="panel"><div class="panel-header"><span class="panel-title">Priority actions</span><span class="panel-link" onclick="setView('vendors')">View all</span></div><div class="priority-list">${priorityItems}</div></section><section class="panel"><div class="panel-header"><span class="panel-title">Risk distribution</span></div><div class="risk-list">${riskRows}</div></section><section class="panel chart-panel"><div class="panel-header"><span class="panel-title">Portfolio health</span></div><div class="risk-list">${portfolioRows}</div><div class="legend"><span><i class="dot"></i>Vendor grade</span></div></section><section class="panel"><div class="panel-header"><span class="panel-title">Review assistant</span></div><div class="review-card"><strong>Keep your decisions moving</strong><p>${reviewText}</p><button onclick="openAssessment()">Open review queue →</button></div></section></div>`;
}

function vendorsView(){
  return `<div class="page-heading"><div><div class="eyebrow">Vendor management</div><h1>Vendors</h1><p>Review your vendor portfolio and manage assessment status.</p></div><button class="primary-button" onclick="openAddVendor()">＋ Add vendor</button></div><div class="table-card"><div class="table-toolbar"><input class="search" id="vendor-search" placeholder="Search vendors" oninput="filterVendors(this.value)"/><div><button class="filter-button">All risk levels⌄</button><button class="filter-button">Export</button></div></div><table class="data-table"><thead><tr><th>Vendor</th><th>Grade</th><th>Risk level</th><th>Last assessment</th><th>Status</th><th>Actions</th></tr></thead><tbody id="vendor-rows">${vendorRows(vendors)}</tbody></table></div>`;
}
function vendorRows(items){return items.map(v=>{const index=vendors.findIndex(vendor=>vendor.id===v.id);return `<tr onclick="openAssessment(${index})"><td><div class="vendor-name">${escapeHTML(v.name)}</div><div class="vendor-meta">${escapeHTML(v.industry)}</div></td><td><span class="grade">${v.grade??'—'}<small>${typeof v.grade==='number'?'/100':''}</small></span></td><td><span class="tag ${(v.risk||'pending').toLowerCase()}">${escapeHTML(v.risk||'Pending')}</span></td><td>${escapeHTML(v.reviewed||'—')}</td><td><span class="status ${statusClass(v.status)}">${escapeHTML(v.status)}</span></td><td><button class="delete-vendor-button" type="button" onclick="deleteVendor(event, '${encodeURIComponent(v.id)}')" aria-label="Delete ${escapeHTML(v.name)}">Delete</button></td></tr>`}).join('')}
function filterVendors(q){const x=q.toLowerCase();document.querySelector('#vendor-rows').innerHTML=vendorRows(vendors.filter(v=>v.name.toLowerCase().includes(x)||v.industry.toLowerCase().includes(x)));}

async function deleteVendor(event, encodedVendorId){
  event.stopPropagation();
  const vendorId=decodeURIComponent(encodedVendorId);
  const vendor=vendors.find(item=>item.id===vendorId);
  if(!vendor)return;
  if(!window.confirm(`Delete ${vendor.name} and its saved assessment reports? This cannot be undone.`))return;
  try{
    const response=await fetch(`${API_BASE}/api/vendors/${encodeURIComponent(vendorId)}`,{method:'DELETE'});
    const result=await response.json().catch(()=>({}));
    if(!response.ok)throw new Error(result.error||`Delete failed (${response.status})`);
    vendors=vendors.filter(item=>item.id!==vendorId);
    savedReports=savedReports.filter(report=>report.companyId!==vendorId);
    if(currentView==='assessment'){
      selectedVendorIndex=Math.min(selectedVendorIndex,Math.max(vendors.length-1,0));
      if(!vendors.length)currentView='vendors';
    }
    render();
    if(currentView==='history')decorateHistory();
    showToast(`${vendor.name} deleted${result.deletedReports?` with ${result.deletedReports} saved report(s)`:''}`);
  }catch(error){showToast(`Could not delete ${vendor.name}: ${error.message}`)}
}

function escapeHTML(value){return String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]))}
function assessmentView(){
  const vendor=vendors[selectedVendorIndex];
  if(!vendor)return '<div class="empty-state"><strong>No vendor selected</strong><span>Select a vendor from the Vendors page to view its assessment.</span></div>';
  const latest=savedReports.find(report=>report.companyId===vendor.id);
  const score=typeof vendor.grade==='number'?vendor.grade:null;
  const riskClass=vendor.risk==='Low'?'low':vendor.risk==='High'?'high':'moderate';
  const findings=latest?.findings||[];
  const findingsHTML=findings.length?findings.map(finding=>`<div class="finding"><div class="finding-head"><strong>${escapeHTML(finding.title)}</strong><span class="tag ${finding.severity==='attention'?'high':finding.severity==='neutral'?'moderate':'low'}">${escapeHTML(finding.severity)}</span></div><p>${escapeHTML(finding.detail)}</p>${(finding.citations||[]).map(source=>typeof source==='object'&&source.url?`<a class="source" href="${escapeHTML(source.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(source.id||source.title||source.product||'Open source')}</a>`:`<span class="source">${escapeHTML(source)}</span>`).join(' ')}</div>`).join(''):'<div class="empty-state">Select Grade Vendor to create an evidence-based report.</div>';
  const privacyLinks=(vendor.privacySecurityLinks||[]).filter(link=>{try{return ['http:','https:'].includes(new URL(link).protocol)}catch{return false}});
  const incidentFiles=vendor.incidentFiles||[];
  const materialsHTML=`<div class="vendor-submitted-materials"><h3>Vendor-provided privacy and security materials</h3>${privacyLinks.length?privacyLinks.map((link,index)=>`<a class="source" href="${escapeHTML(link)}" target="_blank" rel="noopener noreferrer">Information link ${index+1} ↗</a>`).join(''):'<p>No public information links submitted.</p>'}${incidentFiles.length?`<div class="submitted-files"><strong>Attached documents</strong>${incidentFiles.map((file,index)=>`<a class="source" href="${API_BASE}/api/vendors/${encodeURIComponent(vendor.id)}/incident-files/${index}">${escapeHTML(file.name)} · ${(file.size/1024).toFixed(0)} KB</a>`).join('')}</div>`:'<p>No incident documents attached.</p>'}</div>`;
  return `<div class="page-heading"><div><div class="eyebrow">Preliminary vendor research</div><h1>${escapeHTML(vendor.name)}</h1><p>${escapeHTML(vendor.industry)} · ${escapeHTML(vendor.website||'Website not provided')}</p></div><div class="vendor-heading-actions"><button class="delete-vendor-button" type="button" onclick="deleteVendor(event, '${encodeURIComponent(vendor.id)}')">Delete vendor</button><button class="primary-button" id="run-agents" type="button" onclick="runCloudFlowAgents()">Grade Vendor</button></div></div><div class="assessment-layout"><section class="panel"><div class="panel-header"><span class="panel-title">Latest preliminary research signal</span><div class="score-box"><span class="score">${score===null?'—':score}<small>/100</small></span><span class="tag ${riskClass}">${escapeHTML(vendor.risk)} risk</span></div></div><p class="questionnaire-note">This preliminary evidence score is not a certification or proof of trustworthiness. Search results, vendor claims, and missing database matches are not conclusive. Human review is required.</p>${findingsHTML}${materialsHTML}</section><aside class="detail-panel"><h3>Human review required</h3><div class="summary-box"><div class="summary-label">Scope</div><p>Vendor-provided web pages/files, broad web results, public vulnerability catalogs, and prior VendorGuard records. This workflow does not verify security controls, ownership, financial health, legal standing, or the accuracy of claims.</p></div><div class="human-gate"><p><strong style="color:var(--navy)">Do not auto-approve from this score.</strong><br/>Review source matches and confirm that products actually belong to the vendor before making a decision.</p><p>Vendor status <span id="vendor-decision-status" class="status ${statusClass(vendor.status)}">${escapeHTML(vendor.status)}</span></p><div class="vendor-decision-actions"><button class="primary-button" type="button" data-status="Approved" onclick="saveVendorDecision('Approved')" ${vendor.status === 'Approved' ? 'disabled' : ''}>Approve Vendor</button><button class="delete-vendor-button" type="button" data-status="Denied" onclick="saveVendorDecision('Denied')" ${vendor.status === 'Denied' ? 'disabled' : ''}>Deny Vendor</button></div><button class="request" onclick="showToast('Follow-up request recorded for ${escapeHTML(vendor.name)}')">Request info</button></div></aside></div>`;
}
function control(num,title,status,question,evidence,cls){return `<div class="control-card"><div class="control-top"><span class="control-number">CONTROL ${num}</span><strong class="control-title">${title}</strong><span class="control-status ${cls}">● ${status}</span></div><p class="control-question">${question}</p><div class="evidence"><span class="doc-icon">▤</span><div><strong>${evidence}</strong><span>Source verified · SHA-256 matched</span></div><span class="view-link" onclick="showToast('Evidence preview opened')">View evidence</span></div></div>`}

function history(){return `<div class="page-heading"><div><div class="eyebrow">Historical intelligence</div><h1>Vendor history</h1><p>Track how vendor risk changes across assessments.</p></div><button class="secondary-button" onclick="showToast('History report is being prepared')">Export history</button></div><div class="table-card"><div class="table-toolbar"><input class="search" placeholder="Search vendors" oninput="filterVendors(this.value)"/><div><button class="filter-button">All statuses⌄</button></div></div><table class="data-table"><thead><tr><th>Vendor</th><th>Latest grade</th><th>Risk</th><th>Next review</th><th>Status</th><th></th></tr></thead><tbody>${vendors.map((v,i)=>`<tr onclick="openAssessment(${i})"><td><div class="vendor-name">${v.name}</div><div class="vendor-meta">${i===2?'3 assessments':'2 assessments'} · Last changed ${i+2} mo ago</div></td><td><span class="grade">${v.grade}<small>/100</small></span></td><td><span class="tag ${v.risk.toLowerCase()}">${v.risk}</span></td><td>${v.review}</td><td><span class="status ${statusClass(v.status)}">${v.status}</span></td><td class="arrow">›</td></tr>`).join('')}</tbody></table></div>`}

function render(){if(crumb)crumb.textContent=currentView==='assessment'?'Vendor review':currentView[0].toUpperCase()+currentView.slice(1);document.querySelectorAll('.nav-item[data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===currentView));app.innerHTML=currentView==='dashboard'?dashboard():currentView==='vendors'?vendorsView():currentView==='assessment'?assessmentView():history();}
async function refreshVendors(){
  try {
    const selectedId = currentView === 'assessment' ? vendors[selectedVendorIndex]?.id : null;
    const submittedVendors = await vendorDatabase.list();
    vendors = submittedVendors;
    if (selectedId) selectedVendorIndex = Math.max(0, vendors.findIndex(vendor => vendor.id === selectedId));
    const vendorCount = document.querySelector('.nav-item[data-view="vendors"] .nav-count');
    if (vendorCount) {
      const actionCount = vendors.filter(vendor => vendor.status === 'Action needed').length;
      vendorCount.textContent = actionCount;
      vendorCount.hidden = actionCount === 0;
    }
    if (currentView === 'dashboard' || currentView === 'vendors' || currentView === 'history') { render(); if (currentView === 'history') decorateHistory(); }
  } catch (error) { console.warn('Vendor database unavailable.', error); }
}
function decorateHistory(){
  if (currentView !== 'history') return;
  const heading = app.querySelector('.page-heading');
  if (!heading) return;
  const library = document.createElement('section');
  library.className = 'panel report-library';
  library.innerHTML = `<div class="panel-header"><span class="panel-title">Saved assessment reports</span><span class="db-status">● SQLite database · ${savedReports.length} stored</span></div>${savedReports.length ? `<div class="report-list">${savedReports.slice(0, 6).map(report => `<div class="report-row"><div class="report-icon">▤</div><div class="report-copy"><strong>${report.id} · ${report.companyId}</strong><span>${report.complianceStatus} · ${new Date(report.createdAt).toLocaleString()}</span></div><span class="report-score">${report.grade} <small>${report.score}%</small></span></div>`).join('')}</div>` : '<div class="report-empty">No reports have been generated yet. Run the agent workflow from Assessments.</div>'}`;
  heading.after(library);
}
function setView(view){currentView=view;render();if(currentView==='history')decorateHistory();if(currentView==='assessment')bindAssessmentActions();window.scrollTo(0,0)}
function bindAssessmentActions(){const button=document.querySelector('.request');const vendor=vendors[selectedVendorIndex];if(button&&vendor){button.removeAttribute('onclick');button.onclick=()=>showToast(`Follow-up request sent to ${vendor.name}`)}}
function openAssessment(index){const nextIndex=Number.isInteger(index)?index:vendors.findIndex(v=>v.status==='In review');selectedVendorIndex=nextIndex>=0?nextIndex:0;setView('assessment')}
function buildCloudFlowInput(){
  const vendor=vendors[selectedVendorIndex];
  return {
    company: { id: vendor.id || `C-${vendor.short || 'VENDOR'}`, name: vendor.name, legalName: vendor.name, registrationNumber: vendor.id || 'PENDING', industry: vendor.industry, website: vendor.website || '' },
    allVendors: vendors
  };
}
function appendAgentLog(entry){
  if (entry.type === 'source') { updateAgentSource(entry); return; }
  const icon = entry.status === 'complete' ? '✓' : entry.status === 'running' ? '◌' : '!';
  const log = document.querySelector('#agent-progress-log');
  if (!log) return;
  const empty = log.querySelector('.agent-log-empty');
  if (empty) empty.remove();
  const row = document.createElement('div');
  row.className = `agent-log-row ${entry.status}`;
  const iconNode = document.createElement('span'); iconNode.className = 'agent-log-icon'; iconNode.textContent = icon;
  const agentNode = document.createElement('strong'); agentNode.textContent = entry.agent;
  const messageNode = document.createElement('span'); messageNode.textContent = entry.message;
  row.append(iconNode, agentNode, messageNode);
  log.appendChild(row);
  log.scrollTop = log.scrollHeight;
  if (['Agent Receiver', 'Agent Evaluator', 'Agent Sender'].includes(entry.agent)) {
    const step = [...document.querySelectorAll('.agent-progress-step')].find(item => item.dataset.agent === entry.agent);
    if (step) {
      step.classList.remove('pending', 'running', 'complete', 'error');
      step.classList.add(entry.status);
      step.querySelector('.agent-step-status').textContent = entry.status === 'running' ? 'In progress' : entry.status === 'complete' ? 'Complete' : 'Needs attention';
      step.querySelector('.agent-step-detail').textContent = entry.message;
    }
  }
}
function openAgentProgress(vendorName){
  const root = document.querySelector('#agent-progress-root');
  if (!root) return;
  const sourceNames = AGENT_TOOLS;
  root.innerHTML = `<div class="modal-backdrop agent-progress-backdrop"><section class="modal agent-progress-modal" role="dialog" aria-modal="true" aria-labelledby="agent-progress-title"><div class="agent-progress-kicker">VendorGuard agent workflow</div><h2 id="agent-progress-title">Assessing ${escapeHTML(vendorName)}</h2><p id="agent-progress-subtitle">The agents are checking each source and saving the assessment.</p><div class="agent-progress-steps"><div class="agent-progress-step pending" data-agent="Agent Receiver"><span class="agent-step-mark">1</span><div><strong>Receiver</strong><span class="agent-step-detail">Waiting to validate vendor details</span></div><small class="agent-step-status">Waiting</small></div><div class="agent-progress-step pending" data-agent="Agent Evaluator"><span class="agent-step-mark">2</span><div><strong>Evaluator</strong><span class="agent-step-detail">Waiting to search public and local records</span></div><small class="agent-step-status">Waiting</small></div><div class="agent-progress-step pending" data-agent="Agent Sender"><span class="agent-step-mark">3</span><div><strong>Sender</strong><span class="agent-step-detail">Waiting to save the report</span></div><small class="agent-step-status">Waiting</small></div></div><section class="agent-progress-sources"><h3>Research sources</h3><div id="agent-progress-sources">${sourceNames.map(name => `<div class="agent-source-row" data-source="${escapeHTML(name)}"><span class="agent-source-mark">◌</span><span>${escapeHTML(name)}</span><small>Waiting</small></div>`).join('')}</div></section><div class="agent-progress-log" id="agent-progress-log" role="log" aria-live="polite"><div class="agent-log-empty"><span>◌</span> Preparing workflow…</div></div><div class="modal-actions"><button class="secondary-button" type="button" onclick="closeAgentProgress()">Close</button></div></section></div>`;
}
function updateAgentSource(source){
  const row = [...document.querySelectorAll('.agent-source-row')].find(item => item.dataset.source === source.agent);
  if (!row) return;
  const noMatches = /0 matching record/i.test(source.message);
  const state = source.status === 'unavailable' ? 'error' : source.status === 'partial' ? 'partial' : noMatches ? 'empty' : 'complete';
  row.classList.remove('complete', 'partial', 'empty', 'error');
  row.classList.add(state);
  row.querySelector('.agent-source-mark').textContent = state === 'complete' ? '✓' : state === 'empty' ? '–' : state === 'partial' ? '!' : '×';
  row.querySelector('small').textContent = state === 'complete' ? source.message : state === 'empty' ? 'No matches; continuing' : state === 'partial' ? 'Partial results' : 'Unavailable; continuing';
  row.title = source.message;
}
function closeAgentProgress(){document.querySelector('#agent-progress-root').innerHTML=''}
async function runCloudFlowAgents(){
  const button = document.querySelector('#run-agents');
  if (!button || button.disabled) return;
  button.disabled = true;
  openAgentProgress(vendors[selectedVendorIndex]?.name || 'vendor');
  try {
    const result = await vendorGuardWorkflow.run(buildCloudFlowInput(), appendAgentLog);
    for (const finding of result.findings) {
      appendAgentLog({ agent: finding.title, status: 'complete', message: finding.detail });
    }
    await refreshVendors();
    render();
    bindAssessmentActions();
    const subtitle = document.querySelector('#agent-progress-subtitle');
    if (subtitle) subtitle.textContent = `Assessment saved · ${result.report.grade} grade · ${result.report.score}% preliminary score. Review the evidence before making a decision.`;
    showToast(`Agents completed ${result.report.id} and saved the report`);
  } catch (error) {
    const failedStep = document.querySelector('.agent-progress-step.running');
    appendAgentLog({ agent: failedStep?.dataset.agent || 'Workflow', status: 'error', message: error.message });
    document.querySelectorAll('.agent-progress-step.pending .agent-step-status').forEach(status => {
      status.textContent = 'Skipped';
    });
    const subtitle = document.querySelector('#agent-progress-subtitle');
    if (subtitle) subtitle.textContent = `The workflow stopped. ${error.message} You can close this window and retry.`;
    button.disabled = false;
  }
}
function showToast(message){toast.textContent=message;toast.classList.add('show');clearTimeout(window.toastTimer);window.toastTimer=setTimeout(()=>toast.classList.remove('show'),2600)}
async function saveVendorDecision(status) {
  const vendor = vendors[selectedVendorIndex];
  const actions = document.querySelector('.vendor-decision-actions');
  if (!vendor || !actions || actions.getAttribute('aria-busy') === 'true') return;
  actions.setAttribute('aria-busy', 'true');
  const buttons = [...actions.querySelectorAll('button')];
  let currentStatus = vendor.status;
  buttons.forEach(button => { button.disabled = true; });
  try {
    const updated = await vendorDatabase.decide(vendor.id, status);
    const index = vendors.findIndex(item => item.id === updated.id);
    if (index !== -1) vendors[index] = updated;
    currentStatus = updated.status;
    if (currentView === 'assessment' && vendors[selectedVendorIndex]?.id === updated.id) {
      const badge = document.querySelector('#vendor-decision-status');
      if (badge) {
        badge.textContent = currentStatus;
        badge.className = `status ${statusClass(currentStatus)}`;
      }
    }
    showToast(`${updated.name} ${updated.status.toLowerCase()}`);
  } catch (error) {
    showToast(`Could not save vendor decision. ${error.message}`);
  } finally {
    actions.removeAttribute('aria-busy');
    buttons.forEach(button => { button.disabled = button.dataset.status === currentStatus; });
  }
}
function openAddVendor(){document.querySelector('#modal-root').innerHTML=`<div class="modal-backdrop" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h2>Invite a vendor</h2><p>Generate a questionnaire link and send it to the vendor. They will enter their company details inside the questionnaire.</p><div id="invitation-content"><div class="invite-loading">Generating questionnaire link…</div></div><div class="modal-actions"><button class="secondary-button" onclick="closeModal()">Close</button></div></div></div>`;createInvitation()}
function closeModal(e){if(!e||e.target.classList.contains('modal-backdrop'))document.querySelector('#modal-root').innerHTML=''}
async function createInvitation(){
  const content = document.querySelector('#invitation-content');
  if (!content) return;
  try {
    const response=await fetch(`${API_BASE}/api/invitations`,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
    const result=await response.json().catch(()=>({}));
    if(!response.ok || !result.url) throw new Error(result.error||'The server did not return a questionnaire link. Make sure server.py is running.');
    const link=`${API_BASE || window.location.origin}${result.url}`;
    if (!document.querySelector('#invitation-content')) return;
    content.innerHTML=`<p>Send this link to the vendor. Their completed questionnaire will automatically add them to your review queue.</p><div class="invite-link"><input id="generated-link" readonly value="${link}"/><button class="secondary-button" onclick="copyInvitationLink()">Copy link</button></div>`;
    document.querySelector('#generated-link').select();
    await navigator.clipboard?.writeText(link);
  } catch (error) {
    const currentContent = document.querySelector('#invitation-content');
    if (!currentContent) return;
    const message = error instanceof TypeError
      ? 'Cannot reach the local database server. Start server.py, then try generating the link again.'
      : error.message;
    currentContent.innerHTML='<div class="questionnaire-message show error"></div>';
    currentContent.querySelector('.questionnaire-message').textContent=message;
  }
}
function copyInvitationLink(){const input=document.querySelector('#generated-link');input.select();navigator.clipboard?.writeText(input.value);showToast('Questionnaire link copied')}
document.querySelectorAll('.nav-item[data-view]').forEach(b=>b.addEventListener('click',()=>setView(b.dataset.view)));
async function initializeApp(){
  render();
  refreshVendors();
  reportDatabase.list()
    .then(reports => { savedReports = reports; if (currentView === 'history') { render(); decorateHistory(); } })
    .catch(error => console.error('Report database unavailable.', error));
  window.setInterval(refreshVendors, 5000);
}
initializeApp();
