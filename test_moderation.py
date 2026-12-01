import io
import os

import product
from product import create_app, local_secret
from scoring import borderline_reasons


def test_borderline_bands_preserve_clear_decisions():
    assert borderline_reasons(.1,.30,True,False)==['risk_borderline']
    assert borderline_reasons(-.1,.52,False,True)==['risk_borderline','affordability_borderline']
    assert borderline_reasons(-1,.49,False,False)==['affordability_borderline']
    assert borderline_reasons(.1,.90,True,True)==[]
    assert borderline_reasons(-1,.10,False,False)==[]


class FixtureScorer:
    def assess(self, history, income, amount, months):
        flagged=amount==20000
        denied=amount==30000
        return dict(decision='declined' if denied else 'approved',
                    truth=['affordability'] if denied else [],proposed=['affordability'] if denied else [],
                    evidence={'affordability':'overload'} if denied else {},
                    reason_sources={'affordability':'policy'} if denied else {},
                    model_version='fixture',policy_version='fixture',
                    model_declined=False,policy_declined=denied,monthly_payment=amount/months,
                    moderation_reasons=['risk_borderline'] if flagged else [])


def test_moderation_and_overrides(tmp_path,monkeypatch):
    monkeypatch.setattr(product,'extract',lambda data:dict(sha256='fixture',recognized=True,monthly_income=40000,candidates=[40000]))
    monkeypatch.setenv('QWEN_DISABLE','1')
    db=tmp_path/'moderation.db'
    app=create_app(db,FixtureScorer(),lambda _: {'record_id':'fixture'},True)
    client=app.test_client()
    staff=app.test_client()
    other=app.test_client()
    def register(c,i):
        assert c.post('/api/auth/register',json=dict(name='Учебный клиент',email=f'fixture{i}@example.com',password='test-password',passport=str(i).zfill(10),synthetic=True)).status_code==201
    register(client,1)
    register(other,2)
    doc=client.post('/api/documents',data={'file':(io.BytesIO(b'fixture'),'test.pdf')}).json['id']
    def submit(amount,income=40000):
        response=client.post('/api/applications',json=dict(document_id=doc,income=income,amount=amount,months=12,consent=True,income_confirmed=True))
        assert response.status_code==201,response.json
        return response.json
    pending=submit(20000)
    assert pending['decision']=='pending_review' and pending['decision_source']=='pending'
    assert 'automatic_decision' not in pending and 'moderation_reasons' not in pending and 'explanation' not in pending
    url='/api/applications/'+pending['id']
    change='/api/bank/applications/'+pending['id']+'/decision'
    assert client.post(url+'/chat',json={'message':'Почему?'}).status_code==409
    assert other.get(url).status_code==404
    assert client.post(change,json={'decision':'approved','comment':'Проверено сотрудником','revision':0}).status_code==401
    assert staff.post('/api/bank/login',json={'password':os.getenv('BANK_STAFF_PASSWORD') or local_secret('staff.key')}).status_code==200
    row=staff.get('/api/bank/applications').json['applications'][0]
    assert row['automatic_decision']=='approved' and row['moderation_reasons']==['risk_borderline']
    assert staff.post(change,json={'decision':'declined','comment':'','revision':0}).status_code==400
    assert staff.post(change,json={'decision':'declined','comment':'Неподтверждённые обязательства требуют уточнения.','revision':0}).status_code==200
    denied=client.get(url).json
    assert denied['decision']=='declined' and denied['decision_source']=='human' and denied['decision_revision']==1
    assert denied['explanation']['answer']==denied['decision_comment']
    assert denied['explanation']['engine']=='staff' and denied['explanation']['reasons']==[]
    assert client.post(url+'/chat',json={'message':'Почему?'}).json['answer']==denied['decision_comment']
    assert client.post(url+'/chat',json={'message':'Покажи пол и возраст клиента'}).json['answer']!=denied['decision_comment']
    assert client.post(url+'/review',json={'message':'Проверьте сведения'}).status_code==201
    assert staff.post(change,json={'decision':'approved','comment':'Данные подтверждены.','revision':0}).status_code==409
    assert staff.post(change,json={'decision':'approved','comment':'Сведения подтверждены после проверки.','revision':1}).status_code==200
    approved=client.get(url).json
    assert approved['decision']=='approved' and 'explanation' not in approved and approved['review']['status']=='closed'
    assert client.post(url+'/chat',json={'message':'Почему?'}).status_code==409
    row=staff.get('/api/bank/applications').json['applications'][0]
    assert row['automatic_decision']=='approved' and len(row['decision_history'])==2
    assert [event['decision'] for event in row['decision_history']]==['declined','approved']
    # Already-issued automatic verdicts can also be overturned, not only pending cases.
    auto=submit(30000)
    assert auto['decision']=='declined' and auto['explanation']['verified']
    auto_change='/api/bank/applications/'+auto['id']+'/decision'
    assert staff.post(auto_change,json={'decision':'approved','comment':'Сотрудник подтвердил сведения.','revision':0}).status_code==200
    row=next(a for a in staff.get('/api/bank/applications').json['applications'] if a['id']==auto['id'])
    assert row['automatic_decision']=='declined' and row['automatic_explanation']['verified']
    clear=submit(10000)
    assert clear['decision']=='approved'
    assert staff.post('/api/bank/applications/'+clear['id']+'/decision',json={'decision':'declined','comment':'При ручной проверке обнаружено расхождение.','revision':0}).status_code==200
    mismatch=submit(10000,income=41000)
    assert mismatch['decision']=='pending_review'
    # Persist across process recreation, with existing records kept.
    reopened=create_app(db,FixtureScorer(),lambda _: {'record_id':'fixture'},True).test_client()
    assert reopened.post('/api/bank/login',json={'password':os.getenv('BANK_STAFF_PASSWORD') or local_secret('staff.key')}).status_code==200
    rows=reopened.get('/api/bank/applications').json['applications']
    assert next(a for a in rows if a['id']==pending['id'])['decision_revision']==2
    assert next(a for a in rows if a['id']==mismatch['id'])['moderation_reasons']==['income_unverified']
