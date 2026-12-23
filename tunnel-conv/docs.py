"""터널관리 — 문서 파일(엑셀·CSV·PDF·HWP·HWPX)에서 선형 제원 읽기.

문서를 표(행 × 칸 글자) 목록으로 바꾼 뒤(read_doc), 머리 줄 글자로 표 종류를 알아내
도면 추출과 같은 모양의 결과(res: plan · profile · pattern · facility · eqs)를 만듭니다(analyze).
  - 평면 IP 제원표 (IP, X, Y, R, 완화곡선)  ·  측점 좌표표 (STA, X, Y)
  - 종단 VIP (STA, EL, 종곡선 L, GL)  ·  측점별 계획고·지반고 표 (경사가 바뀌는 점 = VIP)
  - 지보패턴 구간 (시점, 종점, 패턴[, 적용단면])  또는 (시점, 연장, 패턴)
  - 부속 시설 (이름, STA[, 종류, 지름])  ·  파정 (뒤 STA = 앞 STA)
"""
import collections, csv, io, math, re, struct, zipfile, zlib
try:   # 올린 문서의 XML(HWPX) — 엔티티 폭탄 막기
    from defusedxml import ElementTree as ET
except ImportError:
    from xml.etree import ElementTree as ET

DOC_EXT = ('xlsx', 'xlsm', 'xls', 'csv', 'txt', 'pdf', 'hwp', 'hwpx')


# ------------------------------------------------------------------ 측점 · 숫자
def sta_of(t):
    """'12+345.678' · '12k345.678' · 'STA.12+345' · '12km345.6' · '12,345.6' · 숫자 → m"""
    if t is None: return None
    if isinstance(t, (int, float)): return float(t)
    s = re.sub(r'\s+', '', str(t)).upper().replace('STA.', '').replace('STA', '').replace('NO.', '')
    m = re.fullmatch(r'(-?)(\d+)(?:\+|K|KM)(\d+(?:\.\d+)?)', s)
    if m:
        v = int(m[2]) * 1000 + float(m[3]); return -v if m[1] else v
    return num(s)


def num(t):
    if t is None: return None
    if isinstance(t, (int, float)): return float(t)
    s = str(t).strip().replace(',', '').replace('m', '').replace('M', '')
    s = re.sub(r'^(R|L|EL|GL|FL)\s*=\s*', '', s, flags=re.I)
    try:
        return float(s)
    except ValueError:
        return None


def fmt_sta(s, d=3):
    neg = s < 0; s = abs(s); km = int(s // 1000); r = s - km * 1000
    if round(r, d) >= 1000: km += 1; r = 0.0
    return ('-' if neg else '') + f'{km}+{r:0{4 + d if d else 3}.{d}f}'


STA_TOK = r'(?:STA\.?\s*)?(-?\d+\s*(?:\+|[kK][mM]?)\s*\d+(?:\.\d+)?)'
EQ_RE = re.compile(r'파\s*정[^0-9]{0,20}' + STA_TOK + r'\s*(?:=|＝|→|->|~)\s*' + STA_TOK)
EQ_RE2 = re.compile(STA_TOK + r'\s*(?:\(\s*뒤\s*\)|BK|BACK)?\s*=\s*' + STA_TOK + r'\s*(?:\(\s*앞\s*\)|AH|AHEAD)?', re.I)


def find_eqs(lines):
    """글자에서 파정(뒤 STA = 앞 STA) 찾기. '파정' 글자가 있거나 '뒤/앞 · BK/AH' 표시가 있는 'A = B' 꼴만"""
    out = []
    for t in lines:
        if not t: continue
        for m in EQ_RE.finditer(t):
            out.append((sta_of(m[1]), sta_of(m[2])))
        if not EQ_RE.search(t) and re.search(r'뒤|앞|BK|BACK|AHEAD|파정', t, re.I):
            for m in EQ_RE2.finditer(t):
                out.append((sta_of(m[1]), sta_of(m[2])))
    seen, res = set(), []
    for a, b in out:
        if a is None or b is None or abs(a - b) < 1e-6: continue
        k = (round(a, 3), round(b, 3))
        if k not in seen: seen.add(k); res.append([a, b])
    return sorted(res)


# ------------------------------------------------------------------ 문서 → 표
def cell(v):
    if v is None: return ''
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15: return str(int(v)) if abs(v) < 1e6 else repr(v)
    return re.sub(r'\s+', ' ', str(v)).strip()


def read_doc(path, ext):
    """→ (tables, lines). tables = [{'name', 'rows': [[str]]}], lines = 본문 글자 줄(파정 등 찾기)"""
    ext = ext.lower()
    if ext in ('xlsx', 'xlsm'): return _xlsx(path)
    if ext == 'xls': return _xls(path)
    if ext in ('csv', 'txt'): return _csv(path)
    if ext == 'pdf': return _pdf(path)
    if ext == 'hwpx': return _hwpx(path)
    if ext == 'hwp': return _hwp(path)
    raise ValueError('지원하지 않는 문서 형식: ' + ext)


def _xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    T, L = [], []
    for ws in wb.worksheets:
        rows = [[cell(v) for v in r] for r in ws.iter_rows(values_only=True)]
        for rg in ws.merged_cells.ranges:   # 병합 칸: 위 왼쪽 값을 아래로(세로 병합) 채움 — 구간 표에서 패턴이 여러 줄에 걸칠 때
            v = ws.cell(rg.min_row, rg.min_col).value
            if v is None: continue
            for r in range(rg.min_row, rg.max_row + 1):
                if r - 1 < len(rows) and rg.min_col - 1 < len(rows[r - 1]) and not rows[r - 1][rg.min_col - 1]:
                    rows[r - 1][rg.min_col - 1] = cell(v) if rg.min_col == rg.max_col else ''
        T.append({'name': ws.title, 'rows': rows})
        L += [' '.join(c for c in r if c) for r in rows]
    return T, L


def _xls(path):
    import xlrd
    wb = xlrd.open_workbook(path)
    T, L = [], []
    for sh in wb.sheets():
        rows = [[cell(sh.cell_value(r, c)) for c in range(sh.ncols)] for r in range(sh.nrows)]
        T.append({'name': sh.name, 'rows': rows}); L += [' '.join(c for c in r if c) for r in rows]
    return T, L


def _decode(raw):
    for enc in ('utf-8-sig', 'cp949'):
        try: return raw.decode(enc)
        except UnicodeDecodeError: pass
    return raw.decode('utf-8', 'replace')


def _split_line(t):
    if '\t' in t: return [c.strip() for c in t.split('\t')]
    if ',' in t and t.count(',') >= 2: return [c.strip() for c in next(csv.reader([t]))]
    if ';' in t: return [c.strip() for c in t.split(';')]
    return t.split()


def _csv(path):
    txt = _decode(open(path, 'rb').read())
    lines = [l for l in txt.splitlines()]
    return [{'name': '본문', 'rows': [_split_line(l) for l in lines if l.strip()]}], lines


def _pdf(path):
    import pdfplumber
    T, L = [], []
    with pdfplumber.open(path) as pdf:
        for k, pg in enumerate(pdf.pages, 1):
            try:
                for j, tb in enumerate(pg.extract_tables() or [], 1):
                    T.append({'name': f'{k}쪽 표{j}', 'rows': [[cell(c) for c in r] for r in tb]})
            except Exception:
                pass
            txt = pg.extract_text() or ''
            ls = [l for l in txt.splitlines() if l.strip()]
            L += ls
            T.append({'name': f'{k}쪽 글자', 'rows': [_split_line(l) for l in ls]})   # 선 없는 표(글자만 줄 맞춤)
    return T, L


def _hwpx(path):
    T, L = [], []
    loc = lambda e: e.tag.rsplit('}', 1)[-1]
    with zipfile.ZipFile(path) as z:
        secs = sorted((n for n in z.namelist() if re.match(r'Contents/section\d+\.xml$', n)), key=lambda n: int(re.findall(r'\d+', n)[-1]))
        for sn in secs:
            root = ET.fromstring(z.read(sn))
            def txt(e): return re.sub(r'\s+', ' ', ''.join(x.text or '' for x in e.iter() if loc(x) == 't')).strip()
            for tb in (e for e in root.iter() if loc(e) == 'tbl'):
                cells = {}
                for tr in (e for e in tb if loc(e) == 'tr'):
                    for tc in (e for e in tr if loc(e) == 'tc'):
                        ad = next((e for e in tc if loc(e) == 'cellAddr'), None)
                        r, c = (int(ad.get('rowAddr', 0)), int(ad.get('colAddr', 0))) if ad is not None else (len(cells), 0)
                        cells[(r, c)] = ' '.join(txt(p) for p in tc.iter() if loc(p) == 'p' and not any(loc(q) == 'tbl' for q in p.iter() if q is not p)) or txt(tc)
                if cells:
                    nr = max(r for r, _ in cells) + 1; nc = max(c for _, c in cells) + 1
                    T.append({'name': f'표{len(T) + 1}', 'rows': [[cells.get((r, c), '') for c in range(nc)] for r in range(nr)]})
            for p in (e for e in root.iter() if loc(e) == 'p'):
                t = txt(p)
                if t: L.append(t)
    T.append({'name': '본문', 'rows': [_split_line(l) for l in L]})
    return T, L


def _hwp_text(b):
    """PARA_TEXT (UTF-16LE + 제어 문자). 확장·인라인 제어는 8글자(16바이트) 차지"""
    out, i, n = [], 0, len(b) // 2
    while i < n:
        c = struct.unpack_from('<H', b, i * 2)[0]
        if c >= 32: out.append(chr(c)); i += 1; continue
        if c in (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23):
            if c == 9: out.append(' ')
            i += 8; continue
        if c in (10, 13): out.append(' ')
        i += 1
    return ''.join(out)


def _hwp(path):
    import olefile
    ole = olefile.OleFileIO(path)
    hdr = ole.openstream('FileHeader').read()
    if not hdr.startswith(b'HWP Document File'):
        raise ValueError('HWP 5 문서가 아닙니다 (HWP 3 이하는 한글에서 HWPX로 저장해 올려 주세요)')
    flags = struct.unpack_from('<I', hdr, 36)[0]
    if flags & 2 or flags & 4:
        raise ValueError('암호·배포용 HWP는 읽을 수 없습니다 — 한글에서 일반 문서(HWPX)로 저장해 올려 주세요')
    comp = flags & 1
    secs = sorted((e for e in ole.listdir() if e[0] == 'BodyText' and e[1].startswith('Section')), key=lambda e: int(e[1][7:]))
    T, L = [], []
    for sec in secs:
        data = ole.openstream(sec).read()
        if comp: data = zlib.decompress(data, -15)
        recs, p = [], 0
        while p + 4 <= len(data):
            h = struct.unpack_from('<I', data, p)[0]; p += 4
            tag, lev, sz = h & 0x3ff, (h >> 10) & 0x3ff, (h >> 20) & 0xfff
            if sz == 0xfff: sz = struct.unpack_from('<I', data, p)[0]; p += 4
            recs.append((tag, lev, data[p:p + sz])); p += sz
        for k, (tag, lev, pl) in enumerate(recs):
            if tag == 67 and lev == 1:   # 본문 문단(겉 수준)
                t = _hwp_text(pl).strip()
                if t: L.append(t)
            if tag != 71 or pl[:4][::-1] != b'tbl ': continue
            nr = nc = 0; cells = {}; cur = None
            for tag2, lev2, pl2 in recs[k + 1:]:
                if lev2 <= lev: break
                if tag2 == 77 and lev2 == lev + 1 and len(pl2) >= 8:
                    nr, nc = struct.unpack_from('<HH', pl2, 4)
                elif tag2 == 72 and lev2 == lev + 1 and len(pl2) >= 16:
                    c, r = struct.unpack_from('<HH', pl2, 8)
                    if nc and nr and not (c < nc and r < nr):
                        c, r = struct.unpack_from('<HH', pl2, 6)
                    cur = (r, c); cells.setdefault(cur, [])
                elif tag2 == 67 and lev2 == lev + 2 and cur is not None:
                    cells[cur].append(_hwp_text(pl2).strip())
            if cells:
                nr = max(nr, max(r for r, _ in cells) + 1); nc = max(nc, max(c for _, c in cells) + 1)
                T.append({'name': f'표{len(T) + 1}', 'rows': [[re.sub(r'\s+', ' ', ' '.join(cells.get((r, c), []))).strip() for c in range(nc)] for r in range(nr)]})
    T.append({'name': '본문', 'rows': [_split_line(l) for l in L]})
    return T, L


# ------------------------------------------------------------------ 표 → 제원
ROLE = [
    ('back', r'(뒤측점|BACK|^뒤|이전측점|파정전)'), ('ahead', r'(앞측점|AHEAD|^앞|이후측점|파정후)'),
    ('sta_a', r'^(시점|시작|FROM|BEGIN)|시점측점|시점STA|시작측점'), ('sta_b', r'^(종점|끝|TO|END)|종점측점|종점STA|끝측점'),
    ('x', r'^(X|X좌표|N|북|NORTH|좌표X|X\(N\)|X\(북\))$|^X\(|^X좌'), ('y', r'^(Y|Y좌표|E|동|EAST|좌표Y|Y\(E\)|Y\(동\))$|^Y\(|^Y좌'),
    ('r', r'^(R|RM|R\(M\))$|반경|반지름|^곡선R$'), ('ls', r'완화|^TCL|^LS$|^CL$'),
    ('vl', r'종곡선|종단곡선|^VCL|곡선장|^L$|^L\(M\)$|^VL'),
    ('el', r'계획고|^EL|^FL|시공기면|계획표고'), ('gl', r'지반고|^GL|지반표고|지표고'),
    ('pat', r'지보패턴|지보형식|지보타입|^패턴|PATTERN|^지보$|TYPE$'), ('stype', r'적용단면|단면형식|단면종류|^단면$'),
    ('len', r'^연장|^길이|LENGTH|^L\(M\)연장'), ('kind', r'^종류|^형식|^구조물종류'), ('dia', r'내경|지름|직경|^D$|^D\(M\)$'),
    ('sta', r'측점|^STA|STATION|CHAINAGE|위치|^IP측점'),
    ('name', r'^(IP|IPNO|NO|번호|점번호|명칭|이름|시설명|구조물명|구조물|구분|IP번호|VIP|PVI|점)$'),
]


def norm(t):
    return re.sub(r'[\s\[\]·:,]', '', str(t or '')).upper()


def roles_of(row):
    out = {}
    for j, c in enumerate(row):
        h = norm(c)
        if not h or len(h) > 24 or num(c) is not None: continue
        for k, rx in ROLE:
            if k not in out and re.search(rx, h):
                out[k] = j; break
    return out


def header(rows):
    """머리 줄(위 8줄 안, 두 줄 머리 합침 포함) → (데이터 시작 줄, {역할: 칸})"""
    best = (None, {})
    for i in range(min(8, len(rows))):
        for span in (1, 2):
            if i + span > len(rows): continue
            hr = [' '.join(rows[i + k][j] if j < len(rows[i + k]) else '' for k in range(span)) for j in range(max(len(rows[i + k]) for k in range(span)))]
            rl = roles_of(hr)
            if len(rl) > len(best[1]) + (span - 1) * 0.5:
                best = (i + span, rl)
    return best


def transpose(rows):
    n = max((len(r) for r in rows), default=0)
    return [[r[j] if j < len(r) else '' for r in rows] for j in range(n)]


FAC_RE = re.compile(r'환기구|작업구|정거장|수직구|횡갱|연결통로|집수정|사갱|경사갱|출입구')


def analyze(tables, lines, log=print, name=''):
    res = {'kinds': []}
    plans, profs, pats, facs = [], [], [], []
    for tb in tables:
        rows = [r for r in tb['rows'] if any(c for c in r)]
        if len(rows) < 2: continue
        for R in (rows, transpose(rows)):
            st, rl = header(R)
            if st is None or len(rl) < 2: continue
            D = R[st:]
            g = lambda r, k: r[rl[k]] if k in rl and rl[k] < len(r) else ''
            # 파정 표
            if 'back' in rl and 'ahead' in rl:
                for r in D:
                    a, b = sta_of(g(r, 'back')), sta_of(g(r, 'ahead'))
                    if a is not None and b is not None: lines.append(f'파정 {fmt_sta(a)} = {fmt_sta(b)}')
                continue
            # 평면 IP 제원표
            if 'x' in rl and 'y' in rl and ('r' in rl or 'name' in rl) and 'el' not in rl:
                P = []
                for r in D:
                    x, y = num(g(r, 'x')), num(g(r, 'y'))
                    if x is None or y is None or abs(x) < 1000 or abs(y) < 1000: continue
                    P.append((g(r, 'name') or f'IP{len(P)}', x, y, abs(num(g(r, 'r')) or 0), abs(num(g(r, 'ls')) or 0), sta_of(g(r, 'sta'))))
                if len(P) >= 2 and ('r' in rl or any(re.match(r'(BP|IP|EP)', p[0], re.I) for p in P)):
                    plans.append((tb['name'], P, 'ip')); break
            if 'x' in rl and 'y' in rl and 'sta' in rl:
                P = [(sta_of(g(r, 'sta')), num(g(r, 'x')), num(g(r, 'y'))) for r in D]
                P = [p for p in P if None not in p]
                if len(P) >= 2: plans.append((tb['name'], P, 'pts')); break
            # 지보패턴 구간
            if 'pat' in rl and ('sta_a' in rl and ('sta_b' in rl or 'len' in rl)):
                M = []
                for r in D:
                    a = sta_of(g(r, 'sta_a')); b = sta_of(g(r, 'sta_b')) if 'sta_b' in rl else (a + (num(g(r, 'len')) or 0) if a is not None else None)
                    p = g(r, 'pat').strip()
                    if a is None or b is None or not p or b <= a or num(p) is not None: continue
                    M.append((a, b, p, g(r, 'stype').strip()))
                if M: pats.append((tb['name'], M)); break
            # 종단
            if 'sta' in rl and ('el' in rl or 'gl' in rl):
                E, G, VL = {}, {}, {}
                for r in D:
                    s = sta_of(g(r, 'sta'))
                    if s is None: continue
                    e, gl, vl = num(g(r, 'el')), num(g(r, 'gl')), num(g(r, 'vl'))
                    if e is not None: E[round(s, 3)] = e
                    if gl is not None: G[round(s, 3)] = gl
                    if vl is not None: VL[round(s, 3)] = vl
                if len(E) >= 2 or len(G) >= 2: profs.append((tb['name'], E, G, VL, 'vl' in rl or 'name' in rl and any(re.match(r'(VIP|PVI|BVC)', g(r, 'name') or '', re.I) for r in D))); break
            # 부속 시설
            if 'sta' in rl and 'name' in rl and 'x' not in rl:
                F = []
                for r in D:
                    n, s = g(r, 'name'), sta_of(g(r, 'sta'))
                    if s is None or not FAC_RE.search(n or ''): continue
                    k = '정거장' if '정거장' in n else '환기구' if '환기구' in n else '수직구'
                    F.append(dict(name=n, s=s, kind=k, D=num(g(r, 'dia'))))
                if F: facs.append((tb['name'], F)); break
    # 평면 — IP가 가장 많은 표
    if plans:
        tn, P, mode = max(plans, key=lambda q: len(q[1]))
        if mode == 'ip':
            P = list(P); P[0] = ('BP',) + P[0][1:]; P[-1] = ('EP',) + P[-1][1:]
            L = sum(math.dist(a[1:3], b[1:3]) for a, b in zip(P, P[1:]))
            sta0 = P[0][5]
            if sta0 is None:   # 표에 측점 칸이 없으면 글자 'BP STA. -0+249.000' · 'BP = 0+000'
                bp = next((sta_of(m[1]) for t in lines for m in [re.search(r'\bB\.?P\b[^0-9+\-]{0,15}' + STA_TOK, t or '')] if m), None)
                sta0 = bp if bp is not None else 0.0
            txt = '\n'.join([f'# IP, X(북), Y(동), R, 완화곡선 X — 문서 \'{name}\' {tn}'] + [f'{n}, {x:.4f}, {y:.4f}, {R:g}, {X:g}' for n, x, y, R, X, _ in P])
            res['plan'] = dict(mode='ip', plan=txt, layer=f'문서 {tn}', length=L, sta0=sta0, sta1=sta0 + L, ips=len(P) - 2, copies=1, keys=0, notes=['문서 표에서 읽음 — 연장은 IP 사이 거리(곡선 전)'])
        else:
            P.sort()
            txt = '\n'.join([f'# STA, X(북), Y(동) — 문서 \'{name}\' {tn}'] + [f'{fmt_sta(s)}, {x:.4f}, {y:.4f}' for s, x, y in P])
            res['plan'] = dict(mode='pts', plan=txt, layer=f'문서 {tn}', length=P[-1][0] - P[0][0], sta0=P[0][0], sta1=P[-1][0], ips=0, copies=1, keys=0, notes=[])
        log(f"평면(문서 {tn}): {'IP 제원표' if mode == 'ip' else '측점 좌표표'} {len(P)}줄")
    if profs:
        tn, E, G, VL, isvip = max(profs, key=lambda q: len(q[1]) * 2 + len(q[2]))
        S = sorted(E)
        if isvip or len(S) < 8:
            VS = [(s, E[s]) for s in S]; Ls = [VL.get(s, 0) for s in S]
        else:   # 측점별 계획고 표 → 경사가 바뀌는 점
            VS = [(S[0], E[S[0]])]
            for k in range(1, len(S) - 1):
                g1 = (E[S[k]] - E[S[k - 1]]) / (S[k] - S[k - 1]); g2 = (E[S[k + 1]] - E[S[k]]) / (S[k + 1] - S[k])
                if abs(g2 - g1) > 0.0002: VS.append((S[k], E[S[k]]))
            VS.append((S[-1], E[S[-1]])); Ls = [0] * len(VS)
        txt = [f"# 종단 VIP — STA, EL(계획고), 종단곡선 L, GL · 문서 '{name}' {tn}"] + [f'{fmt_sta(s)}, {v:.3f}, {Ls[i]:g},' for i, (s, v) in enumerate(VS)] + [f'{fmt_sta(s)}, , , {v:.2f}' for s, v in sorted(G.items())]
        if VS:
            res['profile'] = dict(prof='\n'.join(txt), s0=VS[0][0], s1=VS[-1][0], vip=len(VS), Rv=0, maxdev=0.0, n=len(S), el={str(k): v for k, v in E.items()}, gl={str(k): v for k, v in G.items()}, notes=[], rows=1)
            log(f'종단(문서 {tn}): 계획고 {len(S)}점 · VIP {len(VS)}개 · 지반고 {len(G)}점')
    if pats:
        tn, M = max(pats, key=lambda q: len(q[1]))
        M.sort()
        st = [(a, b, t) for a, b, _, t in M if t]
        res['pattern'] = dict(pat='\n'.join(['# 지보패턴 구간 — 시작 STA, 끝 STA, 패턴 (문서 ' + tn + ')'] + [f'{fmt_sta(a, 1)}, {fmt_sta(b, 1)}, {p}' for a, b, p, _ in M]),
                              stype='\n'.join(['# 적용단면 구간 — 시작 STA, 끝 STA, 단면'] + [f'{a:.2f}, {b:.2f}, {t}' for a, b, t in st]) if st else '',
                              n=len(M), gaps=sum(1 for x, y in zip(M, M[1:]) if y[0] - x[1] > 0.05), nst=len(st), s0=M[0][0], s1=M[-1][1], kinds=collections.Counter(p for _, _, p, _ in M).most_common())
        log(f'지보패턴(문서 {tn}): {len(M)}구간')
    if facs:
        F = [f for _, fs in facs for f in fs]
        res['facility'] = [dict(name=f['name'], s=f['s'], kind=f['kind']) for f in F]
        log(f'부속(문서): {len(F)}곳')
    eqs = find_eqs(lines)
    if eqs:
        res['eqs'] = eqs; log('파정: ' + ', '.join(f'{fmt_sta(a)} = {fmt_sta(b)}' for a, b in eqs))
    res['kinds'] = [k for k in ('plan', 'profile', 'pattern', 'facility', 'eqs') if k in res]
    res['doc'] = {'tables': len([t for t in tables if len(t['rows']) > 1])}
    if not res['kinds']:
        log(f"문서 표 {res['doc']['tables']}개에서 선형 제원(IP·X·Y·R / 측점·계획고 / 시점·종점·패턴 / 파정) 머리 줄을 찾지 못했습니다")
    return res
