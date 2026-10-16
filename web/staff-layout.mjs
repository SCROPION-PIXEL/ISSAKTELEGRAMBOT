export function setup({el,tabs,section,overview,buttons}) {
 tabs.hidden=true;
 const toolbar=el('div','');toolbar.className='staff-tool-picker';const label=el('label','Open a tool'),picker=document.createElement('select'),home=el('button','← Tools');home.type='button';picker.setAttribute('aria-label','Choose a staff tool');label.append(picker);toolbar.append(home,label);tabs.after(toolbar);
 const map=new Map(buttons.map(([button,key])=>[key,button]));
 const titles={overview:'Tools home',commands:'My Commands',access:'Admin access & benefits'};
 const categories=[['Members',['member-info','member-activity','actions','referral-audit','account-review','administrators']],['Coins',['grant','setbal']],['Group controls',['media','visibility','access','restrictions']],['Games',['daily-games','custom-events','game-reserve']],['Commands',['commands']]];
 const option=el('option','Tools home');option.value='overview';picker.append(option);
 for(const [title,keys]of categories){const group=el('optgroup','');group.label=title;for(const key of keys){const button=map.get(key);if(!button)continue;const option=el('option',titles[key]||button.textContent);option.value=key;group.append(option);}if(group.children.length)picker.append(group);}
 picker.onchange=()=>map.get(picker.value)?.click();home.onclick=()=>map.get('overview')?.click();
 const grid=el('div','');grid.className='staff-tool-grid';overview.prepend(el('p','Choose a tool. Only the selected tool opens below.'),grid);
 const descriptions={'member-info':'Find a member and moderation actions','member-activity':'Review coins, claims and invites',actions:'Warn, mute or ban a member',commands:'Find and copy your commands',access:'Manage admin command access',grant:'Add coins to a member',setbal:'Replace a member’s balance','referral-audit':'Review who invited whom','account-review':'Review account evidence',administrators:'Manage Telegram admin rights',media:'Stickers, emoji and GIFs',visibility:'Show or hide menu commands',restrictions:'Developer group policies'};
 const categoryPicker=document.createElement('select');categoryPicker.setAttribute('aria-label','Tool category');overview.insertBefore(categoryPicker,grid);
 for(const [title,keys]of categories)if(keys.some(key=>map.has(key))){const option=el('option',title);option.value=title;categoryPicker.append(option);}
 function tiles(){grid.replaceChildren();const category=categories.find(([title])=>title===categoryPicker.value);for(const key of category?.[1]||[]){const original=map.get(key);if(!original)continue;const button=el('button','');button.type='button';button.className='staff-tool-tile';button.append(el('b',titles[key]||original.textContent),el('small',descriptions[key]||'Open tool'));button.onclick=()=>original.click();grid.append(button);}}
 categoryPicker.onchange=tiles;tiles();
 // Keep the merchant's peer-to-peer link available without filling the home page.
 for(const link of [...tabs.querySelectorAll('a')])toolbar.append(link);
 return {select(key){picker.value=key;home.hidden=key==='overview';}};
}
