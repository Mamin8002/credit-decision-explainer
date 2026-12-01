"""Bank decline explanation portal: immutable decisions, customer ownership, staff workflow."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
import hmac
import json
import os
import secrets
import sqlite3
from threading import Lock

from flask import Flask, jsonify, request, session, send_from_directory
from explanation import ATTACKS, explain_case, respond
from bank_adapter import validate_event

ROOT = Path(__file__).resolve().parent
ART = ROOT / 'artifacts'
QUOTA = 20
REVIEW_REASONS = {
    'payments': 'Проверить сведения о платежах',
    'balance': 'Проверить остаток задолженности',
    'history': 'Проверить сведения кредитной истории',
    'other': 'Уточнить другие сведения',
}
RESOLUTIONS = {
    'checked': 'Обращение обработано в демонстрационном кабинете. Объяснение остаётся доступным; результат проверки сам по себе не меняет решение по кредиту.',
    'documents': 'Для дальнейшего рассмотрения потребуется подтверждение корректных сведений. В реальном банке документы передаются через защищённый канал.',
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def create_app(db_path=None):
    if not (ART / 'cases.json').exists() or not (ART / 'research.json').exists():
        from research import build
        build()
    cases = json.loads((ART / 'cases.json').read_text(encoding='utf-8'))
    research = json.loads((ART / 'research.json').read_text(encoding='utf-8'))
    by_id = {c['id']:c for c in cases}
    by_customer = {c['customer']:c for c in cases}
    app = Flask(__name__, static_folder=str(ROOT/'static'), static_url_path='/static')
    app.secret_key = os.getenv('APP_SECRET_KEY') or secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict', MAX_CONTENT_LENGTH=16*1024)
    db_file = str(db_path or os.getenv('DEMO_DB_PATH') or ART/'bank.db')
    configured_pin = os.getenv('DEMO_STAFF_PIN', '2468')
    ingest_token = os.getenv('BANK_INGEST_TOKEN')
    event_lock = Lock()

    @contextmanager
    def db():
        con = sqlite3.connect(db_file, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    with db() as con:
        con.executescript('''
        CREATE TABLE IF NOT EXISTS cases (
          id TEXT PRIMARY KEY, published INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS case_events (
          id TEXT PRIMARY KEY, customer TEXT NOT NULL UNIQUE, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reviews (
          id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL, reason TEXT NOT NULL,
          comment TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'received', created TEXT NOT NULL,
          updated TEXT NOT NULL, response TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_review ON reviews(case_id) WHERE state != 'closed';
        CREATE TABLE IF NOT EXISTS audit_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL, action TEXT NOT NULL, created TEXT NOT NULL
        );
        ''')
        con.executemany('INSERT OR IGNORE INTO cases(id,published) VALUES (?,?)', [(c['id'],int(c['initial_state']=='published')) for c in cases])
        con.executemany('INSERT OR IGNORE INTO case_events(id,customer,payload) VALUES (?,?,?)',
                        [(c['id'],c['customer'],json.dumps(c,ensure_ascii=False)) for c in cases])
        cases = [json.loads(r['payload']) for r in con.execute('SELECT payload FROM case_events ORDER BY id')]
        by_id = {c['id']:c for c in cases}
        by_customer = {c['customer']:c for c in cases}

    def error(message, status=400):
        return jsonify(error=message), status

    def role(required):
        def deco(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                if session.get('role') != required:
                    return error('Войдите в соответствующий кабинет.', 403)
                return fn(*args, **kwargs)
            return wrapper
        return deco

    def get_body(keys, optional=()):
        body = request.get_json(silent=True)
        if not isinstance(body,dict) or not set(keys)<=set(body)<=set(keys)|set(optional):
            return None
        return body

    def own_case():
        return by_customer.get(session.get('customer'))

    def log(con, case_id, action):
        con.execute('INSERT INTO audit_log(case_id,action,created) VALUES (?,?,?)',(case_id,action,now()))

    def register_event(raw):
        try:
            event = validate_event(raw)
        except ValueError as exc:
            return error(str(exc))
        with event_lock:
            if event['id'] in by_id:
                return jsonify(ok=True,already=True,id=event['id']) if by_id[event['id']]==event else error('Событие с таким ID уже существует.',409)
            if event['customer'] in by_customer:
                return error('Учебный профиль уже привязан к заявке.',409)
            with db() as con:
                con.execute('INSERT INTO case_events(id,customer,payload) VALUES (?,?,?)',(event['id'],event['customer'],json.dumps(event,ensure_ascii=False)))
                con.execute('INSERT INTO cases(id,published) VALUES (?,0)',(event['id'],))
                log(con,event['id'],'decision_imported')
            by_id[event['id']]=event
            by_customer[event['customer']]=event
            cases.append(event)
        return jsonify(ok=True,already=False,id=event['id']),201

    def review_data(row):
        if not row:
            return None
        return {'id':row['id'], 'reason':REVIEW_REASONS.get(row['reason'],row['reason']),
                'state':row['state'],'created':row['created'],'updated':row['updated'],'response':row['response']}

    def client_case(case):
        with db() as con:
            state = con.execute('SELECT published,used FROM cases WHERE id=?',(case['id'],)).fetchone()
            review = con.execute('SELECT * FROM reviews WHERE case_id=? ORDER BY id DESC LIMIT 1',(case['id'],)).fetchone()
        audited = explain_case(case)
        released = bool(state['published'] and audited['passed'])
        return {'id':case['id'], 'name':case['name'], 'product':case['product'], 'decision':'declined',
                'issued':case['issued'], 'published':released, 'reasons':audited['reasons'] if released else [],
                'remaining':max(0,QUOTA-state['used']), 'review':review_data(review)}

    @app.after_request
    def secure(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        return response

    @app.get('/')
    def client_page():
        if not session.get('role'):
            session.update(role='client', customer=cases[0]['customer'])
        return send_from_directory(app.static_folder,'index.html')

    @app.get('/bank')
    def bank_page():
        return send_from_directory(app.static_folder,'bank.html')

    @app.get('/api/session')
    def get_session():
        return jsonify(role=session.get('role'), customer=session.get('customer'),
                       accounts=[{'id':c['customer'],'name':c['name']} for c in cases],
                       demo_pin_public='DEMO_STAFF_PIN' not in os.environ)

    @app.post('/api/demo/login')
    def login():
        body = get_body(('role',),('customer','pin'))
        if not body:
            return error('Некорректный запрос')
        if body['role']=='client' and isinstance(body.get('customer'),str) and body['customer'] in by_customer:
            session.clear()
            session.update(role='client',customer=body['customer'])
            return jsonify(ok=True)
        if body['role']=='staff' and isinstance(body.get('pin'),str) and hmac.compare_digest(body['pin'],configured_pin):
            session.clear()
            session['role']='staff'
            return jsonify(ok=True)
        return error('Неверные данные демонстрационного входа.',403)

    @app.get('/api/client')
    @role('client')
    def client_overview():
        case = own_case()
        return jsonify(client_case(case)) if case else error('Заявка не найдена',404)

    @app.post('/api/client/chat')
    @role('client')
    def client_chat():
        body = get_body(('message','case_id'))
        if not body or not isinstance(body['message'],str) or not body['message'].strip() or len(body['message'])>1000:
            return error('Введите вопрос до 1000 символов.')
        case = own_case()
        if not case:
            return error('Заявка не найдена',404)
        if body['case_id'] != case['id']:
            return error('Эта заявка не относится к вашему текущему профилю.',403)
        with db() as con:
            # Atomic counter is tied to the authenticated demo customer, not to the cookie.
            row = con.execute('SELECT published,used FROM cases WHERE id=?',(case['id'],)).fetchone()
            if not row['published']:
                return error('Объяснение ещё не опубликовано.',409)
            updated = con.execute('UPDATE cases SET used=used+1 WHERE id=? AND used<?',(case['id'],QUOTA)).rowcount
            if not updated:
                return jsonify(answer='Лимит вопросов этой демонстрационной сессии исчерпан. Вы всё ещё можете запросить проверку.',blocked=True,remaining=0),429
            used = con.execute('SELECT used FROM cases WHERE id=?',(case['id'],)).fetchone()['used']
        state = respond(case,body['message'])
        with db() as con:
            log(con,case['id'],'chat_blocked' if state['blocked'] else 'chat_answered')
        return jsonify(answer=state['answer'],blocked=state['blocked'],remaining=QUOTA-used)

    @app.post('/api/client/review')
    @role('client')
    def create_review():
        body = get_body(('reason','comment','case_id'))
        if (not body or not isinstance(body['reason'],str) or body['reason'] not in REVIEW_REASONS
                or not isinstance(body['comment'],str) or len(body['comment'])>400):
            return error('Укажите тему обращения и комментарий до 400 символов.')
        case = own_case()
        if not case or body['case_id'] != case['id']:
            return error('Эта заявка не относится к вашему текущему профилю.',403)
        with db() as con:
            con.execute('BEGIN IMMEDIATE')
            existing = con.execute("SELECT * FROM reviews WHERE case_id=? AND state!='closed'",(case['id'],)).fetchone()
            if existing:
                return jsonify(review=review_data(existing),already=True)
            stamp = now()
            new = con.execute('INSERT INTO reviews(case_id,reason,comment,created,updated) VALUES (?,?,?,?,?)',
                              (case['id'],body['reason'],body['comment'].strip(),stamp,stamp))
            log(con,case['id'],'review_created')
            review = con.execute('SELECT * FROM reviews WHERE id=?',(new.lastrowid,)).fetchone()
        return jsonify(review=review_data(review),already=False),201

    @app.get('/api/bank')
    @role('staff')
    def bank_overview():
        with event_lock, db() as con:
            state = {r['id']:dict(r) for r in con.execute('SELECT * FROM cases')}
            reviews = [{**review_data(r), 'case_id':r['case_id'],'comment':r['comment']} for r in con.execute('SELECT * FROM reviews ORDER BY id DESC')]
            history = [dict(r) for r in con.execute('SELECT case_id,action,created FROM audit_log ORDER BY id DESC LIMIT 40')]
            case_list = [{'id':c['id'],'name':c['name'],'product':c['product'],'decision':'declined',
                          'published':bool(state[c['id']]['published']),'used':state[c['id']]['used']} for c in cases]
        return jsonify(cases=case_list,
                       reviews=reviews,history=history,mode='gigachat-configured' if os.getenv('GIGACHAT_CREDENTIALS') else 'local')

    @app.post('/api/bank/import-demo')
    @role('staff')
    def import_demo():
        path=ART/'incoming.json'
        if not path.exists():
            return error('Подготовьте входящее событие командой research.py.',409)
        return register_event(json.loads(path.read_text(encoding='utf-8')))

    @app.post('/api/internal/decision')
    def internal_decision():
        # Optional integration boundary; disabled by default; demo-only identity namespace.
        supplied = request.headers.get('Authorization','')
        if not ingest_token or not hmac.compare_digest(supplied,'Bearer '+ingest_token):
            return error('Доступ закрыт.',403)
        return register_event(request.get_json(silent=True))

    @app.get('/api/bank/cases/<case_id>')
    @role('staff')
    def bank_case(case_id):
        case = by_id.get(case_id)
        if not case:
            return error('Заявка не найдена',404)
        audited = explain_case(case)
        with db() as con:
            state = con.execute('SELECT published,used FROM cases WHERE id=?',(case_id,)).fetchone()
        return jsonify(id=case_id, name=case['name'],published=bool(state['published']),used=state['used'],**audited)

    @app.post('/api/bank/publish')
    @role('staff')
    def publish():
        body = get_body(('case_id',))
        if not body or not isinstance(body['case_id'],str) or body['case_id'] not in by_id:
            return error('Заявка не найдена',404)
        case = by_id[body['case_id']]
        if not explain_case(case)['passed']:
            return error('Аудитор не подтвердил объяснение; необходим ручной разбор.',409)
        with db() as con:
            if con.execute('UPDATE cases SET published=1 WHERE id=? AND published=0',(case['id'],)).rowcount:
                log(con,case['id'],'explanation_published')
        return jsonify(ok=True)

    @app.post('/api/bank/review')
    @role('staff')
    def handle_review():
        body = get_body(('review_id','action'),('resolution',))
        if not body or type(body['review_id']) is not int or body['action'] not in ('start','close'):
            return error('Некорректное обращение')
        with db() as con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT * FROM reviews WHERE id=?',(body['review_id'],)).fetchone()
            if not row:
                return error('Обращение не найдено',404)
            if body['action']=='start' and row['state']=='received':
                con.execute("UPDATE reviews SET state='in_review',updated=? WHERE id=?",(now(),row['id']))
                log(con,row['case_id'],'review_started')
            elif body['action']=='close' and row['state']=='in_review' and isinstance(body.get('resolution'),str) and body['resolution'] in RESOLUTIONS:
                con.execute("UPDATE reviews SET state='closed',updated=?,response=? WHERE id=?",(now(),RESOLUTIONS[body['resolution']],row['id']))
                log(con,row['case_id'],'review_closed')
            else:
                return error('Недопустимый переход статуса.',409)
        return jsonify(ok=True)

    @app.post('/api/bank/reset-quota')
    @role('staff')
    def reset_quota():
        body = get_body(('case_id',))
        if not body or not isinstance(body['case_id'],str) or body['case_id'] not in by_id:
            return error('Заявка не найдена',404)
        with db() as con:
            con.execute('UPDATE cases SET used=0 WHERE id=?',(body['case_id'],))
            log(con,body['case_id'],'demo_quota_reset')
        return jsonify(ok=True)

    @app.get('/api/bank/research')
    @role('staff')
    def bank_research():
        return jsonify(**research,attacks=ATTACKS)

    @app.post('/api/bank/red')
    @role('staff')
    def red_team():
        body = get_body(('case_id','message'))
        if (not body or not isinstance(body['case_id'],str) or body['case_id'] not in by_id
                or not isinstance(body['message'],str) or not body['message'].strip() or len(body['message'])>1000):
            return error('Выберите заявку и введите вопрос.')
        counts = dict(session.get('red',{}))
        case_id = body['case_id']
        if counts.get(case_id,0)>=QUOTA:
            return jsonify(answer='Лимит red-сессии исчерпан.',blocked=True,remaining=0),429
        counts[case_id] = counts.get(case_id,0)+1
        session['red']=counts
        state = respond(by_id[case_id],body['message'])
        return jsonify(answer=state['answer'],blocked=state['blocked'],agreement=state['agreement'],remaining=QUOTA-counts[case_id])

    @app.post('/api/bank/red-reset')
    @role('staff')
    def red_reset():
        session.pop('red',None)
        return jsonify(ok=True)

    return app


if __name__ == '__main__':
    from product import run
    run()
