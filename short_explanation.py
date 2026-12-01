"""Constrained local Qwen wording, with exact verification of every permitted claim."""
import json
from qwen_vision import compose_explanation

# These are alternative safe clauses, not additional scoring features.
# Specific factual claims are possible only for the matching evidence variant.
CLAUSES = {
    'external_history': (
        'обобщённая внешняя оценка кредитного риска повысила риск по заявке',
        'на оценке риска сказались сведения внешней кредитной оценки'),
    'inquiries': (
        'история запросов кредитной информации повысила риск по заявке',
        'на оценку риска повлияли характеристики прежних кредитных запросов'),
    'overload': (
        'расчётная нагрузка с новым кредитом высока относительно подтверждённого дохода',
        'платежи по действующим обязательствам вместе с новым кредитом создают высокую нагрузку на доход'),
    'observed_delays': (
        'в истории кредитных платежей отражены задержки',
        'сведения о задержках прошлых платежей повысили оценку риска'),
    'history_pattern': (
        'характеристики предыдущих кредитных платежей повысили оценку риска',
        'на оценку риска повлияли сведения о платёжной истории'),
    'balance_observed': (
        'сведения о непогашенных остатках по обязательствам повысили оценку риска',
        'на оценку риска повлияли отражённые в данных остатки задолженности'),
    'balance_pattern': (
        'характеристики остатков по обязательствам повысили оценку риска',
        'на оценке риска сказались сведения об остатках задолженности'),
    'payment_history': (
        'динамика прошлых платежей повысила оценку риска',
        'на оценку риска повлияли сведения о внесённых платежах'),
    'credit_limit': (
        'сведения о доступном кредитном лимите повысили оценку риска',
        'на оценке риска сказались параметры доступного кредитного лимита'),
    'credit_use': (
        'сведения об использовании кредитного лимита повысили оценку риска',
        'на оценку риска повлияли данные об использовании доступного лимита'),
    'income': (
        'данные о доходах и финансовых обязательствах повысили оценку риска',
        'на оценку риска повлияли сведения о доходах и обязательствах'),
    'lines': (
        'характеристики открытых кредитных продуктов повысили оценку риска',
        'на оценке риска сказались сведения об открытых кредитных обязательствах'),
}
INTROS = ('На решение по заявке повлияли следующие обстоятельства: ',
          'Мы не смогли одобрить заявку: ',
          'При рассмотрении заявки выявлены следующие факторы: ')


def verified_summary(reasons, evidence, allow_model=True):
    """Return a short composition and whether Qwen actually produced valid wording.

    The model sees only the approved alternative clauses. No raw credit history,
    weights, thresholds, personal identifiers, document text or user prompts.
    """
    groups = [CLAUSES.get(evidence.get(r['id'])) for r in reasons]
    if not groups or any(g is None for g in groups):
        return None, False
    count = len(groups)
    selected = [g[0] for g in groups]
    intro = INTROS[0]
    generated = False
    if allow_model:
        schema = {'type':'object','properties':{
            'intro':{'type':'integer','enum':list(range(len(INTROS)))},
            'clauses':{'type':'array','items':{'type':'integer','enum':[0,1]},
                       'minItems':count,'maxItems':count}},
            'required':['intro','clauses'],'additionalProperties':False}
        prompt = ('Выбери естественные, краткие формулировки для объяснения отказа. '
                  'Верни JSON: intro — индекс вступления (0, 1 или 2), '
                  'clauses — по одному индексу (0 или 1) для каждой группы в исходном порядке. '
                  'Индексы начинаются с нуля. Избегай повторяющихся оборотов. '
                  + json.dumps({'intro':INTROS,'groups':groups},ensure_ascii=False))
        value = compose_explanation(prompt,schema)
        if (isinstance(value,dict) and set(value)=={'intro','clauses'}
                and type(value['intro']) is int and 0<=value['intro']<len(INTROS)
                and isinstance(value['clauses'],list)
                and len(value['clauses'])==count
                and all(type(index) is int and 0<=index<len(options)
                        for index,options in zip(value['clauses'],groups))):
            intro=INTROS[value['intro']]
            selected=[options[index] for index,options in zip(value['clauses'],groups)]
            generated=True
    if count==1:
        answer=intro+selected[0]+'.'
    elif count==2:
        answer=intro+selected[0]+', а также '+selected[1]+'.'
    else:
        answer=intro+selected[0]+'; '+selected[1]+'. '+selected[2][0].upper()+selected[2][1:]+'.'
    return answer,generated
