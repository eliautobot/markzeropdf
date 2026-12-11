// Claude as the brain, from the Connections dialog to a finished assistant turn and a hand-off.
// Anthropic's package and service are replaced by the stand-in in provider_fixture.py (REVIEW_TEST_CLAUDE), which
// writes down every request the app sends. Nothing here reaches the internet, and the key is a made-up test value.
const {chromium}=require('playwright-core');
const {once}=require('node:events'),{createInterface}=require('node:readline');
const {spawn}=require('node:child_process'),path=require('node:path'),fs=require('node:fs'),os=require('node:os');
const assert=require('node:assert/strict');

const KEPT={type:'ephemeral'},FALLBACK='server-side-fallback-2026-07-01';
const OPUS='claude-opus-5-5',HAIKU='claude-haiku-5-5';

async function main(){
  const errors=[];
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'markzeropdf-claude-')),log=path.join(folder,'requests.jsonl');
  const sent=()=>fs.existsSync(log)?fs.readFileSync(log,'utf8').split('\n').filter(Boolean).map(line=>JSON.parse(line)):[];
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],
    {stdio:['pipe','pipe','inherit'],windowsHide:true,env:{...process.env,REVIEW_TEST_CLAUDE:log}});
  const finished=once(fixture,'exit');let browser;
  try{
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),finished.then(()=>{throw Error('Fixture exited')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const p=await browser.newPage();p.on('pageerror',e=>errors.push(e.message));
    const modal=p.locator('#mb'),note=modal.locator('[data-claude-note]'),key=modal.locator('[name=key]'),status=modal.locator('[data-status]');
    const post=(op,args)=>p.evaluate(async([op,args])=>await(await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard'},body:JSON.stringify(args)})).json(),[op,args]);
    await p.goto(base);await p.locator('#assistant-toggle').click();await p.locator('#agent-connect').click();

    // Claude is one of the two built-in brains. Without credentials the dialog says what is needed, in plain words.
    assert.deepEqual(await modal.locator('[data-providers] option').allTextContents(),['ChatGPT','Claude']);
    await modal.locator('[data-providers]').selectOption('claude');
    await note.filter({hasText:'Claude needs credentials'}).waitFor();
    for(const words of [/API key from the Claude Console/,/ant auth login/,/Claude\.ai chat subscription cannot be used by other apps/])assert.match(await note.innerText(),words);
    assert.match(await modal.locator('.endpoint-address').innerText(),/Anthropic · Claude API/);
    assert.equal(await modal.getByText('Test connection',{exact:true}).count(),0);
    await modal.getByRole('button',{name:'Save key'}).click();await status.filter({hasText:'Paste the API key first.'}).waitFor();

    // A key the service does not accept is saved, and the connection test says what is wrong with it.
    await key.fill('not-the-fixture-key');await modal.getByRole('button',{name:'Save key'}).click();
    await status.filter({hasText:'The Claude key was saved.'}).waitFor();
    await note.filter({hasText:'Claude will use the API key saved in MarkZeroPDF.'}).waitFor();
    assert.equal(await key.inputValue(),'');assert.equal(await key.getAttribute('placeholder'),'Saved key');  // never shown again
    const picker=modal.locator('select[aria-label=Model]');
    assert.deepEqual(await picker.locator('option').allTextContents(),['Claude Opus 5.5','Claude Haiku 5.5']);  // the default first
    await modal.getByText('Test connection',{exact:true}).click();
    await status.filter({hasText:'Claude did not accept the API key saved in MarkZeroPDF.'}).waitFor();
    await modal.getByRole('button',{name:'Remove key'}).click();await status.filter({hasText:'The Claude key was removed.'}).waitFor();
    await note.filter({hasText:'Claude needs credentials'}).waitFor();
    assert.equal(await modal.getByText('Test connection',{exact:true}).count(),0);

    // With a working key the chosen model is tested with a real tool call.
    await key.fill('fixture-claude-key');await modal.getByRole('button',{name:'Save key'}).click();
    await status.filter({hasText:'The Claude key was saved.'}).waitFor();
    await picker.selectOption(HAIKU);await modal.getByText('Test connection',{exact:true}).click();
    await status.filter({hasText:'Tool calling verified with '+HAIKU+'.'}).waitFor();
    assert.equal(JSON.stringify(await post('inference_status',{})).includes('fixture-claude-key'),false);  // the key never comes back

    // The assistant works with Claude: it scans two sheets (one forced tool call a sheet), proposes two pins and applies them.
    await p.locator('#mclose').click();await p.locator('#agent-model option[value="'+OPUS+'"]').waitFor({state:'attached'});
    await p.locator('#agent-model').selectOption(OPUS);
    assert.deepEqual(await p.locator('#agent-effort option').evaluateAll(options=>options.map(option=>option.value)),['default','low','medium','high','xhigh']);
    await p.locator('#agent-effort').selectOption('xhigh');
    await p.locator('#agent-message').fill('Scan the two sheets for reviewer markups.');await p.locator('#agent-send').click();
    try{await p.getByRole('button',{name:'Apply changes'}).click({timeout:30000})}
    catch(error){throw Error((await p.locator('#assistant-panel').innerText())+' '+errors.join(', ')+' '+error.message)}
    await p.locator('#conversation strong').filter({hasText:/^Applied$/}).waitFor();
    await p.locator('#conversation').getByText('The two pins are ready for review.').first().waitFor({state:'attached'});  // folded away once applied
    assert.equal((await post('comments_list',{review:'R'})).filter(row=>row.text==='Clarify slope.').length,2);

    // A hand-off runs with Claude as well: it reads the cited note, then proposes a response.
    await p.locator('#assistant-close').click();await p.locator('[data-mode=sheet].on').waitFor();await p.locator('[data-mode=inbox]').click();
    await p.locator('[data-run=C]').click();await picker.selectOption(HAIKU);
    await modal.locator('select[aria-label="Reasoning effort"]').selectOption('low');
    await modal.getByText('Run with Claude').click();await p.locator('.card').getByText(/Reviewed the note/).waitFor();
    assert.equal((await post('comment_get',{review:'R',id:'C'})).status,'needs_input');

    // What the app sent to Claude, request by request.
    const all=sent(),names=r=>r.tools.join(),kinds=m=>m.content.map(part=>part.type);
    for(const r of all){
      for(const banned of ['thinking','temperature','top_p','top_k','stream','stop_sequences'])assert.equal(banned in r,false,banned);
      assert.equal(r.max_tokens,64000);assert.equal(JSON.stringify(r).includes('budget_tokens'),false);
      assert.equal(r.beta,r.model===OPUS);assert.deepEqual(r.betas,r.model===OPUS?[FALLBACK]:undefined);assert.equal(r.fallbacks,r.model===OPUS?'default':undefined);
    }
    const [refused,probe,...work]=all;
    assert.deepEqual([refused.key,refused.model,names(refused)],['not-the-fixture-key',OPUS,'connection_check']);
    assert.equal(all.slice(1).every(r=>r.key==='fixture-claude-key'),true);
    // A forced tool call: the current models take no forced choice, so Claude is told in the conversation, and nothing is kept ready for a question asked once.
    assert.deepEqual([probe.model,names(probe)],[HAIKU,'connection_check']);
    const pages=work.filter(r=>names(r)==='page_findings'),turn=work.filter(r=>r.tools.includes('scan_pdf')),handoff=work.filter(r=>r.tools.includes('submit_proposal'));
    assert.deepEqual([pages.length,turn.length,handoff.length,work.length],[2,2,2,6]);
    for(const once of [probe,...pages]){
      assert.deepEqual(once.tool_choice,{type:'auto',disable_parallel_tool_use:true});
      assert.equal('cache_control' in once,false);assert.equal(JSON.stringify(once).includes('cache_control'),false);
      assert.match(once.messages.at(-1).content.at(-1).text,/must be answered through the (connection_check|page_findings) tool/);
    }
    for(const page of pages){
      assert.equal(page.model,OPUS);assert.deepEqual(page.output_config,{effort:'xhigh'});
      assert.deepEqual(kinds(page.messages[0]),['text','image','text']);assert.ok(page.messages[0].content[1].source.data>1000);
    }
    // A tool loop: the tools, the instructions and the conversation are marked to be kept ready, and Claude's own
    // turn (its signed thinking included) goes back exactly as it came, followed by the result of its tool call.
    for(const [loop,model,effort,first,result] of [[turn,OPUS,'xhigh',['thinking','text','tool_use'],'scan_pdf'],[handoff,HAIKU,'low',['thinking','tool_use'],'read_source']]){
      for(const r of loop){
        assert.equal(r.model,model);assert.deepEqual(r.output_config,{effort});assert.deepEqual(r.cache_control,KEPT);assert.equal('tool_choice' in r,false);
        assert.equal(r.system.length,1);assert.deepEqual(r.system[0].cache_control,KEPT);assert.ok(r.system[0].text.length>200);
      }
      const [asked,again]=loop;
      assert.deepEqual(asked.messages.map(m=>m.role),['user']);assert.deepEqual(again.messages.map(m=>m.role),['user','assistant','user']);
      assert.deepEqual(again.messages[0],asked.messages[0]);assert.deepEqual(again.system,asked.system);assert.deepEqual(again.tools,asked.tools);
      const mine=again.messages[1].content;
      assert.deepEqual(mine.map(part=>part.type),first);assert.match(mine[0].signature,/^fixture-signature-\d+$/);assert.equal(mine.at(-1).name,result);
      const outcome=again.messages[2].content;
      assert.deepEqual(outcome.map(part=>part.type),['tool_result']);assert.equal(outcome[0].tool_use_id,mine.at(-1).id);assert.equal('is_error' in outcome[0],false);
    }
    assert.ok(['scan_pdf','project_create','comment_update','open_view','review_create'].every(tool=>turn[0].tools.includes(tool)));
    assert.deepEqual(errors,[]);
    console.log('Claude credentials, a refused key, model discovery, the connection test, an assistant turn with two visual pins, a cited hand-off and the requests the app sends passed.');
  }finally{if(browser)await browser.close();fixture.stdin.end();await finished;fs.rmSync(folder,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1});
