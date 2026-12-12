// ---------------------------------------------------------------- helpers
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  const ct = r.headers.get('content-type') || '';
  const body = ct.includes('json') ? await r.json() : await r.text();
  if (!r.ok) throw new Error(body.detail || body || r.statusText);
  return body;
}
const postJSON = (p, b) => api(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) });
function setSt(el, text, cls) { $(el).textContent = text; $(el).className = cls || ''; }
let STATUS = null;

document.querySelectorAll('nav button').forEach((b) => b.onclick = () => {
  document.querySelectorAll('nav button').forEach((x) => x.classList.toggle('active', x === b));
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.id === 'tab-' + b.dataset.tab));
  if (b.dataset.tab === 'status') loadStatus();
  if (b.dataset.tab === 'enrol') loadContacts();
  if (b.dataset.tab === 'docs') loadDocs();
});

async function loadStatus() {
  STATUS = await api('/api/status');
  const dt = STATUS.detectif && STATUS.detectif.configured, gpu = STATUS.gpu && STATUS.gpu.cuda;
  $('chipDt').className = 'chip' + (dt ? '' : ' off'); $('chipDt').textContent = dt ? 'DetectifAI linked' : 'DetectifAI not set up';
  $('chipGpu').className = 'chip' + (gpu ? '' : ' off'); $('chipGpu').textContent = gpu ? `GPU: ${STATUS.gpu.name.replace('NVIDIA GeForce ', '')}` : 'No GPU';
  document.querySelectorAll('.badge[data-feature]').forEach((b) => {
    const f = STATUS.features[b.dataset.feature]; if (!f) return;
    b.textContent = f.status; b.className = 'badge ' + f.status.replace(' ', ''); b.title = f.detail;
  });
  $('featTable').innerHTML = '<tr><th>Feature</th><th>Status</th><th>Exact behaviour</th></tr>' +
    Object.entries(STATUS.features).map(([k, f]) => `<tr><td>${k}</td><td><span class="badge ${f.status.replace(' ', '')}">${f.status}</span></td><td>${esc(f.detail)}</td></tr>`).join('');
  $('sysOut').textContent = JSON.stringify({ gpu: STATUS.gpu, voice_model: STATUS.voice_model, image_model: STATUS.photoscan_model, watermark: STATUS.watermark }, null, 1);
  const s = STATUS.settings;
  $('thSim').value = s.voice_similar_threshold; $('thDiff').value = s.voice_different_threshold;
  $('thMin').value = s.voice_min_speech_sec; $('thSnr').value = s.voice_min_snr_db;
}
$('btnTh').onclick = async () => {
  await postJSON('/api/settings', { voice_similar_threshold: $('thSim').value, voice_different_threshold: $('thDiff').value,
    voice_min_speech_sec: $('thMin').value, voice_min_snr_db: $('thSnr').value });
  loadStatus();
};
$('btnWipe').onclick = async () => {
  if (!confirm('Delete all enrolments, recordings, photos (including originals), documents and watermark records?')) return;
  alert(JSON.stringify(await api('/api/data', { method: 'DELETE' })));
  loadContacts();
};
$('btnUnload').onclick = async () => { $('sysOut').textContent = JSON.stringify(await postJSON('/api/photoscan/unload', {}), null, 1); };

// ---------------------------------------------------------------- KAVACH: call
const call = { ws: null, pc: null, stream: null, me: null, token: null, room: null, aws: null, cap: null, participants: [] };
let CONTACTS = [];

function resClass(s) {
  return s.startsWith('Similar') || s.startsWith('Real voice') ? 'res-sim'
    : s.startsWith('Different') || s.startsWith('AI-generated') ? 'res-diff' : 'res-na';
}

$('btnCreate').onclick = async () => {
  const { room } = await postJSON('/api/rooms', {});
  $('roomId').value = room; joinRoom();
};
$('btnJoin').onclick = () => joinRoom();

async function joinRoom() {
  const room = $('roomId').value.trim(); const name = $('callName').value.trim() || 'Guest';
  if (!room) return alert('Enter a room code or create a room.');
  localStorage.setItem('kb_name', name);
  // 1) microphone (needs HTTPS secure context)
  try {
    setSt('stMic', 'requesting…');
    call.stream = await getMic();
    setSt('stMic', 'granted', 'st-ok');
  } catch (e) {
    setSt('stMic', 'DENIED / unavailable: ' + e.message, 'st-bad');
    return;
  }
  call.room = room;
  // If this page was opened as localhost, a phone can't use that address: share the laptop's LAN IP instead.
  let origin = location.origin;
  if (['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) {
    try {
      const { ips } = await api('/api/lan');
      if (ips && ips.length) origin = `${location.protocol}//${ips[0]}${location.port ? ':' + location.port : ''}`;
    } catch (e) { /* keep location.origin */ }
  }
  const link = `${origin}/?room=${encodeURIComponent(room)}`;
  $('shareLink').textContent = link; $('shareBox').classList.remove('hidden');
  api('/api/qr?data=' + encodeURIComponent(link)).then((svg) => $('qr').innerHTML = svg).catch(() => {});
  const glink = `${link}&guardian=1`;
  $('guardLink').textContent = glink;
  api('/api/qr?data=' + encodeURIComponent(glink)).then((svg) => $('guardQr').innerHTML = svg).catch(() => {});
  history.replaceState(null, '', '/?room=' + encodeURIComponent(room));
  // 2) signalling websocket to the laptop
  const ws = new WebSocket(`wss://${location.host}/ws/signal/${encodeURIComponent(room)}?name=${encodeURIComponent(name)}`);
  call.ws = ws;
  setSt('stSig', 'connecting…');
  ws.onopen = () => setSt('stSig', 'connected', 'st-ok');
  ws.onclose = () => { setSt('stSig', 'disconnected', 'st-bad'); };
  ws.onmessage = (ev) => onSignal(JSON.parse(ev.data));
  $('btnCreate').disabled = $('btnJoin').disabled = true;
  $('btnMute').disabled = $('btnEnd').disabled = false; $('consent').disabled = false;
  clearInterval(call.pingT);
  call.pingT = setInterval(() => ws.readyState === 1 && ws.send(JSON.stringify({ type: 'ping' })), 15000);
  call.t0 = Date.now(); call.mon = {}; call.alerted = {};
  try { call.actx = call.actx || new AudioContext(); } catch (e) { /* no audio alarm */ }
  $('monitor').classList.remove('hidden');
  clearInterval(call.tick); call.tick = setInterval(renderMonitor, 1000);
  renderMonitor();
}

// ---------------------------------------------------------------- live call monitor
// Per-participant state built from analysis messages: DetectifAI checks + voice-match results.
function monState(pid) {
  return call.mon[pid] || (call.mon[pid] = { dt: [], dtErr: null, match: null, matchNote: null, lines: [], flags: {}, sttErr: null });
}

// Live transcript of a participant + scam phrases found in it
function monitorTalk(m) {
  const st = monState(m.peer_id);
  if (m.error) { st.sttErr = m.error; renderMonitor(); return; }
  st.lines.push({ t: m.time, text: m.text, flags: m.flags }); st.lines = st.lines.slice(-8);
  let newHigh = false;
  for (const f of m.flags) {
    if (!st.flags[f.key]) { st.flags[f.key] = f; if (f.severity === 'high') newHigh = true; }
  }
  if (newHigh && m.peer_id !== call.me) alarm();
  renderMonitor();
}
function markText(text, flags) {
  let h = esc(text);
  for (const f of flags) {
    const s = esc(f.match);
    if (s) h = h.split(s).join(`<mark>${s}</mark>`);
  }
  return h;
}
// never show a flat 0% or 100%: the model is never certain
const pct = (s) => { const p = s * 100; return p >= 99.5 ? `${Math.min(p, 99.99).toFixed(2)}%` : p < 1 ? `${Math.max(p, 0.01).toFixed(2)}%` : `${Math.round(p)}%`; };
const ago = (t) => { const s = Math.max(0, Math.round((Date.now() - t) / 1000)); return s < 60 ? `${s}s ago` : `${Math.floor(s / 60)}m ${s % 60}s ago`; };
const clock = (ms) => { const s = Math.floor(ms / 1000); return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; };

function monitorUpdate(m) {
  const st = monState(m.peer_id); const r = m.result; const now = Date.now();
  if (r.source === 'DetectifAI') {
    if (r.verdict === 'fake' && m.peer_id !== call.me) alarm();
    if (r.verdict === 'real' || r.verdict === 'fake') {
      st.dt.push({ t: now, score: r.score ?? 0, verdict: r.verdict }); st.dt = st.dt.slice(-30); st.dtErr = null;
    } else { st.dtErr = { t: now, reason: r.reason || r.status }; }
  } else if (typeof r.score === 'number') {
    st.match = { t: now, score: r.score, status: r.status }; st.matchNote = null;
  } else {
    st.matchNote = r.reason && r.reason.includes('No reference') ? null : (r.reason || r.status);
    if (r.reason && r.reason.includes('No reference')) st.match = null;
  }
  renderMonitor();
}

// Warning sound + phone vibration when the OTHER person's voice is flagged as AI-generated.
function alarm() {
  if (navigator.vibrate) navigator.vibrate([300, 120, 300, 120, 300]);
  const a = call.actx; if (!a) return;
  a.resume && a.resume();
  [0, 0.28, 0.56].forEach((t) => {
    const o = a.createOscillator(), g = a.createGain();
    o.type = 'square'; o.frequency.value = 880;
    g.gain.setValueAtTime(0.0001, a.currentTime + t);
    g.gain.exponentialRampToValueAtTime(0.15, a.currentTime + t + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + t + 0.22);
    o.connect(g).connect(a.destination); o.start(a.currentTime + t); o.stop(a.currentTime + t + 0.24);
  });
}

// "Is this really <contact>, or a deepfake?" from voice match (enrolled contact) + DetectifAI (AI voice).
// match: {status, score} | null ; ai: {verdict:'real'|'fake', score} | null
function identityVerdict(name, match, ai) {
  const sim = match && match.status.startsWith('Similar'), diff = match && match.status.startsWith('Different');
  const ms = match ? ` (voice match ${match.score})` : '';
  if (ai && ai.verdict === 'fake') {
    if (sim) return ['bad', `Deepfake of ${name}`, `Sounds like ${name}${ms}, but DetectifAI rates the voice ${pct(ai.score)} AI-generated: a voice clone.`];
    if (diff) return ['bad', `AI voice, not ${name}`, `Doesn't match ${name}${ms}, and DetectifAI rates it ${pct(ai.score)} AI-generated.`];
    return ['bad', 'AI-generated voice', `DetectifAI rates it ${pct(ai.score)} AI-generated. Can't tell yet whether it imitates ${name}.`];
  }
  if (ai && ai.verdict === 'real') {
    if (sim) return ['ok', `Real ${name}`, `Matches ${name}'s enrolled voice${ms} and DetectifAI found no AI voice.`];
    if (diff) return ['warn', `Not ${name}`, `A real human voice, but it doesn't match ${name}${ms}: someone else.`];
    return ['warn', `Can't confirm it's ${name}`, `Real human voice, but the match with ${name} is unclear${ms}. Need more clear speech.`];
  }
  if (sim) return ['warn', `Sounds like ${name}: not checked for cloning`, `Matches ${name}${ms}, but a clone can sound identical. Turn on DetectifAI to check.`];
  if (diff) return ['warn', `Not ${name}`, `Doesn't match ${name}'s enrolled voice${ms}.`];
  return ['wait', `Checking if it's ${name}…`, 'Waiting for enough clear speech.'];
}

// Overall verdict for one participant: [css class, headline, explanation]
function riskOf(p, st) {
  const last = st.dt[st.dt.length - 1];
  const fakes = st.dt.filter((x) => x.verdict === 'fake').length;
  if (!p.consent) return ['idle', 'Not monitored', `${p.name} hasn't ticked the consent box, so their voice isn't analysed.`];
  const high = Object.values(st.flags).filter((f) => f.severity === 'high');
  if (high.length) {
    const ai = last && last.verdict === 'fake';
    return ['bad', ai ? 'AI voice + scam talk' : 'Scam talk detected',
      `${ai ? 'AI-generated voice, and the caller is ' : 'The caller is '}${high.map((f) => f.label.toLowerCase()).join('; ')}.`];
  }
  if (p.target_name && (st.match || last)) return identityVerdict(p.target_name, st.match, last || null);
  if (last && last.verdict === 'fake') return ['bad', 'AI voice suspected', `DetectifAI flagged ${fakes} of ${st.dt.length} checks as AI-generated.`];
  if (st.match && st.match.status.startsWith('Different')) return ['warn', "Voice doesn't match", `Doesn't sound like the trusted voice "${p.target_name}".`];
  if (fakes) return ['warn', 'Caution', `Latest check looks real, but ${fakes} earlier check${fakes > 1 ? 's were' : ' was'} flagged as AI-generated.`];
  if (last) return ['ok', 'Real voice', `${st.dt.length} AI-voice check${st.dt.length > 1 ? 's' : ''} passed${st.match && st.match.status.startsWith('Similar') ? `; matches "${p.target_name}"` : ''}.`];
  if (!call.dtOn) return ['wait', 'Listening', call.dtConf ? 'AI-voice check is off. The host can switch on DetectifAI below.' : 'AI-voice check not set up on the laptop.'];
  return ['wait', 'Listening…', 'First AI-voice result after about 10 seconds of speech.'];
}

function renderMonitor() {
  if (!call.t0 || $('monitor').classList.contains('hidden')) return;
  $('monTimer').textContent = clock(Date.now() - call.t0);
  const anyStreaming = call.participants.some((p) => p.streaming);
  $('monLive').className = 'live' + (anyStreaming ? '' : ' off');
  $('monLive').textContent = anyStreaming ? 'Live analysis' : 'Not analysing';
  const total = Object.values(call.mon).reduce((n, s) => n + s.dt.length, 0);
  const g = call.guardians || [];
  $('monChecks').textContent = (call.dtOn ? `DetectifAI on · ${total} check${total === 1 ? '' : 's'}` : 'DetectifAI off')
    + ' · transcript on' + (g.length ? ` · Guardian watching: ${g.join(', ')}` : '');
  // other participants first: they are the ones you are worried about
  const people = call.participants.filter((p) => !p.host);  // only the caller is analysed
  const flagged = [];
  $('monPeople').innerHTML = people.map((p) => {
    const st = monState(p.id); const [cls, head, why] = riskOf(p, st);
    const last = st.dt[st.dt.length - 1];
    if (cls === 'bad') flagged.push({ p, last });
    const aiColor = !last ? 'var(--no)' : last.verdict === 'fake' ? 'var(--bad)' : 'var(--ok)';
    const ai = !call.dtOn && !last ? '<span class="small muted">Off</span>'
      : last ? `<span class="big">${pct(last.score)}</span> <span class="small muted">AI likelihood · ${ago(last.t)}</span>`
        : '<span class="small muted">Waiting for enough speech…</span>';
    const tl = st.dt.map((x) => `<i class="${x.verdict === 'fake' ? 'bad' : ''}" style="height:${Math.max(8, x.score * 100)}%" title="${new Date(x.t).toLocaleTimeString()} · ${pct(x.score)} · ${x.verdict}"></i>`).join('');
    const mt = st.match;
    const mColor = !mt ? 'var(--no)' : mt.status.startsWith('Similar') ? 'var(--ok)' : mt.status.startsWith('Different') ? 'var(--bad)' : 'var(--exp)';
    const match = !p.target_name ? '<span class="small muted">No trusted voice picked. Choose one under Participants.</span>'
      : mt ? `<span class="big">${esc(mt.status.replace(' (score in uncertain zone)', ''))}</span> <span class="small muted">vs "${esc(p.target_name)}" · score ${mt.score}</span>`
        : `<span class="small muted">${esc(st.matchNote || 'Waiting for enough speech…')}</span>`;
    return `<div class="person ${cls}">
      <div class="pname"><b>${esc(p.name)}${p.id === call.me ? ' (you)' : ''}</b>
        <span class="small muted">${p.streaming ? 'audio → laptop' : 'not sending audio'}</span></div>
      <div class="verdict">${esc(head)}</div><div class="why">${esc(why)}</div>
      <div class="sig talk"><div class="lbl"><span>What ${p.id === call.me ? 'you are' : 'they are'} asking for (live transcript)</span></div>
        ${Object.keys(st.flags).length ? `<div class="chips2">${Object.values(st.flags).map((f) => `<span class="${f.severity}" title="${esc(f.why)}">${esc(f.label)}</span>`).join('')}</div>` : ''}
        <div class="lines">${st.lines.length ? st.lines.slice(-3).map((l) => `<div>${esc(l.t)} · ${markText(l.text, l.flags)}</div>`).join('')
          : `<span>${esc(st.sttErr || (p.streaming ? 'Listening… each sentence appears when the speaker pauses.' : 'Not transcribing: no consent / no audio.'))}</span>`}</div></div>
      <div class="sig"><div class="lbl"><span>AI-generated voice check (DetectifAI)</span></div>${ai}
        <div class="meter"><i style="width:${last ? last.score * 100 : 0}%;background:${aiColor}"></i></div>
        <div class="tl">${tl}</div>
        ${st.dtErr ? `<div class="small st-warn">Last check: ${esc(st.dtErr.reason)} (${ago(st.dtErr.t)})</div>` : ''}</div>
      <div class="sig"><div class="lbl"><span>Voice match with trusted contact</span></div>${match}
        ${mt ? `<div class="meter"><i style="width:${Math.max(0, Math.min(1, mt.score)) * 100}%;background:${mColor}"></i></div>` : ''}</div>
    </div>`;
  }).join('') || '<p class="muted">Waiting for the caller to join… Only the caller’s voice is checked, not yours.</p>';
  const al = $('monAlert');
  if (flagged.length) {
    const names = flagged.map((f) => f.p.name).join(', ');
    const f0 = flagged[0], st0 = monState(f0.p.id);
    const talk = Object.values(st0.flags).filter((x) => x.severity === 'high').map((x) => x.label.toLowerCase());
    const aiTxt = f0.last && f0.last.verdict === 'fake' ? `DetectifAI rated the voice ${pct(f0.last.score)} likely AI-generated. ` : '';
    al.innerHTML = `<b>Warning: likely scam call — ${esc(names)}</b><br>${esc(aiTxt)}${talk.length ? `Caller is ${esc(talk.join('; '))}. ` : ''}
      Don't share OTPs, PINs or passwords and don't send money. Hang up and call back on a number you already know.`;
    al.classList.remove('hidden');
  } else al.classList.add('hidden');
}

function newPc() {
  // No STUN/TURN servers: LAN-only. Host candidates are enough on the same Wi-Fi/hotspot.
  const pc = new RTCPeerConnection({ iceServers: [] });
  call.stream.getTracks().forEach((t) => pc.addTrack(t, call.stream));
  pc.onicecandidate = (e) => e.candidate && call.ws.send(JSON.stringify({ type: 'signal', data: { candidate: e.candidate } }));
  pc.ontrack = (e) => {
    const a = $('remoteAudio'); a.srcObject = e.streams[0];
    a.play().catch(() => $('btnPlay').classList.remove('hidden'));
  };
  pc.onconnectionstatechange = () => {
    const s = pc.connectionState;
    setSt('stRtc', s === 'connected' ? 'connected — you should hear each other' : s, s === 'connected' ? 'st-ok' : (s === 'failed' || s === 'disconnected') ? 'st-bad' : 'st-warn');
  };
  return pc;
}
$('btnPlay').onclick = () => { $('remoteAudio').play(); $('btnPlay').classList.add('hidden'); };

async function onSignal(m) {
  if (m.type === 'error') { alert(m.message); setSt('stSig', m.message, 'st-bad'); return; }
  if (m.type === 'welcome') {
    call.me = m.peer_id; call.token = m.token; call.host = m.host;
    if (m.host) {  // the host is the protected person: only the caller's voice is analysed
      $('consent').checked = false; $('consent').disabled = true;
      setSt('stAna', 'not needed: only the caller is checked');
    }
  }
  if (m.type === 'participants') {
    call.participants = m.list; call.dtOn = !!m.detectif; call.dtConf = !!m.detectif_configured; call.guardians = m.guardians || [];
    renderParticipants(); renderDetectif(m); renderMonitor();
  }
  if (m.type === 'ready' && m.initiator) {
    call.pc = newPc();
    const offer = await call.pc.createOffer(); await call.pc.setLocalDescription(offer);
    call.ws.send(JSON.stringify({ type: 'signal', data: { sdp: call.pc.localDescription } }));
  }
  if (m.type === 'signal') {
    const d = m.data;
    if (d.sdp) {
      if (d.sdp.type === 'offer') {
        if (call.pc) call.pc.close();
        call.pc = newPc();
        await call.pc.setRemoteDescription(d.sdp);
        const ans = await call.pc.createAnswer(); await call.pc.setLocalDescription(ans);
        call.ws.send(JSON.stringify({ type: 'signal', data: { sdp: call.pc.localDescription } }));
      } else { await call.pc.setRemoteDescription(d.sdp); }
    } else if (d.candidate && call.pc) { try { await call.pc.addIceCandidate(d.candidate); } catch (e) {} }
  }
  if (m.type === 'peer_left') {
    setSt('stRtc', `${m.name} left / disconnected`, 'st-bad');
    if (call.pc) { call.pc.close(); call.pc = null; }
  }
  if (m.type === 'analysis') addResult(m);
  if (m.type === 'transcript') monitorTalk(m);
}

async function renderParticipants() {
  if (!CONTACTS.length) CONTACTS = await api('/api/contacts');
  const opts = (sel) => '<option value="">— no reference —</option>' + CONTACTS.map((c) => `<option value="${c.id}" ${c.id === sel ? 'selected' : ''}>${esc(c.name)}</option>`).join('');
  $('participants').innerHTML = call.participants.map((p) => `
    <div class="part"><b>${esc(p.name)}</b> ${p.id === call.me ? '(you)' : ''} ${p.host ? '<span class="small muted">host</span>' : ''}<br>
    ${p.host ? '<span class="small muted">Protected person: their own voice is not analysed.</span></div>' : `
    <span class="small">Consent for analysis: ${p.consent ? '<span class="st-ok">yes</span>' : '<span class="st-warn">no</span>'}
     · Audio to laptop: ${p.streaming ? '<span class="st-ok">streaming</span>' : 'off'}</span>
    <label class="small">Who does ${esc(p.name)} claim to be? Compare with trusted contact:
      <select data-target="${p.id}">${opts(p.target_contact)}</select></label></div>`}`).join('') || 'Waiting…';
  document.querySelectorAll('select[data-target]').forEach((s) => s.onchange = () =>
    call.ws.send(JSON.stringify({ type: 'set_target', peer_id: s.dataset.target, contact_id: s.value })));
}

// DetectifAI cloud check: only the host can switch it; everyone sees whether it is on.
function renderDetectif(m) {
  $('dtOn').checked = !!m.detectif;
  $('dtOn').disabled = !(call.host && m.detectif_configured);
  $('dtNote').innerHTML = !m.detectif_configured
    ? 'Not configured on the laptop: set DETECTIF_API_KEY or create detectif.key, then restart the server.'
    : m.detectif
      ? '<span class="st-warn">ON: consented participants’ audio clips are being sent to DetectifAI (one ~12 s clip per 10 s).</span>'
      : (call.host ? 'Off. Tick to check consented participants for AI-generated voices.' : 'Off. Only the host can turn it on.');
}
$('dtOn').onchange = () => call.ws && call.ws.send(JSON.stringify({ type: 'detectif', value: $('dtOn').checked }));

$('consent').onchange = async () => {
  const on = $('consent').checked;
  call.ws.send(JSON.stringify({ type: 'consent', value: on }));
  if (on) { setTimeout(startAnalysisUpload, 300); } else stopAnalysisUpload();
};

async function startAnalysisUpload() {
  const aws = new WebSocket(`wss://${location.host}/ws/audio/${encodeURIComponent(call.room)}/${call.me}?token=${call.token}`);
  aws.binaryType = 'arraybuffer'; call.aws = aws;
  aws.onopen = async () => {
    setSt('stAna', 'sending your mic audio (16 kHz chunks)', 'st-ok');
    call.cap = new PcmCapture(call.stream, (chunk) => aws.readyState === 1 && aws.send(chunk.buffer));
    await call.cap.start();
  };
  aws.onclose = () => { setSt('stAna', 'off'); if (call.cap) { call.cap.stop(); call.cap = null; } };
}
function stopAnalysisUpload() {
  if (call.cap) { call.cap.stop(); call.cap = null; }
  if (call.aws) { call.aws.close(); call.aws = null; }
  setSt('stAna', 'off');
}

function addResult(m) {
  monitorUpdate(m);
  const r = m.result; const q = r.quality || {};
  // merge repeats: same person, same source, same result text as their previous row
  const key = m.peer_id + '|' + (r.source || 'match');
  const sig = r.status + '|' + (r.reason || '');
  call.logLast = call.logLast || {};
  const prev = call.logLast[key];
  if (prev && prev.sig === sig && prev.tr.isConnected && r.score == null) {
    prev.n += 1; prev.tr.cells[0].textContent = `${m.time} (×${prev.n})`; return;
  }
  const tr = document.createElement('tr');
  call.logLast[key] = { sig, tr, n: 1 };
  const tag = r.source ? ` <span class="badge Experimental">${esc(r.source)}</span>` : '';
  tr.innerHTML = `<td>${m.time}</td><td>${esc(m.name)}${m.peer_id === call.me ? ' (you)' : ''}</td>
    <td class="${resClass(r.status)}">${esc(r.status)}${tag}${r.reason ? `<br><span class="small muted">${esc(r.reason)}</span>` : ''}</td>
    <td>${r.score ?? '—'}</td><td>${r.speech_used_sec ?? q.speech_sec ?? '—'} s</td><td>${q.snr_db ?? '—'} dB</td><td>${r.latency_ms ?? '—'} ms</td>`;
  $('results').prepend(tr);
  while ($('results').children.length > 60) $('results').lastChild.remove();
  $('logCount').textContent = `${$('results').children.length} rows`;
}

// ---------------------------------------------------------------- family guardian view (?room=...&guardian=1)
{
  const qs = new URLSearchParams(location.search);
  if (qs.get('guardian') === '1' && qs.get('room')) {
    document.body.classList.add('gmode');
    $('gName').value = localStorage.getItem('kb_guardian') || '';
    const gState = (cls, head, text) => { $('gCard').className = 'card gview ' + cls; $('gHead').textContent = head; $('gText').textContent = text; };
    $('btnGuard').onclick = () => {
      const name = $('gName').value.trim() || 'Guardian';
      localStorage.setItem('kb_guardian', name);
      try { call.actx = call.actx || new AudioContext(); } catch (e) { /* no sound */ }
      $('gStart').classList.add('hidden');
      gState('', 'Connecting…', '');
      const ws = new WebSocket(`wss://${location.host}/ws/guardian/${encodeURIComponent(qs.get('room'))}?name=${encodeURIComponent(name)}`);
      let alerts = 0;
      ws.onmessage = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.type === 'error') gState('', 'Link not active', m.message);
        if (m.type === 'status' && !alerts) {
          if (m.active) gState('calm', 'All calm', `Watching over the call with ${m.people.join(' and ') || '…'}. Keep this page open; you'll get an alarm if it's flagged.`);
          else gState('', 'Call ended', 'The call has ended. No alerts were raised.');
        }
        if (m.type === 'status' && alerts && !m.active) $('gText').textContent = 'The call has ended.';
        if (m.type === 'alert') {
          alerts += 1;
          gState('danger', `Possible scam call: ${m.name}`, 'Call them now on their usual number and tell them to hang up. Don’t let them share an OTP or PIN or send money.');
          $('gAlert').innerHTML = `<b>${esc(m.title)}</b><br>${esc(m.detail)}<br><span class="small">${esc(m.time)}</span>`;
          $('gAlert').classList.remove('hidden');
          if (alerts === 1) $('gLog').innerHTML = '';
          $('gLog').insertAdjacentHTML('afterbegin', `<div><b>${esc(m.time)}</b> · ${esc(m.title)}</div>`);
          alarm(); setTimeout(alarm, 900);
        }
      };
      ws.onclose = () => { if (!alerts) gState('', 'Disconnected', 'Lost connection to the laptop. Reload this page to reconnect.'); };
      setInterval(() => ws.readyState === 1 && ws.send('ping'), 15000);
    };
  }
}

// ---------------------------------------------------------------- overview: jump buttons + phone links open the call
function showTab(name) {
  const b = document.querySelector(`nav button[data-tab="${name}"]`);
  if (b) { b.click(); window.scrollTo({ top: 0, behavior: 'smooth' }); }
}
document.querySelectorAll('[data-go]').forEach((b) => b.onclick = () => showTab(b.dataset.go));
{
  const qs = new URLSearchParams(location.search);
  if (qs.get('room') && qs.get('guardian') !== '1') showTab('call');
}

// ---------------------------------------------------------------- message check
const MSG_EXAMPLES = [  // fictional samples
  'Dear Customer, your SBI YONO account will be blocked today. Update PAN/KYC immediately: http://sbi-kyc-update.in/verify',
  'Hello! Part time job available. Earn Rs 3000 daily by liking YouTube videos. Contact us on WhatsApp wa.me/915550100199',
  'Dear consumer, your electricity will be disconnected tonight at 9:30 pm as your last month bill is not updated. Please call our officer 9555010019 immediately.',
  '482913 is your OTP for login to Net Banking. Valid for 5 minutes. Do not share it with anyone. -Bank',
];
document.querySelectorAll('[data-ex]').forEach((b) => b.onclick = () => { $('msgText').value = MSG_EXAMPLES[+b.dataset.ex]; $('btnMsg').click(); });
function highlightSpans(text, spans) {
  let out = '', pos = 0;
  for (const s of spans) {
    if (s.start < pos) continue;  // skip overlaps
    out += esc(text.slice(pos, s.start)) + `<mark class="${s.severity}" title="${esc(s.label)}">${esc(text.slice(s.start, s.end))}</mark>`;
    pos = s.end;
  }
  return out + esc(text.slice(pos));
}
$('btnMsg').onclick = async () => {
  const text = $('msgText').value.trim(); if (!text) return alert('Paste the message first.');
  try {
    const r = await postJSON('/api/message/check', { text });
    const cls = r.verdict === 'bad' ? 'bad' : r.verdict === 'warn' ? 'warn' : 'ok';
    const items = [
      ...r.findings.map((f) => `<li class="${f.severity === 'high' ? 'bad' : ''}"><b>${esc(f.label)}</b> <span class="small">“${esc(f.match)}”</span><span>${esc(f.why)}</span></li>`),
      ...r.links.filter((l) => l.level !== 'none').map((l) => `<li class="${l.level === 'high' ? 'bad' : ''}"><b>Link: ${esc(l.host)}</b>${l.flags.map((f) => `<span><b>${esc(f.label)}.</b> ${esc(f.why)}</span>`).join('')}</li>`),
      ...r.links.filter((l) => l.official).map((l) => `<li class="okl"><b>Link: ${esc(l.host)}</b><span>Official website of the company.</span></li>`),
    ].join('');
    const act = r.verdict === 'bad'
      ? '<div class="qract"><b>Don’t reply, tap links, call the number or share any code.</b> Delete and block the sender. Report it at <b>sancharsaathi.gov.in</b> (Chakshu) or forward the SMS to <b>1909</b>. If you already paid or shared details, call <b>1930</b> now.</div>' : '';
    $('msgOut').innerHTML = `<div class="qrres ${cls}"><div class="person ${cls}" style="border:0;padding:0;background:none">
      <div class="verdict">${esc(r.headline)}</div>
      <div class="why">${r.findings.length + r.links.filter((l) => l.level !== 'none').length} warning sign(s) found${r.notes.length ? ' · ' + r.notes.map(esc).join(' ') : ''}</div></div>
      <div class="msgtext">${highlightSpans(text, r.spans)}</div>
      ${items ? `<ul class="qrflags">${items}</ul>` : ''}${act}</div>`;
  } catch (e) { $('msgOut').innerHTML = `<p class="st-bad">${esc(e.message)}</p>`; }
};

// ---------------------------------------------------------------- payment check: UPI QR
$('qrFile').onchange = () => {
  const f = $('qrFile').files[0];
  $('qrPreview').innerHTML = f ? `<img class="thumb" src="${URL.createObjectURL(f)}" alt="">` : '';
  $('qrOut').innerHTML = '';
};
$('btnQr').onclick = async () => {
  const f = $('qrFile').files[0]; if (!f) return alert('Choose a photo or screenshot of the QR code first.');
  $('btnQr').disabled = true;
  $('qrOut').innerHTML = '<div class="progress"><div class="indet"></div><span>Reading the QR code…</span></div>';
  try {
    const fd = new FormData(); fd.append('file', f); fd.append('intent', $('qrIntent').value);
    const r = await api('/api/payment/check-qr', { method: 'POST', body: fd });
    $('qrOut').innerHTML = r.results.map((x) => {
      const cls = x.verdict === 'bad' ? 'bad' : x.verdict === 'warn' ? 'warn' : 'ok';
      const fields = x.fields ? `<table class="kv">${Object.entries(x.fields).map(([k, v]) => `<tr><td>${esc(k)}</td><td><b>${esc(v)}</b></td></tr>`).join('')}</table>` : '';
      const flags = x.flags.map((fl) => `<li class="${fl.level}"><b>${esc(fl.title)}</b><span>${esc(fl.why)}</span></li>`).join('');
      const act = x.verdict === 'bad'
        ? '<div class="qract"><b>Do not scan or pay.</b> Block the sender. If you already paid, call <b>1930</b> (National Cyber Crime Helpline) and report at <b>cybercrime.gov.in</b> right away.</div>'
        : x.type === 'upi' ? '<div class="qract">Only pay if you meant to pay this person. Check the name your UPI app shows before entering your PIN.</div>' : '';
      return `<div class="qrres ${cls}"><div class="person ${cls}" style="border:0;padding:0;background:none">
        <div class="verdict">${esc(x.headline)}</div><div class="why">${esc(x.summary)}</div></div>
        ${fields}<ul class="qrflags">${flags}</ul>${act}
        <details class="small muted"><summary>Raw QR content</summary><code>${esc(x.raw)}</code></details></div>`;
    }).join('');
  } catch (e) { $('qrOut').innerHTML = `<p class="st-bad">${esc(e.message)}</p>`; }
  finally { $('btnQr').disabled = false; }
};

// ---------------------------------------------------------------- photo shield: privacy check
async function uploadPhoto(f) {
  const fd = new FormData(); fd.append('file', f);
  return api('/api/photoscan/upload', { method: 'POST', body: fd });
}
$('pvFile').onchange = async () => {
  const f = $('pvFile').files[0]; if (!f) return;
  $('pvOut').innerHTML = '<div class="progress"><div class="indet"></div><span>Reading hidden data…</span></div>';
  try {
    const r = await uploadPhoto(f);
    const fs = r.findings || [];
    const img = `<img class="thumb" src="${URL.createObjectURL(f)}" alt="">`;
    if (!fs.length) {
      $('pvOut').innerHTML = `${img}<div class="person ok" style="border:0;padding:0;background:none"><div class="verdict">Nothing personal found</div>
        <div class="why">No location, phone or time data in this file. It's safe to share as it is.</div></div>`;
      return;
    }
    const where = fs.find((x) => x.kind === 'location');
    $('pvOut').innerHTML = `${img}<div class="person bad" style="border:0;padding:0;background:none">
      <div class="verdict">This photo reveals ${fs.length} private detail${fs.length > 1 ? 's' : ''}</div>
      <div class="why">${where ? 'Anyone who gets this file can find <b>where it was taken</b> — maybe your home.' : 'Anyone who gets this file can read these.'}</div></div>
      <ul class="finds">${fs.map((x) => `<li><span>${esc(x.label)}</span><b>${esc(x.value)}</b>${x.map ? ` · <a href="${esc(x.map)}" target="_blank" rel="noopener">show on map</a>` : ''}</li>`).join('')}</ul>
      <button id="btnPvSafe">Make safe to share</button>`;
    $('btnPvSafe').onclick = async () => {
      const v = await api(`/api/photoscan/${r.job}/verify-export?which=clean&fmt=jpg`);
      const left = Object.keys(v.metadata_after.exif || {}).length;
      $('pvOut').innerHTML = `${img}<div class="person ${left ? 'warn' : 'ok'}" style="border:0;padding:0;background:none">
        <div class="verdict">${left ? `${left} field(s) remain` : 'Safe to share'}</div>
        <div class="why">Removed and checked in the exported file: ${fs.map((x) => esc(x.label.toLowerCase())).join(', ')}. The picture itself is unchanged.</div></div>
        <ul class="finds safe">${fs.map((x) => `<li><span>${esc(x.label)}</span><b>Removed</b></li>`).join('')}</ul>
        <a href="/api/photoscan/${r.job}/export?which=clean&fmt=jpg"><button>Download safe copy</button></a>`;
    };
  } catch (e) { $('pvOut').innerHTML = `<p class="st-bad">${esc(e.message)}</p>`; }
};

// ---------------------------------------------------------------- photo shield: find who leaked it
$('btnLkMake').onclick = async () => {
  const f = $('lkFile').files[0]; if (!f) return alert('Choose the photo you want to share first.');
  const names = $('lkNames').value.split(',').map((s) => s.trim()).filter(Boolean).slice(0, 6);
  if (!names.length) return alert('Enter at least one name.');
  $('btnLkMake').disabled = true; $('lkOut').innerHTML = '';
  $('lkCopies').innerHTML = '<div class="progress"><div class="indet"></div><span>Hiding a code in each copy…</span></div>';
  try {
    const { job } = await uploadPhoto(f);
    const made = [];
    for (const n of names) made.push(await postJSON(`/api/photo/${job}/share`, { recipient: n }));
    $('lkCopies').innerHTML = made.map((c) => `<a href="${c.url}" download="photo_for_${esc(c.recipient).replace(/\W+/g, '_')}.png">
      <img src="${c.url}" alt=""><b>${esc(c.recipient)}</b><br><span class="small muted">download</span></a>`).join('');
  } catch (e) { $('lkCopies').innerHTML = `<p class="st-bad">${esc(e.message)}</p>`; }
  finally { $('btnLkMake').disabled = false; }
};
$('btnLkFind').onclick = async () => {
  const f = $('lkLeak').files[0]; if (!f) return alert('Choose the leaked copy first.');
  $('btnLkFind').disabled = true;
  $('lkOut').innerHTML = '<div class="progress"><div class="indet"></div><span>Looking for the hidden code…</span></div>';
  try {
    const fd = new FormData(); fd.append('file', f);
    const r = await api('/api/watermark/decode', { method: 'POST', body: fd });
    $('lkOut').innerHTML = r.record
      ? `<div class="reveal bad"><div class="small muted">This copy was given to</div><div class="verdict st-bad">${esc(r.record.recipient)}</div>
         <div class="small muted">Hidden code ${esc(r.copy_id)} · made ${esc(r.record.created)}. Shows whose copy it was, not who forwarded it.</div></div>`
      : `<div class="reveal"><div class="verdict">No owner found</div><div class="small muted">${esc(r.message)}</div></div>`;
  } catch (e) { $('lkOut').innerHTML = `<p class="st-bad">${esc(e.message)}</p>`; }
  finally { $('btnLkFind').disabled = false; }
};

// ---------------------------------------------------------------- voice-note AI check (DetectifAI)
$('btnVn').onclick = async () => {
  const f = $('vnFile').files[0];
  if (!f) return alert('Choose an audio file first.');
  $('btnVn').disabled = true;
  $('vnOut').innerHTML = '<div class="progress"><div class="indet"></div><span>Checking with DetectifAI…</span></div>';
  try {
    const fd = new FormData(); fd.append('file', f);
    const r = await api('/api/voice/ai-check-file', { method: 'POST', body: fd });
    const fake = r.verdict === 'fake', real = r.verdict === 'real';
    const segs = (r.segments || []).map((s) => `<i class="${s.verdict === 'fake' ? 'bad' : ''}" style="height:${Math.max(8, s.score * 100)}%" title="${s.start}–${s.end}s · ${pct(s.score)}"></i>`).join('');
    $('vnOut').innerHTML = `<div class="vn ${fake ? 'bad' : real ? 'ok' : ''}">
      <div class="person ${fake ? 'bad' : real ? 'ok' : 'idle'}" style="flex:1;min-width:240px;border:0;background:none;padding:0">
        <div class="small muted">${esc(f.name)}${r.duration_sec ? ` · ${r.duration_sec}s` : ''}</div>
        <div class="verdict">${fake ? 'AI-generated voice' : real ? 'Real voice' : 'Could not check'}</div>
        <div class="why">${typeof r.score === 'number' ? `${pct(r.score)} AI likelihood (DetectifAI) · ${r.api_ms} ms` : esc(r.reason || r.status)}</div>
        ${fake ? '<div class="small st-bad">Treat this message as suspicious: call the person back on a number you already know before acting on it.</div>' : ''}
      </div>
      <div style="flex:1;min-width:220px"><div class="small muted">Score over time</div><div class="tl">${segs}</div>
        <audio controls src="${URL.createObjectURL(f)}" style="width:100%;margin-top:8px"></audio></div></div>`;
  } catch (e) {
    $('vnOut').innerHTML = `<p class="st-bad">${esc(e.message)}</p>`;
  } finally { $('btnVn').disabled = false; }
};

$('btnMute').onclick = () => {
  const t = call.stream.getAudioTracks()[0]; t.enabled = !t.enabled;
  $('btnMute').textContent = t.enabled ? 'Mute' : 'Unmute';
};
$('btnEnd').onclick = () => {
  stopAnalysisUpload();
  if (call.pc) call.pc.close();
  if (call.ws) call.ws.close();
  if (call.stream) call.stream.getTracks().forEach((t) => t.stop());  // microphone fully released
  Object.assign(call, { pc: null, ws: null, stream: null });
  setSt('stMic', 'released'); setSt('stRtc', 'ended'); setSt('stSig', 'closed');
  $('consent').checked = false; $('consent').disabled = true;
  $('btnCreate').disabled = $('btnJoin').disabled = false; $('btnMute').disabled = $('btnEnd').disabled = true;
  $('participants').textContent = 'Not in a room.';
  $('dtOn').checked = false; $('dtOn').disabled = true; $('dtNote').textContent = 'Join a room first.';
  clearInterval(call.tick); clearInterval(call.pingT); $('monTimer').textContent += ' (ended)';
  $('monLive').className = 'live off'; $('monLive').textContent = 'Call ended';
};

// ---------------------------------------------------------------- KAVACH: enrolment
const PROMPTS = [
  'Hello, this is me. I am calling to check how everyone at home is doing today.',
  'The weather has been changing a lot, so please carry an umbrella when you go out.',
  'I will reach the station around seven thirty and then take an auto to the house.',
  'Please remember to take your medicines after dinner and drink enough water.',
  'Count slowly from one to ten: one, two, three, four, five, six, seven, eight, nine, ten.',
];
let enSid = null;
async function loadContacts() {
  CONTACTS = await api('/api/contacts');
  $('contacts').innerHTML = CONTACTS.length ? CONTACTS.map((c) => `<div class="part"><b>${esc(c.name)}</b> <span class="small muted">${c.created}</span><br>
    <span class="small">${c.utterances} utterances, ${c.speech_sec}s speech · stores: ${esc(c.stores)}<br>
    self-consistency (each utterance vs the rest): ${c.self_consistency.join(', ')}</span><br>
    <button class="danger ghost" data-del="${c.id}">Delete reference</button></div>`).join('') : '<span class="muted">No trusted voices enrolled.</span>';
  document.querySelectorAll('[data-del]').forEach((b) => b.onclick = async () => {
    if (!confirm('Delete this voice reference (and any saved recordings)?')) return;
    await api('/api/contacts/' + b.dataset.del, { method: 'DELETE' }); loadContacts();
  });
  $('pfContact').innerHTML = CONTACTS.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
}
$('btnEnStart').onclick = async () => {
  try {
    const r = await postJSON('/api/enrol/start', { name: $('enName').value, consent: $('enConsent').checked, save_recordings: $('enSave').checked });
    enSid = r.session;
  } catch (e) { return alert(e.message); }
  $('enSteps').classList.remove('hidden'); $('btnEnStart').disabled = true;
  $('enPrompts').innerHTML = PROMPTS.map((p, i) => `<li><i>"${p}"</i><br><button data-utt="${i}">Record 5 s</button> <span id="utt${i}" class="small"></span></li>`).join('');
  document.querySelectorAll('[data-utt]').forEach((b) => b.onclick = () => recordUtt(b, +b.dataset.utt));
};
async function recordUtt(btn, i) {
  btn.disabled = true; $('utt' + i).textContent = 'recording… speak now';
  try {
    const pcm = await recordPcm(5);
    $('utt' + i).textContent = 'checking…';
    const fd = new FormData(); fd.append('file', new Blob([pcm.buffer]), 'utt.pcm');
    const r = await api(`/api/enrol/${enSid}/utterance`, { method: 'POST', body: fd });
    $('utt' + i).innerHTML = `${r.usable ? '<span class="st-ok">usable</span>' : `<span class="st-bad">not usable: ${esc(r.reason)}</span>`}
      — speech ${r.quality.speech_sec}s, signal/noise ${r.quality.snr_db} dB, clipping ${r.quality.clipped_pct}%`;
    $('btnEnFinish').disabled = r.usable_count < 3;
    $('btnEnFinish').textContent = `Create voice reference (${r.usable_count} usable)`;
  } catch (e) { $('utt' + i).innerHTML = `<span class="st-bad">${esc(e.message)}</span>`; }
  btn.disabled = false; btn.textContent = 'Re-record';
}
$('btnEnFinish').onclick = async () => {
  $('enOut').textContent = 'Computing embedding…';
  try {
    const r = await api(`/api/enrol/${enSid}/finish`, { method: 'POST' });
    $('enOut').innerHTML = `<p class="st-ok">Saved reference for ${esc(r.name)}. Stores: ${esc(r.stores)}.</p>`;
    enReset(); loadContacts();
  } catch (e) { $('enOut').innerHTML = `<span class="st-bad">${esc(e.message)}</span>`; }
};
$('btnEnCancel').onclick = async () => { if (enSid) await postJSON(`/api/enrol/${enSid}/cancel`, {}); enReset(); $('enOut').textContent = 'Cancelled; nothing stored.'; };
function enReset() { enSid = null; $('btnEnStart').disabled = false; $('enSteps').classList.add('hidden'); $('btnEnFinish').disabled = true; $('enOut').textContent = ''; }
$('btnPf').onclick = async () => {
  const f = $('pfFile').files[0]; if (!f) return alert('Choose a recording first.');
  const name = $('pfContact').selectedOptions[0] ? $('pfContact').selectedOptions[0].textContent : 'the contact';
  const fd = new FormData(); fd.append('contact_id', $('pfContact').value); fd.append('file', f);
  const dtOn = STATUS && STATUS.detectif && STATUS.detectif.configured;
  $('pfOut').textContent = '';
  $('pfVerdict').innerHTML = `<div class="progress"><div class="indet"></div><span>Comparing with ${esc(name)}${dtOn ? ' and checking for AI voice' : ''}…</span></div>`;
  try {
    const [m, ai] = await Promise.all([
      api('/api/voice/compare-file', { method: 'POST', body: fd }),
      dtOn ? (() => { const g = new FormData(); g.append('file', f); return api('/api/voice/ai-check-file', { method: 'POST', body: g }).catch(() => null); })() : null,
    ]);
    const match = typeof m.score === 'number' ? { status: m.status, score: m.score } : null;
    const aiR = ai && (ai.verdict === 'real' || ai.verdict === 'fake') ? ai : null;
    const [cls, head, why] = match || aiR ? identityVerdict(name, match, aiR) : ['idle', 'Could not check', m.reason || m.status];
    $('pfVerdict').innerHTML = `<div class="vn ${cls === 'ok' ? 'ok' : cls === 'bad' ? 'bad' : ''}"><div class="person ${cls}" style="flex:1;border:0;background:none;padding:0">
      <div class="small muted">${esc(f.name)} vs ${esc(name)}</div><div class="verdict">${esc(head)}</div><div class="why">${esc(why)}</div>
      <div class="small muted">Voice match: ${match ? `${esc(m.status)} (score ${m.score})` : esc(m.reason || m.status)} ·
        AI-voice check: ${aiR ? `${aiR.verdict === 'fake' ? 'AI-generated' : 'real'} (${pct(aiR.score)} AI likelihood)` : dtOn ? 'unavailable' : 'off (DetectifAI not set up)'}</div>
      <div class="small muted">Voice checks can be wrong. If in doubt, hang up and call back on their known number.</div></div></div>`;
    $('pfOut').textContent = JSON.stringify({ voice_match: m, ai_check: ai }, null, 1);
  } catch (e) { $('pfVerdict').innerHTML = `<p class="st-bad">${esc(e.message)}</p>`; }
};

// ---------------------------------------------------------------- PHOTOSCAN
let job = null; let boxes = []; let redImg = null;
const fileUrl = (n) => `/api/photoscan/${job}/file/${n}?t=${Date.now()}`;
function metaTable(m) {
  const ex = Object.entries(m.exif || {});
  return `${m.format} ${m.size.join('×')} · GPS location: <b class="${m.has_gps ? 'st-bad' : 'st-ok'}">${m.has_gps ? 'PRESENT' : 'none'}</b> ·
    EXIF fields: ${ex.length} · other embedded info: ${(m.info_keys || []).join(', ') || 'none'}
    ${ex.length ? `<details><summary>Show EXIF</summary><pre>${esc(ex.map(([k, v]) => k + ': ' + v).join('\n'))}</pre></details>` : ''}`;
}
$('psFile').onchange = async () => {
  const f = $('psFile').files[0]; if (!f) return;
  const fd = new FormData(); fd.append('file', f);
  $('psMeta').textContent = 'Uploading…';
  try {
    const r = await api('/api/photoscan/upload', { method: 'POST', body: fd });
    job = r.job; $('psJob').textContent = 'job ' + job;
    $('psMeta').innerHTML = '<b>Metadata in your original:</b> ' + metaTable(r.metadata_before) + '<br>Original file is kept unchanged on this laptop until you delete it.';
    $('psWork').classList.remove('hidden'); $('ckOut').innerHTML = ''; $('psProtOut').innerHTML = ''; $('evOut').innerHTML = ''; boxes = [];
    loadRedCanvas('clean.png');
  } catch (e) { $('psMeta').innerHTML = `<span class="st-bad">Invalid image: ${esc(e.message)}</span>`; }
};
function loadRedCanvas(name) {
  redImg = new Image(); redImg.onload = drawRed; redImg.src = fileUrl(name);
}
function drawRed() {
  const c = $('redCanvas'); c.width = redImg.width; c.height = redImg.height;
  const g = c.getContext('2d'); g.drawImage(redImg, 0, 0);
  g.strokeStyle = '#ff3b3b'; g.lineWidth = Math.max(2, c.width / 250); g.fillStyle = 'rgba(255,0,0,.25)';
  boxes.forEach((b) => { g.fillRect(b[0] * c.width, b[1] * c.height, b[2] * c.width, b[3] * c.height); g.strokeRect(b[0] * c.width, b[1] * c.height, b[2] * c.width, b[3] * c.height); });
}
(() => {
  const c = $('redCanvas'); let start = null;
  const pt = (e) => { const r = c.getBoundingClientRect(); return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]; };
  c.onpointerdown = (e) => { start = pt(e); c.setPointerCapture(e.pointerId); };
  c.onpointermove = (e) => { if (!start) return; const p = pt(e); drawRed(); const g = c.getContext('2d');
    g.strokeRect(Math.min(start[0], p[0]) * c.width, Math.min(start[1], p[1]) * c.height, Math.abs(p[0] - start[0]) * c.width, Math.abs(p[1] - start[1]) * c.height); };
  c.onpointerup = (e) => { if (!start) return; const p = pt(e);
    const b = [Math.min(start[0], p[0]), Math.min(start[1], p[1]), Math.abs(p[0] - start[0]), Math.abs(p[1] - start[1])];
    if (b[2] > 0.01 && b[3] > 0.01) boxes.push(b); start = null; drawRed(); };
})();
$('btnRedClear').onclick = () => { boxes = []; loadRedCanvas('clean.png'); };
$('btnRedApply').onclick = async () => {
  if (!boxes.length) return alert('Draw at least one box.');
  await postJSON(`/api/photoscan/${job}/redact`, { boxes, mode: $('redMode').value });
  boxes = []; loadRedCanvas('redacted.png'); $('useRed').checked = true;
};

function pollUntil(fn, ms = 1000) { return new Promise((res) => { const t = setInterval(async () => { if (await fn()) { clearInterval(t); res(); } }, ms); }); }

$('btnProtect').onclick = async () => {
  try {
    await postJSON(`/api/photoscan/${job}/protect`, { iters: +$('psIters').value, eps: +$('psEps').value,
      watermark_recipient: $('psWm').value, use_redacted: $('useRed').checked });
  } catch (e) { return alert(e.message); }
  $('btnProtect').disabled = true; $('psProg').classList.remove('hidden'); $('psProtOut').innerHTML = '';
  await pollUntil(async () => {
    const s = await api(`/api/photoscan/${job}/progress`);
    $('psProg').querySelector('div').style.width = ((s.progress || 0) * 100) + '%';
    $('psProg').querySelector('span').textContent = `${s.phase || ''} ${s.progress ? Math.round(s.progress * 100) + '%' : ''} ${s.loss ? '· encoder loss ' + s.loss : ''}`;
    if (s.state === 'error') { $('psProtOut').innerHTML = `<p class="st-bad">${esc(s.error)}</p>`; return true; }
    if (s.state === 'protected') { showProtect(s.result); return true; }
    return false;
  });
  $('btnProtect').disabled = false; $('psProg').classList.add('hidden');
};
function showProtect(r) {
  const p = r.protect, v = r.visual_change_vs_unprotected;
  $('psProtOut').innerHTML = `<div class="imgs">
    <figure><img src="${fileUrl('prepared.png')}"><figcaption>Before protection (512×512)</figcaption></figure>
    <figure><img src="${fileUrl('protected.png')}"><figcaption>Protected (saved PNG)</figcaption></figure></div>
    <p class="small">Real processing: ${p.iters} PGD steps in <b>${p.seconds}s</b> on GPU (peak ${p.peak_vram_gb} GB VRAM) · budget ±${p.eps_in_8bit_levels}/255 per pixel ·
      encoder loss ${p.loss_start} → ${p.loss_end} · visual change: PSNR ${v.psnr_db} dB, SSIM ${v.ssim} (describes visibility only, not protection)<br>
      Processing order: ${r.order.map(esc).join(' → ')}
      ${r.watermark_id ? `<br>Watermark ${r.watermark_id} after perturbation: ${r.watermark_after_perturbation.decoded && r.watermark_after_perturbation.copy_id === r.watermark_id ? '<span class="st-ok">still decodes</span>' : '<span class="st-bad">NOT decoded</span>'}` : ''}</p>`;
}

$('btnCloak').onclick = async () => {
  try {
    await postJSON(`/api/photoscan/${job}/cloak`, { true_label: $('ckTrue').value, decoy: $('ckDecoy').value,
      eps_255: +$('ckEps').value, iters: +$('ckIters').value, watermark_recipient: $('ckWm').value, use_redacted: $('useRed').checked });
  } catch (e) { return alert(e.message); }
  $('btnCloak').disabled = true; $('ckProg').classList.remove('hidden'); $('ckOut').innerHTML = '';
  await pollUntil(async () => {
    const s = await api(`/api/photoscan/${job}/progress`);
    $('ckProg').querySelector('div').style.width = ((s.cloak_progress || 0) * 100) + '%';
    $('ckProg').querySelector('span').textContent = `${s.cloak_phase || ''} ${s.cloak_progress ? Math.round(s.cloak_progress * 100) + '%' : ''}`;
    if (s.cloak_state === 'error') { $('ckOut').innerHTML = `<p class="st-bad">${esc(s.cloak_error)}</p>`; return true; }
    if (s.cloak_state === 'done') { showCloak(s.cloak_result); return true; }
    return false;
  });
  $('btnCloak').disabled = false; $('ckProg').classList.add('hidden');
};
const CK_LABELS = { before: 'Before cloak', cloaked_png: 'Cloaked (saved PNG)', cloaked_jpeg_q70: 'Cloaked → JPEG q70', cloaked_resize_50pct: 'Cloaked → resized 50% & back' };
function showCloak(r) {
  const c = r.cloak, h = r.heldout;
  const cells = Object.entries(h.results).map(([k, x]) => {
    const fooled = k !== 'before' && x.p_true < 0.5;
    return `<div class="evcell"><b>${CK_LABELS[k] || k}</b><img src="${fileUrl('cloakv_' + k + '.png')}">
      CLIP-L/14 thinks: <b>${esc(x.top_label)}</b> (${Math.round(x.p_top * 100)}%)<br>
      P("${esc(h.true_label)}") = <b>${Math.round(x.p_true * 100)}%</b>${x.p_decoy !== null ? ` · P(decoy) = ${Math.round(x.p_decoy * 100)}%` : ''}<br>
      BLIP caption: <i>${esc(x.caption)}</i><br>
      ${k === 'before' ? '<span class="muted">reference</span>' : fooled ? '<span class="st-ok">held-out judge misreads it</span>' : '<span class="st-bad">held-out judge still recognises it</span>'}</div>`;
  }).join('');
  $('ckOut').innerHTML = `<p class="small">Real processing: ${c.iters} steps in <b>${c.seconds}s</b> on ${c.device.toUpperCase()}${c.peak_vram_gb ? ` (peak ${c.peak_vram_gb} GB GPU memory)` : ''} ·
    budget ±${c.eps_255}/255 max, average ±${c.mean_budget_255}/255 · output ${c.out_size.join('×')} · visual change PSNR ${r.visual_change.psnr_db} dB, SSIM ${r.visual_change.ssim}<br>
    Order: ${r.order.map(esc).join(' → ')}
    ${r.watermark_id ? `<br>Watermark ${r.watermark_id} after cloak: ${r.watermark_after_cloak.decoded && r.watermark_after_cloak.copy_id === r.watermark_id ? '<span class="st-ok">still decodes</span>' : '<span class="st-bad">NOT decoded</span>'}` : ''}</p>
    <p class="small">Judges below were <b>never used to build the cloak</b> (${h.judges.map(esc).join(', ')}).</p>
    <div class="evgrid">${cells}</div>
    <p class="note warn small">${esc(r.limits)}</p>`;
}

$('btnEval').onclick = async () => {
  const transforms = [['trJ85', 'jpeg85'], ['trJ70', 'jpeg70'], ['trR50', 'resize50']].filter(([i]) => $(i).checked).map(([, t]) => t);
  try {
    await postJSON(`/api/photoscan/${job}/evaluate`, { prompt: $('evPrompt').value, seed: +$('evSeed').value, steps: +$('evSteps').value,
      mask: $('evMask').value, transforms, noise_control: $('trNoise').checked });
  } catch (e) { return alert(e.message); }
  $('btnEval').disabled = true; $('evProg').classList.remove('hidden'); $('evOut').innerHTML = '';
  await pollUntil(async () => {
    const s = await api(`/api/photoscan/${job}/progress`);
    $('evProg').querySelector('span').textContent = s.eval_phase || '';
    if (s.eval_state === 'error') { $('evOut').innerHTML = `<p class="st-bad">${esc(s.eval_error)}</p>`; return true; }
    if (s.eval_state === 'done') { showEval(s.eval); return true; }
    return false;
  });
  $('btnEval').disabled = false; $('evProg').classList.add('hidden');
};
const LABELS = { unprotected: 'Unprotected image', protected_png: 'Protected (saved PNG)', protected_jpeg_q85: 'Protected → JPEG q85',
  protected_jpeg_q70: 'Protected → JPEG q70', protected_resize_50pct: 'Protected → resized 50% & back', random_noise_control: 'CONTROL: random noise, same budget' };
function showEval(ev) {
  const cells = Object.entries(ev.rows).map(([k, r]) => `<div class="evcell"><b>${LABELS[k] || k}</b>
    <img src="${fileUrl('in_' + k + '.png')}" title="input"><img src="${fileUrl('edit_' + k + '.png')}" title="AI edit result">
    ${k === 'unprotected' ? 'Reference edit (what the editor normally produces)' :
      `Edit vs reference edit: SSIM <b>${r.edit_vs_unprotected_edit.ssim}</b>, PSNR ${r.edit_vs_unprotected_edit.psnr_db} dB<br>
       Heuristic: ${r.disrupted_heuristic ? '<span class="st-ok">edit looks disrupted</span>' : '<span class="st-bad">edit NOT clearly disrupted</span>'}`}
    <br>Person region vs input SSIM: ${r.person_region_vs_input.kept_region_ssim}
    ${r.watermark_decoded !== undefined ? `<br>Watermark: ${r.watermark_decoded === true ? '<span class="st-ok">decoded</span>' : '<span class="st-bad">not decoded</span>'}` : ''}
    <br><span class="muted">edit ${r.edit_seconds}s</span></div>`).join('');
  $('evOut').innerHTML = `<p class="small">Model: <b>${esc(ev.model)}</b> · Method: ${esc(ev.method)} · prompt "${esc(ev.settings.prompt)}", seed ${ev.settings.seed}, ${ev.settings.steps} steps, mask ${ev.settings.mask}.
    Top image = input given to the editor, bottom = AI edit. Heuristic flag = SSIM between this edit and the reference edit &lt; 0.5. <b>Judge the images yourself</b>; failures are valid results.</p>
    <div class="evgrid">${cells}</div><p class="note warn small">${esc(ev.transfer)}</p>`;
}
document.querySelectorAll('[data-export]').forEach((b) => b.onclick = () => {
  const [w, f] = b.dataset.export.split(':'); location.href = `/api/photoscan/${job}/export?which=${w}&fmt=${f}`;
});
document.querySelectorAll('[data-verify]').forEach((b) => b.onclick = async () => {
  const [w, f] = b.dataset.verify.split(':');
  try { const r = await api(`/api/photoscan/${job}/verify-export?which=${w}&fmt=${f}`);
    $('exOut').innerHTML = `Re-opened the exported ${f.toUpperCase()} (${r.export_bytes} bytes): ` + metaTable(r.metadata_after);
  } catch (e) { $('exOut').textContent = e.message; }
});
$('btnPsDel').onclick = async () => { await api(`/api/photoscan/${job}`, { method: 'DELETE' }); $('psProtOut').innerHTML = $('evOut').innerHTML = ''; $('exOut').textContent = 'Processed files deleted. Original kept.'; };
$('btnPsDelAll').onclick = async () => { if (!confirm('Delete the original too?')) return; await api(`/api/photoscan/${job}?include_original=true`, { method: 'DELETE' }); job = null; $('psWork').classList.add('hidden'); $('psMeta').textContent = 'Deleted.'; };
$('btnWmOnly').onclick = async () => {
  if (!job) return alert('Select a photo first.');
  $('wmOut').textContent = 'Embedding…';
  try { const r = await postJSON(`/api/photoscan/${job}/watermark`, { recipient: $('wmRec').value, use_redacted: $('useRed').checked });
    $('wmOut').innerHTML = `Copy ID <b>${r.copy_id}</b> embedded. Self-check on saved PNG: ${r.decode_png.copy_id === r.copy_id ? '<span class="st-ok">decoded</span>' : '<span class="st-bad">not decoded</span>'};
      after JPEG q80: ${r.decode_after_jpeg80.copy_id === r.copy_id ? '<span class="st-ok">decoded</span>' : '<span class="st-bad">not decoded</span>'}. Visual change PSNR ${r.visual_change.psnr_db} dB.
      <a href="/api/photoscan/${job}/export?which=watermarked&fmt=png">Download watermarked PNG</a> · <a href="/api/photoscan/${job}/export?which=watermarked&fmt=jpg">JPEG</a>`;
  } catch (e) { $('wmOut').innerHTML = `<span class="st-bad">${esc(e.message)}</span>`; }
};
$('btnWmDecode').onclick = async () => {
  if (!$('wmFile').files[0]) return;
  const fd = new FormData(); fd.append('file', $('wmFile').files[0]);
  $('wmOut').textContent = 'Decoding…';
  try { const r = await api('/api/watermark/decode', { method: 'POST', body: fd });
    $('wmOut').innerHTML = `${r.decoded ? '<span class="st-ok">Identifier found: ' + esc(r.copy_id) + '</span>' : '<span class="st-warn">No identifier decoded</span>'}<br>${esc(r.message)}`;
  } catch (e) { $('wmOut').innerHTML = `<span class="st-bad">${esc(e.message)}</span>`; }
};

// ---------------------------------------------------------------- DOCUMENTS
async function loadDocs() {
  const docs = await api('/api/documents');
  $('docList').innerHTML = docs.map((d) => `<div class="part"><b>${esc(d.label)}</b> <span class="small muted">${d.saved} · sha256 ${d.sha256.slice(0, 16)}…</span>
    <button class="danger ghost" data-ddel="${d.id}">Delete</button></div>`).join('') || '<span class="muted">No trusted originals saved.</span>';
  $('docSel').innerHTML = docs.map((d) => `<option value="${d.id}">${esc(d.label)}</option>`).join('');
  document.querySelectorAll('[data-ddel]').forEach((b) => b.onclick = async () => { await api('/api/documents/' + b.dataset.ddel, { method: 'DELETE' }); loadDocs(); });
}
$('docSens').oninput = () => $('docSensV').textContent = $('docSens').value;
$('btnDocRef').onclick = async () => {
  if (!$('docRef').files[0]) return;
  const fd = new FormData(); fd.append('label', $('docLabel').value); fd.append('file', $('docRef').files[0]);
  try { await api('/api/documents/reference', { method: 'POST', body: fd }); loadDocs(); } catch (e) { alert(e.message); }
};
$('btnDocCmp').onclick = async () => {
  if (!$('docCand').files[0] || !$('docSel').value) return;
  const fd = new FormData(); fd.append('sensitivity', $('docSens').value); fd.append('file', $('docCand').files[0]);
  $('docOut').textContent = 'Comparing…';
  try {
    const r = await api(`/api/documents/${$('docSel').value}/compare`, { method: 'POST', body: fd });
    const cls = r.verdict.startsWith('Potential') ? 'st-bad' : r.verdict.startsWith('No diff') ? 'st-ok' : 'st-warn';
    $('docOut').innerHTML = `<h3 class="${cls}">${esc(r.verdict)}</h3><p>${esc(r.reason)}</p>
      <p class="small"><b>Exact file comparison:</b> ${r.exact.identical_bytes ? 'bytes identical' : 'file bytes differ (this alone can be just recompression)'}<br>
      <b>Alignment:</b> ${esc(JSON.stringify(r.align))}${r.changed_area_pct !== undefined ? `<br><b>Changed area:</b> ${r.changed_area_pct}%` : ''}</p>
      ${r.overlay ? `<img src="${r.overlay}" style="width:100%;border-radius:6px"><p class="small muted">Overlay of original and aligned copy; red boxes = potential changes.</p>` : ''}`;
  } catch (e) { $('docOut').innerHTML = `<span class="st-bad">${esc(e.message)}</span>`; }
};

// ---------------------------------------------------------------- init
(async () => {
  $('callName').value = localStorage.getItem('kb_name') || '';
  const room = new URLSearchParams(location.search).get('room');
  if (room) $('roomId').value = room;
  if (!window.isSecureContext) {
    setSt('stMic', 'Page is not HTTPS — microphone will be blocked. Use the https:// link.', 'st-bad');
  }
  try { await loadStatus(); await loadContacts(); } catch (e) { console.error(e); }
})();
