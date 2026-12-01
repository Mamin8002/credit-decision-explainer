"""Extract candidate monthly income amounts from fictional supporting documents."""
import hashlib
import re
import io
from functools import lru_cache
import fitz
from PIL import Image, ImageOps
from qwen_vision import read_income
from income_table import cells_from_ocr, recognize, form_marker

@lru_cache(maxsize=1)
def ocr_engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR()

def image_ocr(image):
    import numpy as np
    image=ImageOps.exif_transpose(image).convert('RGB')
    if max(image.size)<1400:
        scale=min(2.0,2000/max(image.size))
        image=image.resize((round(image.width*scale),round(image.height*scale)),Image.Resampling.BICUBIC)
    image.thumbnail((2000,2000))
    result,_=ocr_engine()(np.asarray(image))
    return '\n'.join(str(line[1]) for line in result or []),cells_from_ocr(result)

def image_text(image):
    return image_ocr(image)[0]

def extract(data):
    if not data or len(data)>5*1024*1024:
        raise ValueError('Файл должен быть до 5 МБ.')
    texts=[]
    vision=[]
    tables=[]
    def read_page(image,text=''):
        # Layout recognition is separate from LLM extraction. Text-only PDF parsing
        # does not preserve table columns; use OCR bounding boxes for 2-NDFL.
        if form_marker(text):
            _,cells=image_ocr(image)
            table=recognize(cells)
            tables.append(table or {'monthly_income':None,'method':'unverified_table'})
            return
        result=read_income(image,text)
        if result is not None: vision.append(result)
        return result
    if data.startswith(b'%PDF'):
        with fitz.open(stream=data,filetype='pdf') as doc:
            if len(doc)>5: raise ValueError('Допустимо до пяти страниц.')
            for page in doc:
                text=page.get_text()
                scale=min(2.0,1600/max(page.rect.width,page.rect.height,1))
                pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
                image=Image.open(io.BytesIO(pix.tobytes('png')))
                if not text.strip():
                    text,cells=image_ocr(image)
                    table=recognize(cells)
                    if table is not None: tables.append(table)
                    else: read_page(image,text)
                else: read_page(image,text)
                texts.append(text)
    else:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in ('PNG','JPEG','WEBP') or img.width*img.height>20_000_000:
                raise ValueError('Поддерживаются PDF, PNG, JPEG и WEBP.')
            image=ImageOps.exif_transpose(img).convert('RGB')
            text,cells=image_ocr(image)
            texts.append(text)
            table=recognize(cells)
            if table is not None: tables.append(table)
            else: read_page(image,text)
    text='\n'.join(texts)
    if tables:
        verified=[t for t in tables if t['monthly_income'] is not None]
        # Multiple form pages may refer to different tax periods: don't mix them.
        result=verified[0] if len(verified)==1 and len(tables)==1 else {'monthly_income':None,'method':'unverified_table'}
        amount=result['monthly_income']
        return {'sha256':hashlib.sha256(data).hexdigest(),'recognized':True,'engine':'ocr-table',
                'monthly_income':amount,'candidates':[amount] if amount is not None else [],'income_details':result}
    candidates=[]
    for line in text.splitlines():
        for match in re.finditer(r'(?<!\d)\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|(?<!\d)\d{4,8}(?:[.,]\d{2})?(?!\d)',line):
            value=float(match.group().replace(' ','').replace('\u00a0','').replace(',','.'))
            if 1000<=value<=10_000_000 and value not in candidates: candidates.append(value)
    explicit=list(dict.fromkeys(r['monthly_income'] for r in vision if r['monthly_income'] is not None))
    monthly=[v for r in vision for v in r['monthly_amounts']]
    suggestion=explicit[0] if len(explicit)==1 else round(sum(monthly)/len(monthly),2) if not explicit and monthly else None
    # Cross-check explicit labels in a PDF text layer rather than prefilling a conflict.
    labelled=[]
    for line in text.splitlines():
        match=re.search(r'(?:monthly\s+(?:income|salary)|(?:средне\s*месячный|ежемесячный|средний\s+месячный)\s+доход)\s*[:=]?\s*(\d[\d \u00a0]*(?:[.,]\d{2})?)',line,re.I)
        if match:
            try: value=float(match.group(1).replace(' ','').replace('\u00a0','').replace(',','.'))
            except ValueError: continue
            if 1000<=value<=10_000_000 and value not in labelled: labelled.append(value)
    if not explicit and not monthly and len(labelled)==1: suggestion=labelled[0]
    elif labelled and (len(labelled)>1 or suggestion not in labelled): suggestion=None
    # Conflicting explicit values are shown as alternatives, never selected automatically.
    candidates=list(dict.fromkeys(explicit+([suggestion] if suggestion is not None else [])+monthly+labelled+candidates))
    return {'sha256':hashlib.sha256(data).hexdigest(),'candidates':candidates[:20],
            'monthly_income':suggestion,'recognized':bool(text.strip() or candidates),
            'engine':'qwen3-vl-2b' if vision and (explicit or monthly) else 'ocr'}
