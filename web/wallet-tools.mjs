// Server checks identity, role, permissions and current group membership.
export function setup({api, el, toast, tabs, section, showTab, canUse}) {
 const panels=[], buttons=[];
 for(const [command,title] of [['grant','Grant'],['setbal','Set Balance']]) {
  if(!canUse(command))continue;
  let members=[];
  const button=el('button',title);button.type='button';button.dataset.walletView=command;
  const panel=el('div','');panel.className='wallet-tool';panel.hidden=true;
  tabs.append(button);section.append(panel);panels.push(panel);buttons.push(button);
  panel.append(el('h2',title+' points'),el('p',command==='grant'?'Add points to the existing balance.':'Replace the entire balance. This does not add points.'));
  const form=el('form',''),search=document.createElement('input'),picker=document.createElement('select'),amount=document.createElement('input');
  search.type='search';search.placeholder='Search name, @username or ID';search.setAttribute('aria-label','Search members');
  picker.required=true;picker.setAttribute('aria-label','Select a member');
  amount.type='number';amount.min=command==='grant'?'1':'0';amount.step='1';amount.required=true;
  const amountLabel=el('label',command==='grant'?'Points to add':'New total balance');amountLabel.append(amount);
  const status=el('p',''),review=el('button','Review change');review.type='submit';
  const confirmation=el('article','');confirmation.hidden=true;
  form.append(search,picker,status,amountLabel,review);panel.append(form,el('small','Only members recorded by the bot appear here. Ask a missing member to send a group message first.'),confirmation);
  const selected=()=>members.find(m=>String(m.user_id)===picker.value);
  const clear=()=>{confirmation.hidden=true;confirmation.replaceChildren();};
  function populate(){
   const old=picker.value,term=search.value.trim().toLowerCase().replace(/^@/,'');picker.replaceChildren();
   const placeholder=el('option','Choose a member');placeholder.value='';picker.append(placeholder);
   for(const member of members)if(`${member.display_name} ${member.username||''} ${member.user_id}`.toLowerCase().includes(term)){
    const option=el('option',`${member.username?'@'+member.username:member.display_name||'Member'}${member.supporter?' ★':''} · ${member.user_id}`);option.value=member.user_id;picker.append(option);
   }
   if([...picker.options].some(option=>option.value===old))picker.value=old;
   status.textContent=selected()?'Recorded balance: '+Number(selected().points).toLocaleString()+' points':'';clear();
  }
  search.oninput=populate;picker.onchange=async()=>{
   const member=selected();status.textContent=member?'Recorded balance: '+Number(member.points).toLocaleString()+' points':'';clear();
   if(!member)return;
   try{const info=await api('/api/staff/member-info',{query:String(member.user_id)});if(selected()!==member)return;member.supporter=info.supporter;const option=picker.selectedOptions[0];option.textContent=`${member.username?'@'+member.username:member.display_name||'Member'}${member.supporter?' ★':''} · ${member.user_id}`;}catch{/* Membership is checked again by the action endpoint. */}
  };amount.oninput=clear;
  button.onclick=async()=>{showTab(command);review.disabled=true;try{members=(await api('/api/staff/members')).members;populate();}catch(error){status.textContent=error.message;}finally{review.disabled=false;}};
  form.onsubmit=event=>{
   event.preventDefault();const member=selected(),points=Number(amount.value);
   if(!member||!Number.isSafeInteger(points)||points<(command==='grant'?1:0)){toast('Select a member and enter a valid whole points amount.');return;}
   const label=(member.username?'@'+member.username:member.display_name||'Member')+(member.supporter?' ★':'');
   confirmation.replaceChildren(el('h3','Confirm '+title),el('p',`${label} · ID ${member.user_id}`),el('p',command==='grant'?`Add ${points.toLocaleString()} points?`:`Replace the total balance with ${points.toLocaleString()} points?`));
   const confirm=el('button','Confirm '+title),cancel=el('button','Cancel');confirm.type=cancel.type='button';cancel.onclick=clear;
   confirm.onclick=async()=>{
    for(const control of form.elements)control.disabled=true;confirm.disabled=cancel.disabled=true;
    try{
     const result=await api('/api/staff/action',{command,target_id:member.user_id,amount:points});
     clear();amount.value='';toast(result.message);
     try{members=(await api('/api/staff/members')).members;populate();}catch{ /* Action succeeded; refresh failure must not suggest retrying the grant. */ }
     status.textContent=result.message;
    }catch(error){clear();status.textContent=error.message+' If the connection failed, refresh the balance before trying again.';}
    finally{for(const control of form.elements)control.disabled=false;}
   };
   confirmation.append(confirm,cancel);confirmation.hidden=false;
  };
 }
 return {panels,buttons};
}
