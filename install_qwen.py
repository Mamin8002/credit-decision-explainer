"""Install the exact selected official GGUF weights and Windows CPU llama.cpp."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import re
import shutil
import time
import zipfile
import requests

ROOT=Path(__file__).resolve().parent
MODELS=ROOT/'models'/'qwen3-vl-2b'
RUNTIME=ROOT/'models'/'llama'
REPO='https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/main/'
FILES={
    'Qwen3VL-2B-Instruct-Q4_K_M.gguf':(1107409952,'089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae'),
    'mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf':(445053216,'f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82'),
}

def session():
    s=requests.Session()
    # Direct connection is supported when the user's system HTTP proxy is unavailable.
    s.trust_env=os.getenv('QWEN_DOWNLOAD_PROXY','0')=='1'
    s.headers['User-Agent']='CreditDecisionExplainer-local-model-installer/1'
    return s

def sha(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def download(url,dest,size,digest=None):
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists() and dest.stat().st_size==size and (not digest or sha(dest)==digest):
        print(f'{dest.name}: already verified',flush=True); return
    part=dest.with_suffix(dest.suffix+'.part')
    if part.exists() and part.stat().st_size>size: part.unlink()
    for attempt in range(5):
        start=part.stat().st_size if part.exists() else 0
        if start==size: break
        try:
            with session().get(url,headers={'Range':f'bytes={start}-'} if start else {},stream=True,timeout=(20,60)) as r:
                r.raise_for_status()
                if start and r.status_code==206:
                    if not r.headers.get('Content-Range','').startswith(f'bytes {start}-'):
                        raise ValueError('Incorrect range returned')
                    mode='ab'
                else: mode='wb'; start=0
                last=time.monotonic()
                with part.open(mode) as f:
                    for chunk in r.iter_content(1024*1024):
                        if chunk: f.write(chunk); start+=len(chunk)
                        if start>size: raise ValueError('Download exceeded expected size')
                        if time.monotonic()-last>10:
                            print(f'{dest.name}: {start/size:.1%}',flush=True); last=time.monotonic()
            if start==size: break
        except (requests.RequestException,OSError) as exc:
            print(f'{dest.name}: retry {attempt+1}/5 ({type(exc).__name__})',flush=True)
    if not part.exists() or part.stat().st_size!=size: raise RuntimeError(f'Incomplete download: {dest.name}')
    if digest and sha(part)!=digest:
        part.unlink()
        raise RuntimeError(f'SHA256 mismatch: {dest.name}')
    part.replace(dest)
    print(f'{dest.name}: verified',flush=True)

def download_weight(name,info):
    size,digest=info
    dest=MODELS/name
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists() and dest.stat().st_size==size and sha(dest)==digest:
        print(f'{name}: already verified',flush=True); return
    prefix=dest.with_suffix(dest.suffix+'.part')
    offset=prefix.stat().st_size if prefix.exists() else 0
    if offset>size: raise RuntimeError(f'Invalid partial download: {name}')
    # Keep every existing byte range, including partially written segments.
    existing=[(0,offset,prefix)] if offset else []
    for path in dest.parent.glob(dest.stem+'.gguf.range-*.part'):
        match=re.search(r'range-(\d+)-(\d+)\.part$',path.name)
        if not match: continue
        begin,end=map(int,match.groups())
        length=path.stat().st_size
        if length and begin+length<=end+1<=size: existing.append((begin,begin+length,path))
    existing.sort()
    cursor=0; gaps=[]
    for begin,end,path in existing:
        if begin<cursor: raise RuntimeError(f'Overlapping partial files: {name}')
        if begin>cursor: gaps.append((cursor,begin))
        cursor=end
    if cursor<size: gaps.append((cursor,size))
    chunk=24*1024*1024
    ranges=[(a,min(a+chunk,end)-1) for begin,end in gaps for a in range(begin,end,chunk)]
    print(f'{name}: retaining {sum(e-b for b,e,_ in existing)/size:.1%}, {len(ranges)} ranges remaining',flush=True)
    def fetch(bounds):
        begin,end=bounds
        path=dest.with_suffix(f'.gguf.range-{begin}-{end}.part')
        expected=end-begin+1
        for attempt in range(5):
            written=path.stat().st_size if path.exists() else 0
            if written==expected: return path
            try:
                pos=begin+written
                with session().get(REPO+name,headers={'Range':f'bytes={pos}-{end}'},stream=True,timeout=(20,60)) as r:
                    r.raise_for_status()
                    if r.status_code!=206 or r.headers.get('Content-Range')!=f'bytes {pos}-{end}/{size}':
                        raise RuntimeError('Unexpected range response')
                    last=time.monotonic()
                    with path.open('ab') as f:
                        for block in r.iter_content(1024*1024):
                            if block: f.write(block); written+=len(block)
                            if written>expected: raise RuntimeError('Range too long')
                            if time.monotonic()-last>15:
                                print(f'{name}: range {begin//1000000} MB {written/expected:.0%}',flush=True); last=time.monotonic()
                    if written==expected: return path
            except (requests.RequestException,OSError) as exc:
                print(f'{name}: segment retry {attempt+1}/5 ({type(exc).__name__})',flush=True)
        raise RuntimeError(f'Incomplete range {name}: {begin}-{end}')
    with ThreadPoolExecutor(max_workers=8) as pool:
        parts=list(pool.map(fetch,ranges))
    all_parts=sorted(existing+[(b,e+1,p) for (b,e),p in zip(ranges,parts)])
    combined=dest.with_suffix('.gguf.join')
    with combined.open('wb') as out:
        for _,_,p in all_parts:
            with p.open('rb') as f: shutil.copyfileobj(f,out,1024*1024)
    if combined.stat().st_size!=size or sha(combined)!=digest:
        combined.unlink()
        raise RuntimeError(f'SHA256 mismatch: {name}')
    combined.replace(dest)
    for _,_,p in all_parts: p.unlink()
    print(f'{name}: verified',flush=True)

def install_weights():
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda item:download_weight(*item),FILES.items()))

def install_runtime():
    if list(RUNTIME.rglob('llama-server.exe')): return
    with session() as s:
        r=s.get('https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=20',timeout=30)
        r.raise_for_status()
        assets=[a for release in r.json() for a in release.get('assets',[]) if
                'win' in a['name'].lower() and 'cpu' in a['name'].lower() and
                ('x64' in a['name'].lower() or 'x86_64' in a['name'].lower()) and a['name'].endswith('.zip')]
    if not assets: raise RuntimeError('No official Windows CPU llama.cpp release asset found')
    asset=assets[0]; digest=(asset.get('digest') or '').removeprefix('sha256:') or None
    archive=ROOT/'models'/asset['name']
    download(asset['browser_download_url'],archive,asset['size'],digest)
    RUNTIME.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            path=(RUNTIME/member.filename).resolve()
            if not path.is_relative_to(RUNTIME.resolve()): raise RuntimeError('Unsafe archive path')
        z.extractall(RUNTIME)
    if not list(RUNTIME.rglob('llama-server.exe')): raise RuntimeError('llama-server.exe missing from package')
    print('llama.cpp CPU runtime installed',flush=True)

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--weights-only',action='store_true')
    parser.add_argument('--runtime-only',action='store_true')
    args=parser.parse_args()
    if not args.runtime_only: install_weights()
    if not args.weights_only: install_runtime()
