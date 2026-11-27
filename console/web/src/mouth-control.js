import {localize, tr} from './i18n.js?v=20261127-i18n';
// Normalized robot.mouth control; raw microseconds belong to the calibration panel.
export class MouthControl {
  constructor(element,{context,send}) {
    this.element=element;this.context=context;this.send=send;this.active=false;this.robot=null;this.open=0;this.last=performance.now();
    element.innerHTML='<div class="panel-head"><h3>Mouth · 嘴部控制</h3><span>目标值，无位置反馈</span></div><div class="pwm-controls"><label>开度 <output data-open>0%</output></label><input data-mouth-slider type="range" min="0" max="100" step="1" value="0" aria-label="嘴部目标开度"><button data-mouth-start>开启嘴部控制</button><button data-mouth-stop disabled>闭嘴并停止</button></div><p data-mouth-state role="status"></p><p>切换到监控端控制并接管，选择键盘输入后使用；标定接口与方向在配置页调整。</p>';
    localize(element);
    this.q=s=>element.querySelector(s);
    this.q('[data-mouth-slider]').oninput=e=>{this.open=Number(e.target.value)/100;this.q('[data-open]').textContent=`${e.target.value}%`;};
    this.q('[data-mouth-start]').onclick=()=>{if(!this.context().allowed)return;this.open=0;this.q('[data-mouth-slider]').value=0;this.q('[data-open]').textContent='0%';this.active=true;this.last=performance.now();this.emit(0);this.render();};
    this.q('[data-mouth-stop]').onclick=()=>this.stop();
    window.addEventListener('blur',()=>this.stop());
    document.addEventListener('visibilitychange',()=>{if(document.hidden)this.stop();});
    this.timer=setInterval(()=>this.tick(),100);
  }
  emit(open){try{return this.send(this.robot,{open});}catch(e){this.active=false;this.q('[data-mouth-state]').textContent=tr(e.message);return false;}}
  stop(){if(this.active){this.active=false;this.emit(0);}this.render();}
  tick(){const now=performance.now(),gap=now-this.last;this.last=now;
    if(!this.active)return;
    if(gap>300||!this.context().allowed||document.hidden||!document.hasFocus()){this.stop();return;}
    this.emit(this.open);
  }
  render(){const c=this.context();
    if(this.robot!==c.id){if(this.active){this.active=false;this.emit(0);}this.robot=c.id;}
    if(this.active&&!c.allowed){this.active=false;this.emit(0);}
    this.q('[data-mouth-start]').disabled=!c.allowed||this.active;
    this.q('[data-mouth-stop]').disabled=!this.active;
    this.q('[data-mouth-slider]').disabled=!c.allowed||!this.active;
    const s=c.state;
    this.q('[data-mouth-state]').textContent=!s?'等待 robotd 嘴部状态':s.error?s.error:s.inhibited?'关机中，嘴部输出已屏蔽':`${s.interface||'PWM'} · 目标 ${s.target_open==null?'—':Math.round(s.target_open*100)+'%'} · ${s.enabled==null?'输出未知':s.enabled?'输出开启':'输出关闭'} · 已提交 ${s.pulse_us??'—'} µs${s.owner?' / '+s.owner:''}`;
    localize(this.element);
  }
}
