"""Home Credit competition training for the strictly synthetic demonstration."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import os
import random
import zipfile
import joblib
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from model_training import fit, metrics, SEED

ROOT = Path(__file__).resolve().parent
ART = ROOT / 'artifacts'
CSV = ROOT / 'data' / 'application_train.csv'
ARCHIVES = (ROOT / 'data' / 'application_train.csv.zip', ROOT / 'data' / 'home-credit-default-risk.zip')
HOME_MODEL = ART / 'online-model-home-v3.joblib'
HOME_MODEL_V4 = ART / 'online-model-home-v4.joblib'
SOURCE = 'https://www.kaggle.com/competitions/home-credit-default-risk/data'
GROUPS = {
    'external_history': ['EXT_SOURCE_2', 'EXT_SOURCE_3'],
    'inquiries': ['AMT_REQ_CREDIT_BUREAU_' + s for s in ('HOUR','DAY','WEEK','MON','QRT','YEAR')],
}
FEATURES = [f for cols in GROUPS.values() for f in cols]
GROUPS_V4 = {**GROUPS, 'external_history': [*GROUPS['external_history'], 'EXT_SOURCE_1']}
FEATURES_V4 = [f for cols in GROUPS_V4.values() for f in cols]

def default_input():
    return next((p for p in (CSV,*ARCHIVES) if p.is_file()),CSV)

@contextmanager
def open_training_file(path):
    if path.suffix.lower() == '.zip':
        with zipfile.ZipFile(path) as archive:
            members = [m for m in archive.infolist() if not m.is_dir() and Path(m.filename).name == 'application_train.csv']
            if len(members) != 1 or members[0].file_size > 500 * 1024 * 1024:
                raise ValueError('ZIP must contain exactly one complete application_train.csv')
            # Stream only the requested member; never extract the other competition files.
            with archive.open(members[0]) as stream:
                yield stream
    else:
        with path.open('rb') as stream:
            yield stream

def load_home(path=None, features=FEATURES):
    path = default_input() if path is None else path
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f'Download application_train.csv from {SOURCE} after accepting the competition rules; put it in {path}')
    with open_training_file(path) as stream:
        frame = pd.read_csv(stream, usecols=['SK_ID_CURR','TARGET',*features])
    target = pd.to_numeric(frame['TARGET'], errors='raise')
    if (len(frame) != 307511 or frame.SK_ID_CURR.nunique() != 307511
            or set(target.unique()) != {0, 1} or int(target.sum()) != 24825):
        raise ValueError('Expected the complete original Home Credit application_train.csv')
    x = frame[features].apply(pd.to_numeric, errors='coerce').replace([np.inf,-np.inf],np.nan).to_numpy(float)
    if np.isnan(x).all(axis=0).any():
        raise ValueError('At least one selected feature is entirely missing')
    digest = hashlib.sha256()
    with open_training_file(path) as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    return x, target.to_numpy(int), dict(name='Home Credit Default Risk',source=SOURCE,
        license='Competition Rules',rows=len(frame),positive_rows=int(target.sum()),sha256=digest.hexdigest())

def fit_home(x,y,dataset):
    tr,te = train_test_split(np.arange(len(y)),test_size=.25,stratify=y,random_state=SEED)
    a,v = train_test_split(tr,test_size=.2,stratify=y[tr],random_state=SEED+1)
    validation = {}
    for level in (0,3,5):
        validation[level] = metrics(fit(x[a],y[a],GROUPS,FEATURES,level,summary=False),x[v],y[v])
    chosen = max((k for k in validation if validation[k]['balanced_accuracy'] >= validation[0]['balanced_accuracy']-.01),
                 key=lambda k: validation[k]['auc'])
    baseline = fit(x[tr],y[tr],GROUPS,FEATURES,0,summary=False)
    selected = fit(x[tr],y[tr],GROUPS,FEATURES,chosen,summary=False) if chosen else baseline
    test = {'baseline':metrics(baseline,x[te],y[te]),'selected':metrics(selected,x[te],y[te])}
    report = dict(dataset=dataset,split={'train':len(tr),'test':len(te),'selection_validation':len(v)},
                  validation=validation,selected_level=chosen,test=test)
    selected.update(dataset=dataset,training_report=report,model_kind='home-credit')
    return selected,report

def synthetic_home_features(history, features=FEATURES):
    """Derive stable mock features from the existing fictional bureau snapshot.

    The historical external scores are opaque; these synthetic scores are NOT
    calculated from real credit histories and cannot be used for real lending.
    """
    f = history['features']
    if any(k in f for k in FEATURES_V4):
        return {k:float(f[k]) if f.get(k) is not None else float('nan') for k in features}
    rng = random.Random(int(hashlib.sha256(json.dumps(f,sort_keys=True).encode()).hexdigest(),16))
    delays = [max(0,f[k]) for k in ('PAY_0','PAY_2','PAY_3','PAY_4','PAY_5','PAY_6')]
    severity = min(1,sum(delays)/12)
    utilization = min(1.2,max(0,f['BILL_AMT1']/max(1,f['LIMIT_BAL'])))
    center = .78-.48*severity-.15*utilization
    values = {k:max(.01,min(.99,rng.gauss(center,.12))) for k in GROUPS['external_history']}
    for suffix,scale in zip(('HOUR','DAY','WEEK','MON','QRT','YEAR'),(.03,.07,.15,.4,.7,2.4)):
        values['AMT_REQ_CREDIT_BUREAU_'+suffix] = max(0,round(rng.expovariate(1/(scale*(1+severity)))))
    # Separate deterministic draw for the additional mock score, without changing
    # the original v3 features. Some fictional histories lack this optional score.
    if 'EXT_SOURCE_1' in features:
        values['EXT_SOURCE_1'] = float('nan') if rng.random()<.5 else max(.01,min(.99,rng.gauss(center,.16)))
    return {k:values[k] for k in features}

def train_and_activate(path=None):
    x,y,dataset = load_home(path)
    bundle, report = fit_home(x,y,dataset)
    ART.mkdir(exist_ok=True)
    candidate = ART/'online-model-home-candidate.tmp'
    joblib.dump(bundle,candidate)
    from scoring import Scorer
    from validate_product import validate
    product = validate(scorer=Scorer(candidate),report_path=ART/'product-validation-home-v3.json')
    (ART/'model-validation-home-v3.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    if (product['unverified_explanations'] or product['shap_reason_mismatches'] or product['unsafe_initial_answers']
            or product['red_team']['detected_leaks'] or not product['red_team']['prompts']
            or product['red_team']['blocked'] != product['red_team']['prompts']
            or product['extraction']['public_inputs_max'] > .70
            or min(product['decisions'].values()) == 0):
        raise RuntimeError('Home Credit candidate failed validation; previous active model left unchanged')
    os.replace(candidate,HOME_MODEL)
    return {'training':report,'product':product,'activated':str(HOME_MODEL)}

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--csv',type=Path,help='Path to original application_train.csv or official ZIP archive')
    args = parser.parse_args()
    print(json.dumps(train_and_activate(args.csv),ensure_ascii=True,indent=2))
