"""Validated boundary for already-decided, pseudonymous demo bank events."""
from datetime import date
import re
from explanation import CATALOG


def validate_event(event):
    keys = {'id','customer','name','product','decision','issued','proposed','truth','evidence','initial_state'}
    if not isinstance(event,dict) or set(event)!=keys:
        raise ValueError('Неверная структура события.')
    if (not isinstance(event['id'],str) or not re.fullmatch(r'CR-\d{6,12}',event['id'])
            or not isinstance(event['customer'],str) or not re.fullmatch(r'demo-[1-9]\d{0,7}',event['customer'])
            or event['decision']!='declined' or event['initial_state']!='draft'):
        raise ValueError('Принимаются только новые учебные решения об отказе.')
    for field in ('name','product'):
        if not isinstance(event[field],str) or not event[field].strip() or len(event[field])>60:
            raise ValueError('Некорректное название или учебное имя.')
    try:
        if not isinstance(event['issued'],str) or date.fromisoformat(event['issued']).isoformat()!=event['issued']:
            raise ValueError
    except ValueError:
        raise ValueError('Некорректная дата решения.') from None
    for field in ('proposed','truth'):
        value=event[field]
        if not isinstance(value,list) or not 1<=len(value)<=3 or any(not isinstance(x,str) or x not in CATALOG for x in value) or len(set(value))!=len(value):
            raise ValueError('Недопустимая категория причин.')
    evidence=event['evidence']
    if not isinstance(evidence,dict) or set(evidence)!=set(event['proposed']) or any(
        not isinstance(v,str) or v not in CATALOG[k]['versions'] for k,v in evidence.items()):
        raise ValueError('Недопустимые подтверждения причин.')
    # A mismatch is allowed into draft only: SHAP auditor will stop publication.
    return event
