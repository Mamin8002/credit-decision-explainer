"""Run real Qwen inference on an invented income certificate, not a fixture response."""
import io
import sys
from pathlib import Path
import time
from PIL import Image, ImageDraw, ImageFont
from documents import extract, image_text
from qwen_vision import installed, VISION

def main():
    if not installed(): raise RuntimeError('Model files are not installed yet')
    image=Image.new('RGB',(1100,600),'white')
    d=ImageDraw.Draw(image)
    font=ImageFont.truetype('arial.ttf',42)
    heading=ImageFont.truetype('arial.ttf',55)
    d.text((55,45),'УЧЕБНАЯ СПРАВКА О ДОХОДАХ',font=heading,fill='black')
    d.text((55,160),'Документ № 123456',font=font,fill='black')
    d.text((55,250),'Ежемесячный доход: 85 000 руб.',font=font,fill='black')
    d.text((55,340),'Годовой доход: 1 020 000 руб.',font=font,fill='black')
    buf=io.BytesIO(); image.save(buf,format='PNG')
    started=time.monotonic()
    try:
        if '--diagnostic' in sys.argv:
            text=image_text(image)
            print(text.encode('ascii','backslashreplace').decode(),flush=True)
            print(VISION.read(image,text),flush=True)
            return
        result=extract(buf.getvalue())
        print({k:v for k,v in result.items() if k!='sha256'},flush=True)
        print('seconds:',round(time.monotonic()-started,1),flush=True)
        assert result['engine']=='qwen3-vl-2b','Qwen did not complete successfully'
        assert result['monthly_income']==85000,result
    finally: VISION.stop()

if __name__=='__main__': main()
