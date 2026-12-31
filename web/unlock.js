const form=document.querySelector('form');
form.onsubmit=async e=>{
  e.preventDefault();
  const button=form.querySelector('button'),input=form.elements.password;
  if(button.disabled)return;
  button.disabled=true;
  try{
    const response=await fetch('/api/connections_unlock',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:input.value})});
    if(!response.ok)throw Error((await response.json()).error||'Please try again.');
    input.value='';location.reload();
  }catch(err){
    form.querySelector('output').textContent=err.message;input.select();button.disabled=false;
  }
};
