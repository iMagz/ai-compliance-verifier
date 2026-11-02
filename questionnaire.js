const token = window.location.pathname.split('/').filter(Boolean).pop();
const API_BASE = window.location.protocol === 'file:' ? 'http://127.0.0.1:4173' : '';
const loading = document.querySelector('#questionnaire-loading');
const content = document.querySelector('#questionnaire-content');
const form = document.querySelector('#questionnaire-form');
const message = document.querySelector('#questionnaire-message');
let invitation;

document.querySelector('#add-privacy-link').addEventListener('click', () => {
  const row = document.createElement('div');
  row.className = 'privacy-link-row';
  row.innerHTML = '<input type="url" name="privacySecurityLinks" placeholder="https://example.com/privacy" aria-label="Privacy or security information link" /><button class="secondary-button remove-link-button" type="button" aria-label="Remove link">Remove</button>';
  document.querySelector('#privacy-link-list').append(row);
  row.querySelector('input').focus();
});

document.querySelector('#privacy-link-list').addEventListener('click', event => {
  if (event.target.matches('.remove-link-button')) event.target.closest('.privacy-link-row').remove();
});

document.querySelector('#incident-files').addEventListener('change', event => {
  const files = [...event.target.files];
  document.querySelector('#incident-file-list').textContent = files.length
    ? files.map(file => `${file.name} (${(file.size / 1024 / 1024).toFixed(2)} MB)`).join(', ')
    : 'No files selected';
});

function fileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
    reader.readAsDataURL(file);
  });
}

function showMessage(text, type) {
  message.textContent = text;
  message.className = `questionnaire-message show ${type}`;
}

async function loadQuestionnaire() {
  try {
    const response = await fetch(`${API_BASE}/api/questionnaires/${encodeURIComponent(token)}`);
    if (!response.ok) throw new Error('This questionnaire link is invalid or expired.');
    invitation = await response.json();
    document.querySelector('#questionnaire-title').textContent = `${invitation.companyName} questionnaire`;
    loading.hidden = true;
    content.hidden = false;
  } catch (error) {
    loading.textContent = error.message;
    loading.style.color = 'var(--red)';
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const submitButton = form.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  submitButton.textContent = 'Submitting…';
  try {
    const links = [...form.querySelectorAll('[name="privacySecurityLinks"]')]
      .map(input => input.value.trim()).filter(Boolean);
    const files = Array.from(document.querySelector('#incident-files')?.files || []);
    if (!links.length && !files.length) throw new Error('Provide either at least one privacy/security link or at least one supporting file. You do not need both.');
    if (files.length > 5) throw new Error('Attach no more than five files.');
    if (files.some(file => file.size > 5 * 1024 * 1024)) throw new Error('Each attachment must be 5 MB or smaller.');
    if (files.reduce((total, file) => total + file.size, 0) > 20 * 1024 * 1024) throw new Error('Combined attachment size must not exceed 20 MB.');
    const attachments = await Promise.all(files.map(async file => ({
      name: file.name,
      type: file.type || 'application/octet-stream',
      size: file.size,
      contentBase64: await fileAsBase64(file)
    })));
    const response = await fetch(`${API_BASE}/api/questionnaires/${encodeURIComponent(token)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        companyName: document.querySelector('#company-name').value.trim(),
        industry: document.querySelector('#industry').value.trim(),
        website: document.querySelector('#website').value.trim(),
        privacySecurityLinks: links,
        incidentFiles: attachments || []
      })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Unable to submit questionnaire.');
    form.hidden = true;
    showMessage(`Thank you. ${result.name} has been added to the VendorGuard review queue.`, 'success');
  } catch (error) {
    showMessage(error.message, 'error');
    submitButton.disabled = false;
    submitButton.textContent = 'Submit questionnaire';
  }
});

loadQuestionnaire();
