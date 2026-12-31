const roles={
  read:['Read only','Read this review, including its comments, form values, page images, text and markups. No document edits.'],
  suggest:['Suggest changes','Read the review and send proposed comment or drawing changes to your approval inbox. Cannot apply edits directly. Use agent_preview, then agent_propose.'],
  annotate:['Review & mark up','Read, edit and remove markups, add and assign comments, take measurements and work on hand-offs in this review.'],
  operate:['Edit documents','Also add sources, change pages, OCR, edit forms, delete comments and submit this review for sign-off.'],
  workspace:['Whole workspace','All current and future reviews, project tools and shared libraries. May create projects and documents. No access to credentials, printers, OS saves or approval decisions.']
};
const lifetime=h=>h<24?h+' hour'+(h===1?'':'s'):h/24+' day'+(h===24?'':'s');
const when=t=>new Date(t*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
export async function connectAgents({api,review,info,esc,root,visible}){
  let sequence=0;
  const phone=info.platform==='android';
  const el=s=>root.querySelector(s);
  const set=(s,text)=>{if(el(s))el(s).textContent=text};
  const task=(b,fn)=>async e=>{
    e.preventDefault();
    if(b.disabled)return;
    b.disabled=true;set('[data-error]','');
    try{await fn()}catch(err){set('[data-error]',err.message);el('[data-error]')?.scrollIntoView({block:'nearest'})}
    finally{b.disabled=false}
  };
  const pass=(name,title,mode='new-password')=>'<label>'+title+'<input name="'+name+'" type="password" required autocomplete="'+mode+'" minlength="12" maxlength="512"></label>';
  function credentialsForm(change){
    return '<form data-protect>'+(change?pass('previous','Current passphrase','current-password'):'')+pass('password','New workspace passphrase · 12+ characters')+
      pass('repeat','Confirm passphrase')+'<button class="primary">'+(change?'Change passphrase':'Enable protected connections')+'</button></form>';
  }
  function connectionInstructions(){
    const data=phone?{rest:info.rest}:{mcp:JSON.stringify(info.mcp,null,2),cli:info.cli+'\n'+info.tools,rest:info.rest};
    const details=el('[data-instructions]');
    details.innerHTML='<summary>'+(phone?'Connect an app on this Android device':'Manual setup · MCP, CLI and REST')+'</summary>'+
      '<p>Local service: <b data-agent-url></b> · <span data-agent-count></span> API operations before permissions.</p>'+
      Object.entries(data).map(([k,text])=>'<h3>'+({mcp:'MCP',cli:'Command line',rest:'REST'})[k]+'</h3><pre data-agent="'+k+'" tabindex="0">'+esc(text)+'</pre><button data-copy="'+k+'">Copy '+k.toUpperCase()+'</button>').join('')+
      '<p>For a protected connection set MARKZERO_ACCESS_TOKEN in the client’s private environment, or use Authorization: Bearer with the issued key. Do not paste keys into prompts or shared settings.</p>';
    set('[data-agent-url]',info.url);set('[data-agent-count]',info.operations);
    for(const b of root.querySelectorAll('[data-copy]'))b.onclick=task(b,async()=>{await navigator.clipboard.writeText(data[b.dataset.copy]);set('[data-error]','Copied.')});
  }
  async function load(){
    const n=++sequence;
    const [state,catalog]=await Promise.all([api('connections_status'),api('catalog')]);
    if(!visible()||n!==sequence)return;
    const name=id=>catalog.reviews.find(r=>r.id===id)?.name||'Review removed';
    const row=(key,selected)=>'<option value="'+esc(key.id)+'" '+(key.id===selected?'selected':'')+'>'+esc(key.name)+'</option>';
    const active=state.items.filter(i=>!i.revoked&&i.expires>Date.now()/1000);
    root.innerHTML='<div class="access-grid"><div class="access-heading"><div><h3>'+(state.protected?'Protected connections':'Local connections')+'</h3>'+
      '<p>'+esc(info.url)+'</p></div>'+(state.protected&&!state.managed?'<button type="button" data-lock>Lock</button>':'')+'</div>'+
      (phone?'<p>Only for trusted apps on this Android device while MarkZeroPDF is running. Use this local address with a separate key. Recheck the address after restarting.</p>':
        '<p>Agents connect while this app is open. Keys limit API access, not a program that can read files on your computer.</p>')+
      (state.protected?'<button type="button" data-inbox="all">Review agent requests</button>':'')+
      (!state.protected?
      '<div class="access-info"><b>Currently open to local programs</b><p>Set a passphrase to require named keys. Existing clients without keys will stop working. Other windows will need to unlock. Keep your passphrase somewhere safe.</p></div>'+credentialsForm(false):
      '<h3>New connection</h3><form data-issue><label>Agent name<input required name="name" autocomplete="off" maxlength="80" placeholder="Name this connection"></label>'+
      '<label>Access<select name="role">'+Object.entries(roles).map(([id,[title]])=>'<option value="'+id+'">'+title+'</option>').join('')+'</select></label>'+
      '<div data-description class="access-info"></div><label data-review>Review<select required name="review">'+catalog.reviews.map(r=>row(r,review)).join('')+'</select></label>'+
      '<label data-wide hidden class="check-line"><input type="checkbox" name="all">I authorize access to all reviews, including future ones.</label>'+
      '<label>Expires in<select name="hours">'+state.durations.map(h=>'<option value="'+h+'" '+(h===8?'selected':'')+'>'+lifetime(h)+'</option>').join('')+'</select></label>'+
      '<label class="check-line"><input type="checkbox" name="downloads">Allow PDF and package downloads</label>'+
      '<p>Even without downloads, a reader can copy the text and images it sees.</p><button class="primary" data-create-key>Create key</button></form>'+
      '<h3>Active connections · '+active.length+'</h3><div class="connection-items">'+active.map(item=>'<article><div><b>'+esc(item.name)+'</b><p>'+esc(roles[item.role][0])+' · '+esc(item.review?name(item.review):'All reviews')+(item.downloads?' · Downloads':'')+'</p>'+
        '<small>Expires '+esc(when(item.expires))+'<br>Last used: '+esc(item.last_used?when(item.last_used):'Not yet')+'</small></div><button data-revoke="'+esc(item.id)+'">Revoke</button></article>').join('')+'</div>'+
      (!state.managed?'<details><summary>Change workspace passphrase</summary>'+credentialsForm(true)+'</details>':''))+
      '<details data-instructions></details><p data-error role="status"></p></div>';
    connectionInstructions();
    if(el('[data-lock]'))el('[data-lock]').onclick=task(el('[data-lock]'),async()=>{
      if(!confirm('Lock this browser and reload? Save any unsaved edits first.'))return;
      await api('connections_lock');location.reload();
    });
    const protect=el('[data-protect]');
    if(protect)protect.onsubmit=task(protect.querySelector('button'),async()=>{
      const f=protect.elements;
      if(f.password.value!==f.repeat.value)throw Error('The passphrases do not match.');
      await api(state.protected?'connections_password':'connections_protect',{password:f.password.value,previous:f.previous?.value});
      protect.reset();await load();
    });
    for(const b of root.querySelectorAll('[data-revoke]'))b.onclick=task(b,async()=>{
      if(!confirm('Revoke this key now? New requests will be blocked.'))return;
      await api('connections_revoke',{id:b.dataset.revoke});await load();
    });
    const issue=el('[data-issue]');if(!issue)return;
    const f=issue.elements;
    f.role.onchange=()=>{
      const role=f.role.value,wide=role==='workspace';
      el('[data-wide]').hidden=!wide;el('[data-review]').hidden=wide;
      f.all.required=wide;f.review.disabled=wide;
      set('[data-description]',roles[role][1]+' · '+state.roles[role].length+' operations');
    };f.role.onchange();
    issue.onsubmit=task(el('[data-create-key]'),async()=>{
      const payload={name:f.namedItem('name').value,role:f.role.value,review:f.review.value,hours:Number(f.hours.value),downloads:f.downloads.checked,all_reviews:f.all.checked};
      const result=await api('connections_issue',payload);
      if(!visible())return;
      root.innerHTML='<div class="access-grid"><h3>Key ready for '+esc(result.name)+'</h3><p>This is the only time the key is available. The app retains only a verification hash. Expires '+esc(when(result.expires))+'.</p>'+
        '<label>Access key<input type="password" data-fresh readonly autocomplete="off"></label>'+
        '<div class="inline-row"><button data-reveal>Show key</button><button data-token>Copy key</button></div>'+
        (phone?'<div class="access-info">Local address: '+esc(info.url)+'<br>Use this key only in a trusted app’s private credential settings. Do not paste keys into chats.</div>':
         '<div class="access-info">Use MARKZERO_ACCESS_TOKEN in the agent’s private environment. The MCP settings below include the secret. Store them privately.</div>'+
         '<button data-mcp>Copy private MCP settings</button>')+
        '<p data-error role="status"></p><button class="primary" data-done>Done</button></div>';
      const field=el('[data-fresh]');field.value=result.key;
      el('[data-reveal]').onclick=e=>{field.type=field.type==='password'?'text':'password';e.currentTarget.textContent=field.type==='password'?'Show key':'Hide key'};
      const copy=async text=>{await navigator.clipboard.writeText(text);set('[data-error]','Copied. Keep this private.')};
      el('[data-token]').onclick=task(el('[data-token]'),()=>copy(field.value));
      if(!phone)el('[data-mcp]').onclick=task(el('[data-mcp]'),()=>{
        const spec=structuredClone(info.mcp);spec.mcpServers.markzeropdf.env={MARKZERO_ACCESS_TOKEN:field.value};
        return copy(JSON.stringify(spec,null,2));
      });
      el('[data-done]').onclick=task(el('[data-done]'),async()=>{field.value='';await load()});
      document.getElementById('modal').addEventListener('close',()=>{field.value='';root.replaceChildren()},{once:true});
    });
  }
  await load();
}
