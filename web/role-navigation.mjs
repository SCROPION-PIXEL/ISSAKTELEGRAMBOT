export function apply({data,document,el}) {
 const nav=document.querySelector('#nav'),app=document.querySelector('#app');
 const ownerOrDeveloper=Boolean(data.is_owner||data.is_developer);
 const activity=nav.querySelector('button[data-view="activity"]');
 if(activity){activity.hidden=ownerOrDeveloper||data.plan_features?.economy===false;
  if(activity.hidden&&!document.querySelector('#activity').hidden)nav.querySelector('button[data-view="profile"]').click();
 }
 document.querySelectorAll('[data-home-view="activity"]').forEach(node=>node.hidden=ownerOrDeveloper||data.plan_features?.economy===false);
 const referral=nav.querySelector('button[data-view="referrals"]');
 if(referral){referral.hidden=ownerOrDeveloper||data.plan_features?.economy===false;
  if(referral.hidden&&!document.querySelector('#referrals').hidden)nav.querySelector('button[data-view="profile"]').click();
 }
 document.querySelectorAll('[data-home-view="referrals"]').forEach(node=>node.hidden=ownerOrDeveloper||data.plan_features?.economy===false);
 let rent=nav.querySelector('button[data-view="rent-bot"]'),panel=document.querySelector('#rent-bot');
 if(!rent){rent=el('button','Rent Bot');rent.type='button';rent.dataset.view='rent-bot';nav.append(rent);}
 if(!panel){panel=el('section','');panel.id='rent-bot';panel.hidden=true;const card=el('article','');card.className='rent-bot-placeholder';card.append(el('small','BOT RENTAL'),el('h2','Rent Bot'),el('p','Renting is unavailable.'),el('small','No payment or rental request can be made here right now.'));panel.append(card);app.append(panel);}
 rent.hidden=Boolean(data.is_developer);
 if(rent.hidden&&!panel.hidden)nav.querySelector('button[data-view="profile"]').click();
}
