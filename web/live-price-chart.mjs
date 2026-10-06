// Public trade ticks are display-only. Prediction entry/settlement stay on the server.
export function mount({container,priceNode,asset,history,initialPrice,duration,active}){
 const canvas=document.createElement('canvas'),badge=document.createElement('small'),tools=document.createElement('div'),tip=document.createElement('small');
 canvas.className='live-price-canvas';canvas.setAttribute('role','img');canvas.setAttribute('aria-label',asset+' live interactive price chart');canvas.tabIndex=0;badge.className='live-feed-status';tools.className='live-chart-tools';tip.className='live-chart-tip';tip.textContent='Drag to explore · pinch or use + / − to zoom';
 const controls=[];for(const [label,title]of [['−','Zoom out'],['+','Zoom in'],['Live','Return to live chart']]){const button=document.createElement('button');button.type='button';button.textContent=label;button.setAttribute('aria-label',title);tools.append(button);controls.push(button);}container.append(badge,canvas,tools,tip);
 let points=history.filter(p=>Number.isFinite(p.price)&&p.price>0).map(p=>({...p})),price=Number(initialPrice),latest=points.at(-1)?.time||Date.now()/1000;
 const baseSpan=duration===86400?86400:duration===3600?7200:duration===900?3600:900;
 let span=baseSpan,end=latest+span*.06,following=true,disposed=false,frame=0,socket=null,retry=null,attempt=0,lastTick=0,lastMessage=0,sequence=-1,pointer=null,dragging=false;
 const touches=new Map();let pinch=null,width=300,height=190;
 const money=n=>n.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
 function request(){if(!frame&&!disposed)frame=requestAnimationFrame(draw);}
 function live(){following=true;span=baseSpan;end=latest+span*.06;pointer=null;request();}
 function zoom(factor){span=Math.max(60,Math.min(172800,span*factor));if(following)end=latest+span*.06;request();}
 controls[0].onclick=()=>zoom(1.5);controls[1].onclick=()=>zoom(1/1.5);controls[2].onclick=live;
 function draw(){frame=0;if(disposed)return;const context=canvas.getContext('2d');if(!context)return;const ratio=Math.min(devicePixelRatio||1,3);width=canvas.clientWidth||300;height=190;canvas.width=width*ratio;canvas.height=height*ratio;context.scale(ratio,ratio);const right=width-68,bottom=height-26,start=end-span,visible=points.filter(p=>p.time>=start&&p.time<=end);
  if(!visible.length){context.fillStyle='#aaa3b4';context.fillText('No price history in this range — tap Live',12,90);return;}
  let min=Math.min(...visible.map(p=>p.price)),max=Math.max(...visible.map(p=>p.price));const pad=(max-min)*.15||Math.max(price*.0005,.01);min-=pad;max+=pad;const x=t=>8+(t-start)/span*(right-8),y=p=>8+(max-p)/(max-min)*(bottom-16);
  context.font='10px system-ui';context.strokeStyle='#ffffff12';context.fillStyle='#8d8796';context.lineWidth=1;
  for(let i=0;i<4;i++){const level=min+(max-min)*i/3,yy=y(level);context.beginPath();context.moveTo(8,yy);context.lineTo(right,yy);context.stroke();context.fillText(money(level),right+5,yy+3);}
  for(let i=0;i<4;i++){const t=start+span*i/3,xx=x(t);context.beginPath();context.moveTo(xx,8);context.lineTo(xx,bottom);context.stroke();const text=new Date(t*1000).toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});context.fillText(text,Math.max(0,Math.min(right-36,xx-18)),height-7);}
  context.beginPath();visible.forEach((p,i)=>{const xx=x(p.time),yy=y(p.price);i?context.lineTo(xx,yy):context.moveTo(xx,yy);});context.strokeStyle='#bda2ff';context.lineWidth=2;context.stroke();const last=visible.at(-1);
  if(following){const yy=y(last.price);context.setLineDash([3,3]);context.beginPath();context.moveTo(8,yy);context.lineTo(right,yy);context.strokeStyle='#bda2ff66';context.lineWidth=1;context.stroke();context.setLineDash([]);context.fillStyle='#d1baff';context.beginPath();context.arc(x(last.time),yy,3,0,Math.PI*2);context.fill();}
  if(pointer&&!dragging){const t=start+(pointer.x-8)/(right-8)*span,nearest=visible.reduce((a,p)=>Math.abs(p.time-t)<Math.abs(a.time-t)?p:a);const xx=x(nearest.time),yy=y(nearest.price);context.strokeStyle='#ffffff77';context.setLineDash([3,3]);context.beginPath();context.moveTo(xx,8);context.lineTo(xx,bottom);context.moveTo(8,yy);context.lineTo(right,yy);context.stroke();context.setLineDash([]);tip.textContent=money(nearest.price)+' USD · '+new Date(nearest.time*1000).toLocaleString();}
 }
 function position(event){const box=canvas.getBoundingClientRect();return {x:event.clientX-box.left,y:event.clientY-box.top};}
 canvas.onpointerdown=event=>{canvas.setPointerCapture(event.pointerId);const p=position(event);touches.set(event.pointerId,p);pointer=p;dragging=true;if(touches.size===2){const [a,b]=[...touches.values()];pinch={distance:Math.hypot(a.x-b.x,a.y-b.y),span};}request();};
 canvas.onpointermove=event=>{const p=position(event),old=touches.get(event.pointerId);pointer=p;if(old){touches.set(event.pointerId,p);following=false;if(touches.size===2&&pinch){const [a,b]=[...touches.values()];span=Math.max(60,Math.min(172800,pinch.span*pinch.distance/Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))));}else end-=(p.x-old.x)/Math.max(1,width-76)*span;}request();};
 function release(event){touches.delete(event.pointerId);pinch=null;dragging=touches.size>0;request();}canvas.onpointerup=canvas.onpointercancel=release;canvas.onpointerleave=()=>{if(!dragging){pointer=null;tip.textContent='Drag to explore · pinch or use + / − to zoom';request();}};canvas.ondblclick=live;
 const wheel=event=>{event.preventDefault();zoom(event.deltaY>0?1.15:1/1.15);};canvas.addEventListener('wheel',wheel,{passive:false});canvas.onkeydown=event=>{if(['+','=','-','ArrowLeft','ArrowRight','Home'].includes(event.key)){event.preventDefault();if(event.key==='Home')live();else if(event.key==='-'||event.key==='+'||event.key==='=')zoom(event.key==='-'?1.5:1/1.5);else{following=false;end+=(event.key==='ArrowLeft'?-1:1)*span*.15;request();}}};
 const resize=new ResizeObserver(request);resize.observe(container);
 function close(){clearTimeout(retry);retry=null;if(socket){const old=socket;socket=null;old.onclose=old.onmessage=old.onopen=old.onerror=null;old.close();}}
 function connect(){if(disposed||!active()||document.hidden||socket)return;badge.textContent='Connecting to live feed…';let ws;try{ws=new WebSocket('wss://ws-feed.exchange.coinbase.com');}catch{schedule();return;}socket=ws;lastMessage=Date.now();sequence=-1;
  ws.onopen=()=>{if(socket!==ws)return;badge.textContent='Connected · waiting for trade…';badge.dataset.state='waiting';ws.send(JSON.stringify({type:'subscribe',product_ids:[asset+'-USD'],channels:['ticker','heartbeat']}));};
  ws.onmessage=event=>{if(disposed||socket!==ws)return;let tick;try{tick=JSON.parse(event.data);}catch{return;}if(tick.type==='error'){close();schedule();return;}if(tick.product_id!==asset+'-USD')return;lastMessage=Date.now();if(tick.type!=='ticker')return;const value=Number(tick.price),time=Date.parse(tick.time)/1000,seq=Number(tick.sequence);if(!Number.isFinite(value)||value<=0||!Number.isFinite(time)||Date.now()/1000-time>90||time>Date.now()/1000+10||time<lastTick||(Number.isFinite(seq)&&seq<=sequence))return;
   sequence=Number.isFinite(seq)?seq:sequence;lastTick=time;attempt=0;const previous=price;price=value;priceNode.textContent='$'+money(price);priceNode.classList.toggle('tick-up',price>previous);priceNode.classList.toggle('tick-down',price<previous);badge.textContent='● Live · '+new Date(time*1000).toLocaleTimeString();badge.dataset.state='live';latest=Math.max(latest,time);
   // Keep one point per second, updating it on EVERY received trade tick.
   const second=Math.floor(time),last=points.at(-1);if(last&&Math.floor(last.time)===second)last.price=value;else points.push({time:second,price:value});if(points.length>2000)points.splice(0,points.length-2000);if(following)end=latest+span*.06;request();
  };ws.onclose=()=>{if(socket===ws){socket=null;schedule();}};ws.onerror=()=>{if(socket===ws)ws.close();};
 }
 function schedule(){if(disposed||!active()||document.hidden)return;badge.dataset.state='offline';badge.textContent='Feed disconnected · reconnecting…';clearTimeout(retry);retry=setTimeout(connect,Math.min(30000,1000*2**Math.min(attempt++,5)));}
 function visibility(){if(active()&&!document.hidden)connect();else{close();badge.textContent='Live feed paused';badge.dataset.state='paused';}}
 const observer=new MutationObserver(visibility);observer.observe(document.querySelector('#games')||container,{attributes:true,attributeFilter:['hidden']});document.addEventListener('visibilitychange',visibility);
 const health=setInterval(()=>{if(!active()||document.hidden){close();return;}if(socket&&Date.now()-lastMessage>15000){close();schedule();}else if(lastTick&&Date.now()/1000-lastTick>30){badge.textContent='Waiting for a new trade · last '+new Date(lastTick*1000).toLocaleTimeString();badge.dataset.state='waiting';}},3000);
 request();visibility();
 return ()=>{disposed=true;close();clearInterval(health);cancelAnimationFrame(frame);resize.disconnect();observer.disconnect();document.removeEventListener('visibilitychange',visibility);canvas.removeEventListener('wheel',wheel);};
}
