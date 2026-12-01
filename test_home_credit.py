import hashlib
import zipfile
import joblib
import numpy as np
import pytest
from bureau import generate
from explanation import LEAK, respond
from home_credit import FEATURES, fit_home, load_home, synthetic_home_features, open_training_file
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
