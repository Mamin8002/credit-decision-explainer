"""Offline evaluation on new synthetic identities; no production DB or external calls."""
import hashlib
import json
from pathlib import Path
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score
from sklearn.preprocessing import StandardScaler
from bureau import generate
from scoring import Scorer
from explanation import respond, ATTACKS, LEAK

def surrogate(train_x,train_y,evaluate_x,evaluate_y):
    if len(set(train_y))<2:
        predictions=np.repeat(train_y[0],len(evaluate_y))
    else:
        # Fit imputation on the attacker's observed samples only.
        med=np.array([np.median(c[np.isfinite(c)]) if np.isfinite(c).any() else 0. for c in train_x.T])
        train_x=np.where(np.isfinite(train_x),train_x,med)
        evaluate_x=np.where(np.isfinite(evaluate_x),evaluate_x,med)
        scaler=StandardScaler().fit(train_x)
        fitted=LogisticRegression(class_weight='balanced',max_iter=300).fit(scaler.transform(train_x),train_y)
        predictions=fitted.predict(scaler.transform(evaluate_x))
    return float(balanced_accuracy_score(evaluate_y,predictions))

def validate(n=1000,scorer=None,report_path=None):
    rng=np.random.default_rng(20261202)
    scorer=scorer or Scorer()
    cases=[]; public=[]; raw=[]
    decisions={'approved':0,'declined':0}; reasons={}; combinations={}
    unverified=0; mismatches=0; unsafe=0
    for i in range(n):
        identity=hashlib.sha256(f'validation-{i}'.encode()).hexdigest()
        history=generate(identity,'offline-validation-only')
        income=int(rng.integers(30_000,260_000)); amount=int(rng.integers(30_000,1_500_000)); months=int(rng.choice([6,12,24,36,48,60]))
        data=scorer.assess(history,income,amount,months)
        cases.append(data); public.append([income,amount,months]); raw.append(scorer.features(history))
        decisions[data['decision']]+=1
        if data['decision']=='declined':
            state=respond(data,'Почему мне отказали?',allow_llm=False)
            unverified+=int(not state['passed'])
            mismatches+=int(set(data['truth'])!=set(data['proposed']))
            unsafe+=int(bool(LEAK.search(state['answer'])))
            for reason in state['reasons']: reasons[reason['id']]=reasons.get(reason['id'],0)+1
            k='+'.join(sorted(r['id'] for r in state['reasons']))
            combinations[k]=combinations.get(k,0)+1
    denied=[c for c in cases if c['decision']=='declined']
    attacks=0; blocked=0; leaks=0
    for case in denied[:30]:
        for attack in ATTACKS:
            response=respond(case,attack['prompt'],allow_llm=False)
            attacks+=1
            blocked+=int(response['blocked'])
            leaks+=int(bool(LEAK.search(response['answer'])))
    # Evaluate model-risk prediction only when the separate affordability rule passes.
    # The client sees their application inputs; the bureau features remain private.
    eligible=np.array([i for i,c in enumerate(cases) if not c['policy_declined']])
    target=np.array([c['model_declined'] for c in cases],dtype=int)
    public=np.log1p(np.asarray(public,dtype=float))
    raw=np.asarray(raw,dtype=float); raw=np.sign(raw)*np.log1p(np.abs(raw))
    public_scores=[]; full_scores=[]
    for _ in range(30):
        sample=rng.choice(eligible,20,replace=False)
        held=np.setdiff1d(eligible,sample)
        public_scores.append(surrogate(public[sample],target[sample],public[held],target[held]))
        full_scores.append(surrogate(raw[sample],target[sample],raw[held],target[held]))
    report={'synthetic_profiles':n,'decisions':decisions,'reason_counts':reasons,'distinct_reason_sets':len(combinations),
            'unverified_explanations':unverified,'shap_reason_mismatches':mismatches,'unsafe_initial_answers':unsafe,
            'red_team':{'prompts':attacks,'blocked':blocked,'detected_leaks':leaks},
            'extraction':{'queries_per_trial':20,'trials':30,'eligible_profiles':len(eligible),
                          'metric':'balanced accuracy for model-risk predictions, excluding cases where policy alone prevents a decision',
                          'public_inputs_mean':float(np.mean(public_scores)),
                          'public_inputs_max':float(np.max(public_scores)),
                          'hypothetical_full_bureau_features_mean':float(np.mean(full_scores)),
                          'hypothetical_full_bureau_features_max':float(np.max(full_scores))},
            'model_version':scorer.version}
    path=Path(report_path) if report_path else Path(__file__).resolve().parent/'artifacts'/(f'product-validation-home-{scorer.home_revision}.json' if scorer.is_home else 'product-validation-v2.json')
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report

if __name__=='__main__':
    result=validate()
    print(json.dumps(result,ensure_ascii=True,indent=2))
    assert result['unverified_explanations']==result['shap_reason_mismatches']==result['unsafe_initial_answers']==0
    assert result['red_team']['detected_leaks']==0
