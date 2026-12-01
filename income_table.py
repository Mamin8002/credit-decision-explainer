"""Reconcile 2-NDFL income-table cells with the independently printed total."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from itertools import product
import re
import statistics

@dataclass(frozen=True)
class Cell:
    x: float
    y: float
    w: float
    h: float
    text: str

def cells_from_ocr(result):
    cells=[]
    for box,text,*_ in result or []:
        xs=[float(p[0]) for p in box]; ys=[float(p[1]) for p in box]
        cells.append(Cell(sum(xs)/len(xs),sum(ys)/len(ys),max(xs)-min(xs),max(ys)-min(ys),str(text).strip()))
    return cells

def cents_options(text):
    """Preserve decimal cents; consider a missing separator only inside a money cell."""
    s=re.sub(r'\s','',text).replace(',', '.').replace(':','.')
    if re.fullmatch(r'\d{1,9}\.\d{2}',s):
        return [int(Decimal(s)*100)]
    if re.fullmatch(r'\d{3,9}',s):
        n=int(s)
        return list(dict.fromkeys([n*100,n] if len(s)>=5 else [n*100]))
    return []

def month_value(text):
    s=text.strip()
    if re.fullmatch(r'0?[1-9]|1[0-2]',s): return int(s)
    return None

def form_marker(text):
    # The existing OCR occasionally transliterates Cyrillic, but the form codes are digits.
    return bool(re.search(r'1151078|1175018|2\s*[-–]?\s*(?:ндфл|ndfl|hдфл)',text,re.I))

def recognize(cells):
    """Return None for non-table documents; a result with no average on ambiguity."""
    if not cells: return None
    width=max(c.x+c.w/2 for c in cells)-min(c.x-c.w/2 for c in cells)
    if width<=0: return None
    numeric=[c for c in cells if cents_options(c.text)]
    codes=[c for c in cells if re.fullmatch(r'[1-4]\d{3}',c.text)]
    groups=[]
    for c in sorted(codes,key=lambda c:c.x):
        match=next((g for g in groups if abs(c.x-statistics.median(z.x for z in g))<=max(8,width*.012)),None)
        if match is None: groups.append([c])
        else: match.append(c)
    tables=[]
    for group in groups:
        if len(group)<3: continue
        rows=[]
        aligned=sorted(group,key=lambda c:c.y)
        for i,code in enumerate(aligned):
            gaps=[abs(aligned[j].y-code.y) for j in (i-1,i+1) if 0<=j<len(aligned)]
            # OCR boxes often overlap the next row; match by row centre, not box height alone.
            tol=min(max(5,code.h*.75),min(gaps)*.48) if gaps else max(5,code.h*.75)
            right=[c for c in numeric if c.x>code.x+max(code.w,c.w*.25) and c.x-code.x<width*.24
                   and abs(c.y-code.y)<=tol]
            left=[c for c in cells if month_value(c.text) is not None and 0<code.x-c.x<width*.12
                  and abs(c.y-code.y)<=tol]
            if not right: continue
            amount=min(right,key=lambda c:(c.x-code.x,abs(c.y-code.y)))
            month=min(left,key=lambda c:(code.x-c.x,abs(c.y-code.y))) if left else None
            rows.append([code,amount,month_value(month.text) if month else None])
        if len(rows)<3 or sum(r[2] is not None for r in rows)<max(2,len(rows)-2): continue
        # A missing month label can be recovered only between consecutive, aligned rows.
        amount_x=statistics.median(r[1].x for r in rows)
        rows=[r for r in rows if abs(r[1].x-amount_x)<=max(10,width*.024)]
        if len(rows)<3: continue
        for i in range(1,len(rows)-1):
            if rows[i][2] is None and rows[i-1][2] is not None and rows[i+1][2]==rows[i-1][2]+2:
                a,b,c=(rows[j][0].y for j in (i-1,i,i+1))
                if min(b-a,c-b)>0 and max(b-a,c-b)/min(b-a,c-b)<1.4:
                    rows[i][2]=rows[i-1][2]+1
        tables.append(rows)
    marker=form_marker(' '.join(c.text for c in cells))
    if not tables: return {'monthly_income':None,'method':'unverified_table'} if marker else None
    rows=[r for table in tables for r in table]
    months=[r[2] for r in rows]
    known=[m for m in months if m is not None]
    if not marker and len(set(known))<6: return None
    ambiguous={'monthly_income':None,'method':'unverified_table'}
    # Unknown month, overlapping rows, or incomplete year: never guess the divisor.
    if None in months or len(rows)>24 or len(set(known))!=12:
        return ambiguous
    # A full set of months plus the independently printed total guards against
    # missing rows, OCR digit errors, and confusing tax amounts with income.
    bottom=max(r[0].y for r in rows)
    totals=set()
    for cell in numeric:
        if cell.y>bottom+max(8,cell.h) and re.search(r'[.,:]\d{2}$',cell.text):
            totals.update(cents_options(cell.text))
    if not totals: return ambiguous
    options=[cents_options(r[1].text) for r in rows]
    if any(not opts for opts in options) or sum(len(opts)>1 for opts in options)>16:
        return ambiguous
    matches={sum(values) for values in product(*options) if sum(values) in totals}
    if len(matches)!=1: return ambiguous
    total=matches.pop()
    average=(Decimal(total)/Decimal(1200)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    return {'monthly_income':float(average),'total_income':float(Decimal(total)/100),
            'months':12,'method':'annual_total_reconciled'}
