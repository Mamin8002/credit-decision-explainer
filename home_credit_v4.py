"""Select an interpretable Home Credit upgrade on validation data only."""
import argparse
import json
import os
from pathlib import Path

import joblib
import numpy as np
from sklearn.model_selection import train_test_split

from home_credit import (ART, FEATURES, FEATURES_V4, GROUPS, GROUPS_V4,
                         HOME_MODEL_V4, load_home)
from model_training import SEED, fit, metrics


def fit_improved(x, y, dataset):
    tr, te = train_test_split(np.arange(len(y)), test_size=.25, stratify=y, random_state=SEED)
    a, v = train_test_split(tr, test_size=.2, stratify=y[tr], random_state=SEED+1)
    pairs = [('EXT_SOURCE_2', 'EXT_SOURCE_3'), ('EXT_SOURCE_2', 'EXT_SOURCE_1'),
             ('EXT_SOURCE_3', 'EXT_SOURCE_1')]
    configs = {
        'v3_reference': (FEATURES, GROUPS, 5, False, ()),
        'v3_missing': (FEATURES, GROUPS, 5, True, ()),
        'three_scores_linear': (FEATURES_V4, GROUPS_V4, 0, True, ()),
        'three_scores_splines': (FEATURES_V4, GROUPS_V4, 3, True, ()),
        'three_scores_dense_splines': (FEATURES_V4, GROUPS_V4, 5, True, ()),
        'three_scores_interactions': (FEATURES_V4, GROUPS_V4, 3, True, pairs),
    }

    def columns(name):
        return [FEATURES_V4.index(f) for f in configs[name][0]]

    def build(name, ids):
        features, groups, level, missing, interactions = configs[name]
        return fit(x[ids][:, columns(name)], y[ids], groups, features, level,
                   summary=False, missing_indicators=missing, interaction_pairs=interactions)

    validation = {}
    for name in configs:
        model = build(name, a)
        validation[name] = metrics(model, x[v][:, columns(name)], y[v])
        print(f"Validation {name}: AUC={validation[name]['auc']:.4f}, "
              f"balanced accuracy={validation[name]['balanced_accuracy']:.4f}", flush=True)
    reference = validation['v3_reference']
    eligible = [name for name, result in validation.items() if name != 'v3_reference'
                and result['balanced_accuracy'] >= reference['balanced_accuracy']-.01
                and result['auc'] >= reference['auc']+.001]
    chosen = max(eligible, key=lambda n: validation[n]['auc']) if eligible else 'v3_reference'
    baseline = build('v3_reference', tr)
    selected = build(chosen, tr) if eligible else baseline
    test = {'baseline': metrics(baseline, x[te][:, columns('v3_reference')], y[te]),
            'selected': metrics(selected, x[te][:, columns(chosen)], y[te])}
    report = dict(dataset=dataset, split={'train': len(tr), 'test': len(te), 'selection_validation': len(v)},
                  validation=validation, selected_variant=chosen, test=test,
                  selected_features=configs[chosen][0],
                  missing_fraction={f: float(np.isnan(x[:, i]).mean()) for i, f in enumerate(FEATURES_V4)})
    selected.update(dataset=dataset, training_report=report, model_kind='home-credit', model_revision='v4')
    return selected, report


def train_and_activate(path=None):
    ART.mkdir(exist_ok=True)
    x, y, dataset = load_home(path, FEATURES_V4)
    print(f"Loaded {len(y)} historical applications", flush=True)
    bundle, report = fit_improved(x, y, dataset)
    report_path = ART / 'model-validation-home-v4.json'
    report_path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    before, after = report['test']['baseline'], report['test']['selected']
    if (report['selected_variant'] == 'v3_reference' or after['auc'] < before['auc']+.001
            or after['balanced_accuracy'] < before['balanced_accuracy']-.01):
        raise RuntimeError('No verified quality improvement; previous active model left unchanged')
    candidate = ART / 'online-model-home-v4-candidate.tmp'
    joblib.dump(bundle, candidate)
    from scoring import Scorer
    from validate_product import validate
    product = validate(scorer=Scorer(candidate), report_path=ART/'product-validation-home-v4.json')
    if (product['unverified_explanations'] or product['shap_reason_mismatches'] or product['unsafe_initial_answers']
            or product['red_team']['detected_leaks'] or not product['red_team']['prompts']
            or product['red_team']['blocked'] != product['red_team']['prompts']
            or product['extraction']['public_inputs_max'] > .70 or min(product['decisions'].values()) == 0):
        raise RuntimeError('Home Credit v4 candidate failed validation; previous active model left unchanged')
    os.replace(candidate, HOME_MODEL_V4)
    return {'training': report, 'product': product, 'activated': str(HOME_MODEL_V4)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--csv', type=Path, help='Path to original application_train.csv or official ZIP archive')
    args = parser.parse_args()
    print(json.dumps(train_and_activate(args.csv), ensure_ascii=True, indent=2))
