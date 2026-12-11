// The Connections dialog: the Brain, Voice, Decision and Agents tabs, each working against a local stand-in service.
const {chromium}=require('playwright-core');
const {once}=require('node:events'),{createInterface}=require('node:readline');
const {spawn}=require('node:child_process'),http=require('node:http'),path=require('node:path'),os=require('node:os'),fs=require('node:fs');
const assert=require('node:assert/strict');

const body=async req=>{const chunks=[];for await(const chunk of req)chunks.push(chunk);return Buffer.concat(chunks)};
const listen=async handler=>{const server=http.createServer(handler);server.listen(0,'127.0.0.1');await once(server,'listening');return server};
const json=(res,status,value)=>{res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(value))};

// One second of a 440 Hz tone as a 16 kHz mono WAV file in base64: a recording loud enough to be sent for transcription.
function tone(){
  const rate=16000,samples=Buffer.alloc(rate*2),head=Buffer.alloc(44);
  for(let i=0;i<rate;i++)samples.writeInt16LE(Math.round(8000*Math.sin(2*Math.PI*440*i/rate)),i*2);
  head.write('RIFF',0);head.writeUInt32LE(36+samples.length,4);head.write('WAVEfmt ',8);head.writeUInt32LE(16,16);
  head.writeUInt16LE(1,20);head.writeUInt16LE(1,22);head.writeUInt32LE(rate,24);head.writeUInt32LE(rate*2,28);
  head.writeUInt16LE(2,32);head.writeUInt16LE(16,34);head.write('data',36);head.writeUInt32LE(samples.length,40);
  return Buffer.concat([head,samples]).toString('base64')
}

// Speaks to the MCP adapter the way an agent does: one JSON message per line, in and out.
async function mcpSession(settings,env){
  const child=spawn(settings.command,settings.args,{stdio:['pipe','pipe','pipe'],windowsHide:true,env});
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  let complaints='';child.stderr.on('data',text=>{complaints+=text});
  let id=0;
  const ask=async(method,params={})=>{
    child.stdin.write(JSON.stringify({jsonrpc:'2.0',id:++id,method,params})+'\n');
    const {value,done}=await lines.next();
    if(done)throw Error('The MCP adapter stopped: '+complaints);
    const reply=JSON.parse(value);assert.equal(reply.id,id);
    if(reply.error)throw Error(reply.error.message);
    return reply.result
  };
  return {ask,close:async()=>{child.stdin.end();await once(child,'exit')}}
}

async function main(){
  const errors=[],seen={eleven:[],decisions:[],results:[]};
  const scratch=fs.mkdtempSync(path.join(os.tmpdir(),'markzeropdf-connections-'));
  // Stands in for ElevenLabs: two pages of voices, speech as MP3, and a transcript.
  const eleven=await listen(async(req,res)=>{
    try{
      const url=new URL(req.url,'http://service'),data=await body(req);
      seen.eleven.push(req.method+' '+url.pathname);
      if(req.headers['xi-api-key']!=='fixture-eleven-key')return json(res,401,{detail:{status:'invalid_api_key',message:'never shown'}});
      if(req.method==='GET'&&url.pathname==='/v2/voices'){
        assert.equal(url.searchParams.get('page_size'),'100');
        return url.searchParams.get('next_page_token')==='page-two'
          ?json(res,200,{voices:[{voice_id:'voice-a',name:'alpha'}],has_more:false,next_page_token:null})
          :json(res,200,{voices:[{voice_id:'voice-b',name:'Beta'}],has_more:true,next_page_token:'page-two'})
      }
      if(req.method==='POST'&&url.pathname==='/v1/text-to-speech/voice-a'){
        assert.equal(url.searchParams.get('output_format'),'mp3_44100_128');
        assert.deepEqual(JSON.parse(data),{text:'Read this aloud.',model_id:'eleven_multilingual_v2'});
        res.writeHead(200,{'Content-Type':'audio/mpeg'});return res.end(Buffer.concat([Buffer.from([0xFF,0xFB,0x90,0x64]),Buffer.alloc(60)]))
      }
      if(req.method==='POST'&&url.pathname==='/v1/speech-to-text'){
        const sent=data.toString('latin1');
        assert.match(req.headers['content-type'],/^multipart\/form-data; boundary=/);
        assert.match(sent,/name="model_id"\r\n\r\nscribe_v3\r\n/);assert.match(sent,/name="file"; filename="recording\.wav"/);
        return json(res,200,{text:' Check the inlet spacing. '})
      }
      throw Error('Unexpected ElevenLabs request: '+req.method+' '+req.url)
    }catch(e){errors.push(e.message);res.writeHead(500);res.end()}
  });
  // One OpenAI-compatible server plays two parts: the brain, which is given tools, and the decision model, which is not.
  const call=(name,args)=>({id:name,type:'function',function:{name,arguments:JSON.stringify(args)}});
  const models=await listen(async(req,res)=>{
    try{
      if(req.method!=='POST'){assert.equal(req.url,'/v1/models');return json(res,200,{data:[{id:'review-model'}]})}
      assert.equal(req.url,'/v1/chat/completions');
      const p=JSON.parse(await body(req));
      if(!p.tools){
        assert.equal(req.headers.authorization,'Bearer fixture-decision-key');assert.equal(p.model,'small-model');
        const labels=p.response_format.json_schema.schema.properties.decisions.items.properties.choice.enum;
        const items=JSON.parse(p.messages[1].content).items;
        seen.decisions.push({rules:p.messages[0].content,items,labels});
        const decisions=items.map(item=>({id:item.id,choice:/inlet/i.test(item.text)?'drainage':labels.at(-1),confidence:.9}));
        return json(res,200,{choices:[{finish_reason:'stop',message:{role:'assistant',content:JSON.stringify({decisions})}}]})
      }
      assert.equal(req.headers.authorization,'Bearer fixture-key');
      const tools=p.tools.map(t=>t.function.name),answered=p.messages.filter(m=>m.role==='tool');
      let calls=[],content=null;
      if(tools.includes('connection_check'))calls=[call('connection_check',{})];
      else if(!tools.includes('decide'))content='No decision tool is offered.';
      else if(!answered.length){
        assert.match(p.messages[0].content,/A decision model is connected/);
        calls=[call('decide',{instructions:'Which comments concern drainage?',options:{drainage:'Inlets, pipes and ponds.',other:'Anything else.'},
          comments:{review:'R'},list:['drainage']})]
      }else{
        const told=answered[0].content;
        seen.results.push(JSON.parse(typeof told==='string'?told:told.map(part=>part.text||'').join('')));
        content='One comment concerns drainage.'
      }
      json(res,200,{choices:[{finish_reason:calls.length?'tool_calls':'stop',message:{role:'assistant',content,tool_calls:calls}}]})
    }catch(e){errors.push(e.message);res.writeHead(500);res.end()}
  });
  const endpoint='http://127.0.0.1:'+models.address().port+'/v1',served='127.0.0.1:'+models.address().port+' · small-model';
  const env={...process.env,REVIEW_TEST_SPEECH_INSTALL:'4',REVIEW_TEST_ELEVENLABS:'http://127.0.0.1:'+eleven.address().port+'/v1'};
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true,env});
  const finished=once(fixture,'exit');let browser,agent;
  try{
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),finished.then(()=>{throw Error('Fixture exited')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const context=await browser.newContext();
    // The Copy buttons must never reach the clipboard of the person running this test.
    await context.addInitScript(()=>{
      window.copied=[];
      Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{window.copied.push(text)}}})
    });
    const p=await context.newPage();p.on('pageerror',e=>errors.push(e.message));
    const modal=p.locator('#mb'),tab=name=>modal.getByRole('tab',{name,exact:true});
    const status=modal.locator('[data-status]');
    await p.goto(base);await p.locator('#account').click();

    // Brain: the fixed connections, and the services a reviewer can add by name.
    await modal.locator('[data-providers]').waitFor();
    assert.deepEqual(await modal.getByRole('tab').allTextContents(),['Brain','Voice','Decision','Agents']);
    assert.equal(await tab('Brain').getAttribute('aria-selected'),'true');
    assert.deepEqual(await modal.locator('[data-providers] option').allTextContents(),['ChatGPT','Claude']);
    await modal.getByRole('button',{name:'Add connection'}).click();
    assert.deepEqual(await modal.locator('[name=preset] option').allTextContents(),['Ollama','LM Studio','OpenAI API','OpenRouter','Custom endpoint']);
    await modal.locator('[name=preset]').selectOption('OpenRouter');
    assert.equal(await modal.locator('[name=url]').inputValue(),'https://openrouter.ai/api/v1');
    assert.equal(await modal.locator('[name=label]').inputValue(),'OpenRouter');
    await modal.locator('[name=preset]').selectOption('OpenAI API');
    assert.equal(await modal.locator('[name=url]').inputValue(),'https://api.openai.com/v1');
    await modal.getByText('Back',{exact:true}).click();await modal.locator('[data-providers]').waitFor();

    // Voice: speech recognition for this computer is installed from here, and the form survives it.
    await tab('Voice').click();
    const speech=modal.locator('form.audio-profile'),installer=speech.locator('[data-install]');
    await speech.locator('[data-default]').filter({hasText:'not installed on this computer yet'}).waitFor();
    assert.match(await installer.locator('small').textContent(),/one-time download of about 250 MB/);
    await installer.getByRole('button').click();
    await installer.locator('small').filter({hasText:'whisper-bin-x64.zip: 3 MB of 6 MB'}).waitFor();
    // Leaving the tab does not lose the installation: coming back shows the same download still running.
    await tab('Brain').click();await modal.locator('[data-providers]').waitFor();await tab('Voice').click();
    await installer.locator('small').filter({hasText:'whisper-bin-x64.zip: 3 MB of 6 MB'}).waitFor();
    assert.equal(await installer.getByRole('button').isDisabled(),true);
    const reading=speech.locator('fieldset[data-side=tts]');
    await reading.locator('[name=kind]').selectOption('compatible');await reading.locator('[name=url]').fill('http://127.0.0.1:9/v1');
    await speech.locator('[data-message]').filter({hasText:'Speech recognition is installed on this computer.'}).waitFor({timeout:15000});
    await installer.waitFor({state:'hidden'});
    assert.doesNotMatch(await speech.locator('[data-default]').textContent(),/not installed/);
    assert.equal(await reading.locator('[name=url]').inputValue(),'http://127.0.0.1:9/v1');

    // Voice: ElevenLabs has no address to type. The reviewer's own voices are listed by name, and one key serves both directions.
    const post=(op,args,actor)=>p.evaluate(async([op,args,actor])=>await(await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard',...(actor?{'X-Actor':actor}:{})},body:JSON.stringify(args)})).json(),[op,args,actor]);
    const listening=speech.locator('fieldset[data-side=stt]'),catalog=reading.locator('[data-catalog]');
    const showVoices=catalog.getByRole('button',{name:'Show my voices'}),catalogNote=catalog.locator('[data-catalog-note]');
    await reading.locator('[name=kind]').selectOption('elevenlabs');
    assert.equal(await reading.locator('[data-url]').isHidden(),true);
    assert.equal(await reading.locator('[name=model]').inputValue(),'eleven_multilingual_v2');
    assert.equal(await reading.locator('[name=voice]').inputValue(),'6WwXjDDEMyNmFG95zycZ');
    await showVoices.click();await catalogNote.filter({hasText:'Enter your ElevenLabs API key first.'}).waitFor();
    await reading.locator('[name=key]').fill('not-the-key');await showVoices.click();
    await catalogNote.filter({hasText:'ElevenLabs returned HTTP 401. Check the ElevenLabs API key.'}).waitFor();
    await reading.locator('[name=key]').fill('fixture-eleven-key');await showVoices.click();
    await catalog.locator('[name=voicePick]').waitFor();
    assert.deepEqual(await catalog.locator('[name=voicePick] option').allTextContents(),['Choose a voice','alpha','Beta']);
    await catalog.locator('[name=voicePick]').selectOption('voice-a');
    assert.equal(await reading.locator('[name=voice]').inputValue(),'voice-a');
    await listening.locator('[name=kind]').selectOption('elevenlabs');
    assert.equal(await listening.locator('[name=model]').inputValue(),'scribe_v3');
    await speech.getByRole('button',{name:'Save speech settings'}).click();
    await speech.locator('[data-message]').filter({hasText:'Speech settings saved.'}).waitFor();
    for(const side of [listening,reading])assert.match(await side.locator('[data-key-note]').textContent(),/^A key is saved\./);
    const voice=await post('voice_settings',{});
    assert.deepEqual([voice.selection.stt,voice.selection.tts,voice.config.tts.voice],['elevenlabs','elevenlabs','voice-a']);
    assert.doesNotMatch(JSON.stringify(voice),/fixture-eleven-key/);
    const spoken=await post('voice_speak',{text:'Read this aloud.',route:'elevenlabs',stamp:voice.selection.stamp});
    assert.equal(spoken.mime,'audio/mpeg',JSON.stringify(spoken).slice(0,300));assert.equal(Buffer.from(spoken.audio,'base64').length,64);
    assert.deepEqual(await post('voice_transcribe',{audio:tone(),route:'elevenlabs',stamp:voice.selection.stamp}),{text:'Check the inlet spacing.'});
    assert.deepEqual(seen.eleven,['GET /v2/voices','GET /v2/voices','GET /v2/voices','POST /v1/text-to-speech/voice-a','POST /v1/speech-to-text']);

    // Decision: an optional fast model for the assistant. It needs what its kind needs, and the saved one can be tested.
    await tab('Decision').click();
    const decision=modal.locator('form[data-decision]'),field=name=>decision.locator('[name='+name+']');
    await decision.waitFor();
    assert.deepEqual(await field('kind').locator('option').allTextContents(),['Off','JEV (TypeSafe)','Claude','OpenAI-compatible endpoint']);
    assert.equal(await field('kind').inputValue(),'off');assert.equal(await decision.locator('[data-test]').isHidden(),true);
    await field('kind').selectOption('jev');
    assert.equal(await field('model').getAttribute('placeholder'),'jev-latest');
    assert.match(await decision.locator('[data-kind-note]').textContent(),/api\.typesafe\.ai/);
    await decision.getByRole('button',{name:'Save'}).click();await status.filter({hasText:'Enter your TypeSafe API key.'}).waitFor();
    await field('kind').selectOption('claude');
    assert.equal(await field('model').getAttribute('placeholder'),'claude-haiku-5-5');assert.equal(await decision.locator('[data-key]').isHidden(),true);
    await field('kind').selectOption('compatible');
    assert.equal(await field('url').inputValue(),'https://api.openai.com/v1');
    await field('url').fill(endpoint);await field('model').fill('small-model');await field('secret').fill('fixture-decision-key');
    await decision.getByRole('button',{name:'Save'}).click();
    await status.filter({hasText:'Saved. The assistant can now use '+served+'.'}).waitFor();
    assert.equal(await field('secret').inputValue(),'');assert.equal(await field('secret').getAttribute('placeholder'),'Saved key');
    assert.doesNotMatch(JSON.stringify(await post('decision_status',{})),/fixture-decision-key/);
    await decision.getByRole('button',{name:'Test'}).click();
    await status.filter({hasText:/answered a test question in \d+\.\d seconds\./}).waitFor();
    assert.deepEqual(seen.decisions[0].labels,['drainage','signing']);

    // The assistant puts one question about every comment to the decision model, and gets back only what it asked to see.
    await tab('Brain').click();await modal.getByRole('button',{name:'Add connection'}).click();
    await modal.locator('[name=preset]').selectOption('Custom endpoint');await modal.locator('[name=label]').fill('Test brain');
    await modal.locator('[name=url]').fill(endpoint);await modal.locator('[name=secret]').fill('fixture-key');
    await modal.getByText('Save and use').click();
    await modal.getByText('Test connection',{exact:true}).click();await modal.getByText('Tool calling verified with review-model.').waitFor();
    await p.locator('#mclose').click();
    const inlet=(await post('comment_create',{review:'R',comment:{text:'Inlet spacing exceeds the spread limit.'}},'Tester')).id;
    assert.match(inlet,/^QC-/);
    await p.locator('#assistant-toggle').click();await p.locator('#agent-model option[value="review-model"]').waitFor({state:'attached'});
    await p.locator('#agent-message').fill('Which comments concern drainage?');await p.locator('#agent-send').click();
    await p.locator('#conversation').getByText('One comment concerns drainage.').waitFor({timeout:20000});
    assert.deepEqual(seen.results,[{decided_by:served,counts:{drainage:1,other:1},items:{drainage:[[inlet,0.9]]},undecided:[],matched:2}]);
    const asked=seen.decisions.at(-1);
    assert.deepEqual([asked.labels,asked.items.map(item=>item.id)],[['drainage','other'],[1,2]]);
    assert.match(asked.rules,/Which comments concern drainage\?/);assert.match(asked.items[1].text,/^Comment: Inlet spacing exceeds the spread limit\./);
    assert.doesNotMatch(asked.rules,/Inlet spacing/);

    // Switched off, the tool is no longer offered to the assistant.
    await p.locator('#agent-connect').click();await tab('Decision').click();await decision.waitFor();
    assert.equal(await field('kind').inputValue(),'compatible');assert.equal(await field('model').inputValue(),'small-model');
    await field('kind').selectOption('off');await decision.getByRole('button',{name:'Save'}).click();
    await status.filter({hasText:'The decision model is off.'}).waitFor();
    await p.locator('#mclose').click();
    await p.locator('#agent-message').fill('Is a decision tool offered?');await p.locator('#agent-send').click();
    await p.locator('#conversation').getByText('No decision tool is offered.').waitFor({timeout:20000});
    await p.locator('#assistant-close').click();
    await p.locator('#account').click();await modal.locator('[data-providers]').waitFor();

    // Agents: the settings shown are the ones that work. An agent started from them reaches this very workspace.
    await tab('Agents').click();
    await modal.locator('[data-agent-url]').filter({hasText:base}).waitFor();
    assert.ok(Number(await modal.locator('[data-agent-count]').textContent())>40);
    const shown=await modal.locator('pre[data-agent=mcp]').textContent(),settings=JSON.parse(shown).mcpServers.markzeropdf;
    assert.deepEqual(settings.args.slice(-5),['mcp','--actor','AI Agent','--url',base]);
    assert.match(await modal.locator('pre[data-agent=cli]').textContent(),/ call catalog --url http:\/\/127\.0\.0\.1:\d+\n.* tools --url http:/);
    assert.match(await modal.locator('pre[data-agent=rest]').textContent(),/^POST http:\/\/127\.0\.0\.1:\d+\/api\/<operation>/);
    await modal.getByRole('button',{name:'Copy MCP settings'}).click();await status.filter({hasText:'Copied.'}).waitFor();
    assert.deepEqual(await p.evaluate(()=>window.copied),[shown]);
    agent=await mcpSession(settings,{...process.env,MARKZERO_DATA:path.join(scratch,'unused')});
    assert.equal((await agent.ask('initialize',{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'test',version:'1'}})).serverInfo.name,'markzeropdf');
    const offered=(await agent.ask('tools/list')).tools.map(tool=>tool.name);
    assert.equal(offered.length,Number(await modal.locator('[data-agent-count]').textContent()));
    assert.ok(['catalog','comment_create','markup_create','layout_set'].every(name=>offered.includes(name)));
    assert.match((await agent.ask('tools/call',{name:'catalog',arguments:{}})).content[0].text,/Browser fixture/);
    const made=await agent.ask('tools/call',{name:'comment_create',arguments:{review:'R',comment:{text:'Written by an outside agent.'}}});
    assert.ok(!made.isError,JSON.stringify(made));
    await p.locator('#mclose').click();

    // A hand-off run only ever uses the brain, so its dialog has no tabs.
    await p.locator('[data-mode=inbox]').click();await p.locator('[data-run=C]').click();
    await modal.locator('[data-providers]').waitFor();
    assert.equal(await modal.getByRole('tab').count(),0);
    await p.locator('#mclose').click();

    assert.deepEqual(errors,[]);
    console.log('Connection tabs, presets, in-app speech installation, ElevenLabs voices, speech and transcription, the decision model saved, tested, used by the assistant and switched off, agent settings with a live MCP session and the tab-free hand-off dialog passed.');
  }finally{
    if(agent)await agent.close();
    if(browser)await browser.close();
    fixture.stdin.end();await finished;
    eleven.close();models.close();
    fs.rmSync(scratch,{recursive:true,force:true})
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});
