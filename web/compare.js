/* Compare a document with the original, another open file or a project
   revision. The engine supplies the same matches and masks to agents. */
export function comparison(host){
  const {api,selected,current,esc,state:s,icon,modal,closeModal,running}=host;
  return {async render({root,valid}){
    const pdf=current(),at=selected(),sources=[{name:'Original PDF',params:{}}];
    let action=0;
    root.innerHTML='<p>Compare the current review with its original or an earlier document.</p>'+
      '<label>Earlier review<select data-from-review><option value="">Original or open PDF</option>'+
        s.catalog.reviews.map(r=>'<option value="'+esc(r.id)+'">'+esc((s.catalog.projects.find(p=>p.id===r.project)?.name||'My PDFs')+' / '+r.name)+'</option>').join('')+
        '</select></label><label>Compare with<select data-original></select></label>'+
      '<div class="compare-rows" aria-live="polite"></div>';
    const source=root.querySelector('[data-original]'),review=root.querySelector('[data-from-review]'),rows=root.querySelector('.compare-rows');
    const opened=host.openDocuments();
    const options=async()=>{
      const n=++action;
      sources.length=1;
      if(review.value){
        const docs=await api('sources_list',{review:review.value});
        if(!valid()||action!==n)return;
        for(const d of docs.filter(d=>d.pages.length&&(d.id!==at.id||review.value!==at.review)))sources.push({name:d.label||d.name,params:{from_review:review.value,from_id:d.id}});
      }else for(const d of opened)if(d.id!==at.id||d.review!==at.review)sources.push({name:d.name,params:{from_review:d.review,from_id:d.id}});
      source.innerHTML=sources.map((d,i)=>'<option value="'+i+'">'+esc(d.name)+'</option>').join('');
      if(review.value&&sources.length>1)source.value='1';
      await match();
    };
    async function match(){
      const n=++action;
      const previous=sources[Number(source.value)]||sources[0],params={...at,...previous.params};
      rows.innerHTML='<p>Matching pages…</p>';
      const range=pdf.pages.length>300?{first:Math.max(1,pdf.page-30),last:Math.min(pdf.pages.length,pdf.page+30)}:{};
      const data=await api('revision_match',{...params,...range});
      if(!valid()||n!==action)return;
      const diffs=data.matches.filter(r=>r.state!=='same'||r.moved).length;
      rows.innerHTML='<div class="revision-stat"><strong>'+diffs+'</strong> changed or added · '+data.removed.length+' removed</div>'+
        (data.partial?'<p>Showing a window around this page.</p>':'')+
        '<p>Suggested page pairs. Check uncertain matches before reviewing changes.</p>'+
        (data.removed.length?'<p>Removed pages: '+data.removed.join(', ')+'</p>':'')+
        data.matches.map(m=>'<div class="revision-row"><div><strong>'+esc(m.title||'Page '+m.page)+'</strong><small>'+esc(({changed:'Changed',same:'No difference detected',added:'Added'})[m.state]+(m.moved?' · moved':'')+(m.uncertain?' · check match':''))+'</small></div>'+
          '<div class="inline-row"><input aria-label="Earlier page for page '+m.page+'" type="number" min="1" max="'+data.before+'" value="'+(m.from_page||'')+'" placeholder="Page">'+icon('next',16)+'<span>'+m.page+'</span><button data-compare-pages="'+m.page+'">Inspect</button></div></div>').join('');
      rows.onclick=running(async e=>{
        const b=e.target.closest('[data-compare-pages]');if(!b)return;
        const input=b.parentElement.querySelector('input'),from_page=Number(input.value);
        if(!input.checkValidity()||!from_page){input.focus();host.flash('Choose an earlier page first.');return}
        const page=Number(b.dataset.comparePages);
        await inspect({...params,page,from_page,expected:data.revision,baseline:data.baseline},previous.name,pdf.label);
      });
    }
    source.onchange=running(match);review.onchange=running(options);
    await options();
  }};
  async function inspect(params,beforeName,afterName){
    modal('Compare revisions','<div class="compare-studio"><div class="compare-actions">'+
      '<div class="studio-groups"><button data-look="overlay" aria-pressed="true">Changes</button><button data-look="split">Side by side</button><button data-look="swipe">Swipe</button></div>'+
      '<label><input type="checkbox" checked data-align> Align text</label><label>Detail <input type="range" min="10" max="95" value="70" data-detail></label></div>'+
      '<div class="revision-labels"><span><i></i>'+esc(beforeName)+' · p. '+params.from_page+'</span><span><i></i>'+esc(afterName)+' · p. '+params.page+'</span></div>'+
      '<div class="compare-image" data-look-view="overlay"><div><img data-before alt="Earlier page"><img data-after alt="Current page"><img data-change alt="Difference mask"><input type="range" min="0" max="100" value="50" aria-label="Swipe between earlier and current pages"></div></div>'+
      '<div class="compare-status" role="status"></div><div class="actions"><button data-open-current>Go to current page</button></div></div>');
    const ui=document.querySelector('.compare-studio'),box=ui.querySelector('.compare-image'),status=ui.querySelector('.compare-status'),slider=box.querySelector('input');
    let latest=0;
    const setSwipe=()=>box.style.setProperty('--swipe',slider.value+'%');
    setSwipe();slider.oninput=setSwipe;
    for(const b of ui.querySelectorAll('[data-look]'))b.onclick=()=>{
      box.dataset.lookView=b.dataset.look;for(const a of ui.querySelectorAll('[data-look]'))a.setAttribute('aria-pressed',String(a===b));
    };
    async function update(){
      const n=++latest;status.textContent='Rendering both pages…';box.setAttribute('aria-busy','true');
      try{
        const result=await api('revision_compare',{...params,sides:true,align:ui.querySelector('[data-align]').checked,sensitivity:Number(ui.querySelector('[data-detail]').value)});
        if(!ui.isConnected||n!==latest)return;
        for(const [selector,value] of [['before',result.before_image],['after',result.after_image],['change',result.image]])box.querySelector('[data-'+selector+']').src=value;
        status.textContent=result.regions.length+' detected regions · '+(result.change_fraction*100).toFixed(2)+'% of rendered pixels differ'+
          (result.alignment.anchors?' · '+result.alignment.anchors+' alignment points':' · aligned to page edges')+
          (result.size_changed?' · different page sizes, normalized for display':'')+'. Verify changes on both pages.';
      }catch(e){if(n===latest)status.textContent=e.message}
      finally{if(n===latest)box.removeAttribute('aria-busy')}
    }
    ui.querySelector('[data-align]').onchange=ui.querySelector('[data-detail]').onchange=update;
    ui.querySelector('[data-open-current]').onclick=()=>{closeModal();host.closePanel();host.page(params.id,params.page)};
    await update();
  }
}
