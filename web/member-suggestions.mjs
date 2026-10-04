// Suggestions only select a target. Existing handlers and server permissions remain authoritative.
export function setup({section,api,el,referrals=[]}){
 const cleanups=[];let roster=null;
 const getMembers=()=>roster||(roster=api('/api/staff/members').then(data=>data.members).catch(error=>{roster=null;throw error;}));
 function attach(input,{picker=null,source=null,filter=false}={}){
  const box=el('div',''),hint=el('small','');box.className='member-suggestions';box.hidden=true;hint.hidden=true;hint.setAttribute('role','status');input.after(box,hint);let version=0;
  async function draw(){const current=++version;if(!input.value.trim()){box.hidden=true;hint.hidden=true;return;}const term=input.value.trim().toLowerCase().replace(/^@/,'');
   try{const rows=picker?[...picker.options].filter(o=>o.value).map(o=>({id:o.value,label:o.textContent})):source?source(): (await getMembers()).map(m=>({id:String(m.user_id),label:`${m.username?'@'+m.username:m.display_name}${m.supporter?' ★':''} · ${m.user_id}`,search:`${m.display_name} ${m.username||''} ${m.user_id}`}));if(version!==current)return;
    const matches=rows.filter(row=>(row.search||row.label).toLowerCase().includes(term));box.replaceChildren();box.hidden=!matches.length;hint.hidden=false;hint.textContent=matches.length?`${matches.length} matching recorded member${matches.length===1?'':'s'}${matches.length>8?' · Refine your search to see more.':'.'}`:rows.length?'No matching members. Try another name or clear your search.':'No recorded members yet. Ask members to send a normal group message first.';
    for(const row of matches.slice(0,8)){const button=el('button',row.label);button.type='button';button.onclick=()=>{version++;if(picker){picker.value=row.id;picker.dispatchEvent(new Event('change',{bubbles:true}));}else{input.value=filter?(row.query||row.label.split(' · ')[0]):row.id;input.dispatchEvent(new Event('input',{bubbles:true}));}box.hidden=true;hint.hidden=true;};box.append(button);}
   }catch(error){if(version===current){box.hidden=true;hint.hidden=false;hint.textContent=error.message;}}
  }
  input.addEventListener('input',draw);input.addEventListener('focus',draw);let observer;if(picker){observer=new MutationObserver(()=>{if(document.activeElement===input)draw();});observer.observe(picker,{childList:true});}
  cleanups.push(()=>{version++;input.removeEventListener('input',draw);input.removeEventListener('focus',draw);observer?.disconnect();});
 }
 for(const panel of section.querySelectorAll('.wallet-tool,.administrator-tools')){
  if(panel.classList.contains('member-activity-tool'))continue;
  const input=panel.querySelector('input[aria-label="Search members"],input[aria-label="Search members and administrators"]');const picker=panel.querySelector('select');if(input&&picker)attach(input,{picker});
 }
 for(const input of section.querySelectorAll('input[aria-label="Target member ID"],input[aria-label="Member to look up"]')){if(input.type==='number'){input.type='text';input.pattern='[0-9]+';input.placeholder='Search name, @username or member ID';}attach(input);}
 for(const picker of section.querySelectorAll('select[aria-label="Select an administrator"],select[aria-label="Choose a member to trace"]')){const input=document.createElement('input');input.type='search';const admin=picker.getAttribute('aria-label')==='Select an administrator';input.placeholder=admin?'Search an administrator':'Search a member to trace';input.setAttribute('aria-label',admin?'Search administrator accounts':'Search referral sequence members');picker.before(input);attach(input,{picker});}
 const referral=section.querySelector('input[aria-label="Search referral records"]');if(referral)attach(referral,{filter:true,source:()=>{const names=new Map();for(const row of referrals)for(const [id,name]of [[row.referrer_id,row.referrer_name],[row.referee_id,row.invited_username?'@'+row.invited_username:row.invited_name]])if(id)names.set(String(id),{id:String(id),label:`${name||'Member'} · ${id}`,query:String(id)});return [...names.values()];}});
 return ()=>cleanups.forEach(cleanup=>cleanup());
}
