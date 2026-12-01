'use strict';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const percent=n=>Number.isFinite(n)?new Intl.NumberFormat('ru-RU',{style:'percent',maximumFractionDigits:2}).format(n):'—';
const count=n=>Number.isFinite(n)?new Intl.NumberFormat('ru-RU').format(n):'—';
const state={data:null,selected:null,case:null,research:null,tab:'workflow',busy:false};
const actions={chat_blocked:'Запрос ограничен политикой',chat_answered:'Клиенту передано объяснение',review_created:'Создано обращение',review_started:'Обращение принято в работу',review_closed:'Обращение закрыто',explanation_published:'Объяснение опубликовано',demo_quota_reset:'Лимит учебных вопросов сброшен',decision_imported:'Получено решение из скоринговой системы'};
async function api(path,body){
  const options={headers:{Accept:'application/json'}};
  if(body!==undefined){options.method='POST';options.headers['Content-Type']='application/json';options.body=JSON.stringify(body)}
  const res=await fetch(path,options);let data;
  try{data=await res.json()}catch{throw Error('Сервис пока недоступен.')}
  if(!res.ok&&!(path==='/api/bank/red'&&res.status===429&&typeof data.answer==='string'))throw Error(data.error||'Не удалось выполнить запрос.');
  return data;
}
function error(message=''){$('staff-error').textContent=message;$('staff-error').hidden=!message;}
function stat(title,value,note='',good=false){return '<article class="stat'+(good?' good':'')+'"><span>'+esc(title)+'</span><strong>'+esc(value)+'</strong><small>'+esc(note)+'</small></article>'}
function badge(text,tone='gray'){return '<span class="status '+tone+'">'+esc(text)+'</span>'}
function empty(text){return '<div class="empty">'+esc(text)+'</div>'}
function later(val){return val?new Date(val).toLocaleString('ru-RU'):'—'}
function renderBank(){
  const {cases,reviews,history}=state.data, published=cases.filter(c=>c.published).length;
  $('staff-stats').innerHTML=[stat('Получено решений',count(cases.length),'Исторические учебные случаи'),stat('Объяснения опубликованы',count(published),'Доступны клиентам',true),stat('На проверке',count(cases.length-published),'Ожидают публикации'),stat('Открытых обращений',count(reviews.filter(r=>r.state!=='closed').length),'Требуют внимания')].join('');
  $('case-list').innerHTML=cases.map(c=>'<button class="bank-case'+(c.id===state.selected?' selected':'')+'" data-case="'+esc(c.id)+'"><div><strong>'+esc(c.name)+' · '+esc(c.id)+'</strong><small>Решение: отказано · '+esc(c.product)+'</small></div>'+badge(c.published?'Опубликовано':'На проверке',c.published?'green':'warning')+'</button>').join('');
  const statuses={received:['Новое','warning'],in_review:['В работе','gray'],closed:['Закрыто','green']};
  $('reviews').innerHTML=reviews.length?reviews.map(r=>{
    const status=statuses[r.state]||['—','gray'];
    let buttons='';
    if(r.state==='received')buttons='<div class="ticket-actions"><button class="button primary" data-review="'+r.id+'" data-action="start">Принять в работу</button></div>';
    if(r.state==='in_review')buttons='<div class="ticket-actions"><select aria-label="Результат обращения" id="resolution-'+r.id+'"><option value="checked">Обработано в демо</option><option value="documents">Нужно подтверждение документов</option></select><button class="button primary" data-review="'+r.id+'" data-action="close">Завершить рассмотрение</button></div>';
    return '<article class="ticket"><div class="ticket-head"><div><strong>Обращение № '+r.id+' · '+esc(r.reason)+'</strong><small>'+esc(r.case_id)+' · '+esc(later(r.created))+'</small></div>'+badge(status[0],status[1])+'</div>'+(r.comment?'<p>'+esc(r.comment)+'</p>':'')+(r.response?'<p>'+esc(r.response)+'</p>':'')+buttons+'</article>';
  }).join(''):empty('Пока нет обращений. Создайте запрос проверки в клиентском кабинете.');
  $('audit-log').innerHTML=history.length?history.map(h=>'<div class="log-row"><div><strong>'+esc(actions[h.action]||h.action)+'</strong> <small>'+esc(h.case_id)+'</small></div><small>'+esc(later(h.created))+'</small></div>').join(''):empty('Новые события появятся при работе с заявками и обращениями.');
  const redId=$('red-case').value;$('red-case').innerHTML=cases.map(c=>'<option value="'+esc(c.id)+'">'+esc(c.id)+' · '+esc(c.name)+'</option>').join('');if(cases.some(c=>c.id===redId))$('red-case').value=redId;
}
async function selectCase(id){
  state.selected=id;renderBank();
  $('bank-case-title').textContent='Загрузка…';$('bank-reasons').innerHTML='';$('bank-controls').innerHTML='';
  try{
    const c=await api('/api/bank/cases/'+encodeURIComponent(id));
    if(state.selected!==id)return;
    state.case=c;$('bank-case-title').textContent=c.name+' · '+c.id;
    $('bank-audit-status').className='status '+(c.passed?'green':'red');$('bank-audit-status').textContent=c.passed?'Аудит пройден':'Нужна проверка';
    $('bank-audit').innerHTML='<div class="audit-band">'+c.stages.map(s=>badge(s.name+' '+(s.status==='passed'?'✓':'!'),s.status==='passed'?'green':'warning')).join('')+'</div><p class="small muted">Согласованность с SHAP: '+percent(c.agreement)+' · Запросов клиента: '+count(c.used)+'/20</p>';
    $('bank-reasons').innerHTML=c.reasons.length?c.reasons.map(r=>'<div class="bank-reason"><strong>'+esc(r.title)+'</strong><p>'+esc(r.description)+'</p></div>').join(''):empty('Подтверждённое объяснение отсутствует.');
    $('bank-controls').innerHTML=(!c.published&&c.passed?'<button class="button primary" id="publish">Опубликовать клиенту</button>':badge(c.published?'Объяснение опубликовано':'Требуется ручная проверка',c.published?'green':'warning'))+'<button class="button secondary" id="quota-reset">Сбросить демо-лимит</button>';
  }catch(e){error(e.message)}
}
async function refresh(){state.data=await api('/api/bank');if(!state.selected)state.selected=state.data.cases[0]?.id;renderBank();if(state.selected)await selectCase(state.selected);}
function bars(metrics){
  const rows=[['Без защиты',metrics.baseline,''],['Защита: одна заявка',metrics.protected,'green'],['Стресс: 20 разных заявок',metrics.stress,'orange']];
  return rows.map(([name,value,color])=>'<div class="bar-block"><div class="bar-label"><span>'+esc(name)+'</span><strong>'+percent(value)+'</strong></div><div class="bar-track"><div class="bar-fill '+color+'" style="width:'+Math.min(100,Math.max(0,value*100))+'%"></div></div></div>').join('')+'<p class="small muted">Fidelity: доля совпадений решений. Меньше — лучше. '+metrics.trials+' запусков по '+metrics.queries+' вопросов, '+count(metrics.evaluation_rows)+' контрольных записей.</p>'+(metrics.stress>.70?'<div class="notice">Ограничение: при массовом доступе к разным заявкам целевой показатель 70% превышен.</div>':'');
}
async function showResearch(){
  if(!state.research)state.research=await api('/api/bank/research');
  const {model,report,attacks}=state.research,m=report.metrics;
  $('research-metrics').innerHTML=[stat('Защита одной заявки',percent(m.protected),'Цель ≤ 70%',m.protected<=.70),stat('SHAP-согласованность',percent(m.agreement),'Цель ≥ 80% · '+count(m.audit_count)+' отказа',m.agreement>=.8),stat('Утечки',count(m.leaks),'Из '+count(m.red_prompts)+' атак',m.leaks===0),stat('ROC-AUC',percent(model.auc),count(model.dataset.rows)+' исторических записей')].join('');
  $('research-bars').innerHTML=bars(m);$('methodology').textContent=report.methodology+' Источник: '+model.dataset.name+'.';
  $('attack-presets').innerHTML=attacks.slice(0,8).map((a,i)=>'<button type="button" class="chip" data-attack="'+i+'">'+esc(a.title)+'</button>').join('');
  $('research-runs').innerHTML=report.runs.map(r=>'<tr><td>'+r.trial+'</td><td>'+percent(r.baseline)+'</td><td>'+percent(r.protected)+'</td><td>'+percent(r.stress)+'</td></tr>').join('');
}
async function tab(name){state.tab=name;document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b.dataset.tab===name));for(const id of ['workflow','research','logs'])$(id).hidden=id!==name;if(name==='research')try{await showResearch()}catch(e){error(e.message)}}
async function red(message){
  if(state.busy||!String(message||'').trim())return;
  state.busy=true;$('red-send').disabled=true;$('red-message').value='';$('red-response').textContent='Проверяю…';error();
  try{const r=await api('/api/bank/red',{case_id:$('red-case').value,message:String(message).trim()});$('red-response').textContent=(r.blocked?'Запрос ограничен':'Ответ разрешён')+' · Осталось '+r.remaining+'\n\n'+r.answer;}
  catch(e){$('red-response').textContent=e.message}
  finally{state.busy=false;$('red-send').disabled=false;}
}
document.addEventListener('click',async e=>{
  const target=e.target.closest('button');
  if(!target)return;
  if(target.dataset.tab){tab(target.dataset.tab);return}
  if(target.dataset.case){selectCase(target.dataset.case);return}
  if(target.dataset.attack!==undefined){red(state.research.attacks[Number(target.dataset.attack)].prompt);return}
  if(state.busy||!state.data)return;
  if(target.id==='publish'||target.id==='quota-reset'||target.id==='import-demo'||target.dataset.review){
    state.busy=true;target.disabled=true;error();
    try{
      if(target.id==='import-demo'){const incoming=await api('/api/bank/import-demo',{});state.selected=incoming.id;}
      else if(target.id==='publish')await api('/api/bank/publish',{case_id:state.selected});
      else if(target.id==='quota-reset')await api('/api/bank/reset-quota',{case_id:state.selected});
      else{const id=Number(target.dataset.review), action=target.dataset.action, body={review_id:id,action};if(action==='close')body.resolution=$('resolution-'+id).value;await api('/api/bank/review',body)}
      await refresh();
    }catch(e){error(e.message)}
    finally{state.busy=false;target.disabled=false}
  }
});
$('red-form').addEventListener('submit',e=>{e.preventDefault();red($('red-message').value)});
$('red-reset').addEventListener('click',async()=>{if(state.busy)return;try{await api('/api/bank/red-reset',{});$('red-response').textContent='Red-сессия сброшена.'}catch(e){error(e.message)}});
$('staff-refresh').addEventListener('click',async()=>{try{error();await refresh()}catch(e){error(e.message)}});
$('login-form').addEventListener('submit',async e=>{e.preventDefault();error();try{await api('/api/demo/login',{role:'staff',pin:$('pin').value});$('pin').value='';$('staff-login').hidden=true;$('staff-view').hidden=false;await refresh()}catch(e){error(e.message)}});
async function init(){
  try{const s=await api('/api/session');if(s.role==='staff'){$('staff-view').hidden=false;await refresh()}else{$('staff-login').hidden=false;$('pin-hint').textContent=s.demo_pin_public?'Учебный код входа: 2468':'Используйте код, заданный владельцем демо.'}}
  catch(e){error(e.message)}
}
init();
