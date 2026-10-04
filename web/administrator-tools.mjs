export function setup({api,el,tabs,section,showTab,toast}) {
 const button=el('button','Administrators');button.type='button';button.dataset.walletView='administrators';tabs.append(button);
 const panel=el('div','');panel.className='administrator-tools';panel.hidden=true;section.append(panel);
 panel.append(el('h2','Administrators'),el('p','Add or remove administrators, choose Telegram rights and set their visible title. Bot command access and reward benefits remain separate in Access.'));
 const notice=el('p',''),refresh=el('button','Refresh administrators');refresh.type='button';panel.append(notice,refresh);
 const picker=document.createElement('select');picker.setAttribute('aria-label','Select administrator or member');
 const search=document.createElement('input');search.type='search';search.placeholder='Search a member or admin';search.setAttribute('aria-label','Search members and administrators');
 const rightsBox=el('div',''),title=document.createElement('input');rightsBox.dataset.compactList='permissions';title.maxLength=16;title.placeholder='Admin title, e.g. Moderator';title.setAttribute('aria-label','Administrator title');
 const titleLabel=el('label','Tag / custom title (up to 16 characters, no emoji)');titleLabel.append(title);
 const save=el('button','Review admin rights'),tag=el('button','Review title'),remove=el('button','Remove administrator');save.type=tag.type=remove.type='button';remove.className='admin-remove';
 const confirmation=el('article','');confirmation.hidden=true;
 panel.append(search,picker,rightsBox,el('p','Giving “Add and remove other administrators” lets this member appoint other admins. Only grant it to someone you trust.'),save,titleLabel,tag,remove,confirmation);
 let data={admins:[],rights:[],enabled:false},members=[],checks=[];
 const clear=()=>{confirmation.replaceChildren();confirmation.hidden=true;};
 const selected=()=>members.find(member=>String(member.user_id)===picker.value);
 function populate(){
  const old=picker.value,term=search.value.trim().toLowerCase().replace(/^@/,'');picker.replaceChildren();const placeholder=el('option','Choose an admin or group member');placeholder.value='';picker.append(placeholder);
  for(const member of members)if(`${member.name||member.display_name} ${member.username||''} ${member.user_id}`.toLowerCase().includes(term)){
   const option=el('option',`${member.username?'@'+member.username:member.name||member.display_name||'Member'}${member.supporter?' ★':''} · ${member.role||'member'} · ${member.user_id}`);option.value=member.user_id;picker.append(option);
  }
  if([...picker.options].some(option=>option.value===old))picker.value=old;draw();
 }
 function draw(){
  clear();rightsBox.replaceChildren();checks=[];const member=selected(),admin=data.admins.find(a=>String(a.user_id)===picker.value);
  const editable=!!member&&data.enabled&&(!admin||admin.editable);title.value=admin?.title||'';
  save.disabled=!editable;tag.disabled=remove.disabled=!admin?.editable;title.disabled=!admin?.editable;
  for(const right of data.rights){const label=el('label',right.label+' '),checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.checked=!!admin?.rights[right.key];checkbox.disabled=!editable||!right.available;checkbox.onchange=clear;label.append(checkbox);rightsBox.append(label);checks.push({right,checkbox});}
  if(admin&&!admin.editable)notice.textContent='This account is protected or Telegram does not allow the bot to edit it. Manage it in Telegram’s group settings.';
  else notice.textContent=data.enabled?'Select rights and review before applying. Save rights first, then set a title.':'Give this bot Add New Admins permission in a supergroup before using these controls.';
 }
 async function load(){
  refresh.disabled=true;save.disabled=tag.disabled=remove.disabled=true;clear();
  try{const result=await api('/api/staff/administrators');const recorded=(await api('/api/staff/members')).members;data=result;const map=new Map(recorded.map(member=>[member.user_id,member]));for(const admin of data.admins)map.set(admin.user_id,admin);members=[...map.values()];populate();}
  catch(error){data.enabled=false;notice.textContent=error.message;save.disabled=tag.disabled=remove.disabled=true;}
  finally{refresh.disabled=false;}
 }
 button.onclick=()=>{showTab('administrators');return load();};refresh.onclick=load;search.oninput=populate;picker.onchange=draw;title.oninput=clear;
 function review(action){
  const member=selected();if(!member)return;
  const rights=Object.fromEntries(checks.map(({right,checkbox})=>[right.key,checkbox.checked]));
  const payload={target_id:member.user_id,action,rights:action==='rights'?rights:{},title:title.value.trim()};
  const label=(member.username?'@'+member.username:member.name||member.display_name||'Member')+(member.supporter?' ★':'');
  confirmation.replaceChildren(el('h3',action==='remove'?'Remove administrator?':action==='title'?'Set administrator title?':'Save administrator rights?'),el('p',label+' · ID '+member.user_id));
  if(action==='remove')confirmation.append(el('p','This removes their admin rights but does not ban them. Saved bot command permissions will also be cleared.'));
  else if(action==='title')confirmation.append(el('p',payload.title?'Title: '+payload.title:'Clear the current custom title.'));
  else confirmation.append(el('p',checks.filter(item=>item.checkbox.checked).map(item=>item.right.label).join(' · ')||'No rights selected. Choose at least one, or use Remove administrator.'));
  const yes=el('button','Confirm'),no=el('button','Cancel');yes.type=no.type='button';no.onclick=clear;
  yes.onclick=async()=>{
   let outcome='';
   const controls=[picker,search,save,tag,remove,title,refresh,yes,no,...checks.map(item=>item.checkbox)];for(const control of controls)control.disabled=true;
   try{const result=await api('/api/staff/administrators/action',payload);toast(result.message);outcome=result.message;clear();await load();}
   catch(error){clear();outcome=error.message;}
   finally{refresh.disabled=false;search.disabled=picker.disabled=false;draw();notice.textContent=outcome;}
  };
  confirmation.append(yes,no);confirmation.hidden=false;
 }
 save.onclick=()=>review('rights');tag.onclick=()=>review('title');remove.onclick=()=>review('remove');
 return {panels:[panel],buttons:[button]};
}
