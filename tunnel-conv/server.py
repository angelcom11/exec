# -*- coding: utf-8 -*-
"""터널관리 도면 서비스 (굴착관리도 server.js 가 /api/tunnel/* 로 넘겨 줌)

  GET    /files                    불러온 도면 목록 (단계·진행률 포함)
  POST   /files                    {name, size} → 새 파일 id (조각 올리기 시작)
  PUT    /files/<id>/chunk?off=N   파일 조각 (본문 = 바이트)
  POST   /files/<id>/done          다 올림 → 차례로 변환(DWG→DXF)·읽기·추출
  DELETE /files/<id>               지우기
  GET    /files/<id>/dxf           변환된 DXF 받기
  POST   /extract                  다 된 파일을 합쳐 선형·데이터 추출 → {model, report}
  GET    /model                    마지막 추출 결과
"""
import json, os, re, shutil, subprocess, threading, time, uuid, queue, gc, traceback, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import ezdxf
from ezdxf import recover
import extract

DATA = os.environ.get('DATA_DIR', '/data')
FILES = os.path.join(DATA, 'files')
MAX_FILE = int(os.environ.get('MAX_FILE_MB', '600')) * 2**20
MAX_TOTAL = int(os.environ.get('MAX_TOTAL_MB', '6000')) * 2**20
os.makedirs(FILES, exist_ok=True)
LOCK = threading.Lock()
Q = queue.Queue()


def meta_path(i):
    return os.path.join(FILES, i, 'meta.json')


def load(i):
    try:
        with open(meta_path(i), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def save(m):
    p = meta_path(m['id'])
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(m, f, ensure_ascii=False)
    os.replace(tmp, p)


def update(i, **kw):
    with LOCK:
        m = load(i)
        if not m:
            return None
        m.update(kw)
        save(m)
        return m


def all_meta():
    out = []
    for i in os.listdir(FILES):
        m = load(i)
        if m:
            out.append(m)
    out.sort(key=lambda m: m['created'])
    return out


def used_bytes():
    return sum(m.get('size', 0) * (7 if m.get('ext') == 'dwg' else 1) for m in all_meta())


# ------------------------------------------------------------------ 처리 (한 번에 하나)
def worker():
    while True:
        i = Q.get()
        try:
            process(i)
        except Exception as e:
            traceback.print_exc()
            update(i, status='error', stage='오류', error=str(e)[:300])
        gc.collect()


def process(i):
    m = load(i)
    if not m:
        return
    d = os.path.join(FILES, i)
    src = os.path.join(d, 'src.' + m['ext'])
    dxf = src if m['ext'] == 'dxf' else os.path.join(d, 'conv.dxf')
    base = 0
    if m['ext'] == 'dwg':
        update(i, status='work', stage='DWG → DXF 변환', progress=0)
        size = os.path.getsize(src)
        est = size * 6.5     # 도면에 따라 DXF가 DWG의 4~7배
        p = subprocess.Popen(['dwg2dxf', '-y', '-o', dxf, src], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        t0 = time.time()
        while p.poll() is None:
            time.sleep(0.5)
            if not load(i):   # 지워짐
                p.kill(); return
            cur = os.path.getsize(dxf) if os.path.exists(dxf) else 0
            update(i, progress=round(min(38, 38 * cur / est), 1), detail=f'{cur / 2**20:,.1f} MB 씀 · {time.time() - t0:.0f}초')
        out = p.stdout.read().decode('utf-8', 'replace')
        if p.returncode != 0 or not os.path.exists(dxf) or os.path.getsize(dxf) < 1000:
            raise RuntimeError('DWG 변환 실패: ' + ' '.join(l for l in out.splitlines() if 'ERROR' in l or 'rror' in l)[:200])
        errs = sum(1 for l in out.splitlines() if l.startswith('ERROR'))
        update(i, dxfSize=os.path.getsize(dxf), convWarn=errs, convSec=round(time.time() - t0, 1))
        base = 40
    # 읽기 (ezdxf는 진행률을 주지 않으므로 크기로 걸릴 시간을 어림)
    size = os.path.getsize(dxf)
    update(i, status='work', stage='DXF 읽기', progress=base)
    est = 1.5 + size / (6.0 * 2**20)
    box = {}

    def rd():
        try:
            box['doc'] = ezdxf.readfile(dxf)
        except Exception:
            try:
                box['doc'], aud = recover.readfile(dxf)
                box['recover'] = len(aud.errors)
            except Exception as e:
                box['err'] = e
    th = threading.Thread(target=rd)
    t0 = time.time(); th.start()
    span = 88 - base
    while th.is_alive():
        th.join(0.5)
        el = time.time() - t0
        update(i, progress=round(base + span * min(0.97, el / est), 1), detail=f'{size / 2**20:,.1f} MB · {el:.0f}초')
        if not load(i):
            return
    if 'err' in box:
        raise RuntimeError('DXF를 읽지 못했습니다: ' + str(box['err'])[:200])
    doc = box['doc']
    update(i, stage='선형·데이터 찾기', progress=90, detail='')
    logs = []
    res = extract.analyze(doc, log=logs.append)
    del doc, box
    with open(os.path.join(d, 'res.json'), 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False)
    update(i, status='done', stage='완료', progress=100, kinds=res['kinds'], log=logs, detail='', readSec=round(time.time() - t0, 1))


KIND_KO = {'plan': '평면선형', 'profile': '종단', 'pattern': '지보패턴', 'facility': '부속', 'zone': '공구', 'shaft': '작업구 일반도', 'std': '표준단면'}


# ------------------------------------------------------------------ HTTP
class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *a):
        pass

    def send(self, code, obj=None, raw=None, ctype='application/json; charset=utf-8', headers=None):
        body = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body_json(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 1 << 20:
            raise ValueError('too big')
        return json.loads(self.rfile.read(n) or b'{}')

    def route(self):
        u = urllib.parse.urlparse(self.path)
        parts = [p for p in u.path.split('/') if p]
        return parts, urllib.parse.parse_qs(u.query)

    def do_GET(self):
        parts, q = self.route()
        if parts == ['healthz']:
            return self.send(200, {'ok': True})
        if parts == ['files']:
            L = [{k: v for k, v in m.items()} for m in all_meta()]
            for m in L:
                m['kindsKo'] = [KIND_KO.get(k, k) for k in m.get('kinds', [])]
            return self.send(200, {'files': L, 'used': used_bytes(), 'max': MAX_TOTAL})
        if len(parts) == 3 and parts[0] == 'files' and parts[2] == 'dxf':
            m = load(parts[1])
            if not m:
                return self.send(404, {'error': '없는 파일입니다.'})
            d = os.path.join(FILES, m['id'])
            p = os.path.join(d, 'conv.dxf') if m['ext'] == 'dwg' else os.path.join(d, 'src.dxf')
            if not os.path.exists(p):
                return self.send(404, {'error': 'DXF가 아직 없습니다.'})
            name = re.sub(r'\.dwg$', '', m['name'], flags=re.I) + ('.dxf' if m['ext'] == 'dwg' else '')
            self.send_response(200)
            self.send_header('Content-Type', 'application/dxf')
            self.send_header('Content-Length', str(os.path.getsize(p)))
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
            self.end_headers()
            with open(p, 'rb') as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
            return
        if parts == ['model']:
            p = os.path.join(DATA, 'last.json')
            if not os.path.exists(p):
                return self.send(404, {'error': '아직 도면에서 추출한 결과가 없습니다.'})
            with open(p, 'rb') as f:
                return self.send(200, raw=f.read())
        self.send(404, {'error': '없는 주소입니다.'})

    def do_POST(self):
        parts, q = self.route()
        try:
            if parts == ['files']:
                b = self.body_json()
                name = os.path.basename(str(b.get('name', '')))[:200]
                size = int(b.get('size', 0))
                ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
                if ext not in ('dwg', 'dxf'):
                    return self.send(400, {'error': 'DWG 또는 DXF 파일만 불러올 수 있습니다.'})
                if size <= 0 or size > MAX_FILE:
                    return self.send(400, {'error': f'파일 크기는 {MAX_FILE >> 20}MB까지입니다.'})
                if used_bytes() + size * (7 if ext == 'dwg' else 1) > MAX_TOTAL:
                    return self.send(400, {'error': '서버 저장 공간이 모자랍니다. 안 쓰는 도면을 지워 주세요.'})
                i = uuid.uuid4().hex[:12]
                os.makedirs(os.path.join(FILES, i))
                m = dict(id=i, name=name, ext=ext, size=size, got=0, status='upload', stage='올리는 중', progress=0, created=time.time(), kinds=[])
                with LOCK:
                    save(m)
                return self.send(200, m)
            if len(parts) == 3 and parts[0] == 'files' and parts[2] == 'done':
                m = load(parts[1])
                if not m:
                    return self.send(404, {'error': '없는 파일입니다.'})
                src = os.path.join(FILES, m['id'], 'src.' + m['ext'])
                if not os.path.exists(src) or os.path.getsize(src) != m['size']:
                    return self.send(400, {'error': '파일이 다 올라오지 않았습니다.'})
                m = update(m['id'], status='queued', stage='차례 기다림', progress=0)
                Q.put(m['id'])
                return self.send(200, m)
            if parts == ['extract']:
                F = []
                for m in all_meta():
                    if m.get('status') != 'done':
                        continue
                    with open(os.path.join(FILES, m['id'], 'res.json'), encoding='utf-8') as f:
                        F.append({'name': m['name'], 'res': json.load(f)})
                if not F:
                    return self.send(400, {'error': '처리가 끝난 도면이 없습니다. 도면을 불러온 뒤 다시 눌러 주세요.'})
                model, rep = extract.merge(F)
                model['files'] = [f['name'] for f in F]
                model['name'] = '도면에서 추출 (' + ', '.join(f['name'] for f in F)[:120] + ')'
                out = {'model': model, 'report': [dict(zip(('item', 'file', 'text', 'level'), r)) for r in rep], 'at': time.time()}
                with open(os.path.join(DATA, 'last.json'), 'w', encoding='utf-8') as f:
                    json.dump(out, f, ensure_ascii=False)
                return self.send(200, out)
        except Exception as e:
            traceback.print_exc()
            return self.send(500, {'error': '처리 중 오류: ' + str(e)[:200]})
        self.send(404, {'error': '없는 주소입니다.'})

    def do_PUT(self):
        parts, q = self.route()
        if len(parts) == 3 and parts[0] == 'files' and parts[2] == 'chunk':
            m = load(parts[1])
            if not m or m['status'] != 'upload':
                return self.send(404, {'error': '올릴 수 없는 파일입니다.'})
            off = int((q.get('off') or ['0'])[0])
            n = int(self.headers.get('Content-Length') or 0)
            if off != m['got'] or n <= 0 or off + n > m['size'] or n > 64 << 20:
                return self.send(409, {'error': '조각 위치가 맞지 않습니다.', 'got': m['got']})
            src = os.path.join(FILES, m['id'], 'src.' + m['ext'])
            with open(src, 'ab') as f:
                left = n
                while left:
                    b = self.rfile.read(min(left, 1 << 20))
                    if not b:
                        break
                    f.write(b); left -= len(b)
            got = os.path.getsize(src)
            m = update(m['id'], got=got, progress=round(100 * got / m['size'], 1))
            return self.send(200, {'got': got})
        self.send(404, {'error': '없는 주소입니다.'})

    def do_DELETE(self):
        parts, q = self.route()
        if len(parts) == 2 and parts[0] == 'files':
            d = os.path.join(FILES, os.path.basename(parts[1]))
            if not os.path.isdir(d):
                return self.send(404, {'error': '없는 파일입니다.'})
            with LOCK:
                shutil.rmtree(d, ignore_errors=True)
            return self.send(200, {'ok': True})
        self.send(404, {'error': '없는 주소입니다.'})


def main():
    # 다시 켜졌을 때: 하다 만 파일은 다시 차례에, 올리다 만 파일은 지움
    for m in all_meta():
        if m['status'] in ('queued', 'work'):
            update(m['id'], status='queued', stage='차례 기다림', progress=0); Q.put(m['id'])
        elif m['status'] == 'upload' and time.time() - m['created'] > 6 * 3600:
            shutil.rmtree(os.path.join(FILES, m['id']), ignore_errors=True)
    threading.Thread(target=worker, daemon=True).start()
    port = int(os.environ.get('PORT', '8790'))
    print(f'터널관리 도면 서비스 :{port}', flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), H).serve_forever()


if __name__ == '__main__':
    main()
