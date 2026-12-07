/* CreditClarity Advisor chat. Loaded on every page.
   - Normal pages: a floating "Ask the advisor" button that opens a side panel.
   - /advisor: set window.ADVISOR_FULL = true and add <div id="advisorRoot"> to render it full-size.
   The conversation is kept in sessionStorage so it follows you from page to page in this tab. */
(function () {
  const FULL = !!window.ADVISOR_FULL;
  const store = {
    get: (k, d) => { try { const v = sessionStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set: (k, v) => { try { sessionStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
  };
  let history = store.get('cc_adv_hist', []);
  let useLlm = store.get('cc_adv_llm', true);
  let llmOn = false;

  const css = `
  .adv-fab{position:fixed;right:22px;bottom:22px;z-index:9998;background:#2F6FED;color:#fff;border:none;border-radius:28px;padding:12px 18px;font:600 13px -apple-system,Segoe UI,Roboto,Arial,sans-serif;cursor:pointer;box-shadow:0 6px 18px rgba(15,39,68,.3)}
  .adv-panel{display:flex;flex-direction:column;background:#fff;border:1px solid #e2e6ee;font:13px -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#1c2534;overflow:hidden}
  .adv-float{position:fixed;right:22px;bottom:22px;z-index:9999;width:380px;max-width:calc(100vw - 24px);height:560px;max-height:calc(100vh - 44px);border-radius:14px;box-shadow:0 10px 34px rgba(15,39,68,.35);display:none}
  .adv-float.open{display:flex}
  .adv-full{height:calc(100vh - 150px);min-height:420px;border-radius:10px}
  .adv-head{background:#0F2744;color:#fff;padding:12px 14px;display:flex;justify-content:space-between;align-items:center;font-weight:600}
  .adv-head button{background:none;border:none;color:#9fb3cf;font-size:18px;cursor:pointer}
  .adv-opts{padding:8px 12px;border-bottom:1px solid #e2e6ee;background:#fafbfd;font-size:11px;color:#6b7688}
  .adv-opts label{display:flex;gap:6px;align-items:center;font-weight:600;color:#1c2534}
  .adv-msgs{flex:1;overflow-y:auto;padding:12px;background:#f4f6fa}
  .adv-msg{margin-bottom:9px;padding:9px 12px;border-radius:12px;max-width:90%;white-space:pre-wrap;line-height:1.45}
  .adv-msg.user{background:#2F6FED;color:#fff;margin-left:auto}
  .adv-msg.bot{background:#fff;border:1px solid #e2e6ee}
  .adv-meta{font:11px Consolas,monospace;color:#6b7688;margin-top:6px}
  .adv-chips{padding:6px 12px 0;display:flex;gap:6px;flex-wrap:wrap}
  .adv-chip{background:#e8edf7;color:#2F6FED;border-radius:14px;padding:4px 10px;font-size:11px;cursor:pointer}
  .adv-row{display:flex;gap:8px;padding:10px 12px;border-top:1px solid #e2e6ee}
  .adv-row input{flex:1;padding:9px;border:1px solid #e2e6ee;border-radius:8px;font-size:13px}
  .adv-row button{background:#2F6FED;color:#fff;border:none;border-radius:8px;padding:0 14px;font-weight:600;cursor:pointer}
  .adv-row button:disabled{opacity:.5}`;
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  const CHIPS = ['Where do I stand?', 'Which card for $60 at Trader Joe\'s?', 'I have $300 spare', 'Should I open a new card?'];

  const panel = document.createElement('div');
  panel.className = 'adv-panel ' + (FULL ? 'adv-full' : 'adv-float');
  panel.innerHTML = `
    <div class="adv-head"><span>Credit Advisor</span>${FULL ? '' : '<button aria-label="Close" data-a="close">&times;</button>'}</div>
    <div class="adv-opts"><label><input type="checkbox" data-a="llm"> <span data-a="llmlabel">Use Claude</span></label>
      <div data-a="note"></div></div>
    <div class="adv-msgs" data-a="msgs"></div>
    <div class="adv-chips" data-a="chips"></div>
    <div class="adv-row"><input data-a="input" placeholder="Ask about your cards and spending…" maxlength="500"><button data-a="send">Send</button></div>`;
  const q = a => panel.querySelector(`[data-a="${a}"]`);

  function addMsg(text, who, meta) {
    const d = document.createElement('div'); d.className = 'adv-msg ' + who; d.textContent = who === 'bot' ? String(text).replace(/\*\*(.+?)\*\*/g, '$1').replace(/^#+\s*/gm, '') : text;
    if (meta) { const m = document.createElement('div'); m.className = 'adv-meta'; m.textContent = meta; d.appendChild(m); }
    q('msgs').appendChild(d); q('msgs').scrollTop = q('msgs').scrollHeight; return d;
  }
  function renderNote() {
    const cb = q('llm');
    cb.checked = useLlm && llmOn; cb.disabled = !llmOn;
    q('llmlabel').textContent = llmOn ? 'Use Claude' : 'Claude unavailable (no API key) - using local rules';
    q('note').textContent = (useLlm && llmOn)
      ? 'Claude sees only the wallet numbers a question needs (card names, limits, balances, dates). Untick for fully local answers.'
      : 'Answers are computed locally. Nothing leaves this computer.';
  }
  async function send(text) {
    text = (text || q('input').value).trim(); if (!text) return;
    q('input').value = ''; q('send').disabled = true;
    addMsg(text, 'user');
    const wait = addMsg('…', 'bot');
    try {
      const r = await fetch('/api/advisor/chat', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({message: text, history, use_llm: useLlm})});
      const d = await r.json();
      wait.remove();
      const tools = d.tool_calls && d.tool_calls.length ? 'tools: ' + d.tool_calls.map(t => t.tool).join(', ') : '';
      const how = d.method === 'llm' ? 'Claude' : d.method === 'local' ? 'local rules' : '';
      const gate = d.advice_flags && d.advice_flags.length ? 'blocked wording: ' + d.advice_flags.join(', ')
        : d.rewritten ? 'rewritten to remove: ' + d.first_draft_flags.join(', ') : '';
      addMsg(d.reply || d.error || 'Something went wrong.', 'bot', [how, tools, gate].filter(Boolean).join(' · '));
      history.push({role: 'user', content: text}, {role: 'assistant', content: d.reply || ''});
      history = history.slice(-16); store.set('cc_adv_hist', history);
    } catch (e) {
      wait.remove(); addMsg('Could not reach the app. Is the server running?', 'bot');
    } finally { q('send').disabled = false; q('input').focus(); }
  }

  function mount() {
    if (FULL) { (document.getElementById('advisorRoot') || document.body).appendChild(panel); }
    else {
      document.body.appendChild(panel);
      const fab = document.createElement('button'); fab.className = 'adv-fab'; fab.textContent = '💬 Ask the advisor';
      document.body.appendChild(fab);
      const set = open => { panel.classList.toggle('open', open); fab.style.display = open ? 'none' : 'block'; store.set('cc_adv_open', open); if (open) q('input').focus(); };
      fab.onclick = () => set(true); q('close').onclick = () => set(false);
      set(store.get('cc_adv_open', false));
    }
    history.forEach(h => addMsg(h.content, h.role === 'user' ? 'user' : 'bot'));
    if (!history.length) addMsg('Hi! I can see your wallet. Ask which card to use, where spare cash should go, or what a new card would do to your credit.', 'bot');
    q('chips').innerHTML = ''; CHIPS.forEach(c => { const s = document.createElement('span'); s.className = 'adv-chip'; s.textContent = c; s.onclick = () => send(c); q('chips').appendChild(s); });
    q('send').onclick = () => send();
    q('input').addEventListener('keydown', e => { if (e.key === 'Enter') send(); });
    q('llm').onchange = e => { useLlm = e.target.checked; store.set('cc_adv_llm', useLlm); renderNote(); };
    fetch('/api/llm-status').then(r => r.json()).then(s => { llmOn = !!s.llm_enabled; renderNote(); }).catch(renderNote);
    renderNote();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
})();
