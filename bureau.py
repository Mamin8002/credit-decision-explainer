"""Independent, local mock credit bureau. No real credit reports or identity data."""
from pathlib import Path
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import random
from flask import Flask, request, jsonify

ROOT=Path(__file__).resolve().parent
def service_key():
    path=ROOT/'artifacts'/'bureau.key'
    path.parent.mkdir(exist_ok=True)
    try:
        with path.open('x',encoding='ascii') as f: f.write(secrets.token_hex(32))
    except FileExistsError: pass
    return path.read_text(encoding='ascii').strip()

def generate(identity, key):
    rng=random.Random(int(hmac.new(key.encode(),identity.encode(),hashlib.sha256).hexdigest(),16))
    band=rng.choices(['low','medium','high'],[.52,.32,.16])[0]
    limit=rng.randrange(40,550)*1000
    features={'LIMIT_BAL':limit}
    balances=[]; payments=[]; delays=[]
    for i,field in enumerate(['PAY_0','PAY_2','PAY_3','PAY_4','PAY_5','PAY_6']):
        late=rng.choices([-1,0,1,2,3], {'low':[30,65,5,0,0],'medium':[10,43,23,19,5],'high':[1,9,15,45,30]}[band])[0]
        balance=round(limit*rng.uniform(*{'low':(.02,.38),'medium':(.25,.8),'high':(.65,1.12)}[band]))
        payment=round(balance*rng.uniform(*{'low':(.1,.65),'medium':(.03,.18),'high':(0,.055)}[band]))
        features[field]=late
        features[f'BILL_AMT{i+1}']=balance
        features[f'PAY_AMT{i+1}']=payment
        balances.append(balance); payments.append(payment); delays.append(late)
    return {'features':features,'monthly_obligations':round(balances[0]*.035),'open_accounts':rng.randint(1,5),'source':'synthetic-bureau','record_id':secrets.token_hex(8)}

def create_bureau(db=None,key=None):
    app=Flask(__name__)
    key=key or service_key()
    db=Path(db or ROOT/'artifacts'/'bureau.db')
    db.parent.mkdir(exist_ok=True)
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS histories (identity TEXT PRIMARY KEY, data TEXT NOT NULL)')
    @app.get('/health')
    def health(): return {'status':'ok','source':'synthetic-bureau'}
    @app.post('/v1/history')
    def history():
        if not hmac.compare_digest(request.headers.get('Authorization',''),'Bearer '+key):
            return {'error':'Unauthorized'},401
        body=request.get_json(silent=True)
        identity=body.get('identity_key','') if isinstance(body,dict) and set(body)=={'identity_key'} else ''
        if not isinstance(identity,str) or len(identity)!=64 or any(c not in '0123456789abcdef' for c in identity):
            return {'error':'Invalid synthetic identity'},400
        with sqlite3.connect(db,timeout=10) as conn:
            conn.execute('BEGIN IMMEDIATE')
            row=conn.execute('SELECT data FROM histories WHERE identity=?',(identity,)).fetchone()
            if row: data=json.loads(row[0])
            else:
                data=generate(identity,key)
                conn.execute('INSERT INTO histories VALUES (?,?)',(identity,json.dumps(data)))
        return jsonify(data)
    return app

if __name__=='__main__':
    create_bureau().run(host='127.0.0.1',port=8001,threaded=True)
