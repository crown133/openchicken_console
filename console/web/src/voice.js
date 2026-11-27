import {english, locale, tr} from './i18n.js?v=20261127-i18n';
const t = (zh, en) => english ? en : zh;
// Qwen voice conversation panel. The host owns the session, microphone and API key;
// this panel only sends start / pause / stop and renders the live transcript from each frame.
const STATE = {
  idle: [t('未开始', 'Not started'), ''], connecting: [t('连接中', 'Connecting'), 'amber'], listening: [t('正在听', 'Listening'), 'green'],
  speaking: [t('机器人说话中', 'Speaking'), 'green'], paused: [t('已暂停', 'Paused'), 'amber'], error: [t('出错', 'Error'), 'red'],
};
const ROLE = {you: t('你', 'You'), robot: t('小鸡', 'Robot'), tool: t('动作', 'Action'), error: t('错误', 'Error')};
const escape = text => String(text).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const clock = t => new Date(t * 1000).toLocaleTimeString(locale, {hour12: false});

export class VoicePanel {
  constructor(element, {context, request, toast}) {
    this.element = element; this.context = context; this.request = request; this.toast = toast; this.busy = false;
    element.innerHTML = `<div class="panel-head"><h2>${t('语音对话', 'Voice conversation')} <span>Qwen Omni Realtime</span></h2>
      <span data-voice-badge class="badge">${STATE.idle[0]}</span></div>
      <div class="voice-body"><div class="voice-controls">
        <div class="voice-actions">
          <button data-voice-start class="primary" disabled>${t('开始对话', 'Start conversation')}</button>
          <button data-voice-pause disabled>${t('暂停', 'Pause')}</button>
          <button data-voice-stop disabled>${t('停止', 'Stop')}</button>
        </div>
        <div class="voice-options">
          <label class="check" title="${t('开启后，机器人说话期间麦克风静音，无法打断；关闭后，大于回声的声音可以打断。', 'When enabled, the mic is muted during robot replies. Otherwise, speak louder than the echo to interrupt.')}"><input type="checkbox" data-voice-half>${t('回复时静音麦克风', 'Mute mic during replies')}</label>
          <label class="check" title="${t('关闭时小鸡只会鸡叫或发出电音；开启后可以说话。', 'Off: rooster calls and electronic sounds only. On: spoken replies.')}"><input type="checkbox" data-voice-speech>${t('语音回复', 'Spoken replies')}</label>
          <label class="check" title="${t('需要先在本页面接管控制。手柄或键盘操作、停止或急停会立即取消模型动作。', 'Acquire control on this page first. Controller or keyboard input, Stop and E-stop immediately cancel model actions.')}"><input type="checkbox" data-voice-control disabled>${t('允许语音控制', 'Allow voice control')}</label>
          <label class="voice-select">${t('音色', 'Voice')} <select data-voice-voice aria-label="${t('说话音色', 'Speaking voice')}" translate="no"></select></label>
        </div>
        <p data-voice-agent class="hint voice-agent" role="status"></p>
        <p data-voice-status class="hint" role="status"></p>
      </div><div class="voice-transcript"><h3>${t('对话记录', 'Transcript')}</h3>
        <div data-voice-log class="voice-log" role="log" aria-label="${t('实时对话记录', 'Live conversation transcript')}" aria-live="polite" aria-relevant="additions text"></div>
      </div></div>`;
    this.q = s => element.querySelector(s);
    this.q('[data-voice-start]').onclick = () => this.send('voice_start', {half_duplex: this.q('[data-voice-half]').checked,
      speech: this.q('[data-voice-speech]').checked, voice: this.q('[data-voice-voice]').value});
    this.q('[data-voice-speech]').onchange = e => { if (this.running) this.send('voice_speech', {enabled: e.target.checked}); };
    this.q('[data-voice-control]').onchange = e => this.send('voice_control', {enabled: e.target.checked});
    this.q('[data-voice-pause]').onclick = () => this.send('voice_pause', {paused: this.voice?.state !== 'paused'});
    this.q('[data-voice-stop]').onclick = () => this.send('voice_stop', {});
    this.lastHtml = '';
  }

  async send(type, payload) {
    if (this.busy) return;
    this.busy = true; this.render();
    try { await this.request(type, payload); }
    catch (e) { this.toast(tr(e.message)); }
    finally { this.busy = false; this.render(); }
  }

  render() {
    const {id, voice} = this.context();
    this.voice = voice;
    if (!voice) return;
    const state = voice.state || 'idle', running = !['idle', 'error'].includes(state);
    this.running = running;
    const select = this.q('[data-voice-voice]');
    if (select.options.length !== voice.voices.length)
      select.innerHTML = voice.voices.map(v => `<option>${escape(v)}</option>`).join('');
    if (running || !this.touchedVoice) select.value = voice.voice;
    select.onchange = () => { this.touchedVoice = true; };
    select.disabled = running;
    const speech = this.q('[data-voice-speech]'), control = this.q('[data-voice-control]'), agent = voice.agent;
    if (running && !this.busy) speech.checked = voice.speech;
    speech.disabled = this.busy;
    control.checked = !!(running && agent?.control);
    control.disabled = this.busy || !running || !['listening', 'speaking', 'paused'].includes(state);
    this.q('[data-voice-agent]').textContent = !running || !agent
      ? t('关闭“语音回复”时仅发出鸡叫或电音；开启“允许语音控制”后才能执行动作。', 'Spoken replies off: calls and electronic sounds only. Enable voice control to allow actions.')
      : agent.error ? t(`动作中断：${agent.error}`, `Action interrupted: ${tr(agent.error)}`)
      : agent.active ? t(`正在执行：${agent.last}`, `Running: ${tr(agent.last)}`)
      : !agent.controlled ? t('本页面尚未接管控制，模型无法执行动作或发声。', 'Acquire control on this page to allow model actions and sounds.')
      : agent.last ? t(`上一个动作：${agent.last}`, `Last action: ${tr(agent.last)}`)
      : agent.control ? t('语音控制已开启，可执行动作。', 'Voice control enabled. Actions are allowed.')
      : t('语音控制已关闭，仅可发声。', 'Voice control off. Sounds only.');
    const [label, tone] = STATE[state] || [state, ''];
    const badge = this.q('[data-voice-badge]');
    badge.textContent = label; badge.className = 'badge' + (tone ? ' ' + tone : '');
    const capable = voice.robots.includes(id), configured = !voice.missing.length;
    this.q('[data-voice-start]').disabled = this.busy || running || !capable || !configured;
    this.q('[data-voice-pause]').disabled = this.busy || !['listening', 'speaking', 'paused'].includes(state);
    this.q('[data-voice-pause]').textContent = state === 'paused' ? t('继续', 'Resume') : t('暂停', 'Pause');
    this.q('[data-voice-stop]').disabled = this.busy || !running;
    this.q('[data-voice-half]').disabled = running;
    if (running) this.q('[data-voice-half]').checked = voice.half_duplex;
    this.q('[data-voice-status]').textContent =
      !configured ? t(`Qwen 配置不完整（console/config/qwen.private.json）：${voice.missing.join('、')}`, `Complete the Qwen configuration (console/config/qwen.private.json): ${voice.missing.join(', ')}`)
      : !capable ? t('所选机器人未配置语音下行（audio_endpoint）', 'Audio output is not configured for this robot (audio_endpoint).')
      : voice.error ? tr(voice.error)
      : state === 'idle' ? t(`电脑麦克风 → ${voice.model} → 机器人喇叭`, `Computer microphone → ${voice.model} → Robot speaker`)
      : state === 'paused' ? t('已暂停：麦克风静音，机器人不出声，会话保持连接。', 'Paused: microphone muted and robot silent. Session stays connected.')
      : t(`对话中 · ${voice.robot_id}`, `Session · ${voice.robot_id}`)
        + (voice.half_duplex ? t(' · 回复时麦克风静音', ' · Mic muted during replies') : '')
        + (voice.gate && !voice.half_duplex ? t(` · 麦克风 ${voice.gate.level ?? '—'} dB · 回声最高 ${voice.gate.echo ?? '—'} dB · 放行门限 ${voice.gate.threshold} dB`, ` · Mic ${voice.gate.level ?? '—'} dB · Peak echo ${voice.gate.echo ?? '—'} dB · Gate ${voice.gate.threshold} dB`) : '');
    const rows = voice.transcript.map(item => `<div class="voice-line ${item.role}"><time>${clock(item.time)}</time>`
      + `<b>${ROLE[item.role] || item.role}</b><span translate="no">${escape(['tool', 'error'].includes(item.role) ? tr(item.text) : item.text)}</span></div>`);
    for (const role of ['you', 'robot'])
      if (voice.partial?.[role]) rows.push(`<div class="voice-line ${role} partial"><time>…</time><b>${ROLE[role]}</b><span translate="no">${escape(voice.partial[role])}</span></div>`);
    const html = rows.join('') || `<p class="voice-empty hint">${t('开始对话后，内容会实时显示在这里。', 'Start a conversation to see the live transcript here.')}</p>`;
    if (html !== this.lastHtml) {
      const log = this.q('[data-voice-log]'), atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 30;
      log.innerHTML = html; this.lastHtml = html;
      if (atBottom) log.scrollTop = log.scrollHeight;
    }
  }
}
