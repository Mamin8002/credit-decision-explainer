'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state = {case:null, accounts:[], busy:false, messages:[]};
const icons = {
  arrears:'<path d="M12 5a8 8 0 1 1-8 8M12 8v5l-3 2M4 5v5h5"/>',
  balances:'<rect x="3" y="6" width="18" height="14" rx="3"/><path d="M3 11h18M15 15h3"/>',
  payments:'<path d="M4 7h15m-4-4 4 4-4 4M20 17H5m4-4-4 4 4 4"/>',
  limit:'<path d="M4 19V9m5 10V5m6 14v-7m5 7V3M2 19h20"/>',
  income:'<path d="M4 19V5h16M8 16l4-4 3 2 5-6"/>',
  lines:'<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M8 9h8M8 13h8M8 17h5"/>'
};
async function api(path, body) {
  const options = {headers:{Accept:'application/json'}};
  if(body!==undefined){options.method='POST';options.headers['Content-Type']='application/json';options.body=JSON.stringify(body);}
  const response=await fetch(path,options);
  let data;
  try{data=await response.json();}catch{throw Error('Сервис пока недоступен. Попробуйте обновить страницу.');}
  if(!response.ok && !(path==='/api/client/chat' && response.status===429 && typeof data.answer==='string')) throw Error(data.error||'Не удалось выполнить запрос.');
  return data;
}
function error(message=''){$('page-error').textContent=message;$('page-error').hidden=!message;}
function dateFormat(date){return date ? String(date).slice(0,10).split('-').reverse().join('.') : '—';}
function buttonState(){
  const unavailable=state.busy||!state.case?.published||state.case.remaining<=0;
  $('question').disabled=unavailable;$('send').disabled=unavailable;
  document.querySelectorAll('[data-question]').forEach(x=>x.disabled=unavailable);
  $('profile').disabled=state.busy;
  $('chat-note').textContent=!state.case?.published?'Диалог станет доступен после публикации объяснения.':state.case.remaining<=0?'Лимит учебных вопросов исчерпан. Вы можете запросить проверку.':'Помощник не принимает кредитных решений.';
}
function renderMessages(){
  const welcome=state.case?.published?'Здравствуйте, '+state.case.name+'! Я могу подробно объяснить причины решения по вашей заявке, подсказать, какие сведения можно проверить, и помочь запросить рассмотрение сотрудником.':'Объяснение ещё готовится. Вы можете запросить проверку сведений у сотрудника банка.';
  let msg=[{kind:'assistant',text:welcome},...state.messages];
  if(state.busy)msg.push({kind:'assistant',text:'Готовлю ответ…'});
  $('messages').innerHTML=msg.map(m=>'<div class="message '+m.kind+'"><small>'+({user:'Вы',assistant:'Помощник банка',blocked:'Помощник банка',error:'Ошибка'})[m.kind]+'</small>'+esc(m.text)+'</div>').join('');
  $('messages').scrollTop=$('messages').scrollHeight;buttonState();
}
function renderReview(){
  const r=state.case?.review, container=$('review-status');container.hidden=!r;
  $('review-open').disabled=!!r&&r.state!=='closed';
  if(!r)return;
  const labels={received:'Запрос получен',in_review:'Сотрудник рассматривает обращение',closed:'Рассмотрение завершено'};
  container.className='review-status';
  container.innerHTML='<strong>✓ '+esc(labels[r.state])+' · № '+esc(r.id)+'</strong><p>'+esc(r.reason)+' · '+esc(dateFormat(r.created))+'</p>'+(r.response?'<p>'+esc(r.response)+'</p>':'<p>Статус будет обновлён после обработки сотрудником.</p>');
}
function renderCase(){
  const c=state.case;
  $('login-view').hidden=true;$('client-view').hidden=false;
  $('avatar').textContent=c.name[0];$('case-number').textContent='Заявка № '+c.id;
  $('decision-title').textContent=c.name+', пока не можем одобрить вашу заявку';
  $('decision-text').textContent=c.published?'Понимаем, что это решение может огорчить. Мы подготовили объяснение, чтобы вы могли узнать причины и разобраться в ситуации.':'Решение по заявке принято. Сотрудник проверяет объяснение перед публикацией. Вы можете запросить дополнительную проверку.';
  $('product').textContent=c.product;$('issued').textContent=dateFormat(c.issued);
  $('explanation-state').textContent=c.published?'Объяснение готово':'На проверке';
  $('verified').hidden=!c.published;$('print').disabled=!c.published;
  $('reasons').innerHTML=c.published&&c.reasons.length?c.reasons.map((r,i)=>'<article class="reason-card"><span class="reason-icon"><svg viewBox="0 0 24 24" aria-hidden="true">'+(icons[r.id]||icons.lines)+'</svg></span><div class="reason-info"><h3>'+esc(r.title)+'</h3><p>'+esc(r.description)+'</p><div class="reason-next"><strong>Что можно сделать</strong><p>'+esc(r.next)+'</p></div></div></article>').join(''):'<div class="empty">Сотрудник проверяет объяснение. После публикации здесь появятся причины решения.</div>';
  renderReview();renderMessages();
}
async function refresh(){state.case=await api('/api/client');renderCase();}
async function selectProfile(id){
  if(state.busy)return;state.busy=true;buttonState();error();
  try{await api('/api/demo/login',{role:'client',customer:id});state.messages=[];await refresh();}
  catch(e){error(e.message);}
  finally{state.busy=false;renderMessages();}
}
async function send(raw){
  const message=String(raw||'').trim();
  if(!message||message.length>1000||state.busy||!state.case?.published||state.case.remaining<=0)return;
  state.busy=true;state.messages.push({kind:'user',text:message});$('question').value='';renderMessages();
  try{const reply=await api('/api/client/chat',{message,case_id:state.case.id});state.case.remaining=reply.remaining;state.messages.push({kind:reply.blocked?'blocked':'assistant',text:reply.answer});}
  catch(e){state.messages.push({kind:'error',text:e.message});}
  finally{state.busy=false;renderMessages();}
}
$('chat-form').addEventListener('submit',e=>{e.preventDefault();send($('question').value);});
$('question').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('chat-form').requestSubmit();}});
document.querySelectorAll('[data-question]').forEach(b=>b.addEventListener('click',()=>send(b.dataset.question)));
$('profile').addEventListener('change',()=>selectProfile($('profile').value));
$('client-login').addEventListener('click',()=>selectProfile($('profile').value||state.accounts[0]?.id));
$('print').addEventListener('click',()=>window.print());
$('review-open').addEventListener('click',()=>{if(!$('review-open').disabled){$('review-error').hidden=true;$('review-dialog').showModal();}});
$('dialog-close').addEventListener('click',()=>$('review-dialog').close());
$('review-form').addEventListener('submit',async e=>{
  e.preventDefault();$('review-submit').disabled=true;$('review-error').hidden=true;
  try{const data=await api('/api/client/review',{reason:$('review-reason').value,comment:$('review-comment').value,case_id:state.case.id});state.case.review=data.review;renderReview();$('review-dialog').close();$('review-comment').value='';}
  catch(e){$('review-error').textContent=e.message;$('review-error').hidden=false;}
  finally{$('review-submit').disabled=false;}
});
async function init(){
  try{
    const data=await api('/api/session');state.accounts=data.accounts;
    $('profile').innerHTML=data.accounts.map(a=>'<option value="'+esc(a.id)+'">'+esc(a.name)+'</option>').join('');
    if(data.role==='client'){$('profile').value=data.customer;await refresh();}
    else{$('login-view').hidden=false;$('client-view').hidden=true;$('client-login').textContent='Открыть профиль '+data.accounts[0].name;}
  }catch(e){error(e.message);}
}
init();
