// Hide rows in place so checkboxes, handlers and confirmations retain their state.
export function paginate({container,el,search=null,pageSize=5,label='records'}) {
 let page=0;
 const bar=el('div','');bar.className='compact-pager';
 const previous=el('button','Previous'),next=el('button','Next'),status=el('span','');previous.type=next.type='button';bar.append(previous,status,next);container.after(bar);
 function draw(){const term=(search?.value||'').trim().toLowerCase();const all=[...container.children],matched=all.filter(row=>(row.dataset.search||row.textContent||'').toLowerCase().includes(term));const pages=Math.max(1,Math.ceil(matched.length/pageSize));page=Math.min(page,pages-1);const visible=new Set(matched.slice(page*pageSize,(page+1)*pageSize));for(const row of all)row.hidden=!visible.has(row);previous.disabled=page===0;next.disabled=page>=pages-1;status.textContent=matched.length?`${page+1} / ${pages} · ${matched.length} ${label}`:'No matching '+label;bar.hidden=all.length===0;}
 previous.onclick=()=>{page=Math.max(0,page-1);draw();};next.onclick=()=>{page++;draw();};const onSearch=()=>{page=0;draw();};search?.addEventListener('input',onSearch);
 const observer=new MutationObserver(()=>{page=0;draw();});observer.observe(container,{childList:true});draw();
 return {draw,reset:()=>{page=0;draw();},disconnect:()=>{observer.disconnect();search?.removeEventListener('input',onSearch);},bar};
}

export function watchLists({section,el}) {
 const controllers=new Map();
 function scan(){for(const [container,controller]of controllers)if(!section.contains(container)){controller.disconnect();controllers.delete(container);}for(const container of section.querySelectorAll('[data-compact-list]'))if(!controllers.has(container)){const search=container.dataset.searchKey?section.querySelector(`[data-search-list="${container.dataset.searchKey}"]`):null;controllers.set(container,paginate({container,el,search,pageSize:container.dataset.compactList==='activity'?2:4,label:container.dataset.compactList==='permissions'?'permissions':'records'}));}}
 const observer=new MutationObserver(scan);observer.observe(section,{childList:true,subtree:true});scan();
 return ()=>{observer.disconnect();controllers.forEach(controller=>controller.disconnect());};
}

export function foldSections(container,el){
 const children=[...container.children];let current=null;
 for(const child of children){if(child.tagName==='H3'){const details=el('details','');details.className='compact-setting-group';details.append(el('summary',child.textContent));container.insertBefore(details,child);child.remove();current=details;}else if(current)current.append(child);}
}
