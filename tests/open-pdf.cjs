// Open a PDF on its own, without a project: from the start screen, by dropping it, by the address Windows uses,
// from the command line and through the assistant. Then take it out again.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const {spawn, execFileSync} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const python = process.env.PYTHON || 'python';
const testModel = 'open-pdf-fixture';

(async()=>{
  const errors = [], told = [];
  // Throwaway PDFs to open, each with its own content, and one file that is not a PDF.
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'markzeropdf-open-'));
  execFileSync(python, ['-B', '-c', `
import sys, pymupdf as fitz
for name, pages in (("Roadway plans.pdf", 3), ("Dropped.pdf", 2), ("From Windows (rev B).pdf", 4), ("Detail sheet.pdf", 1), ("Attached.pdf", 1)):
    with fitz.open() as pdf:
        for n in range(1, pages + 1):
            page = pdf.new_page(width=792, height=612)
            page.insert_text((72, 90), f"{name} SHEET {n}", fontsize=20)
            page.draw_rect(fitz.Rect(100, 200, 500, 400), width=1)
        pdf.save(sys.argv[1] + "/" + name)
`, folder], {windowsHide: true});
  const file = name => path.join(folder, name), bytes = name => fs.readFileSync(file(name));
  const picked = (name, as) => ({name: as || name, mimeType: 'application/pdf', buffer: bytes(name)});

  // The stand-in model opens the attached PDF on its own, draws a cloud on it, and then says so.
  const provider = http.createServer(async (req,res)=>{
    try {
      let response;
      if (req.method === 'GET') response = {data:[{id:testModel}]};
      else {
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const payload = JSON.parse(Buffer.concat(chunks));
        const tool = payload.tools.map(t=>t.function).find(t=>t.name==='pdf_open');
        assert.ok(tool,'pdf_open must be offered to the assistant');
        assert.deepEqual(tool.parameters.required,['attachment']);
        const results = payload.messages.filter(m=>m.role==='tool').map(m=>JSON.parse(m.content));
        const call = (name,params)=>({finish_reason:'tool_calls',message:{role:'assistant',content:null,
          tool_calls:[{type:'function',id:'tool-'+results.length,function:{name,arguments:JSON.stringify(params)}}]}});
        let choice;
        if (!results.length) {
          const {attachments} = JSON.parse(payload.messages.find(m=>m.role==='user').content);
          assert.deepEqual(attachments.map(a=>a.name),['Attached.pdf']);
          choice = call('pdf_open',{attachment:attachments[0].id});
        } else if (results.length===1) {
          told.push(results[0]);
          choice = call('markup_create',{review:results[0].review,markup:{doc:results[0].source,page:1,type:'cloud',rect:[.1,.1,.5,.3]}});
        } else choice = {finish_reason:'stop',message:{role:'assistant',content:'The attached PDF is open on its own, with a cloud on its title.'}};
        response = {choices:[choice]};
      }
      res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(response));
    } catch(e) {errors.push(String(e));res.writeHead(500);res.end(String(e))}
  });
  provider.listen(0,'127.0.0.1');await once(provider,'listening');
  const service=spawn(python,['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const stopped=once(service,'exit');let browser;
  try {
    const [base]=await Promise.race([once(createInterface({input:service.stdout}),'line'),stopped.then(()=>{throw Error('Service exited before start')})]);
    // The test's own reads and set-up go in as the screen's do, so that they are not announced as an agent at work.
    const api=async(op,params={},expected=200)=>{
      const response=await fetch(base+'/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','Origin':base,'X-Client':'dashboard','X-Actor':'Browser%20test'},body:JSON.stringify(params)});
      const result=await response.json();
      assert.equal(response.status,expected,op+' '+JSON.stringify(result).slice(0,250));
      return result;
    };
    // An agent at work: its steps are announced, and a window that follows goes where it works.
    const agent=async(op,params)=>{
      const response=await fetch(base+'/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'api','X-Actor':'Plan%20agent'},body:JSON.stringify(params)});
      const result=await response.json();
      assert.equal(response.status,200,op+' '+JSON.stringify(result).slice(0,250));
      return result;
    };
    const announced=async()=>(await (await fetch(base+'/live-activity?after=0&instance=')).json()).events;
    const alone=async()=>(await api('workspace_overview')).reviews.filter(r=>r.project===null);
    const until=async(check,what)=>{
      for(let i=0;i<100;i++){if(await check())return;await new Promise(done=>setTimeout(done,100))}
      assert.fail('Timed out waiting for '+what);
    };
    await api('project_delete',{id:'P',contents:true});
    assert.deepEqual(await api('catalog'),{projects:[],reviews:[]});
    assert.deepEqual(await announced(),[],'the test\'s own set-up is not announced');

    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const watch=tab=>{tab.on('pageerror',err=>errors.push(err.message));return tab};
    const ui=watch(await browser.newPage({viewport:{width:1500,height:900}}));
    await ui.addInitScript(()=>localStorage.setItem('review.live.follow','off'));
    const shown=tab=>tab.evaluate(()=>({project:document.getElementById('project').value,review:document.getElementById('review').value,
      context:document.getElementById('context').textContent,title:document.title,home:document.body.classList.contains('home-open'),
      offline:!document.getElementById('connection-status').hidden}));
    const sheet=tab=>tab.locator('#paper canvas').first().waitFor();
    const heading=(tab,text)=>tab.locator('.project-heading h1').filter({hasText:text}).waitFor();
    const chooser=ui.locator('#open-pdf-file');
    const notice=async text=>{
      await ui.locator('#modal[open]').waitFor();
      assert.equal(await ui.locator('#mt').innerText(),'Open PDF');assert.equal(await ui.locator('#mb').innerText(),text);
      await ui.locator('#mclose').click();
    };

    // An empty workspace starts with the two ways to begin, and Open PDF is the first of them.
    await ui.goto(base);await ui.getByRole('heading',{name:'Welcome to MarkZeroPDF'}).waitFor();
    assert.equal(await ui.title(),'MarkZeroPDF');
    assert.deepEqual(await ui.locator('.start-choices button').allInnerTexts(),['Open PDF','Create project']);
    assert.equal(await ui.locator('.project-list .open-pdf').innerText(),'Open PDF');
    assert.equal(await ui.locator('[data-projects]').innerText(),'No projects yet.');
    assert.equal(await ui.locator('[data-project-key]').count(),0);
    assert.equal(await chooser.getAttribute('accept'),'application/pdf,.pdf');

    // What is not a PDF is refused in plain words, whether the name or the content gives it away.
    await chooser.setInputFiles({name:'notes.txt',mimeType:'text/plain',buffer:Buffer.from('Just a note')});
    await notice('notes.txt is not a PDF.');
    await chooser.setInputFiles({name:'fake.pdf',mimeType:'application/pdf',buffer:Buffer.from('PK not really a PDF')});
    await notice('fake.pdf is not a PDF.');
    assert.deepEqual(await api('catalog'),{projects:[],reviews:[]});

    // Open PDF shows the file with the tools, and it belongs to no project.
    await ui.locator('.start-choices [data-open-pdf]').click();          // the button opens the file chooser
    await chooser.setInputFiles(picked('Roadway plans.pdf'));await sheet(ui);
    const [plans]=await alone();
    assert.deepEqual([plans.name,plans.pages,plans.documents,plans.markups],['Roadway plans.pdf',3,1,0]);
    assert.deepEqual(await api('catalog'),{projects:[],reviews:[{id:plans.id,project:null,name:'Roadway plans.pdf'}]});
    assert.deepEqual(await shown(ui),{project:'',review:plans.id,context:'Roadway plans.pdf',title:'Roadway plans.pdf - MarkZeroPDF',home:false,offline:false});
    assert.deepEqual(await ui.locator('#project option').allInnerTexts(),['PDFs without a project']);
    assert.equal(await ui.locator('#docpick option').count(),1);
    assert.equal(await ui.locator('[data-addpdf],[data-removepdf]').count(),0,'it holds this one PDF');
    assert.equal(await ui.locator('#pagepick option').count(),3);
    const [source]=await api('sources_list',{review:plans.id});
    // The markup tools draw on it and what is drawn is kept, as in a review.
    const layer=ui.locator('.markup-over');
    await ui.locator('.markup-bar [data-tool="rectangle"]').click();
    { const b=await layer.boundingBox();
      await ui.mouse.move(b.x+b.width*.2,b.y+b.height*.3);await ui.mouse.down();
      await ui.mouse.move(b.x+b.width*.3,b.y+b.height*.4,{steps:4});await ui.mouse.move(b.x+b.width*.4,b.y+b.height*.5,{steps:4});await ui.mouse.up(); }
    await until(async()=>(await api('markups_list',{review:plans.id,doc:source.id,page:1})).length===1,'the rectangle to be saved');
    await api('comment_create',{review:plans.id,comment:{id:'C-1',text:'Check the taper',doc:source.id,page:1,x:.6,y:.6}});
    // The Workspace dialog offers what fits a PDF on its own: no review to add in a project, no second file.
    await ui.locator('#setup').click();await ui.locator('#make').waitFor();
    assert.deepEqual(await ui.locator('#kind option').allInnerTexts(),['New project']);
    assert.equal(await ui.locator('#upload').count(),0);
    await ui.locator('#mclose').click();

    // The start screen lists it under its own heading, with what it holds.
    await ui.locator('#projects-button').click();await heading(ui,'PDFs without a project');
    assert.equal(await ui.title(),'MarkZeroPDF');
    const entry=ui.locator('[data-project-key="*pdfs"]'),rows=ui.locator('.pdf-row');
    assert.equal(await entry.getAttribute('aria-current'),'true');assert.match(await entry.innerText(),/PDFs without a project\s+1 PDF$/);
    assert.equal(await rows.count(),1);
    assert.match(await rows.first().innerText(),/^Roadway plans\.pdf\s+3 pages · opened \S.*\s+1 markup · 1 comment\s+Delete$/);

    // A PDF dropped on the start screen opens the same way. One dropped on a sheet is left alone.
    const drop=async(target,name)=>{
      const data=await ui.evaluateHandle(({b64,name})=>{
        const transfer=new DataTransfer();
        transfer.items.add(new File([Uint8Array.from(atob(b64),c=>c.charCodeAt(0))],name,{type:'application/pdf'}));return transfer
      },{b64:bytes(name).toString('base64'),name});
      await ui.dispatchEvent(target,'dragover',{dataTransfer:data});await ui.dispatchEvent(target,'drop',{dataTransfer:data});
    };
    await drop('#portfolio','Dropped.pdf');
    await ui.waitForFunction(()=>document.title==='Dropped.pdf - MarkZeroPDF');await sheet(ui);
    assert.deepEqual((await alone()).map(r=>r.name).sort(),['Dropped.pdf','Roadway plans.pdf']);
    await drop('#paper','Detail sheet.pdf');await ui.waitForTimeout(1200);
    assert.equal((await alone()).length,2);assert.equal(await ui.title(),'Dropped.pdf - MarkZeroPDF');
    assert.equal(await ui.locator('#modal[open]').count(),0);

    // The same PDF opened again is the same record with what was drawn, also under a new file name.
    await ui.locator('#projects-button').click();await rows.nth(1).waitFor();
    await ui.locator('.project-detail [data-open-pdf]').click();
    await chooser.setInputFiles(picked('Roadway plans.pdf','Roadway plans FINAL.pdf'));
    await ui.waitForFunction(()=>document.title==='Roadway plans FINAL.pdf - MarkZeroPDF');
    assert.deepEqual(await shown(ui),{project:'',review:plans.id,context:'Roadway plans FINAL.pdf',title:'Roadway plans FINAL.pdf - MarkZeroPDF',home:false,offline:false});
    await ui.locator('.markup-over g.markup').waitFor({state:'attached'});
    assert.equal(await ui.locator('.markup-over g.markup').count(),1);
    assert.equal((await alone()).length,2);
    await ui.locator('#projects-button').click();await rows.first().filter({hasText:'Roadway plans FINAL.pdf'}).waitFor();
    assert.deepEqual(await ui.locator('.pdf-row .review-name').allInnerTexts(),['Roadway plans FINAL.pdf','Dropped.pdf'],'the one opened last is first');
    await ui.locator('[data-open-alone="'+plans.id+'"]').click();await sheet(ui);
    assert.equal((await shown(ui)).review,plans.id);

    // Beside a project. The review screen moves between the project and the PDFs, and each gets what fits it.
    await api('project_create',{id:'K',name:'Keep'});await api('review_create',{id:'K1',project:'K',name:'Kept review'});
    await ui.locator('#projects-button').click();await ui.locator('[data-project-key="K"]').waitFor();
    assert.equal(await entry.getAttribute('aria-current'),'true','back from a PDF, the PDFs are shown');
    await ui.locator('[data-project-key="K"]').click();await ui.locator('[data-open="K1"]').click();
    await ui.waitForFunction(()=>document.title==='Kept review - MarkZeroPDF');
    assert.deepEqual(await ui.locator('#project option').allInnerTexts(),['PDFs without a project','Keep']);
    await ui.locator('#setup').click();await ui.locator('#make').waitFor();
    assert.deepEqual(await ui.locator('#kind option').allInnerTexts(),['New project','New review in selected project']);
    assert.equal(await ui.locator('#upload').count(),1);
    await ui.locator('#mclose').click();
    await ui.locator('[aria-controls="module-project"][aria-expanded="false"]').click();     // folded in the default layout
    await ui.locator('#project').selectOption('');
    await ui.waitForFunction(()=>document.title==='Roadway plans FINAL.pdf - MarkZeroPDF');
    assert.deepEqual(await ui.locator('#review option').allInnerTexts(),['Roadway plans FINAL.pdf','Dropped.pdf']);
    await ui.locator('#review').selectOption({label:'Dropped.pdf'});
    await ui.waitForFunction(()=>document.title==='Dropped.pdf - MarkZeroPDF');
    assert.equal(await ui.locator('#pagepick option').count(),2);

    // "Open with" in Windows hands the file to the open command, and shows the address it prints in a new window.
    // A window that follows the agents is open on a review meanwhile. A file the person opens does not move it.
    const follower=watch(await browser.newPage({viewport:{width:1300,height:850}}));
    await follower.goto(base);await follower.locator('[data-project-key="K"]').click();await follower.locator('[data-open="K1"]').click();
    await follower.waitForFunction(()=>document.title==='Kept review - MarkZeroPDF');
    const command=spawn(python,['-B','-X','utf8',path.join(__dirname,'..','qc.py'),'open',file('From Windows (rev B).pdf'),'--url',base,'--address'],
      {stdio:['ignore','pipe','pipe'],windowsHide:true});
    let printed='',complaint='';command.stdout.on('data',d=>printed+=d);command.stderr.on('data',d=>complaint+=d);
    const [code]=await once(command,'exit');
    assert.equal(code,0,complaint);
    const windows=(await alone()).find(r=>r.name==='From Windows (rev B).pdf');
    assert.deepEqual(printed.split(/\r?\n/),[base+'/?pdf='+windows.id,''],'one line: the address that shows the PDF');
    assert.deepEqual(await announced(),[],'a file the person opens is not an agent\'s step');
    await follower.waitForTimeout(2500);
    assert.equal((await shown(follower)).review,'K1','the window that was open stays on what it shows');
    // An agent was at work a moment before. The new window names it and stays on the PDF it was opened for.
    await agent('comment_create',{review:'K1',comment:{id:'AG-1',text:'Agent note'}});
    const opened=watch(await browser.newPage({viewport:{width:1300,height:850}}));
    await opened.goto(printed.trim());await sheet(opened);
    await opened.locator('#live-who').filter({hasText:'Plan agent'}).waitFor({state:'attached'});
    await opened.waitForTimeout(2500);
    assert.deepEqual(await shown(opened),{project:'',review:windows.id,context:'From Windows (rev B).pdf',title:'From Windows (rev B).pdf - MarkZeroPDF',home:false,offline:false});
    assert.equal(opened.url(),base+'/','the address is plain again, so a reload stays where the person is by then');
    assert.equal(await opened.locator('#pagepick option').count(),4);
    // From then on it follows the agents like any window, and an agent that opens a PDF is followed to it.
    await agent('comment_create',{review:'K1',comment:{id:'AG-2',text:'Second agent note'}});
    await opened.waitForFunction(()=>document.getElementById('review').value==='K1');
    const detail=await agent('pdf_open',{name:'Detail sheet.pdf',content:bytes('Detail sheet.pdf').toString('base64')});
    assert.deepEqual([detail.name,detail.pages,detail.new],['Detail sheet.pdf',1,true]);
    for(const tab of [follower,opened])await tab.waitForFunction(()=>document.title==='Detail sheet.pdf - MarkZeroPDF');
    // An address that names a PDF which is gone says so, and shows the list.
    await opened.addInitScript(()=>localStorage.setItem('review.live.follow','off'));
    await opened.goto(base+'/?pdf=0000000000000000');await heading(opened,'PDFs without a project');
    assert.match(await opened.locator('#toast').innerText(),/That PDF is no longer in MarkZeroPDF\./);
    assert.equal(opened.url(),base+'/');
    await opened.close();

    // The assistant opens a PDF attached to the chat, and asks before it is kept.
    await ui.evaluate(async({url,model})=>{
      const post=(op,params)=>fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params)});
      await post('inference_status',{});
      const response=await post('inference_save',{url,label:'QA endpoint',model});
      if(!response.ok)throw Error(await response.text());
    },{url:'http://127.0.0.1:'+provider.address().port+'/v1',model:testModel});
    await ui.locator('#assistant-toggle').click();await ui.locator('#agent-model').selectOption(testModel);
    await ui.locator('#agent-file').setInputFiles(picked('Attached.pdf'));
    await ui.locator('#agent-files').filter({hasText:'Attached.pdf'}).waitFor();
    await ui.locator('#agent-message').fill('Open the attached PDF on its own and cloud its title');await ui.locator('#agent-send').click();
    const turn=ui.locator('#conversation article').last();
    await turn.locator('[data-confirm]').waitFor();
    await turn.locator('.turn-heading strong').filter({hasText:'Awaiting approval'}).waitFor();
    assert.deepEqual([told[0].name,told[0].pages,told[0].new],['Attached.pdf',1,true]);
    const proposal=await turn.locator('.turn-effects').innerText();
    assert.match(proposal,/2 actions/);assert.match(proposal,/Open PDF\s+Attached\.pdf · 1 page · without a project/);assert.match(proposal,/Draw cloud/);
    assert.ok(!(await alone()).some(r=>r.name==='Attached.pdf'),'a proposal keeps nothing');
    await turn.locator('[data-confirm]').click();
    await turn.locator('.turn-heading strong').filter({hasText:'Applied'}).waitFor();
    const attached=(await alone()).find(r=>r.name==='Attached.pdf');
    assert.deepEqual([attached.id,attached.pages,attached.markups],[told[0].review,1,1]);
    await ui.locator('#assistant-close').click();
    // The window that follows went to the PDF the assistant opened, as it does for any agent.
    await follower.waitForFunction(()=>document.title==='Attached.pdf - MarkZeroPDF');

    // Taking a PDF out. One with nothing on it goes at once; one that was marked up waits for the tick.
    await ui.locator('#projects-button').click();await entry.click();await heading(ui,'PDFs without a project');
    await entry.filter({hasText:'5 PDFs'}).waitFor();await rows.nth(4).waitFor();
    const dialog=ui.locator('#delete-form'),go=dialog.locator('[name=go]'),sure=dialog.locator('[name=sure]');
    const row=name=>rows.filter({hasText:name});
    const kept=async id=>{const [s]=await api('sources_list',{review:id});return (await fetch(base+'/file/'+id+'/'+s.id)).status};
    const dropped=(await alone()).find(r=>r.name==='Dropped.pdf');
    assert.equal(await kept(dropped.id),200);
    const droppedFile=base+'/file/'+dropped.id+'/'+(await api('sources_list',{review:dropped.id}))[0].id;
    await row('Dropped.pdf').getByRole('button',{name:'Delete Dropped.pdf'}).click();await dialog.waitFor();
    assert.equal(await ui.locator('#mt').innerText(),'Delete this PDF');
    assert.match(await dialog.innerText(),/Delete Dropped\.pdf from MarkZeroPDF for good\?\s+Nothing was drawn or written on it here\. The PDF file on your computer is not touched\. This cannot be undone\./);
    assert.equal(await sure.count(),0);
    await go.click();await row('Dropped.pdf').waitFor({state:'detached'});
    await ui.locator('#toast').filter({hasText:'Deleted Dropped.pdf'}).waitFor();
    assert.equal((await fetch(droppedFile)).status,404,'the copy MarkZeroPDF kept is gone');
    assert.ok(fs.existsSync(file('Dropped.pdf')),'the file on the computer is where it was');
    await row('Roadway plans FINAL.pdf').getByRole('button',{name:'Delete Roadway plans FINAL.pdf'}).click();await dialog.waitFor();
    assert.match(await dialog.innerText(),/It holds 1 comment and 1 markup or measurement\. What was drawn and written on it here is deleted with it, including hand-off chats and history\. The PDF file on your computer is not touched\. This cannot be undone\./);
    assert.equal(await go.isDisabled(),true);
    await dialog.locator('[name=keep]').click();await dialog.waitFor({state:'hidden'});
    assert.ok((await alone()).some(r=>r.id===plans.id),'the safe answer deletes nothing');
    // The closed dialog keeps the last form until the new one is shown: wait for the new one before answering it.
    await row('Roadway plans FINAL.pdf').getByRole('button',{name:'Delete Roadway plans FINAL.pdf'}).click();await dialog.waitFor();
    await sure.check();await go.click();await row('Roadway plans FINAL.pdf').waitFor({state:'detached'});
    // A window that shows a PDF which is deleted elsewhere says so and moves on.
    assert.equal((await shown(follower)).review,attached.id);
    await row('Attached.pdf').getByRole('button',{name:'Delete Attached.pdf'}).click();await dialog.filter({hasText:'Attached.pdf'}).waitFor();
    await sure.check();await go.click();
    await follower.locator('#toast').filter({hasText:'“Attached.pdf” was deleted.'}).waitFor();
    await follower.waitForFunction(id=>document.getElementById('review').value!==id,attached.id);
    assert.equal((await shown(follower)).offline,false);
    // The last ones. The heading stays to open the next PDF from, and the project is as it was.
    for(const name of ['From Windows (rev B).pdf','Detail sheet.pdf']){
      await row(name).getByRole('button',{name:'Delete '+name}).click();await dialog.waitFor();
      if(await sure.count())await sure.check();
      await go.click();await row(name).waitFor({state:'detached'});
    }
    assert.match(await ui.locator('.project-detail .home-empty').innerText(),/No PDFs here yet\. Choose Open PDF, or drop a PDF on this page\./);
    assert.deepEqual(await api('catalog'),{projects:[{id:'K',name:'Keep'}],reviews:[{id:'K1',project:'K',name:'Kept review'}]});
    assert.deepEqual((await api('comments_list',{review:'K1'})).map(c=>c.id),['AG-1','AG-2']);
    await follower.waitForFunction(()=>document.getElementById('review').value==='K1');
    await ui.locator('[data-project-key="K"]').click();await heading(ui,'Keep');
    assert.equal(await entry.count(),0,'with none left, the list of projects is all there is');
    assert.deepEqual(errors,[]);
    console.log('Open PDF from the start screen, by a drop, by its address, from the command line and through the assistant, beside a project, followed or left alone as it should be, and deleted again passed.');
  }finally{
    if(browser)await browser.close();service.stdin.end();await stopped;provider.closeAllConnections();provider.close();
    fs.rmSync(folder,{recursive:true,force:true});
    if(errors.length)console.error(errors);
  }
})().catch(error=>{console.error(error);process.exitCode=1});
