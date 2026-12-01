const $=s=>document.querySelector(s),e=(tag,text,cls)=>{let n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n};
const money=n=>new Intl.NumberFormat('ru-RU',{style:'currency',currency:'RUB'}).format(n);
const labels={approved:'Одобрено',declined:'Отказано',pending_review:'На проверке'};
const reasons={risk_borderline:'Оценка кредитного риска близка к границе решения',affordability_borderline:'Нагрузка близка к границе платёжеспособности',shap_mismatch:'Независимая сверка вклада факторов не пройдена',income_unverified:'Доход требует сверки с документом',explanation_unverified:'Автоматическое объяснение не подтверждено'};
let filter='pending_review',applications=[];
async function api(path,data){let r=await fetch(path,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}),j=await r.json();if(!r.ok)throw Error(j.error);return j}
function error(x){$('#error').hidden=!x;$('#error').textContent=x||''}
const notice=e('div',undefined,'staff-success');notice.hidden=true;notice.setAttribute('role','status');$('#error').after(notice);
async function session(){let s=await api('/api/session');$('#login').hidden=s.staff;$('#workspace').hidden=!s.staff;$('#logout').hidden=!s.staff;if(s.staff)await list()}
$('#login-form').onsubmit=async ev=>{ev.preventDefault();try{await api('/api/bank/login',{password:$('#login-form').elements.password.value});$('#login-form').reset();error('');await session()}catch(x){error(x.message)}};
$('#logout').onclick=async()=>{await api('/api/auth/logout',{});location.reload()};
$('#refresh').onclick=()=>list().catch(x=>error(x.message));
document.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{filter=b.dataset.filter;renderList()});
async function list(){let data=await api('/api/bank/applications');applications=data.applications;renderList()}
function renderList(){
  const box=$('#queue');const opened=new Set([...box.querySelectorAll('details.staffcard[open]')].map(n=>n.dataset.id));
  box.replaceChildren();
  const moderation=applications.filter(a=>a.decision==='pending_review'),appeals=applications.filter(a=>a.status==='pending');
  $('#count').textContent='Всего: '+applications.length+' · На модерации: '+moderation.length+' · Обращения: '+appeals.length;
  $('#moderation-count').textContent=moderation.length;
  $('#appeal-count').textContent=appeals.length;
  document.querySelectorAll('[data-filter]').forEach(b=>{b.classList.toggle('active',b.dataset.filter===filter);b.setAttribute('aria-pressed',String(b.dataset.filter===filter))});
  const visible=filter==='pending_review'?moderation:filter==='appeals'?appeals:applications;
  if(!visible.length){box.append(e('div',filter==='pending_review'?'Нет заявок, ожидающих решения сотрудника.':filter==='appeals'?'Нет открытых обращений.':'Заявок пока нет.','panel muted'));return}
  for(const a of visible){
    let card=e('details',undefined,'panel staffcard');card.dataset.id=a.id;
    let summ=e('summary');summ.append(e('span',a.name+' · '+a.id),e('span',labels[a.decision]||a.decision,'pill '+a.decision));card.append(summ);
    if(a.decision==='pending_review'){
      let warning=e('div',undefined,'moderation-notice');warning.append(e('h3','Почему нужна ручная проверка'));
      let ul=e('ul');for(const code of a.moderation_reasons||[])ul.append(e('li',reasons[code]||'Требуется дополнительная проверка'));warning.append(ul);card.append(warning)
    }
    let details=e('div',undefined,'details');
    for(let [k,v] of Object.entries({'Сумма':money(a.amount),'Срок':a.months+' мес.','Доход':money(a.income),'Рекомендация системы':labels[a.automatic_decision||a.decision],'Текущее решение':labels[a.decision],'Кто принял решение':a.decision_source==='human'?'Сотрудник':a.decision==='pending_review'?'Ожидает сотрудника':'Автоматически','Версия модели':a.model_version,'Версия правила':a.policy_version,'Запись БКИ':a.bureau_record,'Распознан документ':a.document_recognized?'Да':'Нет','Результат модели':a.model_declined?'Отказ':'Одобрение','Проверка нагрузки':a.policy_declined?'Отказ':'Пройдена'})){
      let d=e('div');d.append(e('small',k),e('p',String(v)));details.append(d)
    }
    for(const [label,value] of [['Доход по справке',a.document_monthly_income],['Текущие обязательства в месяц',a.monthly_obligations],['Расчётный платёж по заявке',a.monthly_payment]]){
      let d=e('div');d.append(e('small',label),e('p',value==null?'Нет подтверждённых данных':money(value)));details.append(d)
    }card.append(details);
    if(a.automatic_explanation){card.append(e('h3','Исходное объяснение системы'));for(let r of a.automatic_explanation.reasons||[])card.append(e('p',r.title+' — '+(a.reason_sources[r.id]||'')+': '+r.description,'reason'));if(!a.automatic_explanation.reasons?.length)card.append(e('p',a.automatic_explanation.answer,'reason'))}
    if(a.decision_comment)card.append(e('h3','Текущее объяснение сотрудника'),e('p',a.decision_comment,'reason'));
    if(a.message){
      card.append(e('h3','Обращение клиента'),e('p',a.message,'reason'));
      if(a.status==='pending'){
        let f=e('form'),t=e('textarea');t.required=true;t.minLength=5;t.maxLength=1000;t.placeholder='Результат проверки';let b=e('button','Ответить на обращение','ghost');f.append(t,b);
        f.onsubmit=async ev=>{ev.preventDefault();b.disabled=true;try{await api('/api/bank/reviews/'+a.review_id,{reply:t.value});error('');await list()}catch(x){error(x.message)}finally{b.disabled=false}};card.append(f);
      }else card.append(e('p',a.reply||''))
    }
    let f=e('form',undefined,'decision-form');f.append(e('h3',a.decision==='pending_review'?'Принять решение':'Изменить решение'));
    let label=e('label','Итог по заявке'),s=e('select');s.name='decision';for(const code of ['approved','declined']){let opt=e('option',labels[code]);opt.value=code;s.append(opt)}s.value=a.decision==='pending_review'?a.automatic_decision:a.decision;label.append(s);
    let note=e('label','Причина решения (увидит клиент)'),t=e('textarea');t.name='comment';t.required=true;t.minLength=5;t.maxLength=1000;t.placeholder='Укажите проверенные обстоятельства и причину итогового решения';note.append(t);
    let b=e('button','Сохранить решение','primary');f.append(label,note,b,e('p','Исходная рекомендация и предыдущие решения останутся в истории.','muted'));
    f.onsubmit=async ev=>{ev.preventDefault();if(b.disabled)return;b.disabled=true;error('');notice.hidden=true;try{await api('/api/bank/applications/'+a.id+'/decision',{decision:s.value,comment:t.value,revision:a.decision_revision||0});notice.textContent='Решение по заявке '+a.id+' сохранено. Клиент увидит новый статус.';notice.hidden=false;await list()}catch(x){error(x.message)}finally{b.disabled=false}};
    card.append(f);
    if(a.decision_history?.length){let h=e('details',undefined,'decision-details');h.append(e('summary','История ручных решений'));for(const event of [...a.decision_history].reverse()){let item=e('div',undefined,'reason');item.append(e('strong',labels[event.previous]+' → '+labels[event.decision]),e('p',event.comment),e('small',new Date(event.created).toLocaleString('ru-RU')));h.append(item)}card.append(h)}
    card.open=opened.has(a.id)||a.decision==='pending_review'||a.status==='pending';box.append(card)
  }
}
session().catch(x=>error(x.message));
