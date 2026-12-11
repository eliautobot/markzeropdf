import {voiceSettings} from './voice-settings.js';

// The three kinds of connection. A hand-off run only ever uses the brain, so its dialog shows no tabs.
const ROLES=[['brain','Brain','The AI model that reads the review, answers and makes changes.'],
  ['voice','Voice','How your speech becomes text, and how replies are read aloud.'],
  ['decision','Decision','Optional: a small, fast model the assistant hands bulk sorting and filtering to.'],
  ['agents','Agents','Let an outside AI agent, such as Claude Code, Codex or any MCP client, work in MarkZeroPDF on this computer.']];
const PRESETS={'Ollama':'http://127.0.0.1:11434/v1','LM Studio':'http://127.0.0.1:1234/v1','OpenAI API':'https://api.openai.com/v1','OpenRouter':'https://openrouter.ai/api/v1','Custom endpoint':''};
const DECISION_KINDS=[['off','Off'],['jev','JEV (TypeSafe)'],['claude','Claude'],['compatible','OpenAI-compatible endpoint']];
const DECISION_NOTES={off:'No decision model. The assistant sorts and filters with its own model.',
  jev:'TypeSafe JEV answers multiple-choice questions in a fraction of a second. The text of the comments being sorted is sent to api.typesafe.ai.',
  claude:'A fast Claude model, through the Claude connection on the Brain tab.',
  compatible:'Any fast model on an OpenAI-compatible server: OpenAI, OpenRouter, Ollama, LM Studio or your own.'};
const DECISION_MODELS={jev:'jev-latest',claude:'claude-haiku-5-5',compatible:'Model ID on that server'};

export async function accountDialog(options) {
  const {api, modal, escape:esc, review, comment, onStarted} = options;
  let role='brain';
  modal(comment ? 'Run hand-off · '+comment.id : 'Connections', '<p role="status">Loading connections…</p>');
  const region=document.createElement('div');
  document.getElementById('mb').replaceChildren(region);
  const dialog=document.getElementById('modal');
  const visible=()=>region.isConnected && dialog.open;
  let turn=0;
  const setStatus=message=>{const el=region.querySelector('[data-status]');if(el)el.textContent=message};
  async function act(button,fn){
    button.disabled=true;setStatus('');
    try {await fn()} catch(e){if(visible())setStatus(e.message)} finally {button.disabled=false}
  }
  const button=(host,label,fn,primary=false)=>{
    const b=document.createElement('button');b.type='button';b.textContent=label;
    if(primary)b.className='primary';b.onclick=()=>act(b,fn);host.append(b);return b
  };
  function editor(record) {
    turn++;
    const presets=PRESETS;
    region.innerHTML='<form class="connection-form"><h3>'+(record?'Edit connection':'Add a connection')+'</h3>'+
      (record?'':'<label class="field">Provider<select name="preset">'+Object.keys(presets).map(name=>'<option>'+name+'</option>').join('')+'</select></label>')+
      '<label class="field">Connection name<input name="label" required maxlength="90"></label>'+
      '<label class="field">API base URL<input name="url" type="url" required placeholder="https://host.example/v1"></label>'+
      '<label class="field">API key <small>Optional</small><input name="secret" type="password" autocomplete="new-password"></label>'+
      (record?.has_key?'<label class="check-line"><input name="clear" type="checkbox"> Remove saved key</label><p class="field-note">A saved key stays with its current URL. Enter a new key if you change the address.</p>':'')+
      '<label class="field">Preferred model ID <small>Optional</small><input name="model" placeholder="Use the server’s model list"></label>'+
      '<p class="field-note">The model receives the conversation and any workspace evidence its tools read. Choose a tool-capable model with vision for visual PDF review.</p>'+
      '<p data-status role="status"></p><div class="connection-footer"><button type="button" data-back>Back</button><button class="primary">Save and use</button></div></form>';
    const f=region.querySelector('form'),v=f.elements;
    v.label.value=record?.label||'Ollama';v.url.value=record?.url||presets.Ollama;v.model.value=record?.model||'';
    if(record?.has_key)v.secret.placeholder='Saved key';
    if(v.preset)v.preset.onchange=()=>{v.label.value=v.preset.value;v.url.value=presets[v.preset.value];v.url.focus()};
    f.querySelector('[data-back]').onclick=()=>draw();
    f.onsubmit=e=>{e.preventDefault();act(f.querySelector('.primary'),async()=>{
      const p={label:v.label.value,url:v.url.value,model:v.model.value};
      if(record)p.id=record.id;if(v.secret.value||v.clear?.checked)p.api_key=v.secret.value;
      await api('inference_save',p);await draw()
    })};
    v.label.focus()
  }
  function tabs(){
    if(comment)return '';
    return '<div class="role-tabs" role="tablist" aria-label="Connection type">'+ROLES.map(([id,label])=>
      '<button type="button" role="tab" data-role="'+id+'" aria-selected="'+(id===role)+'">'+label+'</button>').join('')+
      '</div><p class="field-note role-note">'+esc(ROLES.find(r=>r[0]===role)[2])+'</p>'
  }
  function wireTabs(){
    for(const tab of region.querySelectorAll('[data-role]'))tab.onclick=()=>{role=tab.dataset.role;draw()}
  }
  async function voiceTab(active,seq,note){
    region.innerHTML=tabs()+'<div data-voice></div><p data-status role="status"></p>';wireTabs();
    const speech=voiceSettings(region.querySelector('[data-voice]'),api);
    // The form reports its own loading failure.
    try{await speech.load(active)}catch{}
    if(visible()&&seq===turn)setStatus(note)
  }
  async function agentsTab(seq){
    const info=await api('agent_access');if(!visible()||seq!==turn)return;
    if(info.available===false){region.innerHTML=tabs()+'<div class="agent-access"><p></p></div>';region.querySelector('.agent-access p').textContent=info.note;wireTabs();return}
    region.innerHTML=tabs()+'<div class="agent-access"><p>MarkZeroPDF is running at <b data-agent-url></b> and offers <span data-agent-count></span> operations: everything you can do on screen, an agent can do too. It works while MarkZeroPDF is open, from this computer only.</p>'+
      '<h3>MCP agents</h3><p class="field-note">Paste this into the MCP settings of your agent, then restart the agent.</p><pre data-agent="mcp" tabindex="0"></pre><div class="connection-footer"><button type="button" data-copy="mcp">Copy MCP settings</button></div>'+
      '<h3>Command line</h3><p class="field-note">For agents that run commands. The second line lists every operation with its inputs.</p><pre data-agent="cli" tabindex="0"></pre><div class="connection-footer"><button type="button" data-copy="cli">Copy commands</button></div>'+
      '<h3>REST</h3><pre data-agent="rest" tabindex="0"></pre></div><p data-status role="status"></p>';
    wireTabs();
    const text={mcp:JSON.stringify(info.mcp,null,2),cli:info.cli+'\n'+info.tools,rest:info.rest};
    region.querySelector('[data-agent-url]').textContent=info.url;region.querySelector('[data-agent-count]').textContent=info.operations;
    for(const block of region.querySelectorAll('[data-agent]'))block.textContent=text[block.dataset.agent];
    for(const copy of region.querySelectorAll('[data-copy]'))copy.onclick=()=>act(copy,async()=>{
      await navigator.clipboard.writeText(text[copy.dataset.copy]);setStatus('Copied.')
    })
  }
  async function decisionTab(seq,note){
    const saved=await api('decision_status');if(!visible()||seq!==turn)return;
    region.innerHTML=tabs()+'<form class="connection-form" data-decision>'+
      '<label class="field">Decision model<select name="kind">'+DECISION_KINDS.map(([id,label])=>'<option value="'+id+'">'+label+'</option>').join('')+'</select></label>'+
      '<p class="field-note" data-kind-note></p>'+
      '<label class="field" data-preset>Provider<select name="preset">'+Object.keys(PRESETS).map(name=>'<option>'+name+'</option>').join('')+'</select></label>'+
      '<label class="field" data-url>API base URL<input name="url" type="url" placeholder="https://host.example/v1"></label>'+
      '<label class="field" data-model>Model ID<input name="model" maxlength="200"></label>'+
      '<label class="field" data-key>API key<input name="secret" type="password" autocomplete="new-password"></label>'+
      '<label class="check-line" data-clear hidden><input name="clear" type="checkbox"> Remove saved key</label>'+
      '<p data-status role="status"></p><div class="connection-footer"><button type="button" data-test>Test</button><button class="primary">Save</button></div></form>';
    wireTabs();
    const f=region.querySelector('form'),v=f.elements,part=name=>f.querySelector('[data-'+name+']');
    v.kind.value=saved.kind;
    function show(){
      const kind=v.kind.value,same=kind===saved.kind,custom=kind==='compatible';
      part('kind-note').textContent=DECISION_NOTES[kind];
      part('preset').hidden=part('url').hidden=!custom;v.url.required=custom;
      part('model').hidden=kind==='off';v.model.required=custom;v.model.placeholder=DECISION_MODELS[kind]||'';
      part('key').hidden=!(custom||kind==='jev');
      v.url.value=same?saved.url||'':custom?PRESETS['OpenAI API']:'';v.model.value=same?saved.model||'':'';v.secret.value='';v.clear.checked=false;
      v.preset.value=Object.keys(PRESETS).find(name=>PRESETS[name]===v.url.value)||'Custom endpoint';
      const kept=same&&saved.has_key;
      part('clear').hidden=!kept;v.secret.placeholder=kept?'Saved key':kind==='jev'?'Required':'Optional for a server on this computer';
      f.querySelector('[data-test]').hidden=!(same&&saved.ready)
    }
    v.kind.onchange=show;v.preset.onchange=()=>{v.url.value=PRESETS[v.preset.value];v.url.focus()};show();
    f.querySelector('[data-test]').onclick=e=>act(e.currentTarget,async()=>{
      setStatus('Asking the decision model…');
      const result=await api('decision_test');if(visible()&&seq===turn)setStatus(result.message)
    });
    f.onsubmit=e=>{e.preventDefault();act(f.querySelector('.primary'),async()=>{
      const p={kind:v.kind.value,url:v.url.value.trim(),model:v.model.value.trim()};
      if(v.secret.value||v.clear.checked)p.api_key=v.secret.value;
      const result=await api('decision_save',p);
      await draw(result.kind==='off'?'The decision model is off.':'Saved. The assistant can now use '+result.label+'.')
    })};
    setStatus(note)
  }
  async function draw(note=''){
    const seq=++turn;
    try {
      const state=await api('inference_status');if(!visible()||seq!==turn)return;
      if(!comment&&role==='voice')return await voiceTab(state.active,seq,note);
      if(!comment&&role==='decision')return await decisionTab(seq,note);
      if(!comment&&role==='agents')return await agentsTab(seq);
      const active=state.connections.find(c=>c.id===state.active),isChat=active.id==='chatgpt',isClaude=active.id==='claude';
      region.innerHTML=tabs()+'<div class="connection-select"><label class="field">Active connection<select data-providers></select></label><button data-add>Add connection</button></div>'+
      '<section class="provider-detail"><h3>'+esc(active.label)+'</h3><p class="endpoint-address">'+esc(isChat?'OpenAI · ChatGPT subscription':isClaude?'Anthropic · Claude API':active.url)+'</p>'+
      (comment?'<p>Send '+esc(comment.id)+' and the evidence it reads to '+esc(active.label)+' for a recommended action and reviewer response.</p>':'')+
      '<div class="connection-controls"></div><div class="connection-footer"></div></section><p data-status role="status"></p>';
      const select=region.querySelector('[data-providers]'),controls=region.querySelector('.connection-controls'),actions=region.querySelector('.connection-footer');
      for(const c of state.connections)select.add(new Option(c.label,c.id,false,c.id===active.id));
      select.onchange=()=>act(select,async()=>{await api('inference_select',{id:select.value});await draw()});
      region.querySelector('[data-add]').onclick=()=>editor(null);wireTabs();
      if(isClaude){
        const info=await api('claude_status');if(!visible()||seq!==turn)return;
        const about=document.createElement('p');about.className='field-note';about.dataset.claudeNote='';about.textContent=info.note;controls.append(about);
        if(info.installed&&!comment){
          const f=document.createElement('form');f.className='connection-form';
          f.innerHTML='<label class="field">Claude API key <small>'+(info.has_key?'Saved in this browser profile':info.computer?'Optional: this computer is already signed in':'From the Claude Console')+
            '</small><input name="key" type="password" autocomplete="new-password"'+(info.has_key?' placeholder="Saved key"':'')+'></label><div class="connection-footer"><button class="primary">Save key</button></div>';
          controls.append(f);
          if(info.has_key)button(f.querySelector('.connection-footer'),'Remove key',async()=>{await api('claude_key_save',{key:''});await draw('The Claude key was removed.')});
          f.onsubmit=e=>{e.preventDefault();act(f.querySelector('.primary'),async()=>{
            const key=f.elements.key.value.trim();
            if(!key)throw Error('Paste the API key first.');
            await api('claude_key_save',{key});await draw('The Claude key was saved.')
          })}
        }
      }
      if(!isChat&&!isClaude){
        button(actions,'Edit connection',()=>editor(active));
        button(actions,'Remove',async()=>{
          controls.replaceChildren();actions.replaceChildren();controls.textContent='Remove '+active.label+' and its saved key from this browser profile?';
          button(actions,'Cancel',()=>draw());button(actions,'Remove connection',async()=>{await api('inference_remove',{id:active.id});await draw()},true)
        })
      }
      if(isChat){
        const acct=await api('chatgpt_status');if(!visible()||seq!==turn)return;
        if(!acct.sharing){
          let registration=null;
          if(acct.accounts.length){
            registration=document.createElement('select');registration.setAttribute('aria-label','ChatGPT registration');
            for(const r of acct.accounts)registration.add(new Option(r.label,r.id,false,r.id===acct.selected));
            registration.add(new Option('Add another account',''));controls.append(registration)
          }
          button(actions,'Continue with ChatGPT',async()=>{
            const {url}=await api('chatgpt_login',{profile:registration?.value||''});
            if(comment)sessionStorage.setItem('markzeropdf.return',JSON.stringify({review,id:comment.id}));
            location.assign(url)
          },true)
        }
        if(acct.sharing&&!comment){
          const box=document.createElement('details');
          box.innerHTML='<summary>OpenAI voice</summary><form class="connection-form"><p class="field-note">This key enables OpenAI audio as the default for this ChatGPT connection. Choose a different transcription service or speaking voice in the assistant’s Advanced settings. OpenAI audio API usage is billed separately.</p><label class="field">OpenAI audio API key<input name="key" type="password" autocomplete="new-password" required></label><div class="connection-footer"><button class="primary">Save audio key</button></div></form>';
          controls.append(box);const f=box.querySelector('form');
          if(active.openai_audio){
            box.querySelector('summary').textContent='OpenAI voice · connected';
            button(f.querySelector('.connection-footer'),'Remove audio key',async()=>{await api('voice_key_save',{key:''});await draw('Audio key removed.')})
          }
          f.onsubmit=e=>{e.preventDefault();act(f.querySelector('.primary'),async()=>{
            await api('voice_key_save',{key:f.elements.key.value});f.elements.key.value='';await draw('Audio key saved.')
          })}
        }
        if(acct.signed_in){
          const link=document.createElement('a');link.href='https://chatgpt.com/settings/usage';link.target='_blank';link.rel='noopener noreferrer';link.textContent='Manage usage';actions.append(link);
          button(actions,'Sign out',async()=>{const result=await api('chatgpt_logout');await draw(result.message)})
        }
      }
      if(active.ready){
        let picker,effort;
        if(comment||!isChat){
          setStatus('Loading models…');
          const catalog=await api('inference_models',{provider:active.id});
          if(!visible()||seq!==turn)return;
          if(!catalog.length){setStatus('No models found. Load a model on the server or enter a preferred model ID.');return}
          const field=document.createElement('label');field.className='field';field.textContent='Model';picker=document.createElement('select');picker.setAttribute('aria-label','Model');
          for(const m of catalog)picker.add(new Option(m.label,m.id));
          const prior=localStorage.getItem('review.model.'+active.id);if(catalog.some(m=>m.id===prior))picker.value=prior;
          picker.addEventListener('change',()=>localStorage.setItem('review.model.'+active.id,picker.value));
          field.append(picker);controls.append(field);
          if(comment){
            const ef=document.createElement('label');ef.className='field';ef.textContent='Reasoning effort';effort=document.createElement('select');effort.setAttribute('aria-label','Reasoning effort');ef.append(effort);controls.append(ef);
            const update=()=>{const m=catalog.find(m=>m.id===picker.value);effort.replaceChildren(new Option('Model default','default'),...(m.efforts?.length?m.efforts:(isChat||isClaude?['low','medium','high']:['none','low','medium','high'])).map(x=>new Option(x,x)))};
            update();picker.onchange=update
          }
        }
        if(comment)button(actions,'Run with '+active.label,async()=>{
          await api('inference_run',{review,id:comment.id,provider:active.id,model:picker.value,effort:effort.value});
          if(visible())dialog.close();await onStarted()
        },true);
        else button(actions,'Test connection',async()=>{
          setStatus('Testing '+active.label+'…');
          const result=await api('inference_test',{provider:active.id,model:picker?.value});
          if(visible()&&seq===turn)setStatus(result.message)
        },true)
      }
      setStatus(note)
    }catch(e){if(visible()&&seq===turn){if(region.querySelector('[data-status]'))setStatus(e.message);else region.textContent=e.message}}
  }
  await draw()
}

