// Display only. The engine's immutable effect and receipt are never changed.
const words=value=>String(value??'').replaceAll('_',' ').replaceAll('.',' ');
const title=value=>words(value).replace(/^\w/,c=>c.toUpperCase());
const line=parts=>parts.filter(p=>p!=null&&p!=='').join(' · ');
const operations={
  'chat.delete':'Delete hand-off message','chat.message':'Send hand-off message','chat.received':'Mark messages read',
  'work.claim':'Take ownership','work.release':'Release work',
  'review.create':'Create review','review.update':'Edit review','project.create':'Create project','project.update':'Edit project',
  'source.add':'Add document','source.remove':'Remove document','source.pages':'Change pages',
  'stamp.add':'Add stamp to the library','stamp.delete':'Remove stamp from the library','image.add':'Add picture',
  'markup.order':'Change drawing order','comment.renumber':'Renumber pin'
};
const captions={due:'Due date',owner:'Assigned to',response:'Reply',doc:'Document',ai:'AI follow-up',pdf_note:'Note',rect:'Bounds',x:'Horizontal position',y:'Vertical position'};
export const fieldTitle=k=>Object.hasOwn(captions,k)?captions[k]:title(k);
export function showValue(value){
  if(value==null||value==='')return '';
  if(typeof value==='boolean')return value?'Yes':'No';
  if(typeof value==='object')return JSON.stringify(value);
  return String(value);
}
const status=x=>x&&x!=='unaddressed'?title(x):'';
export function describeAction(event,compare,docName){
  const f=event.fields||{},op=event.action||'',where=compare?.location;
  const page=f.page||where?.page,doc=f.doc||where?.id;
  const file=doc?docName(doc,event.review):'';
  let context=line([file,page?'Page '+page:'']),label=operations[op]||title(op),text=f.text||f.name||'';
  const added=op==='comment.import'||op==='comment.create';
  const destructive=op.endsWith('.delete')||op==='source.remove'||!!f.pages_deleted?.length;
  if(added){
    label=f.x!=null?'Add a review pin':'Add a comment';
    context=line([context,f.owner?'For '+f.owner:'',f.due?'Due '+f.due:'',f.ai?'AI follow-up':'',status(f.status)]);
    if(f.response)text=line([text,'Reply: '+f.response]);
  }else if(op==='comment.update'){
    label=Object.keys(f).every(k=>k==='owner'||k==='due')?'Change assignment':'Edit comment';
    // The diff already contains the wording, so do not repeat it.
    text=compare?.previous&&Object.keys(compare.previous).length?'':Object.entries(f).map(([k,v])=>fieldTitle(k)+': '+(showValue(v)||'Cleared')).join(' · ');
  }else if(op==='comment.delete'){
    label=f.x!=null?'Delete comment and pin':'Delete comment';
  }else if(op==='comment.renumber'){
    text=f.old_id+' → '+f.new_id;
  }else if(op.startsWith('markup.')){
    const verb={'markup.create':'Draw','markup.update':'Edit','markup.delete':'Erase'}[op];
    if(verb)label=verb+' '+words(f.type||'markup');
    if(f.changed?.length)context=line([context,f.changed.map(fieldTitle).join(', ')]);
  }else if(op==='scale.set'){
    label=f.scale==='removed'?'Remove the sheet scale':'Set the sheet scale';
    if(f.pages?.length>1)context=line([file,f.pages.length+' sheets']);
    text=f.scale==='removed'?'':showValue(f.scale);
  }else if(op==='pdf.open'){
    label=f.new?'Open PDF':'Open PDF again';
    context=line([f.pages?f.pages+(f.pages===1?' page':' pages'):'','Without a project']);
  }else if(op==='image.add'||op.startsWith('stamp.')){
    if(f.width&&f.height)context=f.width+' × '+f.height+' px';
  }else if(op==='project.delete'||op==='review.delete'){
    label=op==='project.delete'?'Delete project':f.project===null?'Delete PDF':'Delete review';
    const counts=[['reviews','review'],['sources','document'],['comments','comment'],['markups','markup']];
    context=line([...counts.filter(([k])=>f[k]&&!(k==='sources'&&f.project===null)).map(([k,n])=>f[k]+' '+n+(f[k]===1?'':'s')),'Cannot be undone']);
  }else if(op==='source.pages'||op==='source.remove'){
    const n=f.pages_deleted?.length||Number(f.pages_deleted)||0;
    context=line([context,n?'Remove '+n+(n===1?' page':' pages'):'',f.markups?f.markups+' markups':'']);
  }else if(!text&&!context){
    text=line(Object.entries(f).map(([k,v])=>fieldTitle(k)+': '+showValue(v)));
  }
  return {label,text,context,destructive};
}

// Build with escaped values only. Older review turns may not contain deltas.
export function difference(compare,fields,esc){
  const next=compare?.proposed||fields||{};
  return Object.entries(compare?.previous||{}).map(([k,prior])=>{
    const after=Object.hasOwn(next,k)?'<ins aria-label="After">'+esc(showValue(next[k])||'Cleared')+'</ins>':'';
    return '<div class="proposal-diff"><small>'+esc(fieldTitle(k))+'</small><del aria-label="Before">'+esc(showValue(prior)||'Empty')+'</del>'+after+'</div>';
  }).join('');
}
