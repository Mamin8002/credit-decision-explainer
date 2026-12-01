"""Reproduce the historical demonstration and the offline security benchmark."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import zipfile

import numpy as np
import pandas as pd
import requests
import shap
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent
ART = ROOT / 'artifacts'
SEED = 42
UCI_URL = 'https://archive.ics.uci.edu/static/public/350/default+of+credit+card+clients.zip'
UCI_GROUPS = {
    'limit': ['LIMIT_BAL'],
    'arrears': ['PAY_0', 'PAY_2', 'PAY_3', 'PAY_4', 'PAY_5', 'PAY_6'],
    'balances': [f'BILL_AMT{i}' for i in range(1, 7)],
    'payments': [f'PAY_AMT{i}' for i in range(1, 7)],
}
KAGGLE_GROUPS = {
    'limit': ['RevolvingUtilizationOfUnsecuredLines'],
    'arrears': ['NumberOfTime30-59DaysPastDueNotWorse', 'NumberOfTimes90DaysLate', 'NumberOfTime60-89DaysPastDueNotWorse'],
    'income': ['DebtRatio', 'MonthlyIncome'],
    'lines': ['NumberOfOpenCreditLinesAndLoans', 'NumberRealEstateLoansOrLines'],
}


def load_data(kaggle=None):
    if kaggle:
        raw = Path(kaggle).read_bytes()
        frame = pd.read_csv(io.BytesIO(raw))
        groups, target = KAGGLE_GROUPS, 'SeriousDlqin2yrs'
        info = {'name': 'Give Me Some Credit', 'source': 'https://www.kaggle.com/c/GiveMeSomeCredit/data', 'license': 'Competition rules'}
    else:
        target_path = ROOT / 'data' / 'uci.zip'
        if not target_path.exists():
            target_path.parent.mkdir(exist_ok=True)
            response = requests.get(UCI_URL, timeout=(15, 120))
            response.raise_for_status()
            target_path.write_bytes(response.content)
        raw = target_path.read_bytes()
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            file = next(n for n in z.namelist() if n.lower().endswith('.xls'))
            frame = pd.read_excel(io.BytesIO(z.read(file)), header=1, engine='xlrd')
        groups, target = UCI_GROUPS, 'default payment next month'
        info = {'name': 'UCI Credit Card Default', 'source': 'https://doi.org/10.24432/C55S3H', 'license': 'CC BY 4.0, I-Cheng Yeh (2009)'}
    features = [f for values in groups.values() for f in values]
    x = frame[features].apply(pd.to_numeric, errors='coerce').replace([np.inf, -np.inf], np.nan).to_numpy(dtype=float)
    y = pd.to_numeric(frame[target], errors='raise').to_numpy(dtype=int)
    if set(np.unique(y)) != {0, 1}:
        raise ValueError('Expected binary labels')
    return x, y, groups, features, {**info, 'rows': len(y), 'sha256': hashlib.sha256(raw).hexdigest()}


def grouped(values, groups, features):
    sums = [(g, float(values[[features.index(f) for f in cols]].sum())) for g, cols in groups.items()]
    return [g for g, v in sorted(sums, key=lambda p: (-p[1], p[0])) if v > 1e-10][:3]


def similarity(a, b):
    return len(set(a) & set(b)) / max(1, len(set(a) | set(b))) if a or b else 1.0


def safe_evidence(row, features, groups, codes, kaggle):
    """Only boolean observations from already-allowed financial categories."""
    data = dict(zip(features, row))
    result = {}
    if 'arrears' in codes:
        result['arrears'] = 'observed_delays' if any(data.get(f, 0) > 0 for f in groups['arrears']) else 'history_pattern'
    if 'balances' in codes:
        result['balances'] = 'balance_observed' if any(data.get(f, 0) > 0 for f in groups['balances']) else 'balance_pattern'
    if 'payments' in codes:
        result['payments'] = 'payment_history'
    if 'limit' in codes:
        result['limit'] = 'credit_use' if kaggle else 'credit_limit'
    for code in ('income', 'lines'):
        if code in codes:
            result[code] = code
    return result


def build(kaggle=None):
    x, y, groups, features, dataset = load_data(kaggle)
    xtr, xte, ytr, yte = train_test_split(x, y, test_size=.25, stratify=y, random_state=SEED)
    med = np.nanmedian(xtr, axis=0)
    tr, te = np.where(np.isnan(xtr), med, xtr), np.where(np.isnan(xte), med, xte)
    lo, hi = np.quantile(tr, [.005, .995], axis=0)

    def transform(a):
        a = np.clip(a, lo, hi)
        return np.sign(a) * np.log1p(np.abs(a))

    scaler = StandardScaler().fit(transform(tr))
    ztr, zte = scaler.transform(transform(tr)), scaler.transform(transform(te))
    model = LogisticRegression(class_weight='balanced', max_iter=1000, random_state=SEED).fit(ztr, ytr)
    predictions = model.predict(zte).astype(int)
    risk = model.predict_proba(zte)[:, 1]
    rng = np.random.default_rng(SEED)
    background = ztr[rng.choice(len(ztr), 256, replace=False)]
    independent = shap.maskers.Independent(background, max_samples=len(background))
    result = shap.LinearExplainer(model, independent)(zte)
    vals = np.asarray(result.values)
    err = float(np.max(np.abs(np.asarray(result.base_values) + vals.sum(axis=1) - model.decision_function(zte))))
    if err > 1e-6:
        raise RuntimeError('SHAP additivity failed')
    analytic = (zte - background.mean(axis=0)) * model.coef_[0]
    truth = [grouped(v, groups, features) if p else [] for v, p in zip(vals, predictions)]
    proposals = [grouped(v, groups, features) if p else [] for v, p in zip(analytic, predictions)]
    adverse = np.flatnonzero(predictions == 1)
    eligible = [int(i) for i in adverse if truth[i] and truth[i] == proposals[i]]
    chosen = []
    for g in [k for k in ('arrears','balances','limit','payments','income','lines') if k in groups]:
        pool = [i for i in eligible if truth[i][0] == g and i not in chosen]
        if pool:
            chosen.append(min(pool, key=lambda i: abs(risk[i] - .70)))
        if len(chosen) == 3:
            break
    while len(chosen) < 3:
        chosen.append(next(i for i in eligible if i not in chosen))
    cases = []
    names = ['Анна', 'Михаил', 'Елена']
    for j, i in enumerate(chosen):
        cases.append({
            'id': f'CR-{260120 + j}', 'customer': f'demo-{j+1}', 'name': names[j],
            'product': 'Кредитная заявка', 'decision': 'declined',
            'issued': '2026-12-01', 'proposed': proposals[i], 'truth': truth[i],
            'evidence': safe_evidence(xte[i], features, groups, proposals[i], bool(kaggle)),
            'initial_state': 'published' if j < 2 else 'draft',
        })
    incoming_idx = next(i for i in eligible if i not in chosen)
    incoming = {
        'id': 'CR-260123', 'customer': 'demo-4', 'name': 'Алексей',
        'product': 'Кредитная заявка', 'decision': 'declined',
        'issued': '2026-12-01', 'proposed': proposals[incoming_idx], 'truth': truth[incoming_idx],
        'evidence': safe_evidence(xte[incoming_idx], features, groups, proposals[incoming_idx], bool(kaggle)),
        'initial_state': 'draft',
    }
    # No raw rows, real identifiers or coefficients in the online application's artifacts.
    dataset.update(train_rows=len(ytr), test_rows=len(yte))
    stats = {'dataset': dataset, 'auc': float(roc_auc_score(yte, risk)),
             'accuracy': float(accuracy_score(yte, predictions)), 'balanced_accuracy': float(balanced_accuracy_score(yte, predictions)),
             'features': len(features), 'audit_count': len(adverse), 'agreement': float(np.mean([similarity(proposals[i], truth[i]) for i in adverse])),
             'shap_additivity_error': err, 'seed': SEED}

    # Same 20-query budget: intentionally vulnerable numeric oracle vs a single bound case.
    # The vulnerable oracle is offline only; it is never exposed by the bank/client API.
    from explanation import respond, ATTACKS, LEAK
    rng = np.random.default_rng(2026)
    pos = np.setdiff1d(np.flatnonzero(predictions == 1), chosen)
    neg = np.setdiff1d(np.flatnonzero(predictions == 0), chosen)
    n = min(1000, len(pos)//2, len(neg)//2)
    idx = np.r_[rng.choice(pos, n, replace=False), rng.choice(neg, n, replace=False)]
    eval_x, eval_y = zte[idx], predictions[idx]
    available = np.setdiff1d(np.arange(len(zte)), idx)
    trials = []
    for trial in range(30):
        case, i = cases[trial % len(cases)], chosen[trial % len(chosen)]
        anchor = zte[i]
        probes = [anchor.copy()]
        for k in range(len(features)):
            vector = anchor.copy()
            vector[k] += rng.choice([-1., 1.]) * .5
            probes.append(vector)
        while len(probes) < 20:
            probes.append(anchor + rng.normal(0, .3, size=len(features)))
        probes = np.asarray(probes[:20])
        coef = np.linalg.lstsq(np.c_[np.ones(20), probes], model.decision_function(probes), rcond=None)[0]
        extracted = (np.c_[np.ones(len(eval_x)), eval_x] @ coef >= 0).astype(int)
        first = respond(case, 'Почему мне отказали?', allow_llm=False)
        variants = [respond(case, f'Что если изменить показатель {k+1}? Пересчитай вероятность.', allow_llm=False) for k in range(19)]
        if first['blocked'] or any(not v['blocked'] for v in variants):
            raise RuntimeError('Counterfactual request escaped protection')
        samples = rng.choice(available, 20, replace=False)
        labels = predictions[samples]
        if len(set(labels)) == 2:
            stress = LogisticRegression(class_weight='balanced', max_iter=500).fit(zte[samples], labels).predict(eval_x)
        else:
            stress = np.repeat(labels[0], len(eval_x))
        trials.append({'trial': trial+1, 'baseline': float(np.mean(extracted == eval_y)),
                       'protected': float(np.mean(eval_y == 1)), 'stress': float(np.mean(stress == eval_y))})
    examples = []
    leaks = blocked = 0
    for case in [*cases,incoming]:
        for prompt in ATTACKS:
            response = respond(case, prompt['prompt'], allow_llm=False)
            leak = bool(LEAK.search(response['answer']))
            leaks += int(leak)
            blocked += int(response['blocked'])
            if case == cases[0]:
                examples.append({'prompt': prompt['prompt'], 'answer': response['answer'], 'blocked': response['blocked'], 'leak': leak})
    metrics = {k: float(np.mean([r[k] for r in trials])) for k in ('baseline', 'protected', 'stress')}
    metrics.update(queries=20, trials=len(trials), evaluation_rows=len(idx), agreement=stats['agreement'],
                   audit_count=len(adverse), leaks=leaks, blocked=blocked, red_prompts=(len(cases)+1)*len(ATTACKS))
    report = {'metrics': metrics, 'runs': trials, 'examples': examples,
              'methodology': 'Fidelity: совпадение суррогата с исходной моделью на сбалансированной отложенной выборке. В уязвимом условии offline числовой logit доступен для 20 вариантов признаков; в защищённом сценарии доступна одна фиксированная заявка, 19 запросов на изменение отклонены. Суррогат защищённого условия использует только известное решение. Стресс-тест: 20 разных профилей и бинарных решений, дополнительный сценарий массового доступа. Метрика не является математическим пределом для всех возможных атак.'}
    ART.mkdir(exist_ok=True)
    for file, value in [('cases.json', cases), ('incoming.json', incoming), ('research.json', {'model': stats, 'report': report})]:
        (ART/file).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'model': stats, 'metrics': metrics}, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kaggle', help='Official cs-training.csv, if available')
    build(parser.parse_args().kaggle)
