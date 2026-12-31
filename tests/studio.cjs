// Offline Studio acceptance journey. Run from the source folder with node tests/studio.cjs.
// Only the disposable server sees these PDFs. No model, personal files or credentials.
const assert=require('node:assert/strict');
const {spawn,execFileSync}=require('node:child_process');
const fs=require('node:fs'), os=require('node:os'), path=require('node:path');
const {once}=require('node:events');
const {createInterface}=require('node:readline');
const {chromium}=require('playwright-core');
const root=path.resolve(__dirname,'..'),python=process.env.PYTHON||'python';

function fixture(label) {
  return execFileSync(python,['-B','-c', [
    'import pymupdf as pdf, sys',
    'doc=pdf.open(); page=doc.new_page(width=680,height=460)',
    'page.insert_text((42,50),sys.argv[1],fontsize=18)',
    'page.add_rect_annot((80,90,220,170))',
    'page.add_freetext_annot((280,95,550,170),"Check elevation",fontsize=15)',
    'held=page.add_circle_annot((350,210,440,280))',
    'held.set_flags(pdf.PDF_ANNOT_IS_LOCKED|pdf.PDF_ANNOT_IS_PRINT);held.update()',
    'sys.stdout.buffer.write(doc.tobytes())'
  ].join('\n'),label],{cwd:root});
}

async function journey(browser,base,width,height,isMobile) {
  const ctx=await browser.newContext({viewport:{width,height},hasTouch:isMobile,isMobile});
  const p=await ctx.newPage(),errors=[];
  p.setDefaultTimeout(9000);p.on('pageerror',e=>errors.push(e.message));
  const api=async(op,args={})=>{
    const response=await ctx.request.post(new URL('/api/'+op,base).href,{data:args,headers:{'X-Client':'dashboard','X-Actor':'Reviewer'}});
    assert.equal(response.status(),200,op+' '+(response.ok()?'':await response.text()));
    return response.json();
  };
  const shown=selector=>p.locator(selector+':visible').first();
  const press=selector=>isMobile?shown(selector).tap():shown(selector).click();
  const mode=key=>press('.work-modes [data-studio='+key+']');
  const name='Revision '+width+'.pdf',buffer=fixture(name);
  const pick=file=>p.locator('#open-pdf-file').setInputFiles({name:file,mimeType:'application/pdf',buffer});
  try {
    await p.goto(base);await p.waitForSelector('.library-hero');await pick(name);
    await p.waitForSelector('#paper .textLayer span');
    const review=(await api('catalog')).reviews.find(x=>x.name===name).id;
    const items=await api('markups_list',{review});
    assert.equal(items.length,2);
    const box=items.find(x=>x.type==='rectangle');assert.ok(box);
    await mode('review');await p.waitForSelector('.review-entry');
    assert.ok(await p.locator('.review-entry').count()>=3,'show preserved as well as editable objects');
    await press('#studio-pane [data-studio=dismiss]');await mode('markup');
    if(isMobile){
      await press('.markup-bar .shelf-open');
      await press('#modal [aria-label="Star Polygon"]');
      await press('#modal [data-pick=rectangle]');await press('.markup-bar .shelf-style');
      const done=p.locator('.shelf-styles [data-done]');
      await done.waitFor();
      assert.ok(await done.evaluate(b=>{const r=b.getBoundingClientRect();return r.bottom<=innerHeight&&r.top>=0}));
      await press('#modal .swatch[data-set=color][data-value="#1d4ed8"]');
      await done.tap();
      assert.equal(await shown('.markup-bar .swatch[data-set=color][aria-pressed=true]').getAttribute('data-value'),'#1d4ed8');
      await p.keyboard.press('Escape');
    }
    await press('#assistant-toggle');await p.waitForSelector('#agent-message');
    await press('.header-menu');await press('#theme');
    await p.waitForFunction(()=>document.documentElement.classList.contains('dark'));
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
    await press('#assistant-toggle');
    if(!isMobile){
      await api('markup_update',{review,id:box.id,version:box.version,changes:{pdf_note:'Review A only'}});
      await pick('Another client.pdf');
      const choice=p.getByRole('dialog',{name:'Keep this copy separate?'});
      await choice.waitFor();await choice.getByRole('button',{name:'Open a separate copy'}).click();
      await choice.waitFor({state:'hidden'});
      await p.waitForFunction(()=>document.body.innerText.includes('Another client.pdf'));
      const separate=(await api('catalog')).reviews.find(x=>x.name==='Another client.pdf').id;
      assert.notEqual(separate,review);
      assert.equal((await api('markups_list',{review:separate})).some(x=>x.pdf_note==='Review A only'),false);
      assert.ok((await api('markups_list',{review})).some(x=>x.pdf_note==='Review A only'));
    }
    assert.deepEqual(errors,[]);console.log('Studio OK',width,height);
  } finally {await ctx.close()}
}
async function main(){
  const data=fs.mkdtempSync(path.join(os.tmpdir(),'mz-studio-check-'));
  const srv=spawn(python,['-B','qc.py','serve','--port','0'],{cwd:root,stdio:['ignore','pipe','inherit'],windowsHide:true,
    env:{...process.env,MARKZERO_DATA:data,LOCALAPPDATA:data,MARKZERO_UPDATE_CHECK:'0',MARKZERO_ACCESS_TOKEN:''}});
  const stopped=once(srv,'exit');let browser;
  try{
    const lines=createInterface({input:srv.stdout});
    const [base]=await Promise.race([once(lines,'line'),stopped.then(()=>{throw new Error('Test server stopped')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||undefined});
    for(const [w,h] of [[1440,900],[320,568],[390,844],[844,390]])await journey(browser,base,w,h,w<1000);
  } finally {
    if(browser)await browser.close();
    if(srv.exitCode===null && !srv.signalCode){srv.kill();await stopped}
    fs.rmSync(data,{recursive:true,force:true,maxRetries:3});
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});
