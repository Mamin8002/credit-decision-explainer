// Isolated browser QA: no real account, documents or database.
const fs=require('node:fs'),path=require('node:path'),http=require('node:http');
const {spawn}=require('node:child_process'),assert=require('node:assert/strict');
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,timeout=12000){
  const end=Date.now()+timeout;
  while(Date.now()<end){try{if(await fn())return}catch{}await delay(60)}
  throw Error('Timed out waiting for UI');
}
async function main(){
  const staticDir=path.join(__dirname,'static');
  const profile=fs.mkdtempSync(path.join(__dirname,'artifacts','wait-qa-'));
  const apps=[];
  const server=http.createServer(async(req,res)=>{
    const url=req.url;
    if(url.startsWith('/api/')){
      const chunks=[];for await(const chunk of req)chunks.push(chunk);
      let data;
      if(url==='/api/session')data={user:{name:'Test'},staff:true};
      else if(url==='/api/documents')data={id:'doc',recognized:true,monthly_income:40000,candidates:[40000]};
      else if(url==='/api/applications'&&req.method==='POST'){
        const approved=apps.length===1,pendingReview=apps.length===2;
        if(approved)await delay(2600);
        const explanation={answer:'Краткая проверенная причина отказа.',reasons:[{id:'factor',title:'Фактор',description:'Описание',next:'Проверить сведения'}]};
        data={id:'TEST-'+apps.length,name:'Test',decision:pendingReview?'pending_review':approved?'approved':'declined',automatic_decision:approved?'approved':'declined',decision_source:pendingReview?'pending_review':'automatic',decision_revision:0,moderation_reasons:pendingReview?['risk_borderline']:[],reason_sources:{factor:'SHAP'},income:40000,amount:100000,months:12,
          explanation:pendingReview?null:explanation,automatic_explanation:explanation};
        apps.push(data);
      }else if(url==='/api/applications'||url==='/api/bank/applications')data={applications:apps};
      else if(url.startsWith('/api/bank/applications/')&&url.endsWith('/decision')){
        const a=apps.find(x=>x.id===url.split('/')[4]),body=JSON.parse(Buffer.concat(chunks).toString('utf8'));
        assert.equal(body.revision,a.decision_revision);
        (a.decision_history??=[]).push({previous:a.decision,decision:body.decision,comment:body.comment,created:new Date().toISOString()});
        Object.assign(a,{decision:body.decision,decision_revision:a.decision_revision+1,decision_source:'human',decision_comment:body.comment,explanation:body.decision==='declined'?{answer:body.comment,reasons:[]}:null});data=a;
      }
      else if(url.endsWith('/chat'))data={answer:'Проверенный ответ'};
      else if(url.startsWith('/api/applications/'))data=apps.find(x=>x.id===url.split('/')[3]);
      else {res.writeHead(404);res.end('{}');return}
      res.setHeader('content-type','application/json');res.end(JSON.stringify(data));return;
    }
    const file=url==='/'?'portal.html':url==='/bank'?'staff.html':url.split('/').pop();
    const types={js:'text/javascript',css:'text/css',html:'text/html'};
    try{res.setHeader('content-type',types[file.split('.').pop()]+'; charset=utf-8');res.end(fs.readFileSync(path.join(staticDir,file)))}catch{res.writeHead(404);res.end()}
  });
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const chrome=process.env.CHROME_PATH||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
  const child=spawn(chrome,['--headless=new','--remote-debugging-port=0','--disable-gpu','--no-first-run','--no-default-browser-check','--user-data-dir='+profile,'--window-size=1280,900','about:blank'],{stdio:'ignore'});
  let ws;
  try{
    const portFile=path.join(profile,'DevToolsActivePort');
    await until(()=>fs.existsSync(portFile));
    const port=Number(fs.readFileSync(portFile,'utf8').split(/\r?\n/)[0]);
    const page=(await(await fetch('http://127.0.0.1:'+port+'/json/list')).json()).find(p=>p.type==='page');
    ws=new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((resolve,reject)=>{ws.addEventListener('open',resolve,{once:true});ws.addEventListener('error',reject,{once:true})});
    let id=0;const pending=new Map(),errors=[];
    ws.addEventListener('message',ev=>{const d=JSON.parse(ev.data);if(d.id&&pending.has(d.id)){const {resolve,reject}=pending.get(d.id);pending.delete(d.id);d.error?reject(Error(d.error.message)):resolve(d.result)}if(d.method==='Runtime.exceptionThrown')errors.push(d.params.exceptionDetails.text)});
    const cdp=(method,params={})=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});ws.send(JSON.stringify({id:n,method,params}))});
    const evaluate=async expression=>{const r=await cdp('Runtime.evaluate',{expression,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.text);return r.result.value};
    await cdp('Runtime.enable');
    await cdp('Page.navigate',{url:'http://127.0.0.1:'+server.address().port+'/'});
    await until(()=>evaluate("document.querySelector('#cabinet')&&!document.querySelector('#cabinet').hidden"));
    async function submit(){
      await evaluate("(()=>{form.elements.amount.value='100000';form.elements.months.value='12';$('#amount-next').click();const dt=new DataTransfer();dt.items.add(new File(['test'],'test.pdf',{type:'application/pdf'}));$('#file').files=dt.files;$('#file').dispatchEvent(new Event('change'))})()");
      await until(()=>evaluate("!$('#doc-next').disabled"));
      await evaluate("$('#doc-next').click();form.elements.consent.checked=true;form.requestSubmit()");
      assert.equal(await evaluate("decisionDialog.open"),true);
      assert.equal(await evaluate("getComputedStyle(spinner).animationName"),'decision-spin');
      return Date.now();
    }
    let start=await submit();
    await delay(500);assert.equal(await evaluate("decisionDialog.open"),true);
    await until(()=>evaluate("!decisionDialog.open&&!!$('.decision-summary')"));
    assert.ok(Date.now()-start>=1850);
    assert.equal(await evaluate("$('.decision-summary').textContent"),'Краткая проверенная причина отказа.');
    assert.equal(await evaluate("$('.decision-details').open"),false);
    await evaluate("$('#result input').value='Почему?';$('#result form').requestSubmit()");
    await until(()=>evaluate("!!$('.pending-answer')"));
    await delay(500);assert.equal(await evaluate("!!$('.pending-answer')"),true);
    await until(()=>evaluate("!$('.pending-answer')&&$('.chatlog').textContent.includes('Проверенный ответ')"));
    start=await submit();
    await delay(2100);assert.equal(await evaluate("decisionDialog.open"),true);
    await until(()=>evaluate("!decisionDialog.open&&!!$('#result .approved')"));
    assert.ok(Date.now()-start>=2500);
    await submit();
    await until(()=>evaluate("!decisionDialog.open&&!!$('#result .pending_review')"));
    assert.equal(await evaluate("!!$('#result .moderation-notice')"),true);
    assert.equal(await evaluate("!!$('#result .decision-summary')"),false);
    const base='http://127.0.0.1:'+server.address().port;
    await cdp('Page.navigate',{url:base+'/bank'});
    await until(()=>evaluate("!!$('.decision-form')&&!$('#workspace').hidden"));
    assert.equal(await evaluate("$('#queue').textContent.includes('Оценка кредитного риска')"),true);
    await evaluate("$('.decision-form select').value='approved';$('.decision-form textarea').value='Документы подтверждены';$('.decision-form').requestSubmit()");
    await until(()=>evaluate("$('#moderation-count').textContent==='0'"));
    await evaluate(" $('[data-filter=all]').click();$('[data-id=TEST-2]').open=true;$('[data-id=TEST-2] select').value='declined';$('[data-id=TEST-2] textarea').value='Доход не подтвержден проверкой';$('[data-id=TEST-2] .decision-form').requestSubmit()");
    await until(()=>evaluate("!!$('[data-id=TEST-2] .declined')"));
    assert.equal(await evaluate("$('[data-id=TEST-2] .decision-details').textContent.includes('Одобрено → Отказано')"),true);
    await cdp('Page.navigate',{url:base+'/'});
    await until(()=>evaluate("Array.from(document.querySelectorAll('.application')).some(b=>b.textContent.includes('TEST-2'))"));
    await evaluate("Array.from(document.querySelectorAll('.application')).find(b=>b.textContent.includes('TEST-2')).click()");
    await until(()=>evaluate("!!$('#result .declined')"));
    assert.equal(await evaluate("$('#result .decision-summary').textContent"),'Доход не подтвержден проверкой');
    assert.deepEqual(errors,[]);
    console.log('PASS: decision and chat wait, approval, moderation queue, approval and reversal by staff, client sees updated explanation');
  }finally{
    if(ws)ws.close(); child.kill(); server.close();
    await delay(500);
    try{fs.rmSync(profile,{recursive:true,force:true,maxRetries:3,retryDelay:200})}catch{}
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});
