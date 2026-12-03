"""Reproducible model selection on historical default data, without demographic fields."""
import json
from pathlib import Path
import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, balanced_accuracy_score, accuracy_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from research import load_data, SEED

ART=Path(__file__).resolve().parent/'artifacts'
MODEL=ART/'online-model-v2.joblib'

def basis(raw, spec):
    a=np.asarray(raw,dtype=float)
    missing=np.isnan(a)
    a=np.where(np.isnan(a),spec['median'],a)
    a=np.clip(a,spec['lo'],spec['hi'])
    z=np.sign(a)*np.log1p(np.abs(a))
    out=[z]
    for k in spec['knots']:
        out.append(np.maximum(z-k,0))
    if spec['summary']:
        delays=a[:,1:7]
        out.extend([np.max(delays,axis=1)[:,None],np.sum(delays>0,axis=1)[:,None],
                    np.sum(delays[:,:3]>0,axis=1)[:,None]])
    if spec.get('missing_indicators'):
        out.append(missing.astype(float))
    for i,j in spec.get('interaction_pairs', []):
        out.append((z[:,i]*z[:,j])[:,None])
    return np.concatenate(out,axis=1)

def fit(raw,y,groups,features,level,summary=True,missing_indicators=False,interaction_pairs=()):
    raw=np.asarray(raw,dtype=float)
    med=np.nanmedian(raw,axis=0)
    filled=np.where(np.isnan(raw),med,raw)
    lo,hi=np.quantile(filled,[.005,.995],axis=0)
    z=np.clip(filled,lo,hi); z=np.sign(z)*np.log1p(np.abs(z))
    knots=np.quantile(z,[.2,.5,.8] if level==3 else [.1,.25,.5,.75,.9],axis=0) if level else []
    pairs=[]
    for first,second in interaction_pairs:
        if first==second or not any(first in cols and second in cols for cols in groups.values()):
            raise ValueError('Interactions must belong to one explanation group')
        pairs.append((features.index(first),features.index(second)))
    spec=dict(median=med,lo=lo,hi=hi,knots=knots,summary=bool(level and summary),
              missing_indicators=bool(missing_indicators),interaction_pairs=pairs)
    names=list(features)
    for i in range(len(knots)): names.extend(f'{f}__k{i}' for f in features)
    if spec['summary']: names.extend(['arrears_max','arrears_count','arrears_recent_count'])
    if missing_indicators: names.extend(f'{f}__missing' for f in features)
    names.extend(f'{features[i]}__pair_{features[j]}' for i,j in pairs)
    expanded={g:[f for f in names if f in cols or f.split('__')[0] in cols or (g=='arrears' and f.startswith('arrears_'))] for g,cols in groups.items()}
    a=basis(raw,spec)
    scaler=StandardScaler().fit(a)
    a=scaler.transform(a)
    model=LogisticRegression(class_weight='balanced',max_iter=1000,C=.3 if level else 1,random_state=SEED).fit(a,y)
    background=a[np.random.default_rng(SEED).choice(len(a),256,replace=False)]
    return dict(model=model,scaler=scaler,spec=spec,background=background,features=features,groups=groups,
                expanded_features=names,expanded_groups=expanded,level=level)

def transform(bundle,raw):
    return bundle['scaler'].transform(basis(raw,bundle['spec']))

def metrics(bundle,x,y):
    z=transform(bundle,x); model=bundle['model']
    return {k:float(v) for k,v in dict(auc=roc_auc_score(y,model.predict_proba(z)[:,1]),
             accuracy=accuracy_score(y,model.predict(z)),balanced_accuracy=balanced_accuracy_score(y,model.predict(z))).items()}

def train(path=MODEL):
    x,y,groups,features,dataset=load_data()
    tr,te,yt,ye=train_test_split(x,y,test_size=.25,stratify=y,random_state=SEED)
    a,v,ya,yv=train_test_split(tr,yt,test_size=.2,stratify=yt,random_state=SEED+1)
    validation={}
    for level in (0,3,5):
        candidate=fit(a,ya,groups,features,level)
        validation[level]=metrics(candidate,v,yv)
    # Select only using validation, keeping balanced accuracy from deteriorating materially.
    eligible=[k for k in validation if validation[k]['balanced_accuracy']>=validation[0]['balanced_accuracy']-.01]
    chosen=max(eligible,key=lambda k:validation[k]['auc'])
    baseline=fit(tr,yt,groups,features,0)
    selected=fit(tr,yt,groups,features,chosen) if chosen else baseline
    test={'baseline':metrics(baseline,te,ye),'selected':metrics(selected,te,ye)}
    report=dict(dataset=dataset,split={'train':len(tr),'test':len(te),'selection_validation':len(v)},validation=validation,
                selected_level=chosen,test=test)
    selected['dataset']=dataset
    selected['training_report']=report
    path.parent.mkdir(exist_ok=True)
    # Write atomically: a crash cannot leave a partial model for the service.
    temp=path.with_suffix('.tmp')
    joblib.dump(selected,temp); temp.replace(path)
    (path.parent/'model-validation-v2.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report

if __name__=='__main__':
    print(json.dumps(train(),indent=2))
