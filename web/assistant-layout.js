const $=id=>document.getElementById(id);

export function assistantLayout(panel){
  panel.innerHTML=`
    <div id="assistant-resize" role="separator" tabindex="0" aria-label="Resize assistant" aria-controls="assistant-panel" title="Drag or use the arrow keys to resize"></div>
    <div class="assistant-heading">
      <button type="button" id="assistant-menu" class="panel-icon" aria-label="Chat history" title="Chat history" aria-expanded="false" aria-controls="session-rail"><span class="menu-glyph" aria-hidden="true"></span></button>
      <h2>Assistant</h2>
      <button type="button" id="agent-connect" title="Brain, voice, decision model and outside agents">Connections</button>
      <button type="button" id="new-chat" class="panel-icon" aria-label="New chat" title="New chat"><span aria-hidden="true">＋</span></button>
      <button type="button" id="assistant-settings" class="panel-icon" aria-label="Advanced settings" title="Advanced settings" aria-controls="assistant-advanced"><span class="adjust-glyph" aria-hidden="true"></span></button>
      <button type="button" id="assistant-close" class="panel-icon" aria-label="Close assistant" title="Close assistant">×</button>
    </div>
    <div class="assistant-workspace">
      <nav id="session-rail" aria-label="Chat history" hidden>
        <div class="rail-title"><h3>Chats</h3><button type="button" id="rail-close" aria-label="Hide chat history" title="Hide chat history">×</button></div>
        <div id="sessions"></div>
      </nav>
      <div id="assistant-chat">
        <div id="agent-context"></div>
        <div class="conversation-viewport">
          <div id="conversation" aria-label="Assistant conversation" role="region" tabindex="0"><div id="conversation-content"></div></div>
          <button type="button" id="agent-jump-latest" aria-label="Jump to latest message" title="Jump to latest message" aria-controls="conversation" hidden><span aria-hidden="true"></span></button>
        </div>
        <section id="live-panel" aria-label="Agent activity" hidden>
          <button type="button" id="live-disclosure" aria-expanded="true" aria-controls="live-body">
            <span class="live-signal" aria-hidden="true"></span><strong>Agent activity</strong>
            <span id="live-phase">Idle</span><span class="live-chevron" aria-hidden="true"></span>
          </button>
          <div id="live-body">
            <div id="live-current" role="status"><b id="live-who"></b><div id="live-action">Waiting for an agent.</div><p id="live-description"></p></div>
            <div class="live-controls"><select id="live-agent" aria-label="Agent to follow"><option value="">Automatic</option></select><button type="button" id="live-pause">Pause follow</button></div>
            <small id="live-status"></small>
            <details id="live-details"><summary>Recent steps <time id="live-when"></time></summary><div id="live-history"></div></details>
          </div>
        </section>
        <section class="composer" aria-label="Message composer">
          <div id="agent-files"></div>
          <label class="field" for="agent-message">Message</label>
          <textarea id="agent-message" rows="1" maxlength="24000" placeholder="Ask about this review…" spellcheck="true"></textarea>
          <div class="composer-actions">
            <label class="file-button" title="Attach a file"><span aria-hidden="true" class="attach-glyph"></span><input id="agent-file" type="file" aria-label="Attach a file"></label>
            <button type="button" id="dictate" class="mic-button" aria-label="Start microphone" title="Start microphone" aria-pressed="false"><span class="mic-icon" aria-hidden="true"></span></button>
            <button type="button" id="voice-mode" aria-pressed="false" aria-label="Live conversation" title="Start live conversation"><span class="voice-glyph" aria-hidden="true">▥</span><span id="voice-mode-label">Live conversation</span></button>
            <button type="button" id="stop-playback" hidden>Stop audio</button>
            <button type="button" id="agent-send" class="primary" aria-label="Send message" title="Send message" disabled><span aria-hidden="true">↑</span></button>
          </div>
          <div id="voice-activity" data-phase="idle" hidden>
            <div class="voice-readout">
              <span class="voice-light" aria-hidden="true"></span>
              <strong id="voice-stage-label"></strong><span id="voice-remaining" hidden></span>
              <canvas id="voice-wave" role="img" aria-label="Live microphone waveform" hidden></canvas>
            </div>
            <div id="voice-countdown-track" aria-hidden="true" hidden><span id="voice-countdown-fill"></span></div>
          </div>
          <span class="sr-only" id="voice-announcement" role="status" aria-atomic="true"></span>
          <div id="voice-status" role="status"></div>
        </section>
        <div class="assistant-footer">
          <div class="model-row">
            <label title="Assistant model"><span class="sr-only">Model</span><select id="agent-model" aria-label="Model"><option>Loading…</option></select></label>
            <label title="Reasoning effort"><span class="sr-only">Effort</span><select id="agent-effort" aria-label="Effort"><option>Model default</option></select></label>
            <label class="approval-mode" title="Ask before changes includes single edits. Auto-add allows new marks and comments only. Deletions always need approval."><span>Approvals</span>
              <select id="agent-approval" aria-label="Change approvals for this chat" disabled><option value="readonly">Read only</option><option value="manual">Ask before changes</option><option value="auto">Auto-add only</option></select>
            </label>
          </div>
          <p id="agent-status" role="status"></p>
        </div>
      </div>
      <div id="assistant-advanced" hidden>
        <div class="advanced-title"><button type="button" id="assistant-back" aria-label="Back to chat" title="Back to chat">←</button><h2>Advanced settings</h2></div>
        <p id="settings-connection"></p>
        <section class="config-section" aria-labelledby="role-heading">
          <h3 id="role-heading">Plan reviewer instructions</h3>
          <label class="sr-only" for="system-prompt">System prompt</label>
          <textarea id="system-prompt" rows="7" spellcheck="true"></textarea>
          <div class="setting-actions"><button type="button" id="reset-prompt">Restore default</button><button type="button" id="save-prompt" class="primary">Save instructions</button></div>
          <p id="prompt-status" role="status"></p>
        </section>
        <details id="voice-settings" class="config-section">
          <summary>Microphone and playback</summary>
          <label for="voice-pause-delay">Live conversation pause
            <select id="voice-pause-delay" aria-describedby="voice-pause-help">
              <option value="2000">2 seconds</option><option value="4000" selected>4 seconds (default)</option>
              <option value="6000">6 seconds</option><option value="10000">10 seconds</option>
              <option value="manual">Finish manually</option>
            </select>
          </label>
          <p id="voice-pause-help">Keep speaking during the countdown to continue the same message.</p>
          <label>Microphone input<select id="voice-input"><option value="">System default</option></select></label>
          <button type="button" id="voice-devices">Identify microphones</button>
          <label class="check-line"><input type="checkbox" id="voice-send"> Send after recording</label>
          <small id="voice-engine"></small>
          <label id="voice-preview-wrap" hidden><span>Last recording</span><audio id="voice-preview" controls preload="none"></audio></label>
        </details>
        <div id="voice-connections" class="config-section"></div>
      </div>
    </div>`;

  const divider=$('assistant-resize'),composer=$('agent-message'),mobile=matchMedia('(max-width:640px)');
  let width=Number(localStorage.getItem('review.assistant.width'))||440;
  let height=Number(localStorage.getItem('review.assistant.height'))||0;
  let drag=null;
  function limits(){
    if(mobile.matches)return {min:Math.min(280,innerHeight-44),max:innerHeight-36};
    return {min:Math.min(335,innerWidth),max:Math.max(335,Math.min(960,innerWidth-220))}
  }
  function applySize(value){
    const {min,max}=limits(),small=mobile.matches;
    const bounded=Math.max(min,Math.min(max,Math.round(value)));
    document.documentElement.style.setProperty(small?'--assistant-mobile-height':'--assistant-width',bounded+'px');
    divider.setAttribute('aria-orientation',small?'horizontal':'vertical');
    divider.setAttribute('aria-valuemin',min);divider.setAttribute('aria-valuemax',max);
    divider.setAttribute('aria-valuenow',bounded);divider.setAttribute('aria-valuetext',bounded+' pixels '+(small?'high':'wide'));
    return bounded
  }
  function resizeComposer(){
    if(!composer.clientWidth)return;
    const ceiling=Math.max(60,Math.min(340,panel.clientHeight*.38));
    composer.style.height='auto';
    composer.style.height=Math.min(ceiling,Math.max(36,composer.scrollHeight))+'px';
    composer.style.overflowY=composer.scrollHeight>ceiling?'auto':'hidden'
  }
  function fitted(){applySize(mobile.matches?height||innerHeight*.84:width);resizeComposer()}
  function persist(){
    const value=Number(divider.getAttribute('aria-valuenow'));
    if(mobile.matches){height=value;localStorage.setItem('review.assistant.height',value)}
    else{width=value;localStorage.setItem('review.assistant.width',value)}
  }
  divider.onpointerdown=e=>{
    if(e.button!==0)return;
    drag={id:e.pointerId,pos:mobile.matches?e.clientY:e.clientX,size:Number(divider.getAttribute('aria-valuenow'))};
    divider.setPointerCapture(e.pointerId);document.body.classList.add('resizing-assistant');e.preventDefault()
  };
  divider.onpointermove=e=>{
    if(drag?.id===e.pointerId)applySize(drag.size+drag.pos-(mobile.matches?e.clientY:e.clientX))
  };
  divider.onlostpointercapture=()=>{if(drag){persist();drag=null;document.body.classList.remove('resizing-assistant')}};
  divider.onkeydown=e=>{
    const {min,max}=limits(),small=mobile.matches,pos=Number(divider.getAttribute('aria-valuenow')),step=e.shiftKey?64:20;
    const next={Home:min,End:max,[small?'ArrowUp':'ArrowLeft']:pos+step,[small?'ArrowDown':'ArrowRight']:pos-step}[e.key];
    if(next===undefined)return;e.preventDefault();applySize(next);persist()
  };
  window.addEventListener('resize',fitted);
  new ResizeObserver(resizeComposer).observe($('assistant-chat'));
  composer.addEventListener('input',resizeComposer);
  function rail(show,remember=true){
    $('session-rail').hidden=!show;$('assistant-menu').setAttribute('aria-expanded',String(show));
    if(remember)localStorage.setItem('review.assistant.rail',show?'on':'off')
  }
  $('assistant-menu').onclick=()=>{const show=$('session-rail').hidden;rail(show);if(show)$('sessions').querySelector('[aria-current=true]')?.focus()};
  $('rail-close').onclick=()=>{rail(false);$('assistant-menu').focus()};
  $('session-rail').onkeydown=e=>{if(e.key==='Escape'){rail(false);$('assistant-menu').focus()}};
  function advanced(show){
    panel.classList.toggle('advanced-open',show);$('assistant-chat').hidden=show;$('assistant-advanced').hidden=!show;
    if(show){rail(false,false);$('assistant-back').focus()}
    else{rail(localStorage.getItem('review.assistant.rail')==='on'&&panel.clientWidth>=640,false);resizeComposer()}
  }
  function openLayout(){fitted();advanced(false)}
  return {rail,advanced,resizeComposer,open:openLayout}
}

