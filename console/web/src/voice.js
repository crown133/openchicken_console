// Qwen voice conversation panel. The host owns the session, microphone and API key;
// this panel only sends start / pause / stop and renders the live transcript from each frame.
const STATE = {
  idle: ['未开始', ''], connecting: ['连接中', 'amber'], listening: ['正在听', 'green'],
  speaking: ['机器人说话中', 'green'], paused: ['已暂停', 'amber'], error: ['出错', 'red'],
};
const ROLE = {you: '你', robot: '小鸡', tool: '动作', error: '错误'};
const escape = text => String(text).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const clock = t => new Date(t * 1000).toLocaleTimeString([], {hour12: false});

export class VoicePanel {
  constructor(element, {context, request, toast}) {
    this.element = element; this.context = context; this.request = request; this.toast = toast; this.busy = false;
    element.innerHTML = '<div class="panel-head"><h2>语音对话 <span>Qwen Omni Realtime</span></h2>'
      + '<span data-voice-badge class="badge">未开始</span></div>'
      + '<div class="voice-body"><div class="voice-actions">'
      + '<button data-voice-start class="primary" disabled>开始对话</button>'
      + '<button data-voice-pause disabled>暂停</button>'
      + '<button data-voice-stop disabled>停止</button>'
      + '<label class="check" title="勾选：机器人说话期间完全静音，不能打断。不勾选：机器人说话时只放行比回声响的声音，大声说话可以打断"><input type="checkbox" data-voice-half>半双工</label></div>'
      + '<div class="voice-actions"><label class="check" title="关闭时小鸡只会鸡叫（鸡鸣 / 电音），打开后才开口说话"><input type="checkbox" data-voice-speech>语音对话</label>'
      + '<label class="check" title="需要先在本页面接管控制。人一操作手柄或键盘、停止或急停，模型的动作立即取消"><input type="checkbox" data-voice-control disabled>允许语音控制</label>'
      + '<label>音色 <select data-voice-voice aria-label="说话音色"></select></label></div>'
      + '<p data-voice-agent class="hint voice-agent" role="status"></p>'
      + '<p data-voice-status class="hint" role="status"></p>'
      + '<div data-voice-log class="voice-log" aria-live="polite"></div></div>';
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
    catch (e) { this.toast(e.message); }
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
    this.q('[data-voice-agent]').textContent = !running || !agent ? '关闭“语音对话”时小鸡只会鸡叫；打开“允许语音控制”后模型才能做动作。'
      : agent.error ? `动作中断：${agent.error}`
      : agent.active ? `正在执行：${agent.last}`
      : !agent.controlled ? '提示：本页面未接管控制，模型既不能动也不能发声'
      : agent.last ? `上一个动作：${agent.last}` : agent.control ? '模型可以做动作' : '模型只能发声';
    const [label, tone] = STATE[state] || [state, ''];
    const badge = this.q('[data-voice-badge]');
    badge.textContent = label; badge.className = 'badge' + (tone ? ' ' + tone : '');
    const capable = voice.robots.includes(id), configured = !voice.missing.length;
    this.q('[data-voice-start]').disabled = this.busy || running || !capable || !configured;
    this.q('[data-voice-pause]').disabled = this.busy || !['listening', 'speaking', 'paused'].includes(state);
    this.q('[data-voice-pause]').textContent = state === 'paused' ? '继续' : '暂停';
    this.q('[data-voice-stop]').disabled = this.busy || !running;
    this.q('[data-voice-half]').disabled = running;
    if (running) this.q('[data-voice-half]').checked = voice.half_duplex;
    this.q('[data-voice-status]').textContent =
      !configured ? `Qwen 配置不完整（console/config/qwen.private.json）：${voice.missing.join('、')}`
      : !capable ? '所选机器人未配置语音下行（audio_endpoint）'
      : voice.error ? voice.error
      : state === 'idle' ? `PC 麦克风 → ${voice.model} → 机器人喇叭。说话即可打断机器人。`
      : state === 'paused' ? '已暂停：麦克风静音，机器人不出声，会话保持连接'
      : `对话中 · ${voice.robot_id}${voice.half_duplex ? ' · 半双工' : ''}`
        + (voice.gate && !voice.half_duplex ? ` · 麦克风 ${voice.gate.level ?? '—'} dB · 回声最高 ${voice.gate.echo ?? '—'} dB · 放行门限 ${voice.gate.threshold} dB` : '');
    const rows = voice.transcript.map(item => `<div class="voice-line ${item.role}"><time>${clock(item.time)}</time>`
      + `<b>${ROLE[item.role] || item.role}</b><span>${escape(item.text)}</span></div>`);
    for (const role of ['you', 'robot'])
      if (voice.partial?.[role]) rows.push(`<div class="voice-line ${role} partial"><time>…</time><b>${ROLE[role]}</b><span>${escape(voice.partial[role])}</span></div>`);
    const html = rows.join('') || '<p class="hint">对话内容会实时显示在这里</p>';
    if (html !== this.lastHtml) {
      const log = this.q('[data-voice-log]'), atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 30;
      log.innerHTML = html; this.lastHtml = html;
      if (atBottom) log.scrollTop = log.scrollHeight;
    }
  }
}
