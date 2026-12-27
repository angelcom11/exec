# -*- coding: utf-8 -*-
"""터널관리 도면 서비스 (굴착관리도 server.js 가 로그인·현장 확인 뒤 /api/tunnel/* 로 넘겨 줌)

현장마다 도면 목록이 따로: server.js 가 붙여 주는 X-Site-Id / X-User-Id / X-User-Name / X-User-Role 머리글을 씀
(이 서비스는 포트를 밖으로 열지 않으므로 머리글은 server.js 만 붙일 수 있음).

  GET    /files                    불러온 도면 목록 (단계·진행률 포함)
  POST   /files                    {name, size} → 새 파일 id (조각 올리기 시작)
  PUT    /files/<id>/chunk?off=N   파일 조각 (본문 = 바이트)
  POST   /files/<id>/done          다 올림 → 차례로 변환(DWG→DXF)·읽기·추출
  DELETE /files/<id>               지우기
  GET    /files/<id>/dxf           변환된 DXF 받기
  POST   /extract                  다 된 파일을 합쳐 선형·데이터 추출 → {model, report}
  GET    /model                    마지막 추출 결과
  GET    /files/<id>/layers        인식 못 한 도면: 레이어·선 후보 (중심선 직접 고르기)
  POST   /files/<id>/pick          {i, rev, xe, sta0} 고른 선을 평면 중심선으로 / DELETE 는 되돌리기
  GET    /status                   🩺 상태판 (켜진 시간·차례·처리 중·저장소·최근 오류) — 관리자 화면용
  POST   /restart                  도면 서비스 다시 켜기 (전체 관리자만, compose restart 로 바로 다시 뜸)
  GET/PUT /extra                   현장·프로젝트 공유 설정 (🔗 굴착 연동 · 🚧 공구 경계)
  GET/POST/DELETE /dem, GET /dem/bin  ⛰️ 정밀 지형(수치표고) — 앱이 줄인 격자(Float32)를 저장
"""
import json, os, re, shutil, subprocess, threading, time, uuid, queue, gc, traceback, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import ezdxf
SURR = re.compile('[\udc80-\udcff]')
from ezdxf import recover
import extract
import docs
import tmf
import tpf

DATA = os.environ.get('DATA_DIR', '/data')
SITES = os.path.join(DATA, 'sites')
LEGACY_SITE = os.environ.get('LEGACY_SITE', '')   # 현장 나누기 전에 올린 도면(DATA/files)을 옮길 현장
MAX_FILE = int(os.environ.get('MAX_FILE_MB', '600')) * 2**20
MAX_TOTAL = int(os.environ.get('MAX_TOTAL_MB', '6000')) * 2**20
SV_MAX = int(os.environ.get('MAX_SURVEY_MB', '1000')) * 2**20   # 측량데이터(TMF·TPF) 전체 용량
os.makedirs(SITES, exist_ok=True)
LOCK = threading.Lock()
EXTRACT_VER = 12   # extract.py 규칙이 바뀌면 올림 → 켜질 때 다시 처리
Q = queue.Queue()
STARTED = time.time()
ERRS = []   # 최근 오류 (상태판)
BUSY = {}   # 지금 처리 중인 파일


def err_note(where, e):
    ERRS.append({'t': time.time(), 'where': where, 'msg': str(e)[:300]})
    del ERRS[:-30]


def fdir(sid, i=''):
    return os.path.join(SITES, str(sid), 'files', i)


def meta_path(sid, i):
    return os.path.join(fdir(sid, i), 'meta.json')


def load(sid, i):
    try:
        with open(meta_path(sid, os.path.basename(i)), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def clean(o):
    """JSON에 못 쓰는 깨진 글자(서로게이트) → 물음표 기호"""
    if isinstance(o, str):
        return SURR.sub('\ufffd', o)
    if isinstance(o, list):
        return [clean(x) for x in o]
    if isinstance(o, dict):
        return {clean(k): clean(v) for k, v in o.items()}
    return o


def save(m):
    p = meta_path(m['site'], m['id'])
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(clean(m), f, ensure_ascii=False)
    os.replace(tmp, p)


def update(sid, i, **kw):
    with LOCK:
        m = load(sid, i)
        if not m:
            return None
        m.update(kw)
        save(m)
        return m


def all_meta(sid):
    out = []
    d = fdir(sid)
    if os.path.isdir(d):
        for i in os.listdir(d):
            m = load(sid, i)
            if m:
                out.append(m)
    out.sort(key=lambda m: m['created'])
    return out


TPF_FMT = 2   # TPF 요약 규칙 판
SV_FMT = 3   # 측량 파일 요약(meta) 규칙 판 — 올리면 목록 볼 때 다시 셈
SID_RE = re.compile(r'^\d+(p[0-9a-f]{8})?$')   # 현장 '11' 또는 현장의 프로젝트 '11p1a2b3c4d' (프로젝트마다 도면 폴더·추출 결과 따로)


def all_sites():
    return [s for s in os.listdir(SITES) if SID_RE.match(s)]


def proj_path(base):
    return os.path.join(SITES, base, 'projects.json')


def load_projects(base):
    try:
        with open(proj_path(base), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []


def save_projects(base, L):
    os.makedirs(os.path.join(SITES, base), exist_ok=True)
    tmp = proj_path(base) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(L, f, ensure_ascii=False)
    os.replace(tmp, proj_path(base))


def used_bytes(base=None):   # base = 현장 번호 → 그 현장(프로젝트 폴더 포함)만
    return sum(m.get('size', 0) * (7 if m.get('ext') == 'dwg' else 1) for sid in all_sites() if base is None or re.sub(r'p.*', '', sid) == base for m in all_meta(sid))


def sv_used_bytes(base=None):   # 측량데이터 원본 크기 합 (base = 현장 번호 → 그 현장만)
    n = 0
    for sid in all_sites():
        if base is not None and re.sub(r'p.*', '', sid) != base: continue
        d = os.path.join(SITES, sid, 'survey')
        for i in (os.listdir(d) if os.path.isdir(d) else []):
            for e in ('src.tmf', 'src.tpf'):
                fp = os.path.join(d, i, e)
                if os.path.exists(fp): n += os.path.getsize(fp)
    return n


# ------------------------------------------------------------------ 처리 (한 번에 하나)
WANT = set()   # ⚙️ 변환 및 추출을 눌러 변환이 끝나면 추출할 현장(프로젝트)


def worker():
    while True:
        sid, i = Q.get()
        BUSY.update(sid=sid, id=i, t=time.time())
        try:
            process(sid, i)
        except Exception as e:
            traceback.print_exc(); err_note(f'처리 {sid}/{i}', e)
            update(sid, i, status='error', stage='오류', error=str(e)[:300])
        BUSY.clear()
        gc.collect()
        if not any(x[0] == sid for x in list(Q.queue)) and (sid in WANT or os.path.exists(os.path.join(SITES, sid, 'last.json'))):   # ⚙️ 변환 및 추출을 누른 현장(또는 이미 추출한 현장)만, 차례가 다 끝나면 추출
            WANT.discard(sid)
            try:
                auto_merge(sid)
            except Exception:
                traceback.print_exc()


def process(sid, i):
    m = load(sid, i)
    if not m:
        return
    d = fdir(sid, i)
    src = os.path.join(d, 'src.' + m['ext'])
    if m['ext'] in docs.DOC_EXT:   # 문서(엑셀·PDF·한글): 표를 읽어 제원만
        update(sid, i, status='work', stage='문서 표 읽기', progress=30)
        t0 = time.time(); logs = []
        try:
            tables, lines = docs.read_doc(src, m['ext'])
        except Exception as e:
            raise RuntimeError('문서를 읽지 못했습니다: ' + str(e)[:200])
        update(sid, i, progress=70, detail=f'표 {len(tables)}개')
        res = docs.analyze(tables, lines, log=logs.append, name=m['name'])
        with open(os.path.join(d, 'cand.json'), 'w', encoding='utf-8') as f:
            json.dump({'layers': [], 'bbox': None, 'cands': []}, f)
        with open(os.path.join(d, 'res.json'), 'w', encoding='utf-8') as f:
            json.dump(clean(res), f, ensure_ascii=False)
        m = update(sid, i, status='done', stage='완료', progress=100, kinds=res['kinds'], log=logs, detail='', readSec=round(time.time() - t0, 1), ver=EXTRACT_VER, doc=True)
        dedupe(sid, m, res)
        return
    dxf = src if m['ext'] == 'dxf' else os.path.join(d, 'conv.dxf')
    base = 0
    if m['ext'] == 'dwg':
        update(sid, i, status='work', stage='DWG → DXF 변환', progress=0)
        size = os.path.getsize(src)
        est = size * 6.5     # 도면에 따라 DXF가 DWG의 4~7배
        # 경고를 많이 쓰는 도면은 PIPE가 차서 멈춤 → 파일로 받음. 20분 넘으면 끊음
        logf = open(os.path.join(d, 'conv.log'), 'wb')
        p = subprocess.Popen(['dwg2dxf', '-y', '-o', dxf, src], stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        t0 = time.time()
        while p.poll() is None:
            time.sleep(0.5)
            if not load(sid, i):   # 지워짐
                p.kill(); logf.close(); return
            if time.time() - t0 > 1200:
                p.kill(); logf.close(); raise RuntimeError('DWG 변환이 20분 넘게 끝나지 않아 멈췄습니다 — CAD에서 DXF로 저장해 올려 주세요')
            cur = os.path.getsize(dxf) if os.path.exists(dxf) else 0
            update(sid, i, progress=round(min(38, 38 * cur / est), 1), detail=f'{cur / 2**20:,.1f} MB 씀 · {time.time() - t0:.0f}초')
        logf.close()
        with open(os.path.join(d, 'conv.log'), 'rb') as f:
            f.seek(max(0, os.path.getsize(f.name) - 2_000_000))
            out = f.read().decode('utf-8', 'replace')
        if p.returncode != 0 or not os.path.exists(dxf) or os.path.getsize(dxf) < 1000:
            raise RuntimeError('DWG 변환 실패: ' + ' '.join(l for l in out.splitlines() if 'ERROR' in l or 'rror' in l)[:200])
        errs = sum(1 for l in out.splitlines() if l.startswith('ERROR'))
        update(sid, i, dxfSize=os.path.getsize(dxf), convWarn=errs, convSec=round(time.time() - t0, 1))
        base = 40
    # 읽기 (ezdxf는 진행률을 주지 않으므로 크기로 걸릴 시간을 어림)
    size = os.path.getsize(dxf)
    update(sid, i, status='work', stage='DXF 읽기', progress=base)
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
        update(sid, i, progress=round(base + span * min(0.97, el / est), 1), detail=f'{size / 2**20:,.1f} MB · {el:.0f}초')
        if not load(sid, i):
            return
    if 'err' in box:
        raise RuntimeError('DXF를 읽지 못했습니다: ' + str(box['err'])[:200])
    doc = box['doc']
    # 코드페이지 표기가 없거나 틀린 DXF(한글이 서로게이트 글자로 깨져 읽힘) → UTF-8 / CP949 로 다시 읽기
    smp = [l.dxf.name for l in doc.layers] + [e.dxf.text for e in doc.modelspace().query('TEXT')][:3000]
    bad = any(SURR.search(t) for t in smp)
    if bad or (doc.dxfversion < 'AC1021' and (doc.encoding or '').lower() in ('cp1252', 'iso-8859-1', 'latin-1') and size < 400 * 2**20):
        with open(dxf, 'rb') as f:
            raw = f.read()
        enc = None
        if any(b > 127 for b in raw[:4000000]) or bad:
            try:
                raw.decode('utf-8'); enc = 'utf-8'
            except UnicodeDecodeError:
                enc = 'cp949'
        del raw
        if enc:
            update(sid, i, detail=f'한글 글자 코드를 {enc}(으)로 다시 읽는 중')
            doc = ezdxf.readfile(dxf, encoding=enc)
    update(sid, i, stage='선형·데이터 찾기', progress=90, detail='')
    logs = []
    res = extract.analyze(doc, log=logs.append, name=(load(sid, i) or {}).get('name', ''))
    if any('암반등급' in l.dxf.name for l in doc.layers):
        try:
            rr = extract.rocktable(doc)
            if rr:
                res['rock'] = rr
                res['kinds'] = list(dict.fromkeys(res['kinds'] + ['rock']))
                logs.append(f"암반분류표: 패턴/암반/등급 {len(rr)}행을 표에서 읽었습니다")
        except Exception as e:
            logs.append('암반분류표 추출 실패: ' + str(e)[:200])
    cand = extract.candidates(doc)   # 레이어 직접 고르기용 (인식 못 한 도면)
    del doc, box
    with open(os.path.join(d, 'cand.json'), 'w', encoding='utf-8') as f:
        json.dump(clean(cand), f, ensure_ascii=False)
    man = (load(sid, i) or {}).get('manual')
    if man and 'plan' not in res['kinds'] and 0 <= man.get('i', -1) < len(cand['cands']):   # 다시 읽어도 직접 고른 중심선은 유지
        x = cand['cands'][man['i']]
        if x['layer'] == man['layer']:
            res['plan'] = extract.plan_from_pts(x['pts'], x['layer'], man.get('sta0') or 0.0, man.get('rev'), man.get('xe', True))
            res['kinds'].append('plan')
    with open(os.path.join(d, 'res.json'), 'w', encoding='utf-8') as f:
        json.dump(clean(res), f, ensure_ascii=False)
    m = update(sid, i, status='done', stage='완료', progress=100, kinds=res['kinds'], log=logs, detail='', readSec=round(time.time() - t0, 1), ver=EXTRACT_VER)
    dedupe(sid, m, res)


KIND_KO = {'eqs': '파정', 'lines': '다른 선형', 'patsec': '표준지보패턴도', 'land': '용지도', 'plan': '평면선형', 'profile': '종단', 'pattern': '지보패턴', 'facility': '부속', 'zone': '공구', 'shaft': '작업구 일반도', 'std': '표준단면', 'section': '표준단면', 'spec': '표준지보패턴표'}


def stem(name):
    n = re.sub(r'\.(dwg|dxf)$', '', name, flags=re.I)
    return re.sub(r'[\s_\-·.()~!]+', '', n).lower()


def file_md5(sid, m):
    import hashlib
    h = hashlib.md5()
    try:
        with open(os.path.join(fdir(sid, m['id']), 'src.' + m['ext']), 'rb') as f:
            for blk in iter(lambda: f.read(1 << 20), b''): h.update(blk)
    except OSError:
        return None
    return h.hexdigest()


def dedupe(sid, m, res):
    """새로 처리된 도면과 같은 도면이 이미 있으면 예전 것을 지움.
    같은 도면 = 파일 이름이 같음(DWG/DXF 짝 포함, 확장자·기호 무시) 또는 파일 내용이 바이트까지 같음.
    (뽑은 내용이 같다는 이유로는 지우지 않음 — 다른 도면이 같은 중심선만 담고 있을 수 있음)"""
    md = None; gone = []
    for x in all_meta(sid):
        if x['id'] == m['id'] or x.get('status') != 'done' or x['created'] > m['created']:
            continue
        same = stem(x['name']) == stem(m['name'])
        if not same and x.get('size') == m.get('size') and x.get('ext') == m.get('ext'):
            md = md or file_md5(sid, m)
            same = md is not None and md == file_md5(sid, x)
        if same:
            with LOCK:
                shutil.rmtree(fdir(sid, x['id']), ignore_errors=True)
            gone.append(x['name'])
    if gone:
        update(sid, m['id'], dupRemoved=(m.get('dupRemoved') or []) + gone)
        print('중복 삭제', sid, gone, flush=True)
    return gone


def do_merge(sid, by='자동'):
    F = []
    for x in all_meta(sid):
        if x.get('status') != 'done':
            continue
        with open(os.path.join(fdir(sid, x['id']), 'res.json'), encoding='utf-8') as f:
            F.append({'name': x['name'], 'res': json.load(f), 'dup': x.get('dupRemoved') or []})
    lp = os.path.join(SITES, sid, 'last.json')
    if not F:
        if os.path.exists(lp): os.remove(lp)
        return None
    model, rep = extract.merge(F)
    for f in F:
        for g in f['dup']:
            rep.insert(0, ('중복 도면', f['name'], f"같은 도면 '{g}' 를 지우고 이 파일만 남겼습니다", 'ok'))
    model['files'] = [f['name'] for f in F]
    model['name'] = f'도면에서 추출 ({len(F)}개 도면)'
    out = {'model': clean(model), 'report': [dict(zip(('item', 'file', 'text', 'level'), r)) for r in rep], 'at': time.time(), 'by': by, 'files': len(F)}
    tmp = lp + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False)
    os.replace(tmp, lp)
    return out


def auto_merge(sid):
    if any(x.get('status') in ('queued', 'work') for x in all_meta(sid)):
        return
    do_merge(sid)


# ------------------------------------------------------------------ HTTP
class Bad(Exception):
    def __init__(self, code, msg):
        super().__init__(msg); self.code = code


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *a):
        pass

    def send(self, code, obj=None, raw=None, ctype='application/json; charset=utf-8'):
        body = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.drain()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def body_json(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 1 << 20:
            raise Bad(400, '요청이 너무 큽니다.')
        self._read = True
        return json.loads(self.rfile.read(n) or b'{}')

    def drain(self):
        """처리기가 본문을 안 읽었으면 버림 — HTTP/1.1 연결을 다시 쓸 때 남은 본문이 다음 요청 첫 줄로 읽혀 501이 나던 문제"""
        if getattr(self, '_read', False): return
        n = int(self.headers.get('Content-Length') or 0)
        self._read = True
        if 0 < n <= 1 << 20:
            try: self.rfile.read(n)
            except Exception: self.close_connection = True
        elif n > 1 << 20:
            self.close_connection = True   # 큰 본문(조각)을 안 읽고 답하면 연결을 닫음

    def who(self):
        sid = self.headers.get('X-Site-Id', '')
        if not sid.isdigit():
            raise Bad(409, '현장을 먼저 선택하세요.')
        q = lambda k: urllib.parse.unquote(self.headers.get(k, ''))
        return sid, {'uid': q('X-User-Id'), 'uname': q('X-User-Name'), 'role': q('X-User-Role')}

    def handle_any(self, method):
        self._read = False   # 같은 연결의 요청마다 (HTTP/1.1 keep-alive)
        u = urllib.parse.urlparse(self.path)
        P = [p for p in u.path.split('/') if p]
        q = urllib.parse.parse_qs(u.query)
        try:
            if P == ['healthz']:
                return self.send(200, {'ok': True})
            if P == ['status']:
                if urllib.parse.unquote(self.headers.get('X-User-Role', '')) not in ('admin', 'pmanager', 'manager'):
                    raise Bad(403, '관리자만 볼 수 있습니다.')
                tot = used_bytes(); svt = sv_used_bytes()
                return self.send(200, {'ok': True, 'uptime': round(time.time() - STARTED), 'queue': Q.qsize(), 'busy': dict(BUSY),
                                       'used': tot, 'max': MAX_TOTAL, 'svUsed': svt, 'svMax': SV_MAX, 'sites': len(all_sites()), 'errors': ERRS[-10:], 'extractVer': EXTRACT_VER})
            if P == ['restart'] and method == 'POST':
                if urllib.parse.unquote(self.headers.get('X-User-Role', '')) != 'admin':
                    raise Bad(403, '전체 관리자만 다시 켤 수 있습니다.')
                self.send(200, {'ok': True}); self.wfile.flush()
                print('상태판에서 다시 켜기', flush=True)
                threading.Timer(0.5, lambda: os._exit(1)).start(); return
            sid, me = self.who()
            self._P, self._base = P, sid
            if P and P[0] != 'projects':   # 프로젝트를 고르면 그 프로젝트의 도면 폴더(현장 안에 따로)
                pid = (self.headers.get('X-Project') or (q.get('project') or [''])[0]).strip().lower()
                if pid:
                    if not re.fullmatch(r'[0-9a-f]{8}', pid) or not any(x['id'] == pid for x in load_projects(sid)):
                        raise Bad(404, '없는 프로젝트입니다. 프로젝트를 다시 고르세요.')
                    sid = f'{sid}p{pid}'
            fn = getattr(self, f'{method}_' + ('_'.join(x for k, x in enumerate(P) if not (k == 1 and P[0] in ('files', 'projects', 'survey'))) or 'root'), None)
            if not fn:
                raise Bad(404, '없는 주소입니다.')
            m = None
            if P[0] == 'files' and len(P) >= 2:
                m = load(sid, P[1])
                if not m:
                    raise Bad(404, '없는 파일입니다.')
            if method != 'PUT': self.drain() if False else None
            return fn(sid, me, m, q)
        except Bad as e:
            return self.send(e.code, {'error': str(e)})
        except Exception as e:
            traceback.print_exc(); err_note(f'{method} {u.path}', e)
            return self.send(500, {'error': '처리 중 오류: ' + str(e)[:200]})

    def do_GET(self): self.handle_any('GET')
    def do_POST(self): self.handle_any('POST')
    def do_PUT(self): self.handle_any('PUT')
    def do_DELETE(self): self.handle_any('DELETE')

    # ---- 프로젝트 (현장 안에 여러 개 · 도면 폴더와 추출 결과가 프로젝트마다 따로)
    def GET_projects(self, sid, me, m, q):
        L = load_projects(sid)
        for x in L:
            d = os.path.join(SITES, f"{sid}p{x['id']}")
            x['files'] = len(all_meta(f"{sid}p{x['id']}")) if os.path.isdir(d) else 0
            lp = os.path.join(d, 'last.json')
            x['modelAt'] = os.path.getmtime(lp) if os.path.exists(lp) else None
        return self.send(200, {'projects': L})

    def POST_projects(self, sid, me, m, q):
        b = self.body_json()
        name = re.sub(r'\s+', ' ', str(b.get('name', ''))).strip()[:100]
        if not name:
            raise Bad(400, '프로젝트 명을 입력하세요.')
        with LOCK:
            L = load_projects(sid)
            if any(x['name'] == name for x in L):
                raise Bad(409, '같은 이름의 프로젝트가 있습니다.')
            x = dict(id=uuid.uuid4().hex[:8], name=name, created=time.time(), uid=me['uid'], uname=me['uname'])
            L.append(x); save_projects(sid, L)
        return self.send(200, x)

    def DELETE_projects(self, sid, me, m, q):
        pid = self._P[1] if len(self._P) > 1 else ''
        with LOCK:
            L = load_projects(sid); x = next((x for x in L if x['id'] == pid), None)
            if not x:
                raise Bad(404, '없는 프로젝트입니다.')
            if not (me['role'] in ('admin', 'pmanager', 'manager') or str(me['uid']) == str(x.get('uid'))):
                raise Bad(403, '등록한 사람이나 현장 관리자만 지울 수 있습니다.')
            psid = f'{sid}p{pid}'
            if any(s == psid for s, _ in list(Q.queue)):
                raise Bad(409, '처리 중인 도면이 있습니다. 끝난 뒤 지워 주세요.')
            shutil.rmtree(os.path.join(SITES, psid), ignore_errors=True)
            save_projects(sid, [y for y in L if y['id'] != pid])
        return self.send(200, {'ok': True, 'name': x['name']})

    # ---- 📏 터널측량데이터 (.tmf 단면 측량) — 프로젝트(현장) 폴더 안 survey/<id>/
    def _sv_dir(self, sid, i=''):
        return os.path.join(SITES, sid, 'survey', i)

    def _sv_meta(self, sid):
        out = []
        d = self._sv_dir(sid)
        for i in (os.listdir(d) if os.path.isdir(d) else []):
            try:
                mp = os.path.join(d, i, 'meta.json')
                with open(mp, encoding='utf-8') as f:
                    x = json.load(f)
                if x.get('kind') == 'tpf' and x.get('tfmt') != TPF_FMT:   # TPF 읽기 규칙이 바뀌면(여러 요소·종단) 다시 셈
                    with open(os.path.join(d, i, 'src.tpf'), 'rb') as f:
                        x.update(self._tpf_sum(tpf.read_tpf(f.read())))
                    with open(mp, 'w', encoding='utf-8') as f:
                        json.dump(x, f, ensure_ascii=False)
                elif x.get('kind', 'tmf') == 'tmf' and x.get('fmt') != SV_FMT:   # 읽기 규칙이 바뀌면(스테이션 m·측선) 원본에서 다시 셈
                    with open(os.path.join(d, i, 'src.tmf'), 'rb') as f:
                        x.update(self._sv_sum(tmf.read_tmf(f.read())['hdr']))
                    with open(mp, 'w', encoding='utf-8') as f:
                        json.dump(x, f, ensure_ascii=False)
                if not x.get('size'):
                    fp = os.path.join(d, i, 'src.' + ('tpf' if x.get('kind') == 'tpf' else 'tmf'))
                    x['size'] = os.path.getsize(fp) if os.path.exists(fp) else 0
                out.append(x)
            except Exception:
                pass
        return sorted(out, key=lambda x: (x.get('sta', 0), x.get('created', 0)))

    @staticmethod
    def _tpf_sum(t):
        return dict(kind='tpf', tfmt=TPF_FMT, sta=-1, tpf={k: t[k] for k in ('name', 'ver', 's0', 's1', 'L', 'start', 'end', 'az', 'azDeg', 'grade', 'sec', 'secs', 'nEl', 'elCnt', 'nV', 'vRange', 'closure', 'kink', 'spLen')})

    @staticmethod
    def _sv_sum(h):
        return dict(fmt=SV_FMT, cl=h['cl'], sta=h['sta'], n=h['n'], groups=h['groups'], devMin=h['devMin'], devMax=h['devMax'], devAvg=h['devAvg'], chk=h['chk'], ver=h['ver'])

    def GET_survey(self, sid, me, m, q):
        i = self._P[1] if len(self._P) > 1 else ''
        if not i:
            L = self._sv_meta(sid)
            for x in L: x['canDel'] = can_del(me, x)
            return self.send(200, {'files': L, 'used': sv_used_bytes(), 'siteUsed': sv_used_bytes(self._base), 'max': SV_MAX, 'site': sid})
        if not re.fullmatch(r'[0-9a-f]{12}', i) or not os.path.exists(self._sv_dir(sid, i)):
            raise Bad(404, '없는 측량 파일입니다.')
        with open(os.path.join(self._sv_dir(sid, i), 'meta.json'), encoding='utf-8') as f:
            meta = json.load(f)
        if len(self._P) > 2 and self._P[2] == 'src':   # 📁 측량폴더 — 원본 파일 내려받기
            ext = 'tpf' if meta.get('kind') == 'tpf' else 'tmf'
            fp = os.path.join(self._sv_dir(sid, i), 'src.' + ext)
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Length', str(os.path.getsize(fp)))
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(meta.get('name') or ('survey.' + ext)))
            self.end_headers()
            with open(fp, 'rb') as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
            return
        if meta.get('kind') == 'tpf':
            with open(os.path.join(self._sv_dir(sid, i), 'src.tpf'), 'rb') as f:
                t = tpf.read_tpf(f.read())
                r = dict(kind='tpf', tpf={k: v for k, v in t.items() if k != '_els'}, pts=[[round(v, 4) for v in p] for p in tpf.sample(t)])
        else:
            with open(os.path.join(self._sv_dir(sid, i), 'src.tmf'), 'rb') as f:
                r = tmf.read_tmf(f.read())
            r['kind'] = 'tmf'
        r['meta'] = meta
        return self.send(200, r)

    def GET_survey_src(self, sid, me, m, q):   # /survey/<id>/src → GET_survey 안에서 원본을 보냄
        return self.GET_survey(sid, me, m, q)

    def POST_survey(self, sid, me, m, q):
        name = os.path.basename((q.get('name') or [''])[0])[:200]
        ext = name.lower().rsplit('.', 1)[-1] if '.' in name else ''
        if ext not in ('tmf', 'tpf'):
            raise Bad(400, '측량데이터는 TMF(단면 측량)·TPF(터널 선형·설계 단면) 파일만 불러올 수 있습니다.')
        n = int(self.headers.get('Content-Length') or 0)
        if n <= 0 or n > 20 << 20:
            raise Bad(400, '빈 파일이거나 20MB를 넘습니다.')
        if sv_used_bytes() + n > SV_MAX:
            raise Bad(400, f'측량데이터 전체 용량({SV_MAX >> 20:,} MB)을 넘습니다. 쓰지 않는 측량데이터를 지운 뒤 올려 주세요.')
        data = self.rfile.read(n); self._read = True
        try:
            if ext == 'tpf':
                t = tpf.read_tpf(data)   # 선형·설계 단면 요약을 목록에 같이 둠(3D 작은 화면·성과표 단면에 바로 씀)
                summ = self._tpf_sum(t)
            else:
                summ = dict(kind='tmf', **self._sv_sum(tmf.read_tmf(data)['hdr']))
        except Exception as e:
            raise Bad(400, f'{name}: 읽지 못했습니다 — {e}')
        i = uuid.uuid4().hex[:12]
        os.makedirs(self._sv_dir(sid, i))
        with open(os.path.join(self._sv_dir(sid, i), 'src.' + ext), 'wb') as f:
            f.write(data)
        mt = (q.get('mtime') or [''])[0]
        meta = dict(id=i, name=name, size=n, created=time.time(), mtime=int(mt) if mt.isdigit() else None, **summ, **me)
        with open(os.path.join(self._sv_dir(sid, i), 'meta.json'), 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False)
        return self.send(200, meta)

    def DELETE_survey(self, sid, me, m, q):
        i = self._P[1] if len(self._P) > 1 else ''
        mp = os.path.join(self._sv_dir(sid, i), 'meta.json')
        if not re.fullmatch(r'[0-9a-f]{12}', i) or not os.path.exists(mp):
            raise Bad(404, '없는 측량 파일입니다.')
        with open(mp, encoding='utf-8') as f:
            x = json.load(f)
        if not can_del(me, x):
            raise Bad(403, '올린 사람이나 현장 관리자만 지울 수 있습니다.')
        shutil.rmtree(self._sv_dir(sid, i), ignore_errors=True)
        return self.send(200, {'ok': True, 'name': x['name']})

    # ---- 목록
    def GET_files(self, sid, me, m, q):
        L = all_meta(sid)
        for x in L:
            x['kindsKo'] = [KIND_KO.get(k, k) for k in x.get('kinds', [])]
            x['canDel'] = can_del(me, x)
        lp = os.path.join(SITES, sid, 'last.json')
        return self.send(200, {'files': L, 'used': used_bytes(), 'siteUsed': used_bytes(self._base), 'max': MAX_TOTAL, 'site': sid, 'modelAt': os.path.getmtime(lp) if os.path.exists(lp) else None})

    def POST_files(self, sid, me, m, q):
        b = self.body_json()
        name = os.path.basename(str(b.get('name', '')))[:200]
        size = int(b.get('size', 0))
        ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
        if ext not in ('dwg', 'dxf') + docs.DOC_EXT:
            raise Bad(400, 'DWG·DXF 도면 또는 엑셀(xlsx·xls·csv)·PDF·한글(hwp·hwpx) 문서만 불러올 수 있습니다.')
        if size <= 0:
            raise Bad(400, '빈 파일이거나 파일을 읽을 수 없습니다.')
        if size > MAX_FILE:
            raise Bad(400, f'파일 크기는 {MAX_FILE >> 20}MB까지입니다.')
        if used_bytes() + size * (7 if ext == 'dwg' else 1) > MAX_TOTAL:
            raise Bad(400, '서버 저장 공간이 모자랍니다. 안 쓰는 도면을 지워 주세요.')
        i = uuid.uuid4().hex[:12]
        os.makedirs(fdir(sid, i))
        m = dict(id=i, site=sid, name=name, ext=ext, size=size, got=0, status='upload', stage='올리는 중', progress=0, created=time.time(), kinds=[], **me)
        with LOCK:
            save(m)
        return self.send(200, m)

    def PUT_files_chunk(self, sid, me, m, q):
        if m['status'] != 'upload':
            raise Bad(409, '이미 다 올린 파일입니다.')
        off = int((q.get('off') or ['0'])[0])
        n = int(self.headers.get('Content-Length') or 0)
        if off != m['got'] or n <= 0 or off + n > m['size'] or n > 64 << 20:
            return self.send(409, {'error': '조각 위치가 맞지 않습니다.', 'got': m['got']})
        src = os.path.join(fdir(sid, m['id']), 'src.' + m['ext'])
        with open(src, 'ab') as f:
            left = n
            while left:
                b = self.rfile.read(min(left, 1 << 20))
                if not b:
                    break
                f.write(b); left -= len(b)
        self._read = True
        got = os.path.getsize(src)
        update(sid, m['id'], got=got, progress=round(100 * got / m['size'], 1))
        return self.send(200, {'got': got})

    def POST_files_done(self, sid, me, m, q):
        src = os.path.join(fdir(sid, m['id']), 'src.' + m['ext'])
        if not os.path.exists(src) or os.path.getsize(src) != m['size']:
            raise Bad(400, '파일이 다 올라오지 않았습니다.')
        m = update(sid, m['id'], status='ready', stage='올림 완료 — 변환 대기', progress=100)
        return self.send(200, m)

    def POST_convert(self, sid, me, m, q):   # ⚙️ 변환 및 추출: 올림 완료(ready) 도면을 차례에 넣고, 다 끝나면 worker 가 자동 추출
        b = self.body_json()
        ids = set(b.get('ids') or [])
        L = all_meta(sid)
        R = [x for x in L if x.get('status') == 'ready' and (not ids or x['id'] in ids)]
        if R:
            WANT.add(sid)
            for x in R:
                update(sid, x['id'], status='queued', stage='차례 기다림', progress=0, error='')
                Q.put((sid, x['id']))
            return self.send(200, {'queued': len(R), 'names': [x['name'] for x in R]})
        if any(x.get('status') in ('queued', 'work') for x in L):
            raise Bad(409, '변환 중인 도면이 있습니다. 끝나면 자동으로 추출합니다.')
        out = do_merge(sid, me['uname'])   # 변환할 것이 없으면 추출만
        if not out:
            raise Bad(400, '변환할 도면이 없습니다. 도면을 올린 뒤 다시 눌러 주세요.')
        return self.send(200, {'queued': 0, 'model': out})

    def POST_files_retry(self, sid, me, m, q):
        if m['status'] not in ('error', 'done'):
            raise Bad(409, '처리 중인 파일입니다.')
        WANT.add(sid)   # 다시 처리도 사용자가 누른 것 → 끝나면 추출
        m = update(sid, m['id'], status='queued', stage='차례 기다림', progress=0, error='')
        Q.put((sid, m['id']))
        return self.send(200, m)

    def DELETE_files(self, sid, me, m, q):
        if m is None:   # 전체 삭제 (현장의 모든 도면)
            L = all_meta(sid)
            mine = [x for x in L if can_del(me, x)]
            with LOCK:
                for x in mine:
                    shutil.rmtree(fdir(sid, x['id']), ignore_errors=True)
            auto_merge(sid)
            return self.send(200, {'ok': True, 'n': len(mine), 'left': len(L) - len(mine)})
        if not can_del(me, m):
            raise Bad(403, '올린 사람이나 현장 관리자만 지울 수 있습니다.')
        with LOCK:
            shutil.rmtree(fdir(sid, m['id']), ignore_errors=True)
        auto_merge(sid)
        return self.send(200, {'ok': True, 'name': m['name']})


    def _send_file(self, fp, name, ctype='application/octet-stream'):
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(os.path.getsize(fp)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
        self.end_headers()
        with open(fp, 'rb') as f:
            shutil.copyfileobj(f, self.wfile, 1 << 20)

    def GET_files_src(self, sid, me, m, q):   # 📁 도면 폴더 — 올린 원본 그대로 내려받기
        fp = os.path.join(fdir(sid, m['id']), 'src.' + m['ext'])
        if not os.path.exists(fp):
            raise Bad(404, '원본 파일이 없습니다 (업로드가 끝나지 않았거나 끊긴 파일).')
        return self._send_file(fp, m['name'])

    def GET_zip(self, sid, me, m, q):   # ⬇️ 선택한 파일 묶어 받기: /zip?kind=files|survey&ids=a,b,c → 원본을 ZIP 하나로
        import zipfile, tempfile
        kind = (q.get('kind') or [''])[0]
        ids = [i for i in (q.get('ids') or [''])[0].split(',') if i][:500]
        if kind not in ('files', 'survey') or not ids or not all(re.fullmatch(r'[0-9a-f]{12}', i) for i in ids):
            raise Bad(400, '내려받을 파일을 고르세요.')
        items = []
        for i in ids:
            if kind == 'files':
                mm = load(sid, i)
                if not mm: raise Bad(404, '없는 파일이 섞여 있습니다. 목록을 새로 고친 뒤 다시 고르세요.')
                fp, nm = os.path.join(fdir(sid, i), 'src.' + mm['ext']), mm['name']
            else:
                d = self._sv_dir(sid, i); mp = os.path.join(d, 'meta.json')
                if not os.path.exists(mp): raise Bad(404, '없는 측량 파일이 섞여 있습니다. 목록을 새로 고친 뒤 다시 고르세요.')
                with open(mp, encoding='utf-8') as f: mm = json.load(f)
                ext = 'tpf' if mm.get('kind') == 'tpf' else 'tmf'
                fp, nm = os.path.join(d, 'src.' + ext), mm.get('name') or (i + '.' + ext)
            if not os.path.exists(fp): raise Bad(404, f'원본이 없는 파일이 있습니다: {nm}')
            items.append((fp, os.path.basename(nm) or i))
        seen, tmp = {}, tempfile.NamedTemporaryFile(suffix='.zip', delete=False)
        try:
            with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for fp, nm in items:
                    base, dot, ext = nm.rpartition('.') if '.' in nm else (nm, '', '')
                    k = nm.lower(); n = seen.get(k, 0); seen[k] = n + 1
                    z.write(fp, nm if not n else f'{base} ({n}){dot}{ext}')
            tmp.close()
            stamp = time.strftime('%Y%m%d_%H%M')
            return self._send_file(tmp.name, f"{'도면' if kind == 'files' else '측량데이터'}_{len(items)}개_{stamp}.zip", 'application/zip')
        finally:
            try: os.unlink(tmp.name)
            except OSError: pass

    def GET_files_dxf(self, sid, me, m, q):
        d = fdir(sid, m['id'])
        p = os.path.join(d, 'conv.dxf') if m['ext'] == 'dwg' else os.path.join(d, 'src.dxf')
        if not os.path.exists(p):
            raise Bad(404, 'DXF가 아직 없습니다.')
        name = re.sub(r'\.dwg$', '', m['name'], flags=re.I) + ('.dxf' if m['ext'] == 'dwg' else '')
        self.send_response(200)
        self.send_header('Content-Type', 'application/dxf')
        self.send_header('Content-Length', str(os.path.getsize(p)))
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
        self.end_headers()
        with open(p, 'rb') as f:
            shutil.copyfileobj(f, self.wfile, 1 << 20)

    # ---- 레이어 직접 고르기
    def cand(self, sid, m):
        p = os.path.join(fdir(sid, m['id']), 'cand.json')
        if not os.path.exists(p):
            raise Bad(404, '선 후보가 없습니다 (처리가 끝난 뒤 다시 시도).')
        with open(p, encoding='utf-8') as f:
            return json.load(f)

    def GET_files_layers(self, sid, me, m, q):
        c = self.cand(sid, m)
        out = dict(layers=c['layers'], bbox=c['bbox'], pick=m.get('manual'),
                   cands=[{k: v for k, v in x.items() if k != 'pts'} | {'prev': extract.decimate(x['pts'], 300)} for x in c['cands']])
        return self.send(200, out)

    def GET_files_res(self, sid, me, m, q):   # ⑤ 선형 추가 — 이 도면에서 뽑은 평면·종단·다른 선형
        rp = os.path.join(fdir(sid, m['id']), 'res.json')
        if not os.path.exists(rp):
            raise Bad(404, '아직 처리 중입니다.')
        with open(rp, encoding='utf-8') as f:
            r = json.load(f)
        c = self.cand(sid, m) if os.path.exists(os.path.join(fdir(sid, m['id']), 'cand.json')) else {'cands': []}
        return self.send(200, dict(name=m['name'], kinds=r.get('kinds', []), plan=r.get('plan'), prof=(r.get('profile') or {}).get('prof'), lines=r.get('lines') or [],
                                   cands=[dict(i=k, layer=x['layer'], length=x.get('length'), n=len(x['pts'])) for k, x in enumerate(c['cands'][:40])]))

    def GET_files_line(self, sid, me, m, q):   # 선 후보 하나 → 측점 좌표표(측점은 비움 → 앱이 본선에 맞춰 셈)
        c = self.cand(sid, m)
        i = int((q.get('i') or ['-1'])[0])
        if not 0 <= i < len(c['cands']):
            raise Bad(400, '선을 고르세요.')
        x = c['cands'][i]
        p = extract.plan_from_pts(x['pts'], x['layer'], 0.0, False, (q.get('xe') or ['1'])[0] != '0')
        rows = [l if l.startswith('#') else ', ' + l.split(',', 1)[1].strip() for l in p['plan'].split('\n')]
        return self.send(200, dict(name=x['layer'], mode='pts', plan='\n'.join(rows), length=p['length']))

    def POST_files_pick(self, sid, me, m, q):
        b = self.body_json()
        c = self.cand(sid, m)
        i = int(b.get('i', -1))
        if not 0 <= i < len(c['cands']):
            raise Bad(400, '선을 고르세요.')
        x = c['cands'][i]
        sta0 = b.get('sta0')
        plan = extract.plan_from_pts(x['pts'], x['layer'], float(sta0) if sta0 not in (None, '') else 0.0, bool(b.get('rev')), b.get('xe', True) is not False)
        rp = os.path.join(fdir(sid, m['id']), 'res.json')
        with open(rp, encoding='utf-8') as f:
            res = json.load(f)
        res['plan'] = plan
        if 'plan' not in res['kinds']:
            res['kinds'].append('plan')
        with open(rp, 'w', encoding='utf-8') as f:
            json.dump(clean(res), f, ensure_ascii=False)
        man = dict(layer=x['layer'], len=x['len'], i=i, rev=bool(b.get('rev')), xe=b.get('xe', True) is not False, sta0=plan['sta0'], by=me['uname'])
        m = update(sid, m['id'], kinds=res['kinds'], manual=man)
        return self.send(200, {'ok': True, 'plan': {k: v for k, v in plan.items() if k != 'plan'}, 'meta': m})

    def DELETE_files_pick(self, sid, me, m, q):
        rp = os.path.join(fdir(sid, m['id']), 'res.json')
        with open(rp, encoding='utf-8') as f:
            res = json.load(f)
        if m.get('manual'):
            res.pop('plan', None); res['kinds'] = [k for k in res['kinds'] if k != 'plan']
            with open(rp, 'w', encoding='utf-8') as f:
                json.dump(clean(res), f, ensure_ascii=False)
        m = update(sid, m['id'], kinds=res['kinds'], manual=None)
        return self.send(200, {'ok': True, 'meta': m})

    # ---- 추출
    def POST_extract(self, sid, me, m, q):
        out = do_merge(sid, me['uname'])
        if not out:
            raise Bad(400, '처리가 끝난 도면이 없습니다. 도면을 불러온 뒤 다시 눌러 주세요.')
        return self.send(200, out)

    def GET_model(self, sid, me, m, q):
        p = os.path.join(SITES, sid, 'last.json')
        if not os.path.exists(p):
            raise Bad(404, '이 현장은 아직 도면에서 추출한 결과가 없습니다.')
        with open(p, 'rb') as f:
            return self.send(200, raw=f.read())


    # ---- 공유 설정 (🔗 굴착 연동 · 🚧 공구 경계) — 현장·프로젝트마다 하나
    def GET_extra(self, sid, me, m, q):
        p = os.path.join(SITES, sid, 'extra.json')
        try:
            with open(p, encoding='utf-8') as f: return self.send(200, json.load(f))
        except FileNotFoundError: return self.send(200, {})

    def PUT_extra(self, sid, me, m, q):
        if me.get('role') not in ('admin', 'pmanager', 'manager'):
            raise Bad(403, '관리자만 바꿀 수 있습니다.')
        b = self.body_json()
        if not isinstance(b, dict): raise Bad(400, '잘못된 설정입니다.')
        p = os.path.join(SITES, sid, 'extra.json'); os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            with open(p, encoding='utf-8') as f: cur = json.load(f)
        except FileNotFoundError: cur = {}
        for k in ('dig', 'bound'):
            if k in b: cur[k] = b[k]
        cur['by'] = me.get('uname', ''); cur['at'] = time.time()
        with open(p + '.tmp', 'w', encoding='utf-8') as f: json.dump(cur, f, ensure_ascii=False)
        os.replace(p + '.tmp', p)
        return self.send(200, cur)

    # ---- ⛰️ 정밀 지형: 브라우저가 수치표고 파일(.asc·.xyz)을 읽어 줄인 격자(Float32, 북→남 줄)를 보냄
    def GET_dem(self, sid, me, m, q):
        p = os.path.join(SITES, sid, 'dem', 'meta.json')
        try:
            with open(p, encoding='utf-8') as f: return self.send(200, json.load(f))
        except FileNotFoundError: return self.send(200, {})

    def GET_dem_bin(self, sid, me, m, q):
        p = os.path.join(SITES, sid, 'dem', 'grid.bin')
        if not os.path.exists(p): raise Bad(404, '정밀 지형이 없습니다.')
        with open(p, 'rb') as f: return self.send(200, raw=f.read(), ctype='application/octet-stream')

    def POST_dem(self, sid, me, m, q):
        if me.get('role') not in ('admin', 'pmanager', 'manager'):
            raise Bad(403, '관리자만 올릴 수 있습니다.')
        g = lambda k, d='': (q.get(k) or [d])[0]
        try:
            nx, ny = int(g('nx')), int(g('ny')); x0, y1, cell = float(g('x0')), float(g('y1')), float(g('cell'))
        except ValueError:
            raise Bad(400, '격자 정보가 잘못되었습니다.')
        n = int(self.headers.get('Content-Length') or 0)
        if not (2 <= nx <= 4000 and 2 <= ny <= 4000 and n == nx * ny * 4 and 0 < cell < 1000):
            raise Bad(400, '격자 크기가 맞지 않습니다.')
        self._read = True; buf = self.rfile.read(n)
        d = os.path.join(SITES, sid, 'dem'); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'grid.bin'), 'wb') as f: f.write(buf)
        meta = {'nx': nx, 'ny': ny, 'x0': x0, 'y1': y1, 'cell': cell, 'axis': g('axis', 'en'), 'name': g('name')[:200], 'src': g('src')[:40],
                'srcCell': g('srcCell'), 'zmin': g('zmin'), 'zmax': g('zmax'), 'by': me.get('uname', ''), 'at': time.time(), 'size': n}
        with open(os.path.join(d, 'meta.json'), 'w', encoding='utf-8') as f: json.dump(meta, f, ensure_ascii=False)
        return self.send(200, meta)

    def DELETE_dem(self, sid, me, m, q):
        if me.get('role') not in ('admin', 'pmanager', 'manager'):
            raise Bad(403, '관리자만 지울 수 있습니다.')
        shutil.rmtree(os.path.join(SITES, sid, 'dem'), ignore_errors=True)
        return self.send(200, {})


def can_del(me, m):
    return me.get('role') in ('admin', 'pmanager', 'manager') or (me.get('uid') and me.get('uid') == m.get('uid'))


def main():
    # 현장 나누기 전에 올린 도면 → LEGACY_SITE 현장으로
    old = os.path.join(DATA, 'files')
    if os.path.isdir(old) and LEGACY_SITE.isdigit():
        os.makedirs(fdir(LEGACY_SITE), exist_ok=True)
        for i in os.listdir(old):
            m = None
            try:
                with open(os.path.join(old, i, 'meta.json'), encoding='utf-8') as f:
                    m = json.load(f)
            except Exception:
                pass
            if not m:
                continue
            shutil.move(os.path.join(old, i), fdir(LEGACY_SITE, i))
            m.update(site=LEGACY_SITE, uid=m.get('uid', ''), uname=m.get('uname') or '(현장 나누기 전)')
            if m['status'] == 'done' and not os.path.exists(os.path.join(fdir(LEGACY_SITE, i), 'cand.json')):
                m['status'] = 'queued'   # 선 후보(cand.json)를 만들려고 다시 처리
            save(m)
        if os.path.exists(os.path.join(DATA, 'last.json')):
            shutil.move(os.path.join(DATA, 'last.json'), os.path.join(SITES, LEGACY_SITE, 'last.json'))
        try:
            os.rmdir(old)
        except OSError:
            pass
        print('옛 도면을 현장', LEGACY_SITE, '으로 옮김', flush=True)
    for sid in all_sites():
        for m in all_meta(sid):
            if m['status'] == 'done' and m.get('ver', 0) < EXTRACT_VER:
                update(sid, m['id'], status='queued', stage='새 규칙으로 다시 읽기 차례', progress=0); Q.put((sid, m['id']))
            elif m['status'] in ('queued', 'work'):
                update(sid, m['id'], status='queued', stage='차례 기다림', progress=0); Q.put((sid, m['id']))
            elif m['status'] == 'upload' and time.time() - m['created'] > 6 * 3600:
                shutil.rmtree(fdir(sid, m['id']), ignore_errors=True)
    for sid in all_sites():   # 다시 켜질 때 이미 추출한 현장만 낡은 결과를 다시 합침 (추출 안 한 현장은 사용자가 ⚙️ 변환 및 추출을 눌러야 함)
        if not os.path.exists(os.path.join(SITES, sid, 'last.json')):
            continue
        try:
            auto_merge(sid)
        except Exception:
            traceback.print_exc()
    threading.Thread(target=worker, daemon=True).start()
    port = int(os.environ.get('PORT', '8790'))
    print(f'터널관리 도면 서비스 :{port}', flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), H).serve_forever()


if __name__ == '__main__':
    main()
