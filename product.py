"""Client and staff API for the local synthetic lending application."""
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import requests
from flask import Flask, request, session, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from bureau import create_bureau, service_key
from scoring import Scorer
from documents import extract
from explanation import respond, explain_case, intent_for, REFUSAL, NEEDS_REVIEW, REVIEW_TEXT, LEAK

ROOT=Path(__file__).resolve().parent
ART=ROOT/'artifacts'
def local_secret(name):
    ART.mkdir(exist_ok=True)
    path=ART/name
    try:
        with path.open('x',encoding='ascii') as f: f.write(secrets.token_hex(24))
    except FileExistsError: pass
    return path.read_text(encoding='ascii').strip()

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def fail(message,status=400): return {'error':message},status
def read_json():
    data=request.get_json(silent=True)
    return data if isinstance(data,dict) else {}
def safe_number(value,low,high):
    if isinstance(value,bool): raise ValueError()
    n=float(value)
    if not low<=n<=high: raise ValueError()
    return n

def moderation_flags(result, document, income):
    flags=list(result.get('moderation_reasons',[]))
    # An unverified or manually corrected amount needs a person, not a second guess.
    if (not document.get('recognized') or document.get('monthly_income') is None
            or abs(document['monthly_income']-income)>.01):
        flags.append('income_unverified')
    if result['decision']=='declined' and not result.get('explanation',{}).get('verified'):
        flags.append('explanation_unverified')
    return list(dict.fromkeys(flags))

def decision_info(data):
    return {
        'automatic_decision':data.get('automatic_decision',data['decision']),
        'decision_source':data.get('decision_source','automatic'),
        'decision_revision':data.get('decision_revision',0),
        'decision_comment':data.get('decision_comment'),
        'decision_changed_at':data.get('decision_changed_at'),
    }

def create_app(db=None,scorer=None,bureau_client=None,testing=False):
    app=Flask(__name__,static_folder=str(ROOT/'static'))
    app.config.update(SECRET_KEY=local_secret('portal.key'),MAX_CONTENT_LENGTH=6*1024*1024,SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Strict',TESTING=testing)
    db=Path(db or ART/'lending.db')
    db.parent.mkdir(exist_ok=True)
    scorer=scorer or Scorer()
    staff_key=os.getenv('BANK_STAFF_PASSWORD') or local_secret('staff.key')
    @contextmanager
    def conn():
        with sqlite3.connect(db,timeout=15) as d:
            d.row_factory=sqlite3.Row
            d.execute('PRAGMA foreign_keys=ON')
            yield d
    with conn() as d:
        d.executescript("""
        CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL, identity TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), data TEXT NOT NULL, created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id), data TEXT NOT NULL, created TEXT NOT NULL, queries INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, application TEXT UNIQUE NOT NULL REFERENCES applications(id), message TEXT NOT NULL, status TEXT NOT NULL, reply TEXT, created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS rate_limits (scope TEXT NOT NULL, bucket TEXT NOT NULL, window TEXT NOT NULL, attempts INTEGER NOT NULL, PRIMARY KEY(scope,bucket,window));
        """)
    def take_quota(scope,limit,window=None):
        # Use the actual peer address, not client-supplied forwarding headers.
        bucket=hmac.new(app.secret_key.encode(),(request.remote_addr or 'local').encode(),hashlib.sha256).hexdigest()
        window=window or now()[:10]
        with conn() as d:
            d.execute('BEGIN IMMEDIATE')
            d.execute('DELETE FROM rate_limits WHERE window<?',(now()[:10],))
            row=d.execute('SELECT attempts FROM rate_limits WHERE scope=? AND bucket=? AND window=?',(scope,bucket,window)).fetchone()
            if row and row['attempts']>=limit: return False
            d.execute("""INSERT INTO rate_limits VALUES (?,?,?,1)
                         ON CONFLICT(scope,bucket,window) DO UPDATE SET attempts=attempts+1""",(scope,bucket,window))
        return True
    def fetch_history(identity):
        if bureau_client: return bureau_client(identity)
        reply=requests.post('http://127.0.0.1:8001/v1/history',json={'identity_key':identity},headers={'Authorization':'Bearer '+service_key()},timeout=8)
        reply.raise_for_status()
        return reply.json()
    def current():
        with conn() as d:
            u=d.execute('SELECT id,name,email,identity FROM users WHERE id=?',(session.get('user'),)).fetchone()
        return dict(u) if u else None
    def owned(id):
        with conn() as d: return d.execute('SELECT * FROM applications WHERE id=? AND owner=?',(id,session.get('user'))).fetchone()
    def public(row):
        data=json.loads(row['data'])
        out={'id':row['id'],'created':row['created'],'amount':data['amount'],'months':data['months'],'decision':data['decision'],'income':data['income'],'income_source':data.get('income_source','client_confirmed')}
        info=decision_info(data)
        out.update({k:info[k] for k in ('decision_source','decision_revision','decision_comment','decision_changed_at')})
        if data['decision']=='declined':
            out['explanation']=data['explanation']
        with conn() as d:
            review=d.execute('SELECT status,reply FROM reviews WHERE application=?',(row['id'],)).fetchone()
        if review: out['review']=dict(review)
        return out
    @app.before_request
    def origin_guard():
        if request.method=='POST' and request.headers.get('Origin') and request.headers['Origin']!=request.host_url.rstrip('/'):
            return fail('Недопустимый источник запроса.',403)
    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        return response
    @app.errorhandler(413)
    def too_large(_): return fail('Размер файла превышает ограничение.',413)
    @app.get('/')
    def index(): return send_from_directory(app.static_folder,'portal.html')
    @app.get('/bank')
    def bank(): return send_from_directory(app.static_folder,'staff.html')
    @app.get('/api/session')
    def get_session():
        u=current()
        return {'user':{k:u[k] for k in ('id','name','email')} if u else None,'staff':session.get('staff',False)}
    @app.post('/api/auth/register')
    def register():
        a=read_json()
        if not take_quota('register',12): return fail('Достигнут дневной лимит регистрации с этого адреса.',429)
        name=str(a.get('name','')).strip()
        email=str(a.get('email','')).strip().lower()
        password=a.get('password','')
        passport=str(a.get('passport','')).replace(' ','')
        if a.get('synthetic') is not True or not 2<=len(name)<=100 or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or len(email)>120 or not isinstance(password,str) or not 8<=len(password)<=128 or not re.fullmatch(r'\d{10}',passport):
            return fail('Заполните данные вымышленного клиента, паспорт из 10 цифр и пароль от 8 символов.')
        identity=hmac.new(app.secret_key.encode(),passport.encode(),hashlib.sha256).hexdigest()
        uid=secrets.token_hex(12)
        try:
            with conn() as d: d.execute('INSERT INTO users VALUES (?,?,?,?,?)',(uid,name,email,generate_password_hash(password),identity))
        except sqlite3.IntegrityError: return fail('Тестовый паспорт или адрес уже зарегистрирован.',409)
        session.clear(); session['user']=uid
        return {'user':{'id':uid,'name':name,'email':email}},201
    @app.post('/api/auth/login')
    def login():
        a=read_json()
        if not take_quota('login',20,now()[:13]): return fail('Слишком много попыток входа. Попробуйте позже.',429)
        with conn() as d: u=d.execute('SELECT * FROM users WHERE email=?',(str(a.get('email','')).lower().strip(),)).fetchone()
        if not u or not isinstance(a.get('password'),str) or not check_password_hash(u['password'],a['password']): return fail('Неверные данные для входа.',401)
        session.clear(); session['user']=u['id']
        return {'user':{k:u[k] for k in ('id','name','email')}}
    @app.post('/api/auth/logout')
    def logout(): session.clear(); return {'ok':True}
    @app.post('/api/documents')
    def document():
        u=current()
        if not u: return fail('Войдите в кабинет.',401)
        f=request.files.get('file')
        if not f: return fail('Выберите учебный документ.')
        try: data=extract(f.read())
        except Exception: return fail('Не удалось прочитать файл. Используйте корректный PDF, PNG, JPEG или WEBP до 5 МБ.')
        id=secrets.token_hex(12)
        with conn() as d: d.execute('INSERT INTO documents VALUES (?,?,?,?)',(id,u['id'],json.dumps(data),now()))
        return {'id':id,'candidates':data['candidates'],'recognized':data['recognized'],'monthly_income':data.get('monthly_income'),'engine':data.get('engine','ocr'),'income_details':data.get('income_details')},201
    @app.get('/api/applications')
    def list_apps():
        if not current(): return fail('Войдите в кабинет.',401)
        with conn() as d: rows=d.execute('SELECT * FROM applications WHERE owner=? ORDER BY created DESC,rowid DESC',(session['user'],)).fetchall()
        return {'applications':[public(r) for r in rows]}
    @app.post('/api/applications')
    def application():
        u=current()
        if not u: return fail('Войдите в кабинет.',401)
        a=read_json()
        if set(a)-{'consent','income_confirmed','income','amount','months','document_id'}:
            return fail('Заявка содержит недопустимые поля.')
        if a.get('consent') is not True or a.get('income_confirmed') is not True: return fail('Подтвердите учебные сведения и согласие на запрос БКИ.')
        try:
            income=safe_number(a.get('income'),1000,10_000_000)
            amount=safe_number(a.get('amount'),1000,10_000_000)
            months=safe_number(a.get('months'),1,120)
            if months!=int(months): raise ValueError()
            months=int(months)
        except (ValueError,TypeError,OverflowError): return fail('Проверьте сумму, срок и ежемесячный доход.')
        with conn() as d:
            doc=d.execute('SELECT data FROM documents WHERE id=? AND owner=?',(str(a.get('document_id','')),u['id'])).fetchone()
            count=d.execute('SELECT count(*) FROM applications WHERE owner=? AND created>=?',(u['id'],now()[:10])).fetchone()[0]
        if not doc: return fail('Загрузите учебное подтверждение дохода.')
        if count>=5: return fail('Достигнут дневной лимит учебных заявок.',429)
        if not take_quota('applications',60): return fail('Достигнут дневной лимит заявок с этого адреса.',429)
        try: history=fetch_history(u['identity'])
        except (requests.RequestException,ValueError): return fail('БКИ временно недоступно. Заявка не создана.',503)
        result=scorer.assess(history,income,amount,months)
        if result['decision']=='declined':
            if 'shap_mismatch' in result.get('moderation_reasons',[]):
                result['explanation']={'reasons':[],'answer':NEEDS_REVIEW,'verified':False,'engine':'local'}
            else:
                # The recommendation is retained privately even when it is escalated.
                explanation=explain_case(result,allow_qwen=True)
                result['explanation']={'reasons':explanation['reasons'],'answer':explanation['answer'],'verified':bool(explanation['passed']),'engine':explanation['mode']}
        id='CR-'+secrets.token_hex(6).upper()
        document_data=json.loads(doc['data'])
        suggested=document_data.get('monthly_income')
        if suggested is None and len(document_data['candidates'])==1: suggested=document_data['candidates'][0]
        source='document_confirmed' if suggested is not None and income==suggested else 'client_entered'
        flags=moderation_flags(result,document_data,income)
        result['automatic_decision']=result['decision']
        result['automatic_explanation']=result.get('explanation')
        result['moderation_reasons']=flags
        result['decision_revision']=0
        result['decision_source']='pending' if flags else 'automatic'
        if flags:
            result['decision']='pending_review'
            result.pop('explanation',None)
        data=dict(result,amount=amount,months=months,income=income,income_source=source,document=document_data,bureau=history,consent=True,income_confirmed=True)
        with conn() as d:
            d.execute('BEGIN IMMEDIATE')
            count=d.execute("SELECT count(*) FROM applications WHERE owner=? AND created>=?",(u['id'],now()[:10])).fetchone()[0]
            if count>=5: return fail('Достигнут дневной лимит учебных заявок.',429)
            d.execute('INSERT INTO applications(id,owner,data,created) VALUES (?,?,?,?)',(id,u['id'],json.dumps(data,ensure_ascii=False),now()))
            row=d.execute('SELECT * FROM applications WHERE id=?',(id,)).fetchone()
        return public(row),201
    @app.get('/api/applications/<id>')
    def detail(id):
        row=owned(id)
        return public(row) if row else fail('Заявка не найдена.',404)
    @app.post('/api/applications/<id>/chat')
    def chat(id):
        a=read_json(); message=a.get('message')
        if set(a)-{'message'}: return fail('Допустим только текст вопроса.')
        if not isinstance(message,str) or not 1<=len(message.strip())<=500: return fail('Введите вопрос до 500 символов.')
        with conn() as d:
            d.execute('BEGIN IMMEDIATE')
            row=d.execute('SELECT * FROM applications WHERE id=? AND owner=?',(id,session.get('user'))).fetchone()
            if not row: return fail('Заявка не найдена.',404)
            data=json.loads(row['data'])
            if data['decision']!='declined': return fail('Объяснение доступно только после отказа.',409)
            if row['queries']>=20: return fail('Лимит вопросов исчерпан. Вы можете запросить проверку.',429)
            d.execute('UPDATE applications SET queries=queries+1 WHERE id=?',(id,))
        if data.get('decision_source')=='human':
            intent=intent_for(message)
            answer=REFUSAL if intent=='attack' else REVIEW_TEXT if intent in ('review','next') else data['decision_comment']
        else:
            answer=respond(data,message,allow_llm=False,allow_qwen=True)['answer']
        # A concurrent human decision must never be explained using a stale verdict.
        latest=owned(id)
        if not latest or decision_info(json.loads(latest['data']))['decision_revision']!=decision_info(data)['decision_revision']:
            return fail('Решение обновилось. Откройте актуальную заявку.',409)
        return {'answer':answer,'remaining':19-row['queries']}
    @app.post('/api/applications/<id>/review')
    def review(id):
        message=read_json().get('message')
        if not isinstance(message,str) or not 5<=len(message.strip())<=1000: return fail('Опишите, какие сведения проверить (от 5 до 1000 символов).')
        try:
            with conn() as d:
                d.execute('BEGIN IMMEDIATE')
                row=d.execute('SELECT * FROM applications WHERE id=? AND owner=?',(id,session.get('user'))).fetchone()
                if not row: return fail('Заявка не найдена.',404)
                if json.loads(row['data'])['decision']!='declined': return fail('Запрос доступен только после отказа.',409)
                d.execute('INSERT INTO reviews VALUES (?,?,?,?,?,?)',(secrets.token_hex(12),id,message,'pending',None,now()))
        except sqlite3.IntegrityError: return fail('Запрос на проверку уже создан.',409)
        return {'status':'pending'},201
    @app.post('/api/bank/login')
    def bank_login():
        p=read_json().get('password')
        if not take_quota('bank_login',10,now()[:13]): return fail('Слишком много попыток входа. Попробуйте позже.',429)
        if not isinstance(p,str) or not hmac.compare_digest(p.encode('utf-8'),staff_key.encode('utf-8')): return fail('Неверный пароль.',401)
        session.clear(); session['staff']=True
        return {'ok':True}
    @app.get('/api/bank/applications')
    def staff_apps():
        if not session.get('staff'): return fail('Требуется вход сотрудника.',401)
        with conn() as d:
            rows=d.execute('SELECT a.*,u.name,r.id review_id,r.message,r.status,r.reply FROM applications a JOIN users u ON a.owner=u.id LEFT JOIN reviews r ON a.id=r.application ORDER BY a.created DESC').fetchall()
        out=[]
        for row in rows:
            data=json.loads(row['data'])
            out.append({**{k:row[k] for k in ('id','name','created','review_id','message','status','reply')},**{k:data[k] for k in ('decision','income','amount','months','model_version','policy_version','reason_sources','model_declined','policy_declined')},**decision_info(data),'bureau_record':data['bureau']['record_id'],'explanation':data.get('explanation'),'automatic_explanation':data.get('automatic_explanation',data.get('explanation')),'document_recognized':data['document']['recognized'],'moderation_reasons':data.get('moderation_reasons',[]),'decision_history':data.get('decision_history',[]),'monthly_payment':data.get('monthly_payment'),'monthly_obligations':data['bureau'].get('monthly_obligations'),'document_monthly_income':data['document'].get('monthly_income')})
        out.sort(key=lambda a:a['decision']!='pending_review' and a['status']!='pending')
        return {'applications':out}
    @app.post('/api/bank/applications/<id>/decision')
    def staff_decision(id):
        if not session.get('staff'): return fail('Требуется вход сотрудника.',401)
        a=read_json()
        decision,comment,revision=a.get('decision'),a.get('comment'),a.get('revision')
        if (set(a)!={'decision','comment','revision'} or decision not in ('approved','declined')
                or not isinstance(comment,str) or not 5<=len(comment.strip())<=1000
                or type(revision) is not int or revision<0):
            return fail('Выберите решение и укажите причину от 5 до 1000 символов.')
        comment=comment.strip()
        if LEAK.search(comment): return fail('Объяснение содержит недопустимые внутренние параметры.')
        with conn() as d:
            d.execute('BEGIN IMMEDIATE')
            row=d.execute('SELECT * FROM applications WHERE id=?',(id,)).fetchone()
            if not row: return fail('Заявка не найдена.',404)
            data=json.loads(row['data'])
            info=decision_info(data)
            if revision!=info['decision_revision']:
                return fail('Решение уже изменено. Обновите список заявок.',409)
            stamp=now()
            data.setdefault('automatic_decision',info['automatic_decision'])
            data.setdefault('automatic_explanation',data.get('explanation'))
            data.setdefault('decision_history',[]).append({'revision':revision+1,'previous':data['decision'],'decision':decision,'comment':comment,'created':stamp,'actor':'staff'})
            data.update(decision=decision,decision_source='human',decision_revision=revision+1,decision_comment=comment,decision_changed_at=stamp)
            if decision=='declined':
                data['explanation']={'reasons':[],'answer':comment,'verified':False,'engine':'staff'}
            else:
                data.pop('explanation',None)
            d.execute('UPDATE applications SET data=? WHERE id=?',(json.dumps(data,ensure_ascii=False),id))
            d.execute("UPDATE reviews SET status='closed',reply=? WHERE application=? AND status='pending'",(comment,id))
        return {'ok':True,'decision':decision,'revision':revision+1}
    @app.post('/api/bank/reviews/<id>')
    def staff_review(id):
        if not session.get('staff'): return fail('Требуется вход сотрудника.',401)
        reply=read_json().get('reply')
        if not isinstance(reply,str) or not 5<=len(reply.strip())<=1000: return fail('Введите результат проверки.')
        if LEAK.search(reply): return fail('Ответ содержит недопустимые внутренние параметры.')
        with conn() as d:
            updated=d.execute("UPDATE reviews SET status='closed',reply=? WHERE id=? AND status='pending'",(reply,id)).rowcount
        return {'ok':True} if updated else fail('Обращение не найдено или уже закрыто.',404)
    return app

def run():
    from werkzeug.serving import make_server
    bureau=make_server('127.0.0.1',8001,create_bureau(),threaded=True)
    threading.Thread(target=bureau.serve_forever,daemon=True).start()
    create_app().run(host='127.0.0.1',port=8000,threaded=True)

if __name__=='__main__':
    run()
