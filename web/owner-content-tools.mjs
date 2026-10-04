export function setup({api,el,tabs,section,showTab,toast}) {
 const panels=[],buttons=[];
 function view(key,title){const button=el('button',title);button.type='button';button.dataset.walletView=key;const panel=el('div','');panel.className='owner-content-tools';panel.hidden=true;tabs.append(button);section.append(panel);buttons.push(button);panels.push(panel);return {button,panel};}
 function review(panel,text,run){
  panel.querySelectorAll('[data-content-confirmation]').forEach(node=>node.remove());
  const card=el('article','');card.dataset.contentConfirmation='true';card.append(el('h3','Confirm change'),el('p',text));
  const yes=el('button','Confirm'),no=el('button','Cancel'),status=el('p','');yes.type=no.type='button';
  no.onclick=()=>card.remove();yes.onclick=async()=>{yes.disabled=no.disabled=true;try{await run();card.remove();}catch(error){status.textContent=error.message;yes.hidden=true;no.disabled=false;no.textContent='Close';}};
  card.append(yes,no,status);panel.append(card);
 }
 const media=view('media','Stickers & Media');
 media.panel.append(el('h2','Stickers, emoji & GIFs'),el('p','Block all messages of a media type, or manage specific sticker packs and emoji. These blocks apply to members and admins. The bot needs Delete Messages permission. Allowing a type does not remove specific blocks or disable spam protection.'));
 const mediaStatus=el('p',''),switches=el('div',''),list=el('div','');list.dataset.compactList='true';media.panel.append(mediaStatus,switches);
 const form=el('form',''),kind=document.createElement('select'),value=document.createElement('input');
 for(const [key,label]of [['pack','Sticker pack name / link'],['unicode_emoji','Ordinary emoji'],['custom_emoji','Telegram custom emoji ID']]){const option=el('option',label);option.value=key;kind.append(option);}
 kind.setAttribute('aria-label','Individual media rule type');value.required=true;value.maxLength=256;value.placeholder='Sticker pack name, emoji or custom emoji ID';value.setAttribute('aria-label','Item to block');
 const add=el('button','Review block');add.type='submit';form.append(kind,value,add);media.panel.append(el('h3','Block a specific item'),form,el('h3','Currently blocked items'),list);
 async function loadMedia(){
  try{const data=await api('/api/staff/media');switches.replaceChildren();list.replaceChildren();
   for(const [key,label]of [['stickers','Stickers'],['emoji','Emoji (including emoji within text)'],['gifs','GIFs']]){
    const row=el('label','Block all '+label+' '),checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.checked=data.categories[key];
    checkbox.onchange=()=>{const blocked=checkbox.checked;checkbox.checked=!blocked;review(media.panel,`${blocked?'Block':'Allow'} ${label} in this group? ${key==='emoji'&&blocked?'Messages containing emoji will be deleted, including their other text.':''}`,async()=>{const result=await api('/api/staff/media/action',{kind:key,blocked});toast(result.message);await loadMedia();});};row.append(checkbox);switches.append(row);
   }
   for(const rule of data.individual){const row=el('article','');row.append(el('b',rule.kind.replaceAll('_',' ')+' · '+rule.value));const unblock=el('button','Unblock');unblock.type='button';unblock.onclick=()=>review(media.panel,'Unblock '+rule.value+'? A block-all switch may still prevent this item.',async()=>{const result=await api('/api/staff/media/action',{kind:rule.kind,value:rule.value,blocked:false});toast(result.message);await loadMedia();});row.append(unblock);list.append(row);}
   if(!data.individual.length)list.append(el('p','No individual sticker packs or emoji are blocked.'));mediaStatus.textContent='';
  }catch(error){mediaStatus.textContent=error.message;throw error;}
 }
 form.onsubmit=event=>{event.preventDefault();const payload={kind:kind.value,value:value.value.trim(),blocked:true};if(!payload.value)return;review(media.panel,'Block '+payload.value+' in this group?',async()=>{const result=await api('/api/staff/media/action',payload);value.value='';toast(result.message);await loadMedia();});};
 media.button.onclick=()=>{showTab('media');loadMedia().catch(()=>{});};
 const visibility=view('visibility','Commands');
 visibility.panel.append(el('h2','Command visibility'),el('p','Show or hide slash commands in member and admin menus. Hiding a command does not disable it or change anyone’s permissions. Owner and developer management access remains available. Group overrides take priority over all-group settings.'));
 const scope=document.createElement('select'),search=document.createElement('input'),commandList=el('div',''),visibilityStatus=el('p','');scope.setAttribute('aria-label','Command visibility scope');search.type='search';search.placeholder='Find a command';search.setAttribute('aria-label','Search visible commands');visibility.panel.append(visibilityStatus,scope,search,commandList);
 commandList.dataset.compactList='true';let scopes=[];
 function drawCommands(){commandList.replaceChildren();const selected=scopes.find(item=>item.key===scope.value),term=search.value.trim().toLowerCase().replace(/^\//,'');
  for(const command of selected?.commands||[])if((command.name+' '+command.description).toLowerCase().includes(term)){
   const row=el('label',''),description=el('span','');description.append(el('b','/'+command.name),el('small',command.description));const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.checked=command.enabled;
   checkbox.onchange=()=>{const enabled=checkbox.checked;checkbox.checked=!enabled;review(visibility.panel,`${enabled?'Show':'Hide'} /${command.name} for ${selected.label}?`,async()=>{const result=await api('/api/staff/visibility/action',{scope:selected.key,command:command.name,enabled});toast(result.message);await loadVisibility();visibilityStatus.textContent=result.message;});};row.append(description,checkbox);commandList.append(row);
  }
 }
 async function loadVisibility(){try{const old=scope.value;scopes=(await api('/api/staff/visibility')).scopes;scope.replaceChildren();for(const item of scopes){const option=el('option',item.label);option.value=item.key;scope.append(option);}if(scopes.some(item=>item.key===old))scope.value=old;drawCommands();visibilityStatus.textContent='';}catch(error){visibilityStatus.textContent=error.message;throw error;}}
 scope.onchange=drawCommands;search.oninput=drawCommands;visibility.button.onclick=()=>{showTab('visibility');loadVisibility().catch(()=>{});};
 return {panels,buttons};
}
