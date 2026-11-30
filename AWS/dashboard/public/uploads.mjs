import {escapeHtml as esc} from './data.mjs';
import {icon} from './icons.mjs';

const MAX_BYTES = 512 * 1024;
const timeText = iso => new Date(iso).toLocaleString();
const label = value => String(value ?? 'Unavailable').replaceAll('_', ' ').toLowerCase();
const score = value => value == null ? 'Unavailable' : String(value);

export function evaluationDocument(result) {
  return result.readings ? result : {...result, export_note:'This older evaluation contains findings only.'};
}

export function checkFile(file) {
  if (!file || !/\.(csv|json)$/i.test(file.name)) throw new Error('Choose a CSV or JSON readings file.');
  if (!file.size || file.size > MAX_BYTES) throw new Error('Choose a nonempty file up to 512 KiB.');
  if (file.name.length > 120 || /[\\/\x00-\x1f\x7f]/.test(file.name)) throw new Error('Use a shorter, valid file name.');
}

export function uploadPage() {
  return `<div class="upload-layout">
    <section class="card upload-card"><h2>${icon('upload')} Readings file</h2>
      <form id="upload-form">
        <label class="file-zone" for="readings-file"><strong>Choose a file from your PC</strong>
          <span>CSV or JSON · 512 KiB maximum · 1,000 device readings</span>
          <input id="readings-file" type="file" accept=".csv,.json,text/csv,application/json" required>
        </label>
        <p id="upload-message" role="status"></p>
        <button class="button primary" type="submit" disabled>Send to Raspberry Pi</button>
      </form>
    </section>
    <section class="card upload-help"><h2>Accepted files</h2>
      <p>Upload CSV or JSON from Readings, Reports, or a saved Pi evaluation. The file must contain recorded measurements from both devices.</p>
      <p>Include timestamp_utc, device, temperature_c, humidity_percent and flame. Use secure and bait as device names.</p>
    </section>
    <section class="card upload-result"><h2>${icon('pi')} Pi evaluation</h2>
      <div id="upload-progress" role="status" aria-live="polite"></div>
      <div id="upload-report"></div>
    </section>
  </div>`;
}

function renderReport(report) {
  const peak = report.strongest_security;
  const metrics = [
    ['Strongest integrity alert', label(peak.security)], ['Fire alert during file', report.first_fire ? 'Yes' : 'No'],
    ['Peak fuzzy score / 100', score(report.peak_score)], ['Final status', label(report.final.status)]
  ];
  const rows = report.transitions.map(t => `<tr><td>${esc(timeText(t.at))}</td><td>${esc(label(t.status))}</td>
    <td>${esc(label(t.security))}</td><td>${esc(score(t.score))}</td></tr>`).join('');
  const why = peak.security === 'NONE' ? (report.first_fire || report.final) : peak;
  return `<div class="upload-metrics">${metrics.map(([k,v]) => `<div><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join('')}</div>
    <p>${esc(report.rows)} readings · ${esc(timeText(report.start))} – ${esc(timeText(report.end))}</p>
    <h3>Evidence at ${esc(timeText(why.at))}</h3><ul>${why.reasons.map(r=>`<li>${esc(r)}</li>`).join('')}</ul>
    <p>Fixed-rule verdict at this time: ${esc(label(why.baseline))}.</p>
    <div class="table-wrap"><table><thead><tr><th>Recorded time</th><th>Status</th><th>Integrity</th><th>Fuzzy score</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    <p>${esc(report.transitions.length)} of ${esc(report.transition_count)} status changes shown.</p>
    <button type="button" id="view-dashboard" class="button primary">View on dashboard</button> <button type="button" id="save-evaluation" class="button outline">${icon('download')} Download ${report.readings ? 'evaluation + readings' : 'findings only'} JSON</button>`;
}

// Only the last job ID is persisted. Each AWS read independently verifies the user's identity.
export function bindUpload(root, {enabled, accountKey, accessToken, download, onCompleted, onView}) {
  const form = root.querySelector('#upload-form');
  const picker = form.querySelector('input');
  const submit = form.querySelector('button');
  const info = form.querySelector('#upload-message');
  const progress = root.querySelector('#upload-progress');
  const reportArea = root.querySelector('#upload-report');
  const key = 'sensormesh.upload.v1.' + accountKey;
  const paused = 'Sign in on the AWS dashboard to send this file to the Pi.';
  let closed = false, timer, sending = false, activeId = '', generation = 0, selectedId = '';
  const requests = new Set();
  const remember = value => { try { if (value) localStorage.setItem(key,value); else localStorage.removeItem(key); } catch {} };
  const recall = () => { try { return localStorage.getItem(key) || ''; } catch { return ''; } };
  const current = version => !closed && version === generation;
  info.textContent = enabled ? 'Use recorded timestamps with a time zone.' : paused;
  progress.textContent = 'Select a readings file to start an evaluation.';

  async function api(path, options) {
    const token = accessToken();
    if (!token) throw new Error('Please sign in again to view your upload.');
    const controller = new AbortController();
    requests.add(controller);
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(path, {...options, cache:'no-store', signal:controller.signal,
        headers:{Authorization:'Bearer ' + token, ...(options?.body ? {'Content-Type':'application/json'} : {})}});
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        const error = new Error(body.error || (response.status === 401 ? 'Sign in again.' : 'Upload service is unavailable.'));
        error.status = response.status;
        throw error;
      }
      return body;
    } finally { clearTimeout(timeout); requests.delete(controller); }
  }

  function display(job, version) {
    if (!current(version)) return;
    reportArea.replaceChildren();
    if (job.status === 'completed') {
      onCompleted?.(job);
      progress.textContent = job.file_name + ' · Evaluated on the Pi';
      reportArea.innerHTML = renderReport(job.result);
      const viewButton = reportArea.querySelector('#view-dashboard');
      if (viewButton) viewButton.onclick = () => onView?.(job);
      reportArea.querySelector('#save-evaluation').onclick = () =>
        download('sensormesh-evaluation-' + job.job_id + '.json', JSON.stringify(evaluationDocument(job.result),null,2), 'application/json');
    } else if (job.status === 'failed') {
      progress.textContent = job.file_name + ' · Evaluation failed. ' + job.error;
    } else {
      progress.textContent = job.file_name + (job.status === 'processing' ? ' · Evaluating on the Pi…' :
        ' · Queued. Waiting for the Pi worker to pick up this file.');
      timer = setTimeout(() => poll(version), 4000);
    }
  }

  async function poll(version) {
    if (!current(version)) return;
    try { display(await api('/api/jobs/' + encodeURIComponent(activeId)), version); }
    catch (error) {
      if (!current(version)) return;
      if (error.status === 404) { remember(''); progress.textContent = 'Job not found or expired. You can submit the file again.'; }
      else if ([401,403].includes(error.status)) progress.textContent = 'Sign in again to retrieve your evaluation.';
      else { progress.textContent = 'Waiting for the upload service. Retrying…'; timer = setTimeout(() => poll(version), 10000); }
    }
  }

  function selected() {
    submit.disabled = true;
    selectedId = '';
    try {
      checkFile(picker.files[0]);
      info.textContent = enabled ? 'Ready to send.' : paused;
      submit.disabled = !enabled || sending;
    } catch (error) { info.textContent = error.message; }
  }
  picker.onchange = selected;
  form.onsubmit = async event => {
    event.preventDefault();
    if (!enabled || sending) return;
    const file = picker.files[0];
    try { checkFile(file); } catch (error) { info.textContent = error.message; return; }
    const version = ++generation;
    clearTimeout(timer);
    sending = true; picker.disabled = submit.disabled = true;
    reportArea.replaceChildren();
    progress.textContent = 'Sending ' + file.name + '…';
    try {
      const bytes = await file.arrayBuffer();
      const content = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
      if (!content.trim()) throw new Error('The file is empty.');
      if (!current(version)) return;
      if (!selectedId) selectedId = crypto.randomUUID();
      activeId = selectedId;
      remember(activeId);
      const job = await api('/api/jobs', {method:'POST', body:JSON.stringify({job_id:activeId,file_name:file.name,content})});
      display(job, version);
    } catch (error) {
      if (current(version)) progress.textContent = (error.name === 'TypeError' ?
        'Check the UTF-8 file and network connection.' : error.message) + ' You can retry with the same file.';
    } finally {
      if (current(version)) { sending = false; picker.disabled = false; submit.disabled = false; }
    }
  };
  if (enabled) {
    activeId = recall();
    if (/^[0-9a-f-]{36}$/.test(activeId)) { progress.textContent = 'Retrieving your last evaluation…'; poll(generation); }
  }
  return () => { closed = true; clearTimeout(timer); for (const controller of requests) controller.abort(); };
}
