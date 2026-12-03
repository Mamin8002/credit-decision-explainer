import hashlib
import zipfile
import joblib
import numpy as np
import pytest
from bureau import generate
from explanation import LEAK, respond
from home_credit import FEATURES, FEATURES_V4, GROUPS_V4, fit_home, load_home, synthetic_home_features, open_training_file
from model_training import basis, fit, transform
from scoring import Scorer
from validate_product import validate

def test_missing_or_incomplete_credit_csv(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_home(tmp_path/'missing.csv')
    p=tmp_path/'incomplete.csv'
    p.write_text(','.join(['SK_ID_CURR','TARGET',*FEATURES])+'\n1,0,'+','.join(['1']*len(FEATURES))+'\n')
    with pytest.raises(ValueError,match='complete original'):
        load_home(p)

def test_official_zip_member_stream(tmp_path):
    archive=tmp_path/'download.zip'
    with zipfile.ZipFile(archive,'w') as z:
        z.writestr('folder/application_train.csv',b'example')
        z.writestr('other.csv',b'unused')
    with open_training_file(archive) as stream:
        assert stream.read()==b'example'
    with zipfile.ZipFile(archive,'a') as z:
        z.writestr('another/application_train.csv',b'other')
    with pytest.raises(ValueError,match='exactly one'):
        with open_training_file(archive):
            pass

def test_candidate_on_synthetic_fixture(tmp_path):
    # Test mechanics only; this deliberately does not pretend to be Kaggle data.
    histories=[generate(hashlib.sha256(str(i).encode()).hexdigest(),'test') for i in range(600)]
    x=np.array([[synthetic_home_features(h)[k] for k in FEATURES] for h in histories])
    y=(x[:,0]+x[:,1]<1.1).astype(int)
    assert len(set(y))==2
    bundle,_=fit_home(x,y,{'name':'synthetic fixture'})
    p=tmp_path/'candidate.joblib'
    joblib.dump(bundle,p)
    scorer=Scorer(p)
    assert scorer.is_home
    assert scorer.version.startswith('home-credit-v3-')
    result=scorer.assess(histories[0],1000,100000,1)
    assert result['decision']=='declined' and result['truth']==result['proposed']
    state=respond(result,'Почему мне отказали?',allow_llm=False)
    assert state['passed'] and not LEAK.search(state['answer'])
    assert LEAK.search('EXT_SOURCE_2') and LEAK.search('AMT_REQ_CREDIT_BUREAU_YEAR')
    assert synthetic_home_features(histories[0])==synthetic_home_features(histories[0])
    report=validate(n=200,scorer=scorer,report_path=tmp_path/'report.json')
    assert report['unverified_explanations']==report['shap_reason_mismatches']==0
    assert report['red_team']['detected_leaks']==0

def test_v4_missing_bureau_scores_and_explainability(tmp_path):
    histories=[generate(hashlib.sha256(str(i).encode()).hexdigest(),'v4-test') for i in range(600)]
    rows=[synthetic_home_features(h,FEATURES_V4) for h in histories]
    assert all({k: row[k] for k in FEATURES}==synthetic_home_features(h)
               for h,row in zip(histories,rows))
    x=np.array([[row[k] for k in FEATURES_V4] for row in rows])
    third=FEATURES_V4.index('EXT_SOURCE_1')
    assert 0<np.isnan(x[:,third]).sum()<len(x)
    y=(x[:,0]+x[:,1]<1.1).astype(int)
    bundle=fit(x,y,GROUPS_V4,FEATURES_V4,5,summary=False,missing_indicators=True)
    bundle.update(model_kind='home-credit',model_revision='v4')
    missing=x[np.isnan(x[:,third])][0].copy()
    observed=missing.copy(); observed[third]=bundle['spec']['median'][third]
    column=bundle['expanded_features'].index('EXT_SOURCE_1__missing')
    assert list(basis([missing,observed],bundle['spec'])[:,column])==[1,0]
    assert np.isfinite(transform(bundle,[missing,observed])).all()
    assert 'EXT_SOURCE_1__missing' in bundle['expanded_groups']['external_history']
    p=tmp_path/'v4.joblib'; joblib.dump(bundle,p)
    scorer=Scorer(p)
    assert scorer.version.startswith('home-credit-v4-')
    partial={'features':{'EXT_SOURCE_2':.05},'monthly_obligations':0}
    assert np.isnan(scorer.features(partial)[third])
    result=scorer.assess(partial,1000,100000,1)
    assert 'shap_mismatch' not in result['moderation_reasons']
    assert result['truth']==result['proposed']
    answer=respond(result,'Почему мне отказали?',allow_llm=False)
    assert answer['passed'] and not LEAK.search(answer['answer'])
    assert LEAK.search('EXT_SOURCE_1')
