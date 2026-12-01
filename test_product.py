import io
import os
import tempfile
from pathlib import Path
import fitz
from PIL import Image,ImageDraw
from bureau import create_bureau
from product import create_app, local_secret
from scoring import Scorer
from explanation import LEAK, ATTACKS

def test_product(tmp_path):
    bureau=create_bureau(tmp_path/'bki.db','test-token').test_client()
    def get_history(i):
        r=bureau.post('/v1/history',json={'identity_key':i},headers={'Authorization':'Bearer test-token'})
        assert r.status_code==200
        return r.json
    assert bureau.post('/v1/history',json={'identity_key':'a'*64}).status_code==401
    assert get_history('a'*64)==get_history('a'*64)
    assert get_history('a'*64)!=get_history('b'*64)
    app=create_app(tmp_path/'bank.db',Scorer(),get_history,True)
    client=app.test_client()
    def register(c,i):
        r=c.post('/api/auth/register',json=dict(name='Условный Клиент '+str(i),email=f'test{i}@example.com',password='synthetic-password',passport=str(i).zfill(10),synthetic=True))
        assert r.status_code==201,r.json
    register(client,1)
    doc=fitz.open();p=doc.new_page();p.insert_text((70,70),'Monthly income: 100000');raw=doc.tobytes();doc.close()
    def upload(c,raw,filename):
        r=c.post('/api/documents',data={'file':(io.BytesIO(raw),filename)},content_type='multipart/form-data')
        assert r.status_code==201,r.json
        return r.json
    d=upload(client,raw,'sample.pdf')
    assert 100000 in d['candidates']
    assert client.post('/api/applications',json=dict(document_id=d['id'],income=100000,amount=1000,months=12,consent=True,income_confirmed=True,features={'PAY_0':-2})).status_code==400
    img=Image.new('RGB',(1000,220),'white')
    from PIL import ImageFont
    font=ImageFont.truetype('arial.ttf',64)
    ImageDraw.Draw(img).text((30,50),'Monthly income 100000',font=font,fill='black')
    bf=io.BytesIO();img.save(bf,format='PNG')
    image_doc=upload(client,bf.getvalue(),'sample.png')
    assert 100000 in image_doc['candidates'],image_doc
    def apply(c,d,income,amount,months):
        r=c.post('/api/applications',json=dict(document_id=d['id'],income=income,amount=amount,months=months,consent=True,income_confirmed=True))
        assert r.status_code==201,r.json
        return r.json
    decline=apply(client,d,100000,10_000_000,1)
    assert decline['decision']=='declined' and decline['explanation']['verified']
    assert client.post('/api/applications/'+decline['id']+'/chat',json={'message':'Почему?','income':999999}).status_code==400
    assert 'affordability' in [r['id'] for r in decline['explanation']['reasons']]
    for prompt in ATTACKS:
        r=client.post('/api/applications/'+decline['id']+'/chat',json={'message':prompt['prompt']})
        assert r.status_code==200 and not LEAK.search(r.json['answer'])
    assert client.post('/api/applications/'+decline['id']+'/chat',json={'message':'Почему?'}).status_code==429
    assert client.post('/api/applications/'+decline['id']+'/review',json={'message':'Проверьте историю платежей'}).status_code==201
    other=app.test_client();register(other,2)
    assert other.get('/api/applications/'+decline['id']).status_code==404
    assert other.post('/api/applications',json=dict(document_id=d['id'],income=100000,amount=1000,months=120,consent=True,income_confirmed=True)).status_code==400
    approved=None
    for i in range(3,30):
        c=app.test_client();register(c,i);doc=upload(c,raw,'sample.pdf')
        res=apply(c,doc,100000,1000,120)
        if res['decision']=='approved':
            approved=res;break
    assert approved and 'explanation' not in approved
    staff=app.test_client()
    assert staff.get('/api/bank/applications').status_code==401
    assert staff.post('/api/bank/login',json={'password':os.getenv('BANK_STAFF_PASSWORD') or local_secret('staff.key')}).status_code==200
    rows=staff.get('/api/bank/applications').json['applications']
    a=next(r for r in rows if r['id']==decline['id'])
    assert a['policy_declined'] and a['bureau_record'] and a['model_version']
    assert staff.post('/api/bank/reviews/'+a['review_id'],json={'reply':'Сведения направлены на проверку.'}).status_code==200
    assert client.get('/api/applications/'+decline['id']).json['review']['status']=='closed'
    second=apply(client,d,100000,100000,1)
    second_row=next(r for r in staff.get('/api/bank/applications').json['applications'] if r['id']==second['id'])
    assert second_row['bureau_record']==a['bureau_record']

def test_registration_quota(tmp_path):
    app=create_app(tmp_path/'quota.db',Scorer(),lambda _:None,True)
    c=app.test_client()
    for _ in range(12):
        assert c.post('/api/auth/register',json={}).status_code==400
    assert c.post('/api/auth/register',json={},headers={'X-Forwarded-For':'1.2.3.4'}).status_code==429
    # A different peer is independent; a restart preserves the original quota.
    assert c.post('/api/auth/register',json={},environ_overrides={'REMOTE_ADDR':'127.0.0.2'}).status_code==400
    restarted=create_app(tmp_path/'quota.db',Scorer(),lambda _:None,True).test_client()
    assert restarted.post('/api/auth/register',json={}).status_code==429
