export function setup({api,el,toast,tabs,section,showTab}) {
 const button=el('button','Activity'),panel=el('div','');button.type='button';button.dataset.walletView='member-activity';panel.hidden=true;panel.className='wallet-tool member-activity-tool';tabs.append(button);section.append(panel);
 const search=document.createElement('input'),picker=document.createElement('select'),category=document.createElement('select'),status=el('p',''),summary=el('div',''),records=el('div',''),more=el('button','Load more records'),refresh=el('button','Refresh');
 search.type='search';search.placeholder='Search name, @username or ID';search.setAttribute('aria-label','Search members');picker.setAttribute('aria-label','Member activity');category.setAttribute('aria-label','Activity category');
 for(const [key,label]of [['coins','Coin records'],['claims','Daily claims'],['referrals','Invited members'],['messages','Accepted messages by day']]){const option=el('option',label);option.value=key;category.append(option);}
 records.dataset.compactList='activity';more.type=refresh.type='button';more.hidden=true;more.textContent='Load older records';
 const suggestions=el('div',''),memberHint=el('p','');suggestions.className='member-suggestions';suggestions.hidden=true;memberHint.setAttribute('role','status');
 panel.append(el('h2','Member activity'),el('p','Review saved earnings, grants, deductions, claims and referrals, one record at a time.'),search,suggestions,memberHint,picker,category,refresh,status,summary,records,more);
 let members=[],cursor=null,generation=0,busy=false;
 const format=n=>Number(n).toLocaleString();
 const date=seconds=>new Date(Number(seconds)*1000).toLocaleString();
 const label=member=>`${member.username?'@'+member.username:member.display_name}${member.supporter?' ★':''} · ${member.user_id}`;
 function populate(){const old=picker.value,term=search.value.trim().toLowerCase().replace(/^@/,'');const matches=members.filter(member=>`${member.display_name} ${member.username||''} ${member.user_id}`.toLowerCase().includes(term));picker.replaceChildren();const empty=el('option',matches.length?'Choose a member':members.length?'No matching members':'No recorded members yet');empty.value='';picker.append(empty);for(const member of matches){const option=el('option',label(member));option.value=String(member.user_id);picker.append(option);}if([...picker.options].some(option=>option.value===old))picker.value=old;if(picker.value!==old)clear();
  memberHint.textContent=!members.length?'No recorded members yet. Members need to send a normal group message so the bot can record them.':!matches.length?'No matching members. Try another name or clear your search.':`${matches.length} recorded member${matches.length===1?'':'s'}${matches.length>8?' · All matches are available in Choose a member.':'.'}`;
  suggestions.replaceChildren();suggestions.hidden=!search.value.trim()||!matches.length;for(const member of matches.slice(0,8)){const choice=el('button',label(member));choice.type='button';choice.onclick=()=>{picker.value=String(member.user_id);suggestions.hidden=true;load();};suggestions.append(choice);}
 }
 function clear(){generation++;cursor=null;busy=false;more.hidden=true;records.replaceChildren();summary.replaceChildren();status.textContent='';}
 function row(record,kind){const card=el('article','');card.className='activity-record';
  if(kind==='coins'){const value=(record.amount>0?'+':'')+format(record.amount)+' coins';card.append(el('h3',record.label),el('strong',value),el('p','Source / actor: '+record.source+(record.actor_supporter?' ★':'')),el('small',date(record.created_at)+' · Record #'+record.id));}
  else if(kind==='claims')card.append(el('h3','Daily claim'),el('p',record.claimed_on+' · UTC day'),el('small','Coin earnings and bonuses are listed separately under Coin records.'));
  else if(kind==='referrals')card.append(el('h3',(record.username?'@'+record.username:record.referee_name)+(record.supporter?' ★':'')),el('p','Member ID: '+record.referee_id),el('p','Invited: '+date(record.created_at)),el('p',record.qualified_at?'Confirmed: '+date(record.qualified_at):'Pending requirements'));
  else card.append(el('h3',record.activity_date+' · UTC day'),el('p',format(record.message_count)+' accepted messages'),el('small','Daily total, not an individual message log.'));
  records.append(card);
 }
 async function load(append=false){const target=picker.value;if(!target){clear();return;}const kind=category.value;if(!append)clear();if(busy)return;const version=generation;busy=true;more.disabled=true;status.textContent='Loading records…';
  try{const data=await api('/api/staff/member-activity',{target_id:Number(target),kind,...(append&&cursor!==null?{before:String(cursor)}:{})});if(version!==generation||picker.value!==target||category.value!==kind)return;
   if(!append){const member=data.member,s=data.summary;summary.append(el('h3',(member.username?'@'+member.username:member.display_name)+(member.supporter?' ★':'')),el('p',`Balance: ${format(member.points)} coins · Recorded gains: ${format(s.earned)} · Recorded deductions: ${format(s.spent)}`),el('p',`${format(s.claims)} claim days · ${format(member.message_count)} accepted messages · ${format(member.games_played)} games · ${format(s.invited)} invited / ${format(s.confirmed)} confirmed`),el('p',data.note));if(s.unexplained_balance_difference!==0)summary.append(el('p','Current balance differs from the saved coin-record total by '+format(s.unexplained_balance_difference)+' coins. Older or removed records may explain this; it is not proof of abuse.'));const known=members.find(m=>String(m.user_id)===target);if(known)known.supporter=member.supporter;}
   for(const record of data.records)row(record,kind);cursor=data.next;more.hidden=cursor===null;status.textContent=records.children.length?records.children.length+' records loaded. Use Previous / Next to browse.':'No saved records in this category.';
  }catch(error){if(version===generation){status.textContent=error.message;toast(error.message);}}finally{if(version===generation){busy=false;more.disabled=false;}}
 }
 search.oninput=populate;picker.onchange=()=>load();category.onchange=()=>load();more.onclick=()=>load(true);refresh.onclick=()=>load();
 button.onclick=async()=>{showTab('member-activity');clear();const version=generation;try{members=(await api('/api/staff/members')).members;if(version!==generation)return;populate();if(picker.value)await load();else status.textContent='Choose a recorded member. Missing members need to send a group message first.';}catch(error){status.textContent=error.message;}};
 return {panels:[panel],buttons:[button]};
}
