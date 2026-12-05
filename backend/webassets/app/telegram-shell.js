'use strict';
// First-party subset of Telegram's native WebView events. The bridge handles
// window chrome and opens Telegram links after a user action.
(function(root){
 const document=root.document,html=document.documentElement;
 if(html.dataset.telegramMini!=='true')return;
 let launchData='',suppliedLaunch=false,launchListener;
 let signedLaunch=Boolean(root.history.state?.uladimTelegramLaunch);
 function captureLaunch(){
  const fragment=new URLSearchParams(root.location.hash.slice(1));
  if(![...fragment.keys()].some(key=>key.startsWith('tgWebApp')))return;
  const envelopes=fragment.getAll('tgWebAppData');
  if(envelopes.length){
   suppliedLaunch=true;
   launchData=envelopes.length===1&&envelopes[0].length<=16384&&envelopes[0].includes('=')?envelopes[0]:'';
   signedLaunch ||= Boolean(launchData);
  }
  // Only a UI marker survives reload. The signed proof stays in memory until exchange.
  const state=signedLaunch?{...root.history.state,uladimTelegramLaunch:true}:root.history.state;
  root.history.replaceState(state,'',root.location.pathname+root.location.search);
  if(envelopes.length)launchListener?.();
 }
 captureLaunch();
 // Telegram may deliver a fresh envelope when reusing the current document.
 root.addEventListener('hashchange',captureLaunch);
 const proxy=root.TelegramWebviewProxy;
 const native=typeof proxy?.postEvent==='function';
 const framed=Boolean(root.parent&&root.parent!==root);
 const telegramWeb='https://web.telegram.org';
 function post(name,data={}){
  try{
   if(native)proxy.postEvent(name,JSON.stringify(data));
   else if(framed)root.parent.postMessage(JSON.stringify({eventType:name,eventData:data}),telegramWeb);
   else return false;
   return true;
  }catch{return false;}
 }
 const routes={
  app:'',pair:'?view=account&section=notifications',signup:'?action=signup',profile:'?view=account&section=profile',import:'?view=account&section=personal-import',
  statements:'?view=money&section=ledger&statementFallback=1',export:'?view=account&section=data-export',security:'?settings=security',deletion:'?settings=deletion'
 };
 function url(target,language){
  const destination=new URL('/app'+(Object.hasOwn(routes,target)?routes[target]:''),root.location.origin);
  if(['ru','en','uz-Latn'].includes(language))destination.searchParams.set('lang',language);
  return destination.href;
 }
 function open(target,language){
  const destination=url(target,language);
  if(!post('web_app_open_link',{url:destination,try_instant_view:false}))root.open(destination,'_blank','noopener,noreferrer');
 }
 function openBotInvite(invite){return post('web_app_open_tg_link',{path_full:invite.pathname+invite.search});}
 const sides=['top','right','bottom','left'];
 let safe={},content={},viewport=0,back;
 let restingHeight=0,layoutWidth,layoutAngle,keyboardWasOpen=false;
 const size=value=>typeof value==='number'&&Number.isFinite(value)?Math.max(0,Math.min(160,value)):0;
 function update(){
  for(const side of sides){
   html.style.setProperty('--telegram-'+side,Math.min(160,size(safe[side])+size(content[side]))+'px');
  }
  const visualViewport=root.visualViewport;
  const visual=visualViewport?.height||root.innerHeight;
  html.style.setProperty('--telegram-viewport-offset-top',Math.floor(Math.max(0,visualViewport?.offsetTop||0))+'px');
  const browserHeight=Math.min(root.innerHeight,visual);
  const height=Math.min(browserHeight,viewport||browserHeight);
  if(height>0)html.style.setProperty('--telegram-visible-height',Math.floor(height)+'px');
  const editing=Boolean(document.activeElement?.matches('input,textarea,[contenteditable=true]'));
  const angle=root.screen?.orientation?.angle??root.orientation;
  const geometryChanged=root.innerWidth!==layoutWidth||angle!==layoutAngle;
  const shrunk=restingHeight-browserHeight>110||root.innerHeight-visual>110;
  // Some WebViews shrink both browser viewports together. Keep the resting
  // height until the keyboard closes, and start fresh for a different layout.
  if(geometryChanged||browserHeight>restingHeight||(!editing&&!(keyboardWasOpen&&shrunk))){
   restingHeight=browserHeight;
   layoutWidth=root.innerWidth;
   layoutAngle=angle;
  }
  keyboardWasOpen=!geometryChanged&&shrunk&&(editing||keyboardWasOpen);
  html.dataset.telegramKeyboard=String(editing&&keyboardWasOpen);
 }
 function receive(name,data){
  if(typeof data==='string'){try{data=JSON.parse(data);}catch{return;}}
  if(name==='back_button_pressed'){back?.();return;}
  if(!data||typeof data!=='object')return;
  if(name==='safe_area_changed')safe=data;
  else if(name==='content_safe_area_changed')content=data;
  else if(name==='viewport_changed'&&typeof data.height==='number'&&Number.isFinite(data.height)&&data.height>=140&&data.height<=4096){
   viewport=data.height;
   if(data.is_state_stable===true)html.dataset.telegramViewport='stable';
  }else return;
  update();
 }
 if(framed){
  root.addEventListener('message',event=>{
   if(event.source!==root.parent||event.origin!==telegramWeb||typeof event.data!=='string')return;
   try{const message=JSON.parse(event.data);receive(message.eventType,message.eventData);}catch{}
  });
 }
 if(native){
  root.Telegram={WebView:{receiveEvent:receive}};
  root.TelegramGameProxy={receiveEvent:receive};
  root.TelegramGameProxy_receiveEvent=receive;
 }
 for(const event of ['resize','scroll'])root.visualViewport?.addEventListener(event,update,{passive:true});
 root.addEventListener('resize',update,{passive:true});
 document.addEventListener('focusin',update);
 document.addEventListener('focusout',()=>root.requestAnimationFrame(update));
 update();
 root.UladimTelegramShell={native,framed,url,open,openBotInvite,
  get signedLaunch(){return signedLaunch;},get suppliedLaunch(){return suppliedLaunch;},
  onLaunch(listener){launchListener=listener;},
  takeLaunchData(){const value=launchData;launchData='';return value;},close:()=>post('web_app_close'),start(onBack,needsGuard){
  back=onBack;
  if(!native&&!framed)return;
  let guarded=false;
  const setGuard=()=>{
   const next=needsGuard();
   if(guarded!==next){guarded=next;post('web_app_setup_closing_behavior',{need_confirmation:next});}
  };
  new MutationObserver(setGuard).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['open']});
  document.addEventListener('input',setGuard);
  for(const name of ['web_app_ready','web_app_expand','web_app_request_viewport',
                     'web_app_request_safe_area','web_app_request_content_safe_area'])post(name);
  post('web_app_setup_back_button',{is_visible:true});
 }};
})(globalThis);
