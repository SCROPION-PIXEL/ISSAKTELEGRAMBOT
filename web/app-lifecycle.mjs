// Browser and Telegram lifecycle events do not always arrive together.
export function startLifecycle(tg){
 let paused=false,hidden=false,last=Date.now(),lastResume=0,disposed=false;
 const visible=()=>!hidden&&!document.hidden&&tg?.isActive!==false;
 function pause(){hidden=true;if(paused)return;paused=true;window.dispatchEvent(new Event('gc-app-pause'));}
 function resume(force=false){if(disposed||!visible())return;const now=Date.now();if(!paused&&!force)return;if(!paused&&now-lastResume<750)return;paused=false;lastResume=now;window.dispatchEvent(new Event('gc-app-resume'));}
 function activated(){hidden=false;resume(true);}
 function visibility(){if(document.hidden)pause();else activated();}
 function focus(){if(!document.hidden){hidden=false;resume();}}
 const bindings=[[document,'visibilitychange',visibility],[document,'freeze',pause],[document,'resume',activated],[window,'pagehide',pause],[window,'pageshow',activated],[window,'focus',focus],[window,'online',activated]];
 for(const [target,event,handler]of bindings)target.addEventListener(event,handler);
 try{tg?.onEvent?.('deactivated',pause);tg?.onEvent?.('activated',activated);}catch{/* Older Telegram clients use browser events. */}
 const heartbeat=setInterval(()=>{const now=Date.now(),gap=now-last;last=now;if(gap>15000&&!document.hidden){hidden=false;resume(true);}},3000);
 return ()=>{disposed=true;clearInterval(heartbeat);for(const [target,event,handler]of bindings)target.removeEventListener(event,handler);try{tg?.offEvent?.('deactivated',pause);tg?.offEvent?.('activated',activated);}catch{}};
}

export const isReadRequest=path=>['/api/groups','/api/dashboard','/api/staff','/api/ranking/photo','/api/staff/members','/api/staff/member-info','/api/staff/member-activity','/api/staff/access','/api/staff/administrators','/api/staff/media','/api/staff/visibility','/api/developer/account-review','/api/developer/restrictions','/api/games/staff/reserve/view','/api/games/overview','/api/games/crypto/chart','/api/games/staff/catalogue','/api/games/custom/list','/api/games/staff/custom/list'].includes(path);
