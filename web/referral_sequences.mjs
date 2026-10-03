// The server supplies only referral records for the developer's selected group.
export function referralGraph(records) {
  const people = new Map(), children = new Map(), parent = new Map();
  for (const r of records) {
    const from = r.referrer_id, to = r.referee_id;
    if (!people.has(from)) people.set(from, {id:from, name:(r.referrer_name || `Member ${from}`)+(r.referrer_supporter?' ★':'')});
    people.set(to, {id:to, name:(r.invited_username ? '@'+r.invited_username : r.invited_name || r.referee_name || `Member ${to}`)+(r.supporter?' ★':'')});
    if (!children.has(from)) children.set(from, []);
    children.get(from).push(r);
    parent.set(to, r);
  }
  for (const entries of children.values()) entries.sort((a,b)=>a.created_at-b.created_at || a.referee_id-b.referee_id);
  function ancestors(id) {
    const links=[], seen=new Set([id]); let current=id;
    while(parent.has(current)) {
      const link=parent.get(current);links.unshift(link);
      if(seen.has(link.referrer_id))return {links,cycle:true};
      seen.add(link.referrer_id);current=link.referrer_id;
    }
    return {links,cycle:false};
  }
  return {people,children,parent,ancestors,roots:[...people.keys()].filter(id=>!parent.has(id))};
}

export function renderReferralSequences(records) {
  const graph=referralGraph(records);
  const make=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
  const panel=make('details','');panel.className='referral-sequences';
  panel.append(make('summary','View referral sequences'));
  panel.append(make('p','Follow inviter → invited member → their invited friends. Dates are UTC. A chain is evidence of invitations, not proof of multiple accounts.'));
  if(!records.length){panel.append(make('p','No referral sequences recorded yet.'));return panel;}
  const select=document.createElement('select');select.setAttribute('aria-label','Choose a member to trace');
  select.append(make('option','All referral chains'));select.firstChild.value='';
  for(const person of [...graph.people.values()].sort((a,b)=>a.name.localeCompare(b.name))){const option=make('option',person.name+' · ID '+person.id);option.value=person.id;select.append(option);}
  panel.append(select);const result=make('div','');panel.append(result);
  const label=id=>{const person=graph.people.get(id);return (person?.name||'Member')+' · ID '+id;};
  const date=stamp=>stamp?new Date(stamp*1000).toISOString().replace('T',' ').slice(0,16)+' UTC':'Date unavailable';
  function drawTree(id,path,covered,depth=0,edge=null){
    covered.add(id);const node=make('details','');node.open=depth<2;
    node.append(make('summary',label(id)+' · '+(graph.children.get(id)||[]).length+' invited'));
    if(edge)node.append(make('p',`Joined: ${date(edge.created_at)} · ${edge.qualified_at?'Confirmed: '+date(edge.qualified_at):'Pending confirmation'} · ${edge.claims||0} claims / ${edge.messages||0} accepted messages since joining`));
    if(path.has(id)){node.append(make('p','Repeated account in this chain — review the recorded cycle.'));return node;}
    if(depth>=30){node.append(make('p','Further levels are available by selecting this member above.'));return node;}
    const next=new Set(path);next.add(id);
    for(const child of graph.children.get(id)||[])node.append(drawTree(child.referee_id,next,covered,depth+1,child));
    return node;
  }
  function render(){result.replaceChildren();const covered=new Set();
    if(select.value){const id=Number(select.value), trail=graph.ancestors(id);const chain=trail.links.length?[trail.links[0].referrer_id,...trail.links.map(r=>r.referee_id)]:[id];result.append(make('h3','Invitation path'),make('p',chain.map(label).join(' → ')));if(trail.cycle)result.append(make('p','A cycle appears in the recorded referrals. Review manually.'));result.append(make('h3','Invitations below this member'),drawTree(id,new Set(),covered));return;}
    for(const root of graph.roots)result.append(drawTree(root,new Set(),covered));
    // Include isolated cycles rather than silently omitting records with no root.
    for(const id of graph.people.keys())if(!covered.has(id))result.append(drawTree(id,new Set(),covered));
  }
  select.onchange=render;render();return panel;
}
