"""Local synthetic credit application scoring; historical model + simulated affordability policy."""
from pathlib import Path
import hashlib
import joblib
import numpy as np
import shap
from research import grouped, safe_evidence
from model_training import MODEL, train, transform
from home_credit import HOME_MODEL, HOME_MODEL_V4, synthetic_home_features

ART = Path(__file__).resolve().parent / 'artifacts'

# Demo review bands around the existing decision boundaries, not new rejection rules.
def borderline_reasons(logit, debt_ratio, model_declined, policy_declined):
    flags=[]
    # A decisive failure of the other independent gate makes a borderline gate immaterial.
    if abs(logit)<=.2 and (not policy_declined or abs(debt_ratio-.5)<=.05):
        flags.append('risk_borderline')
    if abs(debt_ratio-.5)<=.05 and (not model_declined or abs(logit)<=.2):
        flags.append('affordability_borderline')
    return flags

class Scorer:
    def __init__(self, path=None):
        path=Path(path) if path is not None else next((p for p in (HOME_MODEL_V4,HOME_MODEL,MODEL) if p.exists()),MODEL)
        if not path.exists():
            if path != MODEL:
                raise FileNotFoundError(path)
            train(path)
        self.bundle=joblib.load(path)
        b=self.bundle
        self.is_home=b.get('model_kind')=='home-credit'
        self.home_revision=b.get('model_revision','v3') if self.is_home else None
        self.version=(f'home-credit-{self.home_revision}-' if self.is_home else 'uci-v2-')+hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        self.explainer=shap.LinearExplainer(b['model'],shap.maskers.Independent(b['background'],max_samples=len(b['background'])))

    def features(self,history):
        f=synthetic_home_features(history,self.bundle['features']) if self.is_home else history['features']
        return np.array([f[k] for k in self.bundle['features']],dtype=float)

    def assess(self, history, income, amount, months):
        b=self.bundle
        row=self.features(history)
        z=transform(b,[row])
        result=self.explainer(z)
        values=np.asarray(result.values)[0]
        analytic=(z[0]-b['background'].mean(axis=0))*b['model'].coef_[0]
        risk=bool(b['model'].predict(z)[0])
        payment=amount/months # interest-free illustrative payment; no bank offer
        debt_ratio=(payment+history['monthly_obligations'])/income
        affordability=debt_ratio>.5
        logit=float(b['model'].decision_function(z)[0])
        flags=borderline_reasons(logit,debt_ratio,risk,affordability)
        if (not np.allclose(values,analytic,rtol=1e-8,atol=1e-8)
                or not np.allclose(result.base_values+values.sum(),logit,rtol=1e-8,atol=1e-8)):
            flags.append('shap_mismatch')
        truth=grouped(values,b['expanded_groups'],b['expanded_features']) if risk else []
        proposed=grouped(analytic,b['expanded_groups'],b['expanded_features']) if risk else []
        evidence={c:c for c in proposed} if self.is_home else safe_evidence(row,b['features'],b['groups'],proposed,False)
        sources={c:'SHAP' for c in truth}
        if affordability:
            truth=['affordability']+truth[:2]
            proposed=['affordability']+proposed[:2]
            evidence['affordability']='overload'
            sources['affordability']='policy'
        return dict(decision='declined' if risk or affordability else 'approved',truth=truth,proposed=proposed,evidence=evidence,reason_sources=sources,model_version=self.version,policy_version='demo-affordability-v1',model_declined=risk,policy_declined=affordability,monthly_payment=round(payment,2),moderation_reasons=flags)
