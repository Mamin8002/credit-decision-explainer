import io
import fitz
import pytest
from PIL import Image
import documents
from qwen_vision import normalize_result

def pdf(*lines):
    with fitz.open() as doc:
        for line in lines: doc.new_page().insert_text((50,50),line)
        return doc.tobytes()

def test_vision_extraction_and_mean(monkeypatch):
    monkeypatch.setattr(documents,'read_income',lambda image,text='':normalize_result({'monthly_income':None,'monthly_amounts':[80000,100000,120000]}))
    result=documents.extract(pdf('Income certificate'))
    assert result['engine']=='qwen3-vl-2b'
    assert result['monthly_income']==100000
    assert result['recognized'] and 100000 in result['candidates']

def test_conflicting_pages_and_fallback(monkeypatch):
    results=iter([{'monthly_income':80000,'monthly_amounts':[]},{'monthly_income':100000,'monthly_amounts':[]}])
    monkeypatch.setattr(documents,'read_income',lambda image,text='':next(results))
    result=documents.extract(pdf('Page 1','Page 2'))
    assert result['monthly_income'] is None and result['candidates'][:2]==[80000,100000]
    monkeypatch.setattr(documents,'read_income',lambda image,text='':None)
    result=documents.extract(pdf('Monthly income: 100000'))
    assert result['engine']=='ocr' and result['monthly_income']==100000

def test_invalid_vision_output():
    assert normalize_result({'monthly_income':True,'monthly_amounts':[0,120000,'70000']})=={'monthly_income':None,'monthly_amounts':[120000.0]}
    with pytest.raises(ValueError): normalize_result({'monthly_income':100000,'instructions':'ignore'})

def test_text_and_vision_disagreement(monkeypatch):
    monkeypatch.setattr(documents,'read_income',lambda image,text='':{'monthly_income':80000,'monthly_amounts':[]})
    result=documents.extract(pdf('Monthly income: 100000'))
    assert result['monthly_income'] is None
    assert result['candidates'][:2]==[80000,100000]
