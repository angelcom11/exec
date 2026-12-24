# -*- coding: utf-8 -*-
"""터널관리 — 도면(DXF)에서 선형·종단·지보패턴·부속·공구를 뽑는 모듈.

도면 종류는 레이어·글자로 알아낸다(GTX-B 실시설계 도면 규칙, references/gtxb-drawings.md):
  plan     선형개요도  : '…선형중심선' 레이어 폴리선 + 'SP=1km773.6742' 같은 곡선 제원 글자
  profile  종단면도    : '표내용문자-계획고' / '표내용문자-지반고' 20m 표 + 'RailVip' VIP 글자
  pattern  지보패턴    : '#지보패턴 등급'·'_암반등급도(TEXT)' 패턴 글자 + 구간 경계 세로선
  facility 시설 측점   : '작업구#3(횡갱)' 옆 '인기(현)23km845.00'
  zone     공구 경계   : '2-1공구 시점' 옆 '인기(현)14km375.00', 종이공간 'MATCH LINE 인기(현) 14km800.00'
  shaft    작업구 일반도: '작업구 #3 일반도' 제목 + 'PH-1' 치수 + 원(내경)
  section  표준단면도: 장(일반/도심 × 직선/곡선 × 4.4/4.1)마다 굴착선·내공 360점 + 지보패턴별 치수표(T, ts)
  spec     표준지보패턴표: 장마다 패턴별 RMR·굴착공법·굴진장·숏크리트·록볼트·강지보·라이닝·보조공법·Q
좌표: CAD X → Y(동), CAD Y → X(북). 측점 표기 12+345.678.
"""
import math, re, statistics, collections

STA_RE = re.compile(r'(-?)(\d+)\s*km\s*(\d+(?:\.\d+)?)')
PAT_RE = re.compile(r'(PD|PDF|PWD|PI|SPL[A-Z]?|PS|PH)[A-Z]*-\d+(-\d+)?$')   # PI = 경사갱(경사터널) 지보패턴


def parse_km(t):
    m = STA_RE.search(t or '')
    if not m:
        return None
    v = int(m[2]) * 1000 + float(m[3])
    return -v if m[1] else v


def fmt_sta(s, d=3):
    sg = '-' if s < 0 else ''
    a = abs(s)
    k = int(a // 1000)
    r = a - k * 1000
    if round(r, d) >= 1000:
        k += 1
        r = 0
    return f"{sg}{k}+{r:0{4 + d if d else 3}.{d}f}"


def num(t):
    try:
        return float(str(t).strip().replace(',', ''))
    except Exception:
        return None


def texts(space, layers=None):
    out = []
    for e in space.query('TEXT MTEXT'):
        if layers and e.dxf.layer not in layers:
            continue
        try:
            t = e.dxf.text if e.dxftype() == 'TEXT' else e.plain_text()
        except Exception:
            continue
        p = e.dxf.insert
        out.append((e.dxf.layer, p.x, p.y, t.strip(), e.dxf.get('rotation', 0) or 0))
    return out


def poly_pts(e):
    if e.dxftype() == 'LWPOLYLINE':
        return [(p[0], p[1]) for p in e.get_points('xy')]
    if e.dxftype() == 'POLYLINE':
        return [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
    if e.dxftype() == 'LINE':
        return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
    return []


def plen(P):
    return sum(math.dist(a, b) for a, b in zip(P, P[1:]))


# ------------------------------------------------------------------ 종류 알아내기
def classify(doc):
    msp = doc.modelspace()
    lay = collections.Counter(e.dxf.layer for e in msp)
    names = set(lay)
    T = texts(msp)
    alltxt = ' '.join(t[3] for t in T[:20000])
    kinds = []
    if any('선형중심선' in n for n in names):
        kinds.append('plan')
    if any('계획고' in n for n in names) and any('지반고' in n for n in names):
        kinds.append('profile')
    if any(n in names for n in ('#지보패턴 등급', '_암반등급도(TEXT)')):
        kinds.append('pattern')
    if re.search(r'(작업구|환기구)\s*#?\d+\s*\(횡갱\)|정거장', alltxt) and re.search(r'인기\(현\)\s*-?\d+km', alltxt):
        kinds.append('facility')
    if re.search(r'\d-\d공구\s*(시점|종점)', alltxt):
        kinds.append('zone')
    if re.search(r'작업구\s*#\s*\d+\s*일반도', alltxt):
        kinds.append('shaft')
    if 'profile' not in kinds and _profile_rows(T):
        kinds.append('profile')
    if '지보패턴별 치수표' in alltxt or re.search(r'표준지보패턴|숏크리트|표\s*준\s*단\s*면\s*도|콘크리트\s*라이닝', alltxt) and 'CS-EXCV' in names and 'plan' not in kinds:
        kinds.append('std')
    if any('용지' in n for n in names) or (any('편입' in n for n in names) and any('지적' in n for n in names)):
        kinds.append('land')
    return kinds, T


# ------------------------------------------------------------------ 평면 선형
def extract_plan(doc, T, log, want=None):
    msp = doc.modelspace()
    cand = [n for n in {e.dxf.layer for e in msp} if '선형중심선' in n]
    if want:   # 같은 도면의 종단 표와 길이가 같은 짧은 중심선(경사갱 등)이 있으면 그것
        for L in cand:
            r = _pick_short_plan(msp, T, L, want)
            if r:
                out, flat, sta = r
                out['cl'] = flat; out['cl_sta'] = sta
                log(f"평면: {L} · 종단 표와 같은 길이 {out['length']:,.3f}m 선 · IP {out['ips']}개")
                return out

    def rank(n):  # '실시8차' 처럼 차수가 큰 것을 최신으로
        m = re.search(r'(\d+)\s*차', n)
        return (int(m[1]) if m else 0, n)
    cand.sort(key=rank, reverse=True)
    best = None
    for L in cand:
        P = [poly_pts(e) for e in msp.query(f'LWPOLYLINE POLYLINE[layer=="{L}"]')]
        P = [p for p in P if len(p) > 1 and plen(p) > 500]
        if P:
            best = (L, P)
            break
    if not best:
        return None
    L, P = best
    # 같은 선이 두 벌(배치 사본)이면 격자 라벨 값과 맞는 쪽 = 실좌표
    P.sort(key=plen, reverse=True)
    same = [p for p in P if abs(plen(p) - plen(P[0])) < 0.5]
    grid = [num(t[3]) for t in T if 'GRID' in t[0].upper()]
    grid = [g for g in grid if g and g > 1000]
    def score(p):
        ys = [q[1] for q in p]
        if grid:
            return sum(1 for g in grid if min(ys) - 2000 <= g <= max(ys) + 2000)
        return max(ys)
    cl = max(same, key=score)
    copies = len(same)
    # 곡선 제원 글자 (어느 사본에 적혀 있든 측점 값은 같음)
    K = {}
    for lay, x, y, t, r in T:
        if lay != L:
            continue
        m = re.match(r'\s*(SP|PC|CP|PS|BP|EP|BC|EC)\s*=\s*(.+)', t)
        if m:
            s = parse_km(m[2])
            if s is not None:
                K[(m[1], round(s, 4))] = (m[1], s)
    K = sorted(K.values(), key=lambda k: k[1])
    bp = next((k[1] for k in K if k[0] == 'BP'), None)
    # 측점 = BP + 누적 길이 (꼭짓점)
    ch = [0.0]
    for a, b in zip(cl, cl[1:]):
        ch.append(ch[-1] + math.dist(a, b))
    sta0 = bp if bp is not None else 0.0
    sta = [sta0 + c for c in ch]
    rows, notes = [], []
    pts = [k for k in K if k[0] in ('SP', 'PC', 'CP', 'PS')]
    # 완화곡선 없는 곡선(BC/EC)도 받음 → (BC, BC, EC, EC)
    for k in K:
        if k[0] == 'BC':
            pts.append(('SP', k[1])); pts.append(('PC', k[1]))
        if k[0] == 'EC':
            pts.append(('CP', k[1])); pts.append(('PS', k[1]))
    pts.sort(key=lambda k: (k[1], 'SP PC CP PS'.split().index(k[0])))
    curves, i = [], 0
    while i + 3 < len(pts):
        if [p[0] for p in pts[i:i + 4]] == ['SP', 'PC', 'CP', 'PS']:
            curves.append([p[1] for p in pts[i:i + 4]]); i += 4
        else:
            notes.append(f'곡선 제원 순서가 맞지 않는 글자 {pts[i][0]}={fmt_sta(pts[i][1], 4)} 건너뜀'); i += 1

    def idx(s):
        return min(range(len(sta)), key=lambda j: abs(sta[j] - s))

    def az(j):
        a, b = cl[j], cl[j + 1]
        return math.atan2(b[0] - a[0], b[1] - a[1])
    ips = []
    for sp, pc, cp, ps in curves:
        i_sp, i_ps = idx(sp), idx(ps)
        if i_sp < 1 or i_ps >= len(cl) - 1:
            continue
        a1, a2 = az(i_sp - 1), az(i_ps)
        I = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
        p1, p2 = cl[i_sp - 1], cl[i_ps]
        d1 = (math.sin(a1), math.cos(a1)); d2 = (math.sin(a2), math.cos(a2))
        det = d1[0] * (-d2[1]) - (-d2[0]) * d1[1]
        if abs(det) < 1e-12:
            continue
        rx, ry = p2[0] - p1[0], p2[1] - p1[1]
        t = (rx * (-d2[1]) - (-d2[0]) * ry) / det
        ip = (p1[0] + d1[0] * t, p1[1] + d1[1] * t)
        Ls, Lc = ((pc - sp) + (ps - cp)) / 2, cp - pc
        R = circle_r(cl, idx(pc), idx(cp))      # 원곡선 꼭짓점으로 반지름
        if R is None:
            R, X = fit_rx(abs(I), Ls, Lc)
        else:
            R = round(R)
            X = fit_x(R, Ls)
        ips.append(dict(E=ip[0], N=ip[1], R=R, X=X, sp=sp, ps=ps, I=math.degrees(I)))
    out = {'layer': L, 'copies': copies, 'length': ch[-1], 'sta0': sta0, 'sta1': sta[-1], 'keys': len(K), 'notes': notes}
    if ips:
        lines = ['# IP, X(북), Y(동), R, 완화곡선 X (3차 포물선)', f'BP, {cl[0][1]:.4f}, {cl[0][0]:.4f}, 0, 0']
        for n, p in enumerate(ips, 1):
            lines.append(f"IP{n}, {p['N']:.4f}, {p['E']:.4f}, {p['R']:g}, {p['X']:g}")
        lines.append(f'EP, {cl[-1][1]:.4f}, {cl[-1][0]:.4f}, 0, 0')
        out.update(mode='ip', plan='\n'.join(lines), ips=len(ips))
    else:   # 곡선 제원이 없으면 측점 좌표표 (20m)
        lines = ['# STA, X(북), Y(동) — 도면 중심선 꼭짓점에서 20m 간격']
        s, j = math.ceil(sta0 / 20) * 20, 0
        lines.append(f'{fmt_sta(sta0)}, {cl[0][1]:.4f}, {cl[0][0]:.4f}')
        while s < sta[-1]:
            while sta[j + 1] < s:
                j += 1
            f = (s - sta[j]) / (sta[j + 1] - sta[j] or 1)
            lines.append(f'{fmt_sta(s)}, {cl[j][1] + (cl[j + 1][1] - cl[j][1]) * f:.4f}, {cl[j][0] + (cl[j + 1][0] - cl[j][0]) * f:.4f}')
            s += 20
        lines.append(f'{fmt_sta(sta[-1])}, {cl[-1][1]:.4f}, {cl[-1][0]:.4f}')
        out.update(mode='pts', plan='\n'.join(lines), ips=0)
        notes.append('곡선 제원 글자(SP·PC·CP·PS)가 없어 중심선을 20m 간격 좌표표로 넣었습니다.')
    out['cl'] = cl   # 공구 지시선 확인용 (저장하지 않음)
    out['cl_sta'] = sta
    log(f"평면: {L} · 연장 {ch[-1]:,.3f}m · IP {len(ips)}개 · 곡선 글자 {len(K)}개")
    return out


def parab_len(R, X, x):
    """3차 포물선 y = x³/(6RX)의 0~x 곡선 길이 (심프슨)"""
    n = 200
    h = x / n
    f = lambda u: math.sqrt(1 + (u * u / (2 * R * X)) ** 2)
    return h / 3 * (f(0) + f(x) + sum((4 if k % 2 else 2) * f(k * h) for k in range(1, n)))


def circle_r(P, i0, i1):
    """원곡선 구간 꼭짓점(i0~i1) 세 점 외접원 반지름 (여러 조 중앙값)"""
    if i1 - i0 < 2:
        return None
    rs = []
    n = i1 - i0
    for k in range(1, 6):
        a, b, c = P[i0 + (k - 1) * n // 5], P[i0 + (2 * k - 1) * n // 10], P[i0 + k * n // 5]
        ab, bc, ca = math.dist(a, b), math.dist(b, c), math.dist(c, a)
        ar = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2
        if ar > 1e-9:
            rs.append(ab * bc * ca / (4 * ar))
    return statistics.median(rs) if rs else None


def fit_x(R, Ls):
    if Ls < 1e-6:
        return 0
    lo, hi = Ls * 0.8, Ls * 1.0001
    for _ in range(60):
        m = (lo + hi) / 2
        if parab_len(R, m, m) > Ls: hi = m
        else: lo = m
    return round((lo + hi) / 2, 1)


def fit_rx(I, Ls, Lc):
    """교각 I(rad), 완화 길이 Ls, 원곡선 길이 Lc → 설계 R(정수), X(0.1)"""
    if Ls < 1e-6:
        R = Lc / I
        return round(R), 0
    R = (Ls + Lc) / I
    X = Ls
    for _ in range(60):
        lo, hi = Ls * 0.8, Ls * 1.0001     # parab_len(R,X,X) = Ls 인 X
        for _ in range(50):
            m = (lo + hi) / 2
            if parab_len(R, m, m) > Ls: hi = m
            else: lo = m
        X = (lo + hi) / 2
        Ic = I - 2 * math.atan(X / (2 * R))
        R2 = Lc / Ic if Ic > 0 else R
        if abs(R2 - R) < 1e-6:
            break
        R = R2
    return round(R), round(X, 1)


# ------------------------------------------------------------------ 종단
def _cluster_y(items, tol=3.0):
    ys = sorted(round(i[1], 1) for i in items)
    groups = []
    for y in ys:
        if groups and y - groups[-1][-1] <= tol:
            groups[-1].append(y)
        else:
            groups.append([y])
    return groups


def _offset(xs, step=20):
    """글자 x와 측점의 차이 (회전 글자라 몇 m 옆에 찍힘) → (-step/2, step/2]"""
    fr = collections.Counter()
    for x in xs:
        o = x - round(x / step) * step
        fr[round(o, 1)] += 1
    o = fr.most_common(1)[0][0]
    return o


def extract_profile(doc, T, log, glines=None):
    ELl = [t for t in T if '계획고' in t[0] and num(t[3]) is not None]
    GLl = [t for t in T if '지반고' in t[0] and num(t[3]) is not None]
    if len(ELl) < 5:
        return None

    def main_row(items):
        g = _cluster_y([(t[1], t[2]) for t in items])
        top = max(g, key=len)
        y0, y1 = top[0] - 0.01, top[-1] + 0.01
        return [t for t in items if y0 <= round(t[2], 1) <= y1], len(g)
    EL, nEL = main_row(ELl)
    GL, _ = main_row(GLl) if GLl else ([], 0)
    off = _offset([t[1] for t in EL])
    def table(items):
        c = collections.defaultdict(list)
        for t in items:
            c[round(t[1] - off, 2)].append(num(t[3]))
        ks = sorted(c); out = {}
        for i, k in enumerate(ks):   # 장 겹침으로 같은 측점 값이 둘이면 앞뒤 점 평균에 가까운 값
            v = c[k]
            if len(set(v)) > 1:
                nb = [c[ks[j]][0] for j in (i - 1, i + 1) if 0 <= j < len(ks)]
                m = sum(nb) / len(nb) if nb else v[0]
                v = [min(v, key=lambda x: abs(x - m))]
            out[k] = v[0]
        return out
    el, gl = table(EL), table(GL)
    # 절성고(절토고) 줄 · 평면선형 줄(SP=·PC=·R= …) · 수직 그리드 간격 (종단면도 가로 = 측점 m)
    extra = {}
    CUl = [t for t in T if re.search(r'절토고|절성고', t[0]) and num(t[3]) is not None]
    if len(CUl) >= 5:
        CU, _ = main_row(CUl); extra['절성고'] = {str(k): v for k, v in table(CU).items()}
    LNl = [t for t in T if '평면선형' in t[0] and re.match(r'\s*(SP|PC|CP|PS|BC|EC|BP|EP|IP|R|A|L|CL|TL)\s*[=.]', t[3])]
    if LNl:
        ln = []
        for lay, x, y, t, r in LNl:
            m = re.match(r'\s*(SP|PC|CP|PS|BC|EC|BP|EP)\s*=\s*(.+)', t); sk = parse_km(m[2]) if m else None
            ln.append([round(sk if sk is not None else x - off, 2), t.strip()])
        extra['선형'] = sorted({(a, b) for a, b in ln})
    grid = None
    if glines:
        xs = sorted({round(x, 2) for x, ya, yb in glines})
        dd = [round(b - a, 2) for a, b in zip(xs, xs[1:]) if b - a > 0.5]
        if len(dd) >= 3: grid = {'dx': collections.Counter(dd).most_common(1)[0][0]}
    # VIP: RailVip 레이어의 90° 숫자 글자(계획고)
    C = []
    for lay, x, y, t, r in T:
        if lay != 'RailVip' or abs((r % 180) - 90) > 1:
            continue
        v = num(t)
        if v is None or '.' not in t:
            continue
        s = x - off
        sn = round(s / 10) * 10
        C.append((sn if abs(s - sn) < 0.6 else round(s, 2), v))
    # 여러 장에 되풀이된 같은 VIP는 5m 안에서 묶어 가장 많이 적힌 값
    C.sort(); V = {}; grp = []
    for c in C + [(1e18, 0)]:
        if grp and c[0] - grp[0][0] > 5:
            k = collections.Counter(grp).most_common(1)[0][0]; V[k[0]] = k[1]; grp = []
        grp.append(c)
    S = sorted(el)
    s0, s1 = S[0], S[-1]
    for s in (s0, s1):   # 표 끝 = 종단 끝 (VIP 글자가 없으면 표 값)
        if not any(abs(s - k) < 1.0 for k in V):
            V[s] = el[s]
    VS = sorted((s, V[s]) for s in V if s0 - 1 <= s <= s1 + 1)
    notes = []
    if len(VS) < 2:
        return None
    # 종단곡선 반지름 역산: VIP 계획고(접선 교점) − 표 값 = e = Rv·Δg²/8
    g = [(VS[i + 1][1] - VS[i][1]) / (VS[i + 1][0] - VS[i][0]) for i in range(len(VS) - 1)]

    def table_at(s):
        k = min(S, key=lambda u: abs(u - s))
        if abs(k - s) < 0.01:
            return el[k]
        lo = max([u for u in S if u <= s], default=None); hi = min([u for u in S if u >= s], default=None)
        if lo is None or hi is None or hi == lo:
            return None
        return el[lo] + (el[hi] - el[lo]) * (s - lo) / (hi - lo)
    rv = []
    for i in range(1, len(VS) - 1):
        dg = g[i] - g[i - 1]
        tv = table_at(VS[i][0])
        if tv is None or abs(dg) < 0.002:
            continue
        e = abs(VS[i][1] - tv)
        if e > 0.01:
            rv.append(8 * e / dg / dg)
    Rv = round(statistics.median(rv) / 500) * 500 if rv else 0
    Ls = [0] * len(VS)
    for i in range(1, len(VS) - 1):
        Ls[i] = round(Rv * abs(g[i] - g[i - 1]), 3)
    # 겹치면 줄임
    for i in range(1, len(VS) - 1):
        room = min(VS[i][0] - VS[i - 1][0] - Ls[i - 1] / 2, VS[i + 1][0] - VS[i][0] - Ls[i + 1] / 2) * 2
        if Ls[i] > room:
            notes.append(f'{fmt_sta(VS[i][0], 0)} 종단곡선 L {Ls[i]} → {int(room)} (옆 곡선과 겹쳐 줄임)')
            Ls[i] = max(0, int(room))
    # 검산: 표 값과 최대 차
    def prof_at(s):
        i = max(0, min(len(VS) - 2, max(k for k in range(len(VS)) if VS[k][0] <= s) if s >= VS[0][0] else 0))
        for k in range(1, len(VS) - 1):
            b = VS[k][0] - Ls[k] / 2
            if Ls[k] and b <= s <= VS[k][0] + Ls[k] / 2:
                x = s - b
                return VS[k][1] - g[k - 1] * Ls[k] / 2 + g[k - 1] * x + (g[k] - g[k - 1]) / (2 * Ls[k]) * x * x
        return VS[i][1] + g[i] * (s - VS[i][0])
    dev = [abs(prof_at(s) - el[s]) for s in S]
    lines = [f'# 종단 VIP — STA, EL(계획고), 종단곡선 L(= Rv {Rv:,} × 경사차), GL  · 도면 표 {len(S)}점과 최대 차 {max(dev):.3f}m']
    lines += [f'{fmt_sta(s)}, {v:.3f}, {Ls[i]:g},' for i, (s, v) in enumerate(VS)]
    lines += [f'{fmt_sta(s)}, , , {gl[s]:.2f}' for s in sorted(gl)]
    log(f"종단: 계획고 {len(S)}점 ({fmt_sta(s0, 0)}~{fmt_sta(s1, 0)}) · VIP {len(VS)}개 · Rv {Rv:,} · 표와 최대 차 {max(dev):.3f}m")
    out = dict(prof='\n'.join(lines), s0=s0, s1=s1, vip=len(VS), Rv=Rv, maxdev=max(dev), n=len(S), el=el, gl=gl, V=VS, notes=notes, rows=nEL)
    if extra: out['extra'] = extra; log('종단 표 줄: ' + ', '.join(f'{k} {len(v)}' for k, v in extra.items()))
    if grid: out['grid'] = grid
    return out


# ------------------------------------------------------------------ 종단 표 (레이어 이름 대신 줄 머리 글자 '측 점'·'지 반 고'·'계 획 고')
def _profile_rows(T):
    """줄 머리 글자로 종단 표를 찾음 → [(측점 줄, 지반고 줄, 계획고 줄 y, 머리 x)]"""
    nm = lambda t: re.sub(r'\s+', '', t)
    heads = collections.defaultdict(list)
    for lay, x, y, t, r in T:
        k = nm(t)
        if k in ('측점', '지반고', '계획고'):
            heads[k].append((x, y))
    out = []
    for x, y in heads['계획고']:
        st = [q for q in heads['측점'] if abs(q[0] - x) < 60 and 0 < y - q[1] < 200]
        gl = [q for q in heads['지반고'] if abs(q[0] - x) < 60 and 0 < y - q[1] < 200]
        if st:
            s = max(st, key=lambda q: q[1]); g = min(gl, key=lambda q: abs(q[1] - (y + s[1]) / 2)) if gl else None
            out.append((s[1], g[1] if g else None, y, x))
    return out


ROW_NAMES = {'측점': '측점', '지반고': '지반고', '계획고': '계획고', '절성고': '절성고', '절토고': '절성고', '성토고': '성토고', '선형': '선형', '평면선형': '선형', '토피': '토피', '구배': '경사', '경사': '경사'}


def profile_legend(T):
    """종단 표 줄 머리(범례표: 선형·지반고·계획고·절성고·측점 …) — 같은 x 열에 3개 이상 모인 묶음 중 종류가 가장 많은 것, 위→아래 순서"""
    nm = lambda t: re.sub(r'\s+', '', t)
    H = [(x, y, ROW_NAMES[nm(t)]) for lay, x, y, t, r in T if nm(t) in ROW_NAMES and len(t) < 16]
    best = []
    for x, y, k in H:
        g = [h for h in H if abs(h[0] - x) < 8 and abs(h[1] - y) < 160]
        names = []
        for h in sorted(g, key=lambda h: -h[1]):
            if h[2] not in names: names.append(h[2])
        if len(names) >= 3 and (len(names) > len(best) or len(names) == len(best) and '선형' in names and '선형' not in best):
            best = names
    return best


def _vgrid(T_lines, x0, x1, y0, y1):
    """수직 그리드 선(CR-GRID-VERT·수직그리드)의 x 간격 (표 가로 범위 안)"""
    xs = sorted({round(x, 2) for x, ya, yb in T_lines if x0 - 1 <= x <= x1 + 1 and min(ya, yb) < y1 + 400 and max(ya, yb) > y0 - 50})
    d = [round(b - a, 2) for a, b in zip(xs, xs[1:]) if b - a > 0.5]
    return statistics.median(d) if len(d) >= 3 else None


def extract_profile_table(T, log, glines=None):
    """'측 점 / 지 반 고 / 계 획 고' 줄로 된 종단 표 (경사갱 갱구부 계획도 등) — 가장 점이 많은 표.
    VIP = 경사가 바뀌는 표 점 (종단곡선 L 0, 표 점을 그대로 지남). 다른 표의 지반고는 빈 측점만 채움(갱구 밖 지형 등).
    절성고·선형 줄이 있으면 그 값도, 수직 그리드가 있으면 간격(측점 m)도"""
    best = None
    tables = []
    PR = _profile_rows(T)
    for ys, yg, ye, hx in PR:
        gap = min(d for d in (abs(ye - ys), abs(ye - yg) if yg else 1e9, abs(yg - ys) if yg else 1e9) if d > 0)
        tol = gap * 0.45
        right = [t for t in T if t[1] > hx + 20 and t[1] < hx + 40000]
        nx = min([h for a, b, c, h in PR if h > hx + 20 and abs(c - ye) < 150], default=1e18)   # 오른쪽 다음 표 머리
        row = lambda y0: sorted((x, t) for _, x, y, t, r in right if abs(y - y0) < tol and x < nx)
        km, sta = 0, []
        for x, t in row(ys):
            m = re.fullmatch(r'(\d+)\s*\+', t.strip())
            if m: km = int(m[1]); continue
            m = re.fullmatch(r'(\d+)\s*\+\s*(\d+(?:\.\d+)?)', t.strip())
            if m: sta.append((x, int(m[1]) * 1000 + float(m[2]))); continue
            v = num(t)
            if v is not None: sta.append((x, km * 1000 + v))
        sta.sort(); mono = []
        for x, v in sta:   # 측점은 오른쪽으로 갈수록 커야 함 (다른 표 숫자 섞임 방지)
            if not mono or v > mono[-1][1]: mono.append((x, v))
        sta = mono
        if len(sta) < 5: continue
        el_r = [(x, num(t)) for x, t in row(ye) if num(t) is not None]
        gl_r = [(x, num(t)) for x, t in row(yg) if num(t) is not None] if yg else []
        step = statistics.median([b[0] - a[0] for a, b in zip(sta, sta[1:])] or [20])
        el, gl = {}, {}
        for x, s in sta:
            c = min(el_r, key=lambda q: abs(q[0] - x), default=None)
            if c and abs(c[0] - x) < step * 0.4: el[round(s, 2)] = c[1]
            c = min(gl_r, key=lambda q: abs(q[0] - x), default=None)
            if c and abs(c[0] - x) < step * 0.4: gl[round(s, 2)] = c[1]
        # 같은 표의 절성고·선형 줄 (줄 머리가 같은 열에 있을 때)
        extra = {}
        lo_y, hi_y = min(v for v in (ys, yg, ye) if v is not None), max(v for v in (ys, yg, ye) if v is not None)
        nm = lambda t: re.sub(r'\s+', '', t)
        for lay, x, y, t, r in T:
            k = ROW_NAMES.get(nm(t))
            if k in ('절성고', '성토고', '선형') and abs(x - hx) < 60 and lo_y - gap * 3 < y < hi_y + gap * 3:
                rr = row(y)
                if k == '선형':
                    extra[k] = [[round(sta[0][1] + (xx - sta[0][0]) * ((sta[-1][1] - sta[0][1]) / max(1e-9, sta[-1][0] - sta[0][0])), 2), tt] for xx, tt in rr if tt.strip()]
                else:
                    vals = {}
                    for xx, s0 in sta:
                        c = min(((x2, num(t2)) for x2, t2 in rr if num(t2) is not None), key=lambda q: abs(q[0] - xx), default=None)
                        if c and abs(c[0] - xx) < step * 0.4: vals[str(round(s0, 2))] = c[1]
                    extra[k] = vals
        tables.append(dict(el=el, gl=gl, extra=extra, x0=sta[0][0], x1=sta[-1][0], y0=lo_y, y1=hi_y, s0=sta[0][1], s1=sta[-1][1]))
        if len(el) >= 5 and (best is None or len(el) > len(best[0])):
            best = (el, gl, tables[-1])
    if not best:
        return None
    el, gl, bt = best
    gl = dict(gl); add = 0
    for tb in tables:   # 다른 표(같은 측점 체계)의 지반고로 빈 측점 채움
        if tb is bt or not tb['gl']: continue
        if not (bt['s0'] - 200 <= tb['s0'] <= bt['s1'] + 200): continue
        for s, v in tb['gl'].items():
            if s not in gl and all(abs(s - q) > 0.5 for q in gl): gl[s] = v; add += 1
    if add: log(f"종단(표): 다른 종단 표의 지반고 {add}점을 더함")
    S = sorted(el)
    VS = [(S[0], el[S[0]])]
    for k in range(1, len(S) - 1):
        g1 = (el[S[k]] - el[S[k - 1]]) / (S[k] - S[k - 1]); g2 = (el[S[k + 1]] - el[S[k]]) / (S[k + 1] - S[k])
        if abs(g2 - g1) > 0.0002: VS.append((S[k], el[S[k]]))
    VS.append((S[-1], el[S[-1]]))
    lines = [f'# 종단 VIP — STA, EL(계획고), 종단곡선 L, GL · 도면 종단 표 {len(S)}점(측점·지반고·계획고 줄)에서 경사가 바뀌는 점']
    lines += [f'{fmt_sta(s)}, {v:.3f}, 0,' for s, v in VS]
    lines += [f'{fmt_sta(s)}, , , {gl[s]:.2f}' for s in sorted(gl)]
    log(f"종단(표): 계획고 {len(S)}점 ({fmt_sta(S[0], 0)}~{fmt_sta(S[-1], 0)}) · 경사 바뀜 {len(VS)}점")
    out = dict(prof='\n'.join(lines), s0=S[0], s1=S[-1], vip=len(VS), Rv=0, maxdev=0.0, n=len(S), el=el, gl=gl, V=VS, notes=[], rows=1, tables=len(tables))
    if bt['extra']: out['extra'] = bt['extra']
    if glines:
        dx = _vgrid(glines, bt['x0'], bt['x1'], bt['y0'], bt['y1'])
        if dx:
            scale = (bt['s1'] - bt['s0']) / max(1e-9, bt['x1'] - bt['x0'])
            out['grid'] = {'dx': round(dx * scale, 3)}
    return out


# ------------------------------------------------------------------ 볼록(bulge) 폴리선 중심선 → IP 표 (원곡선만, 완화곡선 없음)
def _bulge_len(P):
    L = 0.0
    for (x1, y1, b), (x2, y2, _) in zip(P, P[1:]):
        c = math.hypot(x2 - x1, y2 - y1)
        if abs(b) < 1e-9: L += c
        else:
            th = 4 * math.atan(abs(b)); L += c / (2 * math.sin(th / 2)) * th
    return L


def _flat(P, step=1.0):
    """bulge 폴리선 → 촘촘한 점 + 누적 길이"""
    out = [(P[0][0], P[0][1])]
    for (x1, y1, b), (x2, y2, _) in zip(P, P[1:]):
        if abs(b) < 1e-9:
            out.append((x2, y2)); continue
        th = 4 * math.atan(b); c = math.hypot(x2 - x1, y2 - y1); R = c / (2 * math.sin(abs(th) / 2))
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2; h = R * math.cos(abs(th) / 2)
        nx, ny = -(y2 - y1) / c, (x2 - x1) / c
        sg = 1 if b > 0 else -1
        cx, cy = mx + nx * h * sg, my + ny * h * sg
        a0 = math.atan2(y1 - cy, x1 - cx); n = max(2, int(R * abs(th) / step))
        for k in range(1, n + 1):
            a = a0 + th * k / n; out.append((cx + R * math.cos(a), cy + R * math.sin(a)))
    ch = [0.0]
    for a, b in zip(out, out[1:]): ch.append(ch[-1] + math.dist(a, b))
    return out, ch


def plan_from_bulge(P, layer, sta0=0.0, note=''):
    """P = [(x, y, bulge)] (STA 0 쪽부터). 직선-원곡선-직선 → IP 표(R, X=0)"""
    ips = []
    for k, ((x1, y1, b), (x2, y2, _)) in enumerate(zip(P, P[1:])):
        if abs(b) < 1e-9: continue
        th = 4 * math.atan(b); c = math.hypot(x2 - x1, y2 - y1); R = c / (2 * math.sin(abs(th) / 2))
        az = math.atan2(y2 - y1, x2 - x1)
        t1 = az - th / 2; t2 = az + th / 2          # 호 시작·끝 접선 방향
        T = R * math.tan(abs(th) / 2)
        ips.append((x1 + T * math.cos(t1), y1 + T * math.sin(t1), R))
    # 꺾인 직선(호 없이) 꼭짓점도 IP(R 0)
    for k in range(1, len(P) - 1):
        if abs(P[k - 1][2]) < 1e-9 and abs(P[k][2]) < 1e-9:
            a1 = math.atan2(P[k][1] - P[k - 1][1], P[k][0] - P[k - 1][0]); a2 = math.atan2(P[k + 1][1] - P[k][1], P[k + 1][0] - P[k][0])
            if abs((a2 - a1 + math.pi) % (2 * math.pi) - math.pi) > 1e-5: ips.append((P[k][0], P[k][1], 0))
    flat, ch = _flat(P)
    def pos(q): return min(range(len(flat)), key=lambda j: math.dist(flat[j], q[:2]))
    ips.sort(key=lambda q: pos(q))
    L = _bulge_len(P)
    lines = ['# IP, X(북), Y(동), R, 완화곡선 X — 도면 중심선(직선·원곡선 폴리선)에서 계산' + (f' · {note}' if note else ''), f'BP, {P[0][1]:.4f}, {P[0][0]:.4f}, 0, 0']
    lines += [f'IP{n}, {y:.4f}, {x:.4f}, {round(R, 3):g}, 0' for n, (x, y, R) in enumerate(ips, 1)]
    lines.append(f'EP, {P[-1][1]:.4f}, {P[-1][0]:.4f}, 0, 0')
    return dict(mode='ip', plan='\n'.join(lines), layer=layer, length=L, sta0=sta0, sta1=sta0 + L, ips=len(ips), copies=1, keys=0, notes=[]), flat, [sta0 + c for c in ch]


def _pick_short_plan(msp, T, L, want):
    """종단 표 범위(want)와 길이가 같은 중심선(경사갱 등)을 고름. 방향은 선 옆 측점 글자(100, 200 …)로"""
    span = want[1] - want[0]
    best = None
    for e in msp.query(f'LWPOLYLINE[layer=="{L}"]'):
        P = [(p[0], p[1], p[2]) for p in e.get_points('xyb')]
        if len(P) < 2: continue
        ln = _bulge_len(P)
        if abs(ln - span) < max(3.0, span * 0.01) and (best is None or abs(ln - span) < abs(best[1] - span)):
            best = (P, ln)
    if not best:
        return None
    P = best[0]
    flat, ch = _flat(P, 2.0)
    labs = [(x, y, num(t)) for lay, x, y, t, r in T if lay == L and re.fullmatch(r'\d{2,4}(\.\d+)?', t.strip())]
    def fit(F, C):
        err = []
        for x, y, v in labs:
            j = min(range(len(F)), key=lambda j: math.dist(F[j], (x, y)))
            if math.dist(F[j], (x, y)) < 25 and v <= span + 50: err.append(abs(C[j] + want[0] - v))
        return (statistics.median(err) if err else 1e9, len(err))
    fwd = fit(flat, ch)
    # 뒤집을 때 bulge는 앞 꼭짓점 것 → 한 칸 밀고 부호 반대
    rev_P = [(P[-1 - k][0], P[-1 - k][1], -P[-2 - k][2] if k < len(P) - 1 else 0) for k in range(len(P))]
    fr, cr = _flat(rev_P, 2.0); rv = fit(fr, cr)
    use = rev_P if rv[0] < fwd[0] else P
    return plan_from_bulge(use, L, want[0], f"종단 표 {fmt_sta(want[0], 0)}~{fmt_sta(want[1], 0)}과 길이가 같은 선 · 측점 글자 {max(fwd[1], rv[1])}개로 방향 확인")


# ------------------------------------------------------------------ 다른 선형(상선·하선·다른 중심선) — 본선 말고 더 그릴 평면 선형
LINE_RE = re.compile(r'상선|하선|중심|선형')


def extract_lines(doc, log, main=None):
    """레이어 이름에 상선·하선·중심·선형이 든 열린 폴리선(100m 이상). 본선(main = (레이어, 점))과 겹치는 선·다른 배치 사본(본선에서 50m 넘게 떨어짐)은 뺌.
    같은 자리 선이 여러 판(실시P4·실시8차)이면 차수가 큰 것 하나. 측점은 비워 둠 → 앱이 본선에 가장 가까운 점의 측점으로 이어 붙임"""
    from shapely.geometry import LineString, Point
    msp = doc.modelspace(); C = []
    for e in msp.query('LWPOLYLINE POLYLINE'):
        L = e.dxf.layer
        if not LINE_RE.search(L) or re.search(r'횡단|용지|GRID|그리드|도곽|TEXT|문자|치수|DIM', L, re.I) or getattr(e, 'closed', False): continue
        try:
            if e.dxftype() == 'LWPOLYLINE':
                P = [(q[0], q[1], q[2]) for q in e.get_points('xyb')]
                F = _flat(P, 2.0)[0] if any(abs(q[2]) > 1e-9 for q in P) else [(q[0], q[1]) for q in P]
            else:
                F = poly_pts(e)
        except Exception:
            continue
        F = [q for i, q in enumerate(F) if i == 0 or math.dist(q, F[i - 1]) > 1e-6]
        if len(F) < 6 or plen(F) < 100: continue   # 꼭짓점 몇 개짜리 긴 선 = 지시선·도엽 선
        C.append((L, F, plen(F)))
    if not C: return []
    ML = LineString(main[1]) if main and len(main[1]) > 1 else None
    def samp(F, n=40):
        ch = [0.0]
        for a, b in zip(F, F[1:]): ch.append(ch[-1] + math.dist(a, b))
        out = []
        for k in range(n + 1):
            t = ch[-1] * k / n; j = min(range(len(ch) - 1), key=lambda j: abs(ch[j] - t) if ch[j] <= t <= ch[j + 1] else 1e18)
            a, b = F[j], F[j + 1]; u = (t - ch[j]) / max(1e-9, ch[j + 1] - ch[j]); out.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u))
        return out
    def over(F, G):   # F 점의 몇 %가 G 선 2m 안에 있나
        S = samp(F); return sum(1 for q in S if G.distance(Point(q)) < 2.0) / len(S)
    ver = lambda n: (int(m[1]) if (m := re.search(r'(\d+)\s*차', n)) else 0)
    C.sort(key=lambda c: (ver(c[0]), c[2]), reverse=True)
    keep = []
    for L, F, ln in C:
        G = LineString(F)
        if ML is not None:
            if ML.distance(G) > 50: continue          # 다른 배치 사본·다른 그림
            if over(F, ML) > 0.6: continue            # 본선 그 자체(또는 옛 판)
        if any(over(F, LineString(K[1])) > 0.6 for K in keep): continue
        keep.append((L, F, ln))
    out = []
    for L, F, ln in keep[:8]:
        if len(F) > 1500: F = [F[round(k * (len(F) - 1) / 1499)] for k in range(1500)]
        name = re.sub(r'^\d{6}\s*', '', L).replace('__', ' ').replace('_', ' ').strip()
        rows = ['# STA, X(북), Y(동) — 도면 선 \'' + L + '\' (측점은 비움 → 본선에 가장 가까운 점 측점부터)'] + [f', {y:.4f}, {x:.4f}' for x, y in F]
        out.append(dict(name=name, layer=L, mode='pts', sta0='', plan='\n'.join(rows), length=round(ln, 3)))
    if out: log('다른 선형: ' + ', '.join(f"{o['name']} {o['length']:,.0f}m" for o in out))
    return out


# ------------------------------------------------------------------ 용지도 (용지경계·임대용지 선)
def _land_ents(msp):
    for e in msp.query('LWPOLYLINE POLYLINE LINE INSERT'):
        if e.dxftype() != 'INSERT':
            yield e.dxf.layer, e; continue
        if '용지' not in e.dxf.layer: continue
        try:   # 블록(작업장용지 등)은 풀어서 선만
            for v in e.virtual_entities():
                if v.dxftype() in ('LWPOLYLINE', 'POLYLINE', 'LINE'): yield e.dxf.layer, v
        except Exception:
            continue


def extract_land(doc, T, log):
    msp = doc.modelspace(); out = []; seen = set()
    for L, e in _land_ents(msp):
        if '용지' not in L: continue
        P = poly_pts(e)
        if len(P) < 2 or plen(P) < 5: continue
        key = (L, round(P[0][0], 1), round(P[0][1], 1), round(P[-1][0], 1), round(P[-1][1], 1), len(P))
        if key in seen: continue
        seen.add(key)
        if len(P) > 600: P = [P[round(k * (len(P) - 1) / 599)] for k in range(600)]
        out.append(dict(layer=L, pts=[[round(y, 2), round(x, 2)] for x, y in P], closed=bool(getattr(e, 'closed', False))))
    # 중첩도·지적도: '편입' 지번 글자가 들어 있는 지적 필지 = 편입 용지 → 필지 + 합친 바깥 경계(용지선)
    PJ = [(x, y, t) for lay, x, y, t, r in T if '편입' in lay and t.strip()]
    if PJ:
        from shapely.geometry import Polygon, Point
        from shapely.strtree import STRtree
        from shapely.ops import unary_union
        polys = []
        for e in msp.query('LWPOLYLINE POLYLINE'):
            if '지적' not in e.dxf.layer or '행정' in e.dxf.layer: continue
            P = poly_pts(e)
            if len(P) < 3: continue
            try:
                g = Polygon(P)
                if g.is_valid and 1 < g.area < 5e6: polys.append(g)
            except Exception:
                continue
        if polys:
            tr = STRtree(polys); hit = {}
            for x, y, t in PJ:
                pt = Point(x, y)
                for i in tr.query(pt):
                    if polys[int(i)].contains(pt): hit.setdefault(int(i), t)
            sel = [polys[i] for i in hit]
            for i, t in hit.items():
                P = list(polys[i].exterior.coords)
                if len(P) > 200: P = [P[round(k * (len(P) - 1) / 199)] for k in range(200)]
                out.append(dict(layer='편입 필지(지적도)', pts=[[round(y, 2), round(x, 2)] for x, y in P], closed=True, label=t.strip()))
            if sel:
                U = unary_union([g.buffer(0.05) for g in sel])
                for g in (U.geoms if hasattr(U, 'geoms') else [U]):
                    P = list(g.exterior.coords)
                    if len(P) > 1500: P = [P[round(k * (len(P) - 1) / 1499)] for k in range(1500)]
                    out.append(dict(layer='편입 용지 경계', pts=[[round(y, 2), round(x, 2)] for x, y in P], closed=True))
            log(f"용지도(지적 중첩): 편입 지번 {len(PJ)}개 → 편입 필지 {len(hit)}개 · 경계 {sum(1 for o in out if o['layer'] == '편입 용지 경계')}개")
    if out:
        log(f"용지도: {len(out)}개 선 ({', '.join(sorted({o['layer'] for o in out})[:4])})")
    return out


# ------------------------------------------------------------------ 표준지보패턴도: 패턴마다 단면 (제목 'PI-2' + 축척)
def extract_patsec(doc, T, log):
    msp = doc.modelspace()
    tit = [(x, y, t.strip()) for lay, x, y, t, r in T if PAT_RE.fullmatch(t.strip()) and any(re.match(r'S\s*=\s*1\s*:', t2) and 0 < y - y2 < 900 and abs(x2 - x) < 2500 for _, x2, y2, t2, _ in T)]
    if not tit:
        return None
    arcs = [(e.dxf.center.x, e.dxf.center.y, e.dxf.radius) for e in msp.query('ARC CIRCLE') if e.dxf.layer == 'CS-CONC-MAJR' and 3000 < e.dxf.radius < 9000]
    fls = [(x, y) for lay, x, y, t, r in T if re.match(r'FL\b', t.strip())]
    out = {}
    for tx, ty, pn in tit:
        c = [a for a in arcs if -500 < a[0] - tx < 3000 and 3000 < ty - a[1] < 15000]
        if not c: continue
        cx, cy, r1 = min(c, key=lambda a: (abs(a[0] - tx - 500), a[2]))
        fl = [cy - y for x, y in fls if abs(x - cx) < 1500 and 1500 < cy - y < 6000]
        sl = min(fl) if fl else 2300.0
        ex = _ray_shape(msp, cx, cy, False, {'CS-EXCV'}, flat_above=-sl + 300)   # 설계굴착선 = 중심에서 가까운 굴착선(여유굴착선은 바깥)
        inn = _ray_shape(msp, cx, cy, False, {'CS-CONC-MAJR'})
        ex, inn = fill_rays(ex), fill_rays(inn)
        if ex is None or inn is None: continue
        # 내공 옆벽의 받침대·홈(S.L 아래 몇 °)은 앞뒤 벽 위치로 고름 — 3D·단면 카드에 톱니가 생기지 않게
        def wall(P):
            out = list(P)
            for k in range(360):
                x = abs(P[k][0]); a, b = abs(P[(k - 12) % 360][0]), abs(P[(k + 12) % 360][0])
                if x > 1000 and abs(a - b) < 60 and x < min(a, b) - 150:
                    f = (a + b) / 2 / x; out[k] = (P[k][0] * f, P[k][1] * f)
            for k in range(360):   # 한 광선만 튄 홈
                x = abs(out[k][0]); a, b = abs(out[k - 1][0]), abs(out[(k + 1) % 360][0])
                if x > 1000 and abs(a - b) < 40 and x < min(a, b) - 40:
                    f = (a + b) / 2 / x; out[k] = (out[k][0] * f, out[k][1] * f)
            return out
        inn = wall(inn)
        sh = lambda P: [[round(p[0] / 1000, 4), round((p[1] + sl) / 1000, 4)] for p in P]
        out[pn] = dict(ex=sh(ex), **{'in': sh(inn)}, sl=round(sl / 1000, 3), r1=r1)
    if out:
        log('표준지보패턴도: ' + ', '.join(f"{k}" for k in out))
    return out or None


# ------------------------------------------------------------------ 지보패턴 · 적용단면
def _verticals(msp, y_lo, y_hi, strict=True):
    """y_lo~y_hi 를 지나는 세로선 x 목록.
    strict: 비출력(NPLT)·범위 레이어와 긴 선 제외 (지보패턴 띠)
    아니면 도곽(일정 간격으로 되풀이되는 NPLT 세로선)만 제외 (적용단면 줄)"""
    xs, npl = {}, []
    for e in msp.query('LINE LWPOLYLINE'):
        L = e.dxf.layer
        P = poly_pts(e)
        for a, b in zip(P, P[1:]):
            if abs(a[0] - b[0]) < 1e-6 and min(a[1], b[1]) < y_lo and max(a[1], b[1]) > y_hi:
                x = round(a[0], 2)
                if strict and ('NPLT' in L.upper() or '범위' in L or abs(b[1] - a[1]) >= 130):
                    continue
                xs[x] = L
                if 'NPLT' in L.upper():
                    npl.append(a[0])
    if not strict and len(npl) > 3:
        npl.sort()
        d = collections.Counter(round(b - a) for a, b in zip(npl, npl[1:]) if b - a > 50).most_common(1)
        if d:
            Pd = d[0][0]
            ph = collections.Counter(round(x % Pd, 1) for x in npl).most_common(1)[0][0]
            fr = lambda x: abs(((x - ph) / Pd) - round((x - ph) / Pd)) * Pd < 0.05
            xs = {x: L for x, L in xs.items() if not ('NPLT' in L.upper() and fr(x))}
    return sorted(xs)


def extract_pattern(doc, T, log, span=None):
    msp = doc.modelspace()
    LAY = ('#지보패턴 등급', '#지보패턴 연장', '_암반등급도(TEXT)')
    PT = [t for t in T if t[0] in LAY and PAT_RE.fullmatch(t[3])]
    if len(PT) < 3:
        return None
    py = collections.Counter(round(t[2]) for t in PT).most_common(1)[0][0]
    NT = [t for t in T if t[0] in LAY and re.fullmatch(r'\d+(\.\d+)?', t[3])]
    ly = collections.Counter(round(t[2]) for t in NT if 8 < py - t[2] < 25).most_common(1)
    ly = ly[0][0] if ly else py - 15
    band = (py + ly) / 2
    P = sorted(set((round(t[1], 2), round(t[2], 2), t[3]) for t in PT if abs(t[2] - py) < 8))
    Lt = sorted(set((round(t[1], 2), round(t[2], 2), float(t[3])) for t in NT if abs(t[2] - ly) < 8))
    B = _verticals(msp, band - 0.6, band + 0.6)
    iv = list(zip(B[:-1], B[1:]))
    pairs, used = [], set()
    for x, y, p in P:
        c = sorted((abs(lx - x - 3), k) for k, (lx, lyy, v) in enumerate(Lt) if 13.5 < (y - lyy) < 19 and -2 < lx - x < 12 and k not in used)
        if c:
            k = c[0][1]; used.add(k); pairs.append((Lt[k][0], Lt[k][2], p, x))
        else:
            pairs.append((x, None, p, x))
    cand = []
    for j, (x, v, p, px) in enumerate(pairs):
        for i, (a, b) in enumerate(iv):
            if v is not None and abs((b - a) - v) > 0.11: continue
            if v is None and not (a <= px <= b): continue
            dist = 0 if a <= x <= b else min(abs(x - a), abs(x - b))
            if dist < 150: cand.append((dist, j, i))
    cand.sort(); dJ = set(); dI = {}
    for dist, j, i in cand:
        if j in dJ or i in dI: continue
        dJ.add(j); dI[i] = pairs[j][2]
    S = [(float(iv[i][0]), float(iv[i][1]), p) for i, p in sorted(dI.items())]
    # 측점 줄('0km'·'100'…'1km')이 있으면 그 0km 자리가 측점 0 (경사갱처럼 도면 x가 측점이 아닌 경우)
    org = 0.0
    km = []
    for e in msp.query('TEXT'):
        if e.dxf.layer not in LAY: continue
        m = re.fullmatch(r'(\d+)\s*km', e.dxf.text.strip())
        if m and 0 < e.dxf.insert.y - py < 200:
            ax = e.dxf.align_point.x if e.dxf.get('halign', 0) in (1, 2, 4) and e.dxf.hasattr('align_point') else e.dxf.insert.x
            km.append((int(m[1]), ax - int(m[1]) * 1000))
    if km:
        o = min(km)[1]                        # 가장 작은 km 글자 자리 (글자 폭 때문에 1km 쪽은 몇 m 밀림)
        nb = min(B, key=lambda x: abs(x - o), default=None)
        if nb is not None and abs(nb - o) < 1.5: o = nb   # 바로 옆 경계선이 있으면 그 선
        if abs(o) > 1:
            org = round(o, 2)
            S = [(a - org, b - org, p) for a, b, p in S]
            P = [(x - org, y, t) for x, y, t in P]
            pairs = [(x - org, v, p, px - org) for x, v, p, px in pairs]
            log(f'지보패턴: 측점 줄 0km 자리(x {org:,.2f})를 측점 0으로 맞춤')
    gaps = [(S[k][1], S[k + 1][0]) for k in range(len(S) - 1) if S[k + 1][0] - S[k][1] > 0.01]
    miss = [pairs[j] for j in range(len(pairs)) if j not in dJ]
    fill = []
    for a, b in gaps:
        c = sorted((abs(px - (a + b) / 2), p) for x, v, p, px in miss if a - 15 <= px <= b + 15)
        if c: fill.append((a, b, c[0][1]))
    # 끝 쪽 빈 칸(앞 패턴 글자가 옆 칸까지 걸친 경우 등)도 가까운 남은 글자로
    if S:
        cl = {(round(a, 2), round(b, 2)) for a, b, _ in S + fill}
        for a, b in iv:
            a2, b2 = a - org, b - org
            if (round(a2, 2), round(b2, 2)) in cl or not (b2 <= S[0][0] + 0.01 or a2 >= S[-1][1] - 0.01): continue
            c = sorted((abs(px - (a2 + b2) / 2), p) for x, v, p, px in miss if a2 - 15 <= px <= b2 + 15)
            if c: fill.append((a2, b2, c[0][1])); miss = [m for m in miss if m[2] != c[0][1] or abs(m[3] - (a2 + b2) / 2) != c[0][0]]
    S2 = sorted(S + fill)
    if span:
        S2 = [(max(a, span[0]), min(b, span[1]), p) for a, b, p in S2 if b > span[0] and a < span[1]]
    M = []
    for a, b, p in S2:
        if M and M[-1][2] == p and abs(M[-1][1] - a) < 0.01: M[-1] = (M[-1][0], b, p)
        else: M.append((a, b, p))
    g2 = [(M[k][1], M[k + 1][0]) for k in range(len(M) - 1) if M[k + 1][0] - M[k][1] > 0.01]
    # 적용단면 줄 (패턴 줄 위 7~23)
    st = []
    ST = sorted(set((round(t[1], 2), t[3]) for t in T if py + 7 < t[2] < py + 23 and ('터널' in t[3] or '정거장' in t[3]) and t[3] != '적용단면'))
    if ST:
        sy = statistics.median([t[2] for t in T if py + 7 < t[2] < py + 23 and '터널' in t[3]] or [py + 15])
        SB = _verticals(msp, sy - 4, sy + 4, strict=False)
        ivs = list(zip(SB[:-1], SB[1:]))
        def norm(t):
            t = t.replace('도신', '도심')
            m = re.match(r'복선터널\((직선|곡선),(도심|일반),선로중심간격 (4\.[14])m\)', t.replace(' ', '').replace('선로중심간격', '선로중심간격 '))
            if m: return f'{m[2]} {m[1]} {m[3]}'
            if '정거장' in t: return '정거장'
            return t
        lab = {}
        for x, t in ST:
            for a, b in ivs:
                if a <= x <= b: lab.setdefault((a, b), set()).add(norm(t))
        lab = {k: sorted(v)[0] for k, v in lab.items()}   # 한 칸에 둘이면 이름순 첫째(곡선 > 직선)
        cur = None
        for a, b in ivs:
            t = lab.get((a, b), cur)
            if t is None: continue
            cur = t
            if st and st[-1][2] == t and abs(st[-1][1] - a) < 0.01: st[-1][1] = b
            else: st.append([a, b, t])
        if span:
            st = [[max(a, span[0]), min(b, span[1]), t] for a, b, t in st if b > span[0] and a < span[1]]
    if org: st = [[a - org, b - org, t] for a, b, t in st]
    log(f"지보패턴: 패턴 글자 {len(P)} · 경계선 {len(B)} · {len(M)}구간 (빈틈 {len(g2)}) · 적용단면 {len(st)}구간")
    return dict(pat='\n'.join(['# 지보패턴 구간 — 시작 STA, 끝 STA, 패턴'] + [f'{fmt_sta(a, 1)}, {fmt_sta(b, 1)}, {p}' for a, b, p in M]),
                stype='\n'.join(['# 적용단면 구간 — 시작 STA, 끝 STA, 단면'] + [f'{a:.2f}, {b:.2f}, {t}' for a, b, t in st]) if st else '',
                n=len(M), gaps=len(g2), nst=len(st), s0=M[0][0] if M else None, s1=M[-1][1] if M else None,
                kinds=collections.Counter(p for _, _, p in M).most_common())


# ------------------------------------------------------------------ 시설 측점
def extract_facility(T, log):
    STA = [(x, y, parse_km(t)) for lay, x, y, t, r in T if t.startswith('인기') and parse_km(t) is not None]
    out = {}
    for lay, x, y, t, r in T:
        if t.startswith('인기') or len(t) > 40:
            continue
        m = re.search(r'(본선\s*환기구\s*#\s*\d+|작업구\s*#\s*\d+|[가-힣]+\s*정거장(?!\s*환기구)|[가-힣]+정거장\s*환기구)', t)
        if not m:
            continue
        name = re.sub(r'\s+', ' ', m[1]).replace('#', ' #').replace('  ', ' ').strip()
        name = re.sub(r'작업구\s*#\s*0*(\d+)', r'작업구 #\1', name)
        name = re.sub(r'환기구\s*#\s*0*(\d+)', r'환기구 #\1', name)
        hoeng = '횡갱' in t or '경사갱' in t
        c = sorted((math.hypot(sx - x, sy - y), s) for sx, sy, s in STA if math.hypot(sx - x, sy - y) < 15)
        if not c:
            continue
        s = c[0][1]
        kind = '정거장' if name.endswith('정거장') else '환기구' if '환기구' in name else '수직구'
        pri = 2 if hoeng else 1    # 본선 접속(횡갱) 측점 우선
        if '경사갱' in t and '경사갱' not in name: name += '(경사갱)'
        key = re.sub(r'\(.*\)', '', name)
        if key not in out or pri > out[key][3]:
            out[key] = (name, s, kind, pri)
    F = sorted(out.values(), key=lambda f: f[1])
    if F:
        log(f"부속: {len(F)}곳 ({', '.join(f[0] for f in F[:4])}{' …' if len(F) > 4 else ''})")
    return [dict(name=n, s=s, kind=k) for n, s, k, _ in F]


# ------------------------------------------------------------------ 공구 · 도엽
def extract_zone(doc, T, log):
    STA = [(x, y, parse_km(t)) for lay, x, y, t, r in T if '인기' in t and parse_km(t) is not None]
    marks = []
    for lay, x, y, t, r in T:
        m = re.search(r'(\d+(?:-\d+)?)공구\s*(시점|종점)', t)
        if not m:
            continue
        c = sorted((math.hypot(sx - x, sy - y), s) for sx, sy, s in STA if math.hypot(sx - x, sy - y) < 12)
        if c:
            marks.append((m[1], m[2], c[0][1], x, y))
    Z = {}
    for g, k, s, x, y in marks:
        Z.setdefault(g, {})[k] = s
    zones = [(f'{g}공구', v['시점'], v['종점']) for g, v in Z.items() if '시점' in v and '종점' in v]
    zones.sort(key=lambda z: z[1])
    # 도엽: 종이공간 MATCH LINE
    ml = set()
    for lay in doc.layouts:
        for e in lay.query('TEXT MTEXT'):
            t = e.dxf.text if e.dxftype() == 'TEXT' else e.plain_text()
            if 'MATCH' in t.upper():
                s = parse_km(t)
                if s is not None: ml.add(round(s, 2))
    for lay, x, y, t, r in T:
        if 'MATCH' in t.upper() and parse_km(t) is not None:
            ml.add(round(parse_km(t), 2))
    sheets = []
    if zones and ml:
        cuts = sorted(set([zones[0][1], zones[-1][2]] + [m for m in ml if zones[0][1] < m < zones[-1][2]]))
        sheets = [(f'평면도 {i + 1}', a, b) for i, (a, b) in enumerate(zip(cuts, cuts[1:]))]
    # 지시선 끝점 (중심선 위 점) — 평면 선형과 대조용
    tips = []
    for e in doc.modelspace().query('LWPOLYLINE LINE'):
        P = poly_pts(e)
        if len(P) == 2:
            for g, k, s, x, y in marks:
                for q in P:
                    pass
        tips.extend(P)
    if zones:
        log(f"공구: {', '.join(f'{n} {fmt_sta(a, 2)}~{fmt_sta(b, 2)}' for n, a, b in zones)} · 도엽 {len(sheets)}장")
    return dict(zones=zones, sheets=sheets, marks=marks, tips=tips)


# ------------------------------------------------------------------ 작업구 일반도
def extract_shaft(doc, T, log):
    msp = doc.modelspace()
    out = []
    titles = [(x, y, t) for lay, x, y, t, r in T if re.search(r'작업구\s*#\s*\d+\s*일반도', t)]
    titles.sort()
    dims = []
    for e in msp.query('DIMENSION'):
        try:
            m = e.get_measurement()
            m = float(m) if not hasattr(m, 'x') else None
        except Exception:
            m = None
        if m is None: continue
        p2, p3 = e.dxf.get('defpoint2'), e.dxf.get('defpoint3')
        dims.append(dict(x=e.dxf.defpoint.x, y=e.dxf.defpoint.y, m=m, t=e.dxf.get('text', '') or '',
                         horiz=bool(p2 and p3 and abs(p2.y - p3.y) < 1), vert=bool(p2 and p3 and abs(p2.x - p3.x) < 1)))
    circ = [(e.dxf.center.x, e.dxf.center.y, e.dxf.radius, e.dxf.layer) for e in msp.query('CIRCLE ARC')]
    for k, (tx, ty, t) in enumerate(titles):
        no = int(re.search(r'#\s*(\d+)', t)[1])
        x1 = titles[k + 1][0] if k + 1 < len(titles) else tx + 1e9
        x0 = tx - (x1 - tx) * 0.25 if k + 1 < len(titles) else tx - 40000
        inr = lambda x, y: x0 < x < x1 - (x1 - tx) * 0.25 and y < ty
        ph = [d for d in dims if inr(d['x'], d['y']) and 'PH-1' in d['t']]
        Lh = round(ph[0]['m'] / 1000, 3) if ph else None
        rr = [c for c in circ if inr(c[0], c[1]) and c[3] == 'CS-CONC-MAJR' and 4000 < c[2] < 15000]
        D = round(collections.Counter(round(c[2]) for c in rr).most_common(1)[0][0] * 2 / 1000, 2) if rr else None
        sht = [d for d in dims if inr(d['x'], d['y']) and 'SHT' in d['t'] and d['vert']]
        byx = collections.defaultdict(list)
        for d in sht: byx[round(d['x'])].append(d)
        depth = None
        for x, ds in byx.items():   # 치수 글자를 바꾸지 않은(<>) 쌍 = 실제 길이
            if len(ds) >= 2 and all(re.search(r'\(<>\)|^SHT-\d$', d['t']) for d in ds):
                depth = round(sum(d['m'] for d in ds) / 1000, 3)
        ELs = [(x, y, num(re.sub(r'^EL\.?\s*:?', '', t))) for lay, x, y, t, r in T if inr(x, y) and re.match(r'EL\.?\s*:?\s*\d', t)]
        lab = lambda w: [e for e in ELs if any(w in t2 and math.hypot(x2 - e[0], y2 - e[1]) < 2500 for _, x2, y2, t2, _ in T)]
        top = next((e[2] for e in lab('부지정지고')), None)
        bnd = next((e[2] for e in lab('터널경계')), None)
        aw = next((round(d['m'] / 1000, 2) for d in dims if inr(d['x'], d['y']) and d['horiz'] and 6000 < d['m'] < 9000), None)
        ah = next((round(d['m'] / 1000, 2) for d in dims if inr(d['x'], d['y']) and d['vert'] and 6000 < d['m'] < 9000 and abs(d['m'] - 7782) > 1 and abs(d['m'] - 8082) > 1), None)
        bot = round(bnd - depth, 3) if bnd and depth else None
        out.append(dict(name=f'작업구 #{no}', D=D, Lh=Lh, aw=aw, ah=ah, top=top, bnd=bnd, bot=bot, depth=depth))
    if out:
        log('작업구 일반도: ' + ', '.join(f"{s['name']}(내경 {s['D']}, 횡갱 {s['Lh']}m, 깊이 {s['depth']})" for s in out))
    return out


# ------------------------------------------------------------------ 파일 하나
def analyze(doc, log=print, name=''):
    kinds, T = classify(doc)
    res = {'kinds': kinds}
    msp = doc.modelspace()
    GL_ = []
    for e in msp.query('LINE LWPOLYLINE POLYLINE'):   # 종단면도 수직 그리드 (세로선)
        if not re.search(r'GRID.?VERT|VERT.?GRID|수직\s*그리드', e.dxf.layer, re.I): continue
        P = poly_pts(e)
        if len(P) == 2 and abs(P[0][0] - P[1][0]) < 1e-3: GL_.append((P[0][0], P[0][1], P[1][1]))
    if 'profile' in kinds:
        p = extract_profile(doc, T, log, GL_) or extract_profile_table(T, log, GL_)
        if p: res['profile'] = {k: v for k, v in p.items() if k not in ('el', 'gl')}; res['profile']['el'] = {str(k): v for k, v in p['el'].items()}; res['profile']['gl'] = {str(k): v for k, v in p['gl'].items()}
        if p:
            lg = profile_legend(T)
            if lg: res['profile']['legend'] = lg; log('종단 범례표(줄 머리): ' + ' · '.join(lg))
            if GL_ and 'grid' not in res['profile']: res['profile']['gridLines'] = len(GL_)
    if 'plan' in kinds:
        want = (res['profile']['s0'], res['profile']['s1']) if 'profile' in res and res['profile'].get('Rv') == 0 else None
        p = extract_plan(doc, T, log, want)
        if p: res['plan'] = {k: v for k, v in p.items() if k not in ('cl', 'cl_sta')}; res['_cl'] = (p['cl'], p['cl_sta'])
    ln = extract_lines(doc, log, (res['plan']['layer'], res['_cl'][0]) if 'plan' in res else None)
    if ln: res['lines'] = ln
    if 'land' in kinds:
        ld = extract_land(doc, T, log)
        if ld: res['land'] = ld
    if 'pattern' in kinds:
        sp = (res['profile']['s0'], res['profile']['s1']) if 'profile' in res else None
        p = extract_pattern(doc, T, log, None)
        if p: res['pattern'] = p
    if 'facility' in kinds:
        f = extract_facility(T, log)
        if f: res['facility'] = f
    if 'zone' in kinds:
        z = extract_zone(doc, T, log)
        if z['zones']: res['zone'] = {k: z[k] for k in ('zones', 'sheets')}; res['_tips'] = z['tips']; res['_marks'] = z['marks']
    if 'shaft' in kinds:
        s = extract_shaft(doc, T, log)
        if s: res['shaft'] = s
    ps = extract_patsec(doc, T, log) if 'std' in kinds or any(PAT_RE.fullmatch(t[3]) for t in T[:20000]) else None
    if ps:
        res['patsec'] = ps
    if 'std' in kinds:
        sc = extract_sections(doc, T, log, name)
        if sc: res['section'] = sc
        sp = extract_spec(doc, T, log, name)
        if sp: res['spec'] = sp
        if not sc and not sp and not ps:
            log('표준단면도·지보패턴표로 보이지만 단면·표를 읽지 못했습니다')
    try:   # 파정 (도면 글자 '파정 STA. A = STA. B')
        import docs
        eq = docs.find_eqs([t[3] for t in T])
        if eq: res['eqs'] = eq; kinds.append('eqs'); log('파정: ' + ', '.join(f'{fmt_sta(a)} = {fmt_sta(b)}' for a, b in eq))
    except ImportError:
        pass
    if 'lines' in res and 'lines' not in kinds: kinds.append('lines')
    res['kinds'] = [k for k in kinds if k in res] + (['section'] if 'section' in res else []) + (['spec'] if 'spec' in res else []) + (['patsec'] if 'patsec' in res else [])
    res['kinds'] = [k for k in res['kinds'] if k != 'std']
    res.pop('_cl', None)
    res.pop('_tips', None); res.pop('_marks', None)
    return res


def _sta_of(t):
    t = t.strip()
    m = re.match(r'(-?)(\d+)\+(\d+(?:\.\d+)?)$', t)
    if m:
        v = int(m[2]) * 1000 + float(m[3]); return -v if m[1] else v
    return num(t)


def clip_rows(text, rng):
    if not text or not rng:
        return text
    out = []
    for l in text.split('\n'):
        if l.startswith('#'):
            out.append(l); continue
        c = [x.strip() for x in l.split(',')]
        a, b = _sta_of(c[0]), _sta_of(c[1])
        if a is None or b is None or b <= rng[0] or a >= rng[1]:
            continue
        isplus = '+' in c[0]
        f = (lambda v: fmt_sta(v, 1)) if isplus else (lambda v: f'{v:.2f}')
        out.append(', '.join([f(max(a, rng[0] + 0.01)) if a < rng[0] else c[0], f(min(b, rng[1] - 0.01)) if b > rng[1] else c[1]] + c[2:]))
    return '\n'.join(out)


# ------------------------------------------------------------------ 여러 파일 합치기
PAT_ORDER = lambda p: [int(x) for x in re.findall(r'\d+', p)] + [100 if p.startswith('PDF') else 0]


def merge_std(files):
    """표준단면도(section) · 표준지보패턴표(spec) → 장 이름별 하나로. 같은 장이 여러 파일에 있으면 나중에 올린 파일 값 (앞 것은 '중복' 보고)"""
    rep, sheets, src = [], {}, {}
    sl = rl = None
    for f in files:
        for key, v in (f['res'].get('section') or {}).items():
            sh = sheets.setdefault(key, {})
            if 'gen' in sh: rep.append(('표준단면 중복', f['name'], f"{key}: {src[key + '/s']} 의 같은 장을 이 도면 값으로 바꿈", 'ok'))
            gp = sorted(v['T'], key=PAT_ORDER)
            last = (v['gen'].get('pats') or [None, None])[-1] if 'gen' in v else None
            gen = [p for p in gp if last and PAT_ORDER(p) <= PAT_ORDER(last) and not p.startswith('PDF')] if last in gp else v.get('genPats', [])
            sh.update(gen={k: v['gen'].get(k) for k in ('ex', 'in', 'base', 'sub', 'pipes', 'parts')} if 'gen' in v else None,
                      inv={k: v['inv'].get(k) for k in ('ex', 'in', 'base', 'sub', 'pipes', 'parts')} if 'inv' in v else None,
                      T=v['T'], genPats=gen, r1=v.get('gen', {}).get('r1'))
            src[key + '/s'] = f['name']
            sl = v['gen']['sl'] if 'gen' in v else sl; rl = v['gen']['rl'] if 'gen' in v else rl
        for pn, v in (f['res'].get('patsec') or {}).items():   # 표준지보패턴도: 패턴마다 단면
            key = one_key(f['name'])
            sh = sheets.setdefault(key, {}); bp = sh.setdefault('byPat', {})
            if pn in bp: rep.append(('표준지보패턴도 중복', f['name'], f"{key} {pn}: {src.get(key + '/b')} 의 같은 단면을 이 도면 값으로 바꿈", 'ok'))
            bp[pn] = v; src[key + '/b'] = f['name']
        for key, v in (f['res'].get('spec') or {}).items():
            sh = sheets.setdefault(key, {})
            if sh.get('spec'): rep.append(('지보패턴표 중복', f['name'], f"{key}: {src[key + '/p']} 의 같은 표를 이 도면 값으로 바꿈", 'ok'))
            sh['spec'] = v; src[key + '/p'] = f['name']
    if not sheets:
        return None, rep
    for key, sh in sheets.items():   # 치수표가 없으면 지보패턴표의 숏크리트·라이닝 두께로 T, ts
        if not sh.get('T') and sh.get('spec'):
            T = {}
            for pn, row in sh['spec'].items():
                a = re.search(r'(\d+)\s*mm', row[3] or ''); b = re.search(r'(\d+)\s*mm', row[7] or '')
                if a and b: T[pn] = [int(b[1]), int(a[1])]
            sh['T'] = T
        if sh.get('byPat'):
            for pn, bp in sh['byPat'].items():
                bp['inv'] = bool(sh.get('spec') and pn in sh['spec'] and len(sh['spec'][pn]) > 10 and '인버트' in (sh['spec'][pn][10] or ''))
            sh.setdefault('gen', None); sh.setdefault('inv', None)
            sh['sl'] = statistics.median([b['sl'] for b in sh['byPat'].values()])
    for key in sorted(sheets):
        sh = sheets[key]
        a = '단면 ' + ('일반·인버트' if sh.get('gen') and sh.get('inv') else '일반' if sh.get('gen') else '인버트' if sh.get('inv') else '없음')
        rep.append(('표준단면 · 지보패턴', (src.get(key + '/s') or '') + (' · ' + src[key + '/p'] if key + '/p' in src else ''),
                    f"{key}: {a}" + (f" · 패턴별 단면 {len(sh['byPat'])}개(표준지보패턴도)" if sh.get('byPat') else '') + (f" · 치수표 {len(sh['T'])}패턴 · 일반단면 {sh['genPats'][0]}~{sh['genPats'][-1]}" if sh.get('T') and sh.get('genPats') else '') + (f" · 지보패턴표 {len(sh['spec'])}패턴" if sh.get('spec') else ' · 지보패턴표 없음'),
                    'ok' if (sh.get('gen') or sh.get('byPat')) and sh.get('spec') else 'warn'))
    head = ['RMR', '굴착공법', '굴진장(상/하반, m)', '숏크리트(mm)', '록볼트 길이(m)', '록볼트 종/횡(m)', '강지보재 규격/간격(m)', '콘크리트 라이닝(mm)', '보조공법', 'Q-System', '인버트']
    one = [sh for sh in sheets.values() if sh.get('byPat')]
    if one: sl = one[0]['sl']   # 패턴별 단면이 있으면 그 S.L 높이 (3D 단면은 이것을 씀)
    return dict(sl=sl or 2.3, rl=rl or 0.472, specHead=head, sheets=sheets), rep


BR_RE = [('경사갱', r'경사(갱|터널)|경사용'), ('연결통로', r'연결통로|횡갱')]


def branch_of(name):
    """파일 이름으로 본선에서 갈라지는 구간(경사갱·연결통로) 묶음 — 본선 도면이면 None"""
    if re.search(r'본선\s*-\s*경사갱\s*접속부', name or ''):
        return '경사갱'
    for k, rx in BR_RE:
        if re.search(rx, name or ''):
            return k
    return None


def rocktable(doc):
    """암반분류 및 지보패턴 적용도 표: '!! 암반등급'(패턴) + '축척바-문자'(암반) + RMR(등급) 행을 묶어 반환"""
    msp = doc.modelspace()
    def texts(layer, pred=None):
        out = []
        for e in msp.query('TEXT MTEXT'):
            if e.dxf.layer != layer: continue
            t = (e.dxf.text if e.dxftype() == 'TEXT' else e.plain_text()).strip()
            if pred and not pred(t): continue
            out.append((round(e.dxf.insert.y, 1), round(e.dxf.insert.x, 1), t))
        return out
    pat = texts('!! 암반등급', lambda t: re.fullmatch(r'(?:S[12]|L[1-3]|CB[1-4])', t) is not None)
    if len(pat) < 3: return []
    rock = texts('축척바-문자', lambda t: t in ('풍화암', '풍화토', '토사', '기반암'))
    grade = texts('##. 기본설계 RMR', lambda t: re.fullmatch(r'[ⅠⅡⅢⅣⅤ]', t) is not None) or texts('##. 실시설계 RMR', lambda t: re.fullmatch(r'[ⅠⅡⅢⅣⅤ]', t) is not None)
    sta = []
    for e in msp.query('TEXT MTEXT'):
        t = (e.dxf.text if e.dxftype() == 'TEXT' else e.plain_text()).strip()
        if re.fullmatch(r'\d{2}\+\d{3}\.\d{2}', t): sta.append((round(e.dxf.insert.y, 1), round(e.dxf.insert.x, 1), t))
    def near(a, b, dxmax=120, dymax=4):
        c = [x for x in b if abs(x[0] - a[0]) <= dymax and 0 < abs(x[1] - a[1]) <= dxmax]
        return min(c, key=lambda x: abs(x[1] - a[1])) if c else None
    def stasof(y):
        c = [s for s in sta if abs(s[0] - y) <= 6]
        return c[0][2] if c else (sta[0][2] if sta else '0+000.000')
    rows = []
    for y, x, t in pat:
        r = near((y, x), rock); g = near((y, x), grade, dxmax=1500)
        rows.append(dict(sta=stasof(y), pattern=t, rock=r[2] if r else '', grade=g[2] if g else '', col=round(x)))
    rows.sort(key=lambda r: (-r['col'], r['sta']))
    return rows


def merge(files):
    """본선 도면과 갈래(경사갱·연결통로) 도면을 따로 합친 뒤 하나로: 본선 = 모델 바탕, 갈래 = model['branches'].
    본선 평면이 없으면 앱 기본 본선(gtxb8)에 붙임(mainRef). 접속 측점은 앱이 갈래 시점 좌표를 본선에 투영해 구함"""
    G = collections.OrderedDict()
    for f in files:
        G.setdefault(branch_of(f['name']), []).append(f)
    if list(G) == [None]:
        out, rep = _merge_one(files)
        rock = [r for f in files for r in (f['res'].get('rock') or [])]
        if rock: out['rock'] = rock
        return out, rep
    main_f = G.pop(None, [])
    rep = []
    mp = [f for f in main_f if 'plan' in f['res']]
    if mp:
        out, r = _merge_one(main_f); rep += r
    else:
        out, r = _merge_one(main_f) if main_f else ({'name': '도면에서 추출', 'mode': 'ip', 'sta0': '0+000.000', 'plan': '', 'prof': '', 'acc': '', 'dig': '# 굴착 완료 구간: 시작 STA, 끝 STA, 이름', 'pat': '', 'stype': '', 'zone': '', 'sec': {'kind': 'std', 'W': 11.34, 'H': 7.97, 'base': 0.85}}, [])
        rep += [x for x in r if x[0] not in ('평면선형', '종단선형')]
        out['mainRef'] = 'gtxb8'
        rep.insert(0, ('본선', '-', '본선 평면 도면이 없어 앱 기본 본선(GTX-B 실시8차 선형·종단·지보패턴)에 갈래 구간을 붙여 그립니다', 'ok'))
    br = []
    for key, fs in G.items():
        o, r = _merge_one(fs)
        skip = ('표준단면 · 지보패턴', '용지도', '다른 선형') + (() if o.get('plan') else ('평면선형', '종단선형'))   # 중심선 없는 갈래(횡갱 상세도 등)는 평면·종단 줄을 빼고 아래 한 줄만
        rep += [(f'[{key}] ' + x[0],) + tuple(x[1:]) for x in r if x[0] not in skip]
        if not o.get('plan'):
            rep.append((f'[{key}] 평면선형', '-', '갈래 구간 중심선이 있는 도면이 없어 그리지 못했습니다', 'warn')); continue
        br.append({k: o.get(k, '') for k in ('mode', 'sta0', 'plan', 'prof', 'pat', 'stype')} | {'name': key, 'kind': key, 'land': o.get('land'), 'lines': o.get('lines'), 'profx': o.get('profx')})
    out['branches'] = br
    std, srep = merge_std(files)
    if std:
        out['std'] = std
        rep = [x for x in rep if x[0] != '표준단면 · 지보패턴'] + [x for x in srep if x[0] == '표준단면 · 지보패턴']
    XL = list(out.get('lines') or []); seenL = {(l['layer'], round(l['length'])) for l in XL}
    for b in br:
        for l in b.pop('lines', None) or []:
            if (l['layer'], round(l['length'])) not in seenL: seenL.add((l['layer'], round(l['length']))); XL.append(l)
        if not b.get('profx'): b.pop('profx', None)
    if XL:
        out['lines'] = XL
        if not any(x[0] == '다른 선형' for x in rep):
            rep.append(('다른 선형', ', '.join(sorted({l.get('src', '') for l in XL})), f"{len(XL)}개 — " + ', '.join(f"{l['name']} {l['length']:,.0f}m" for l in XL), 'ok'))
    if not out.get('profx'):
        bx = next((b['profx'] for b in br if b.get('profx')), None)
        if bx: out['profx'] = {k: v for k, v in bx.items() if k in ('legend', 'grid')}   # 범례·그리드 모양은 본선 종단 보기에도
    land = [l for b in br for l in (b.pop('land', None) or [])] + (out.get('land') or [])
    if land:
        seen, L2 = set(), []
        for l in land:
            k = (l['layer'], tuple(l['pts'][0]), tuple(l['pts'][-1]), len(l['pts']))
            if k not in seen: seen.add(k); L2.append(l)
        L2, far = land_near(L2, [out.get('plan', '')] + [b['plan'] for b in br] + [l['plan'] for l in XL])
        if far: rep.append(('용지도', '-', f"{len(far)}개 선({', '.join(sorted({re.sub(r'^.*[$]0[$]', '', l['layer']) for l in far}))})은 선형에서 30km 넘게 떨어져(도면 안 축척 좌표) 뺐습니다", 'warn'))
        out['land'] = L2
    if br:
        rep.append(('갈래 구간', ', '.join(b['name'] for b in br), f"{len(br)}개 — 시점 좌표를 본선 중심선에 투영해 접속 측점을 정하고 본선 벽에서 이어 그립니다", 'ok'))
    rock = [r for f in files for r in (f['res'].get('rock') or [])]
    if rock: out['rock'] = rock
    return out, rep


def land_near(land, plans, lim=30000.0):
    """용지 선 중 선형(평면 표 좌표)에서 lim m(30km) 안에 있는 것만 — 작업구 계획도처럼 축척 도면 안 좌표(수백 km 떨어짐)로 그린 용지는 뺌. 좌표가 하나도 없으면 그대로"""
    ref = []
    for t in plans:
        for c in (t or '').split('\n'):
            if c.startswith('#'): continue
            q = [v.strip() for v in c.split(',')]
            if len(q) >= 3 and num(q[1]) is not None and num(q[2]) is not None: ref.append((num(q[1]), num(q[2])))
    if not ref: return land, []
    ref = ref[::max(1, len(ref) // 400)]
    ok = lambda l: any(abs(N - a) < lim and abs(E - b) < lim for N, E in l['pts'][::10] for a, b in ref)
    return [l for l in land if ok(l)], [l for l in land if not ok(l)]


def _merge_one(files):
    """files: [{name, res}] (올린 순서). 같은 종류가 여럿이면 범위가 넓은 것을 바탕으로, 나중 파일이 겹치는 범위를 대조."""
    rep = []
    out = {'name': '도면에서 추출', 'mode': 'ip', 'sta0': '0+000.000', 'plan': '', 'prof': '', 'acc': '', 'dig': '# 굴착 완료 구간: 시작 STA, 끝 STA, 이름', 'pat': '', 'stype': '', 'zone': '', 'sec': {'kind': 'std', 'W': 11.34, 'H': 7.97, 'base': 0.85}}
    P = [(f, f['res']['plan']) for f in files if 'plan' in f['res']]
    P_rng = None
    if P:
        f, p = max(P, key=lambda q: (q[1].get('ips', 0), q[1]['length'])); pmain = p
        out.update(mode=p['mode'], plan=p['plan'], sta0=fmt_sta(p['sta0']))
        P_rng = (p['sta0'], p['sta1'])
        rep.append(('평면선형' + (' (직접 고름)' if p.get('manual') else ''), f['name'], f"{p['layer']} · 연장 {p['length']:,.3f}m · {fmt_sta(p['sta0'])} ~ {fmt_sta(p['sta1'])} · IP {p['ips']}개" + (f" · 같은 선 {p['copies']}벌 중 실좌표 사용" if p['copies'] > 1 else ''), 'ok'))
        for n in p.get('notes', []): rep.append(('평면선형', f['name'], n, 'warn'))
    else:
        rep.append(('평면선형', '-', '선형 중심선이 있는 도면이 없습니다', 'err'))
    V = [(f, f['res']['profile']) for f in files if 'profile' in f['res']]
    if V:
        V.sort(key=lambda q: q[1]['s1'] - q[1]['s0'], reverse=True)
        f, p = V[0]
        out['prof'] = p['prof']
        rep.append(('종단선형', f['name'], f"계획고 {p['n']}점 {fmt_sta(p['s0'], 0)}~{fmt_sta(p['s1'], 0)} · VIP {p['vip']}개 · Rv {p['Rv']:,} · 표와 최대 차 {p['maxdev']:.3f}m", 'ok'))
        for n in p.get('notes', []): rep.append(('종단선형', f['name'], n, 'warn'))
        # 종단 표 줄(절성고·선형) · 범례표(줄 머리 순서) · 수직 그리드 — 고른 종단 먼저, 없으면 다른 종단 도면에서
        px = {}
        for f2, p2 in V:
            if p2.get('legend') and len(p2['legend']) > len(px.get('legend', [])): px['legend'] = p2['legend']   # 줄 종류가 가장 많은 범례표
            if p2.get('grid') and 'grid' not in px: px['grid'] = p2['grid']
            for k, v in (p2.get('extra') or {}).items():
                if not v: continue
                if k == '선형':
                    have = {round(a) for a, _ in px.get(k, [])}
                    px.setdefault(k, []).extend([a, b] for a, b in v if round(a) not in have)
                else:
                    d0 = px.setdefault(k, {})
                    for a, b in v.items(): d0.setdefault(a, b)
        if px:
            out['profx'] = px
            rep.append(('종단 표 줄', ', '.join(f2['name'] for f2, p2 in V if p2.get('legend') or p2.get('extra') or p2.get('grid')),
                        ' · '.join(([f"범례표 {'·'.join(px['legend'])}"] if 'legend' in px else []) + [f"{k} {len(v)}점" for k, v in px.items() if k in ('절성고', '성토고', '선형')] + ([f"수직 그리드 {px['grid']['dx']:g}m"] if 'grid' in px else [])), 'ok'))
        for f2, p2 in V[1:]:   # 다른 종단 도면과 대조
            e1, e2 = p['el'], p2['el']
            common = [k for k in e2 if k in e1]
            de = [abs(e1[k] - e2[k]) for k in common]
            g1, g2 = p['gl'], p2['gl']
            dg = [abs(g1[k] - g2[k]) for k in g2 if k in g1]
            bad = sum(1 for d in de if d > 0.005); badg = sum(1 for d in dg if d > 0.005)
            rep.append(('종단 대조', f2['name'], f"겹친 {len(common)}점 계획고 차 최대 {max(de) if de else 0:.3f}m ({bad}점 다름) · 지반고 차 최대 {max(dg) if dg else 0:.3f}m ({badg}점 다름)", 'ok' if bad == 0 else 'warn'))
    else:
        rng = P_rng or (0, 1000)
        out['prof'] = f'# 종단 도면이 없어 계획고 0으로 평평하게 넣었습니다 — 종단면도를 올리거나 직접 입력하세요\n{fmt_sta(rng[0])}, 0.000, 0,\n{fmt_sta(rng[1])}, 0.000, 0,'
        rep.append(('종단선형', '-', '계획고 표가 있는 종단 도면이 없어 평평하게(EL 0) 넣었습니다 — 종단면도를 올리거나 ② 종단선형에 직접 입력하세요', 'warn'))
    T = [(f, f['res']['pattern']) for f in files if 'pattern' in f['res']]
    if T:
        f, p = max(T, key=lambda q: q[1]['n'])
        rng = (P_rng[0] - 0.01, P_rng[1] + 0.01) if P_rng else None
        out['pat'] = clip_rows(p['pat'], rng); out['stype'] = clip_rows(p['stype'], rng)
        if rng and p['s1'] > rng[1] + 1:
            rep.append(('지보패턴', f['name'], f"평면 선형 끝({fmt_sta(rng[1], 1)}) 뒤 구간(상선 등)은 뺐습니다", 'ok'))
        R = [[_sta_of(c.split(',')[0]), _sta_of(c.split(',')[1]), c.split(',')[2].strip()] for c in out['pat'].split('\n') if c.strip() and not c.startswith('#')]
        if not R:   # 측점 체계가 다른 도면(경사갱 등) — 평면 선형 범위와 겹치지 않음
            out['pat'] = out['stype'] = ''
            rep.append(('지보패턴', f['name'], f"지보패턴 {p['n']}구간({fmt_sta(p['s0'], 1)}~{fmt_sta(p['s1'], 1)})이 평면 선형 측점 범위" + (f"({fmt_sta(P_rng[0], 1)}~{fmt_sta(P_rng[1], 1)})" if P_rng else '') + "와 겹치지 않아 넣지 않았습니다", 'warn'))
            T = []
    if T:
        gp = sum(1 for k in range(len(R) - 1) if R[k + 1][0] - R[k][1] > 0.05)
        kc = collections.Counter(r[2] for r in R).most_common(5)
        nst = sum(1 for c in out['stype'].split('\n') if c and not c.startswith('#'))
        rep.append(('지보패턴', f['name'], f"{len(R)}구간 {fmt_sta(R[0][0], 1)}~{fmt_sta(R[-1][1], 1)} · 빈틈 {gp} · 적용단면 {nst}구간 · " + ', '.join(f'{k} {v}' for k, v in kc), 'ok' if gp == 0 else 'warn'))
    acc = {}
    order = sorted(files, key=lambda f: -(f['res']['profile']['s1'] - f['res']['profile']['s0']) if 'profile' in f['res'] else 0)
    for f in order:
        for a in f['res'].get('facility', []):
            key = re.sub(r'\(.*\)', '', a['name'])
            acc.setdefault(key, (a, f['name']))
    sh = {}
    for f in files:
        for s in f['res'].get('shaft', []):
            sh[s['name']] = (s, f['name'])
    D = {'정거장': 20, '환기구': 12, '수직구': 14}
    lines = ['# 이름, STA(본선 접속), 종류, 지름 m [, 횡갱 길이 m, 방향 좌/우, 횡갱 폭 m, 횡갱 높이 m, 바닥 EL, 지상 EL, 터널경계 EL]', '# 지름은 일반도가 없으면 가정(정거장 20 · 수직구 14 · 환기구 12) · 횡갱 방향(좌/우)은 도면에 없어 가정']
    out_rng = [k for k, (a, fn) in acc.items() if P_rng and not (P_rng[0] - 1 <= a['s'] <= P_rng[1] + 1)]
    if out_rng:
        rep.append(('부속', '-', '평면 선형 밖이라 뺀 시설: ' + ', '.join(f"{acc[k][0]['name']}({fmt_sta(acc[k][0]['s'], 0)})" for k in out_rng), 'ok'))
        for k in out_rng: acc.pop(k)
    for key, (a, fn) in sorted(acc.items(), key=lambda kv: kv[1][0]['s']):
        s = sh.get(key)
        if s:
            s = s[0]
            v = lambda x: '' if x is None else f'{x:g}'
            lines.append(f"{a['name']}, {fmt_sta(a['s'], 2)}, {a['kind']}, {v(s['D']) or D[a['kind']]}, {v(s['Lh'])}, 좌, {v(s['aw'])}, {v(s['ah'])}, {v(s['bot'])}, {v(s['top'])}, {v(s['bnd'])}")
        else:
            lines.append(f"{a['name']}, {fmt_sta(a['s'], 2)}, {a['kind']}, {D[a['kind']]}")
    if acc:
        out['acc'] = '\n'.join(lines)
        rep.append(('부속', ', '.join(sorted({fn for _, fn in acc.values()})), f'{len(acc)}곳', 'ok'))
    for name, (s, fn) in sh.items():
        if name in acc:
            q = lambda v, u='': '?' if v is None else f'{v:g}{u}'
            rep.append(('작업구 일반도', fn, f"{name}: 내경 {q(s['D'], 'm')} · 횡갱 길이 {q(s['Lh'], 'm')} · 횡갱 {q(s['aw'])}×{q(s['ah'])} · 깊이 {q(s['depth'], 'm')} (바닥 {q(s['bot'])} ~ 지상 {q(s['top'])})" + (' · 좌/우는 가정' if s['Lh'] else ' · 횡갱 길이(PH-1)를 못 찾아 수직구를 본선 위에 그림'), 'warn'))
        elif name in out_rng:
            rep.append(('작업구 일반도', fn, f"{name}: 평면 선형 밖(상선 등)이라 넣지 않음", 'ok'))
        else:
            rep.append(('작업구 일반도', fn, f"{name}: 본선 접속 측점을 찾지 못해 넣지 않음 (부속 측점이 있는 종단·지보패턴 도면이 필요)", 'warn'))
    Z = [(f, f['res']['zone']) for f in files if 'zone' in f['res']]
    if Z:
        zl = ['# 구간 — 이름, 시작 STA, 끝 STA, 종류(공구/도면)']
        seen = set()
        for f, z in Z:
            for n, a, b in z['zones']:
                if n in seen: continue
                seen.add(n); zl.append(f'{n}, {fmt_sta(a, 2)}, {fmt_sta(b, 2)}, 공구')
        for f, z in Z:
            for n, a, b in z['sheets']:
                zl.append(f'{n}, {fmt_sta(a, 2)}, {fmt_sta(b, 2)}, 도면')
        out['zone'] = '\n'.join(zl)
        rep.append(('공구·도면', ', '.join(f['name'] for f, _ in Z), f"공구 {len(seen)}개 · 도엽 {sum(len(z['sheets']) for _, z in Z)}장", 'ok'))
    for f in files:
        pass
        if not f['res']['kinds']:
            rep.append(('인식 못 함', f['name'], '선형·종단·지보패턴·부속 도면 규칙에 맞는 레이어나 글자가 없습니다', 'warn'))
    std, srep = merge_std(files)
    if std:
        out['std'] = std
        # 적용단면 줄이 없고 장 제목 없는 한 장짜리(경사갱 등) 표준단면만 있으면 전 구간 그 단면
        solo = [k for k in std['sheets'] if not re.match(r'(일반|도심) ', k)]
        if not out['stype'].strip('# \n').count(',') and solo and P_rng:
            out['stype'] = f"# 적용단면 구간 — 시작 STA, 끝 STA, 단면 (적용단면 줄이 없어 '{solo[0]}' 표준단면으로)\n{P_rng[0]:.2f}, {P_rng[1]:.2f}, {solo[0]}"
            rep.append(('적용단면', '-', f"지보패턴도에 적용단면 줄이 없어 전 구간을 '{solo[0]}' 표준단면으로 그립니다", 'ok'))
    rep += srep
    # 용지도
    land, seen = [], set()
    for f in files:
        for l in f['res'].get('land') or []:
            k = (l['layer'], tuple(l['pts'][0]), tuple(l['pts'][-1]), len(l['pts']))
            if k in seen: continue
            seen.add(k); land.append(l)
    if land and out.get('plan'):
        land, far = land_near(land, [out['plan']] + [l['plan'] for f2 in files for l in f2['res'].get('lines') or []])
        if far: rep.append(('용지도', '-', f"{len(far)}개 선({', '.join(sorted({re.sub(r'^.*[$]0[$]', '', l['layer']) for l in far}))})은 선형에서 30km 넘게 떨어져(도면 안 축척 좌표) 뺐습니다", 'warn'))
    if land:
        out['land'] = land
        rep.append(('용지도', ', '.join(sorted({f['name'] for f in files if f['res'].get('land')})), f"{len(land)}개 선 · " + ', '.join(sorted({l['layer'] for l in land})[:5]), 'ok'))
    # 파정 (모든 도면·문서에서, 같은 것 하나로)
    EQ = {}
    for f2 in files:
        for a, b in f2['res'].get('eqs') or []:
            EQ.setdefault((round(a, 3), round(b, 3)), f2['name'])
    if EQ:
        out['eq'] = '\n'.join(['# 파정 — 뒤 STA(BK), 앞 STA(AH)  · 앞 − 뒤 > 0 단절(측점 건너뜀), < 0 중복(같은 측점이 두 번)'] + [f'{fmt_sta(a)}, {fmt_sta(b)}' for a, b in sorted(EQ)])
        rep.append(('파정', ', '.join(sorted(set(EQ.values()))), ' · '.join(f"{fmt_sta(a)} = {fmt_sta(b)} ({'단절' if b > a else '중복'} {abs(b - a):,.3f}m)" for a, b in sorted(EQ)), 'ok'))
    # 다른 선형: 도면 안 상선·하선·다른 중심선 + 고르지 않은 다른 평면 도면(종단도 같이 있으면 그 종단)
    XL, seenL = [], set()
    if P:
        for f2, p2 in P:
            if p2 is pmain: continue
            if p2['layer'] == pmain['layer'] and abs(p2['length'] - pmain['length']) < 1: continue
            XL.append(dict(name=re.sub(r'\.(dwg|dxf)$', '', f2['name'], flags=re.I), layer=p2['layer'], mode=p2['mode'], sta0=fmt_sta(p2['sta0']), plan=p2['plan'], prof=f2['res']['profile']['prof'] if 'profile' in f2['res'] and f2 is not (V[0][0] if V else None) else '', length=p2['length'], src=f2['name']))
    for f2 in files:
        for l in f2['res'].get('lines') or []:
            k = (l['layer'], round(l['length']))
            if k in seenL: continue
            seenL.add(k); XL.append({**l, 'src': f2['name']})
    if XL:
        out['lines'] = XL
        rep.append(('다른 선형', ', '.join(sorted({l['src'] for l in XL})), f"{len(XL)}개 — " + ', '.join(f"{l['name']} {l['length']:,.0f}m" for l in XL) + ' · 측점이 없는 선은 본선에 가장 가까운 점의 측점부터, 종단이 없으면 본선 종단을 따라 그림', 'ok'))
    # 종단 표가 평면 끝을 몇 m 못 덮으면 끝 경사로 이어 붙임
    if P_rng and out['prof']:
        rows = [c for c in out['prof'].split('\n') if c and not c.startswith('#') and c.split(',')[1].strip()]
        if len(rows) >= 2:
            (s1, e1), (s2, e2) = [(_sta_of(c.split(',')[0]), float(c.split(',')[1])) for c in rows[-2:]]
            if s2 < P_rng[1] - 1e-4 and P_rng[1] - s2 < 20:
                g = (e2 - e1) / (s2 - s1); i = out['prof'].index(rows[-1]) + len(rows[-1])
                out['prof'] = out['prof'][:i] + f"\n{fmt_sta(P_rng[1])}, {e2 + g * (P_rng[1] - s2):.3f}, 0," + out['prof'][i:]
    return out, rep


# ------------------------------------------------------------------ 레이어 직접 고르기 (인식 못 한 도면)
def candidates(doc, top=40):
    """선 후보: 폴리선 + 같은 레이어 LINE 이어 붙인 것, 긴 순 top 개 (점은 모두 저장)"""
    msp = doc.modelspace()
    lay = collections.defaultdict(collections.Counter)
    C, lines = [], collections.defaultdict(list)
    for e in msp:
        t = e.dxftype(); L = e.dxf.layer
        lay[L][t] += 1
        if t in ('LWPOLYLINE', 'POLYLINE'):
            P = poly_pts(e)
            if len(P) > 1:
                closed = bool(getattr(e, 'closed', False) or (e.dxf.get('flags', 0) & 1 if t == 'POLYLINE' else False))
                C.append(dict(layer=L, kind=t, pts=P, closed=closed))
        elif t == 'LINE':
            lines[L].append(poly_pts(e))
    for L, segs in lines.items():      # 끝점이 맞닿는 LINE 이어 붙이기
        key = lambda p: (round(p[0], 3), round(p[1], 3))
        ends = collections.defaultdict(list)
        for k, sg in enumerate(segs):
            ends[key(sg[0])].append(k); ends[key(sg[1])].append(k)
        used = set()
        for k, sg in enumerate(segs):
            if k in used or len(segs) > 20000:
                continue
            used.add(k); ch = list(sg)
            for side in (1, 0):
                while True:
                    p = ch[-1] if side else ch[0]
                    nx = [j for j in ends[key(p)] if j not in used]
                    if not nx: break
                    j = nx[0]; used.add(j); a, b = segs[j]
                    q = b if key(a) == key(p) else a
                    if side: ch.append(q)
                    else: ch.insert(0, q)
            if len(ch) > 2:
                C.append(dict(layer=L, kind='LINE 이음', pts=ch, closed=key(ch[0]) == key(ch[-1])))
    for c in C:
        c['len'] = round(plen(c['pts']), 3); c['n'] = len(c['pts'])
    C = [c for c in C if c['len'] >= 20]
    C.sort(key=lambda c: (c['closed'], -c['len']))     # 열린 선 먼저, 긴 순
    C = C[:top]
    xs = [p[0] for c in C for p in c['pts']] or [0]; ys = [p[1] for c in C for p in c['pts']] or [0]
    for k, c in enumerate(C):
        c['i'] = k
        if len(c['pts']) > 30000:
            c['pts'] = decimate(c['pts'], 30000)
    layers = sorted(({'layer': L, 'n': sum(v.values()), 'types': dict(v)} for L, v in lay.items()), key=lambda x: -x['n'])[:200]
    return dict(cands=C, layers=layers, bbox=[min(xs), min(ys), max(xs), max(ys)])


def decimate(P, n):
    if len(P) <= n:
        return [[round(p[0], 3), round(p[1], 3)] for p in P]
    st = (len(P) - 1) / (n - 1)
    return [[round(P[round(k * st)][0], 3), round(P[round(k * st)][1], 3)] for k in range(n)]


def plan_from_pts(P, layer, sta0=0.0, rev=False, xe=True):
    """고른 선 → 측점 좌표표 (꼭짓점마다, 많으면 5m 간격). xe: CAD X = 동(Y)"""
    P = list(reversed(P)) if rev else list(P)
    if not xe:
        P = [(p[1], p[0]) for p in P]
    ch = [0.0]
    for a, b in zip(P, P[1:]):
        ch.append(ch[-1] + math.dist(a, b))
    rows = []
    if len(P) <= 5000:
        rows = [(sta0 + c, p) for c, p in zip(ch, P)]
    else:
        j, s = 0, 0.0
        while s < ch[-1]:
            while ch[j + 1] < s: j += 1
            f = (s - ch[j]) / (ch[j + 1] - ch[j] or 1)
            rows.append((sta0 + s, (P[j][0] + (P[j + 1][0] - P[j][0]) * f, P[j][1] + (P[j + 1][1] - P[j][1]) * f)))
            s += 5
        rows.append((sta0 + ch[-1], P[-1]))
    # 같은 자리 점(길이 0) 빼기
    R2 = [rows[0]] + [r for a, r in zip(rows, rows[1:]) if r[0] - a[0] > 1e-6]
    txt = '\n'.join([f'# STA, X(북), Y(동) — 직접 고른 선 {layer} ({len(R2)}점)'] + [f'{fmt_sta(s)}, {p[1]:.4f}, {p[0]:.4f}' for s, p in R2])
    return dict(mode='pts', plan=txt, layer=layer, length=ch[-1], sta0=sta0, sta1=sta0 + ch[-1], ips=0, copies=1, keys=0,
                notes=[f'직접 고른 중심선({layer}) — 곡선 제원이 없어 {len(R2)}점 좌표표로 넣었습니다'], manual=True)


# ------------------------------------------------------------------ 표준단면도 · 표준지보패턴표
SEC_TITLE = re.compile(r'^(일반|도심)\s*(직선|곡선)\s*(4\.[0-9])\s*m?$')


def pat_norm(t):
    t = re.sub(r'\s+', '', t or '')
    t = re.sub(r'\(.*?\)', '', t)
    return t if PAT_RE.fullmatch(t) else None


def _titles(T):
    out = []
    for lay, x, y, t, r in T:
        m = SEC_TITLE.match(t.strip())
        if m:
            out.append(dict(x=x, y=y, key=f'{m[1]} {m[2]} {m[3]}', zone=m[1], align=m[2], gap=m[3]))
    return out


def _title_of(titles, x, y):
    c = [t for t in titles if t['x'] <= x + 2000 and t['y'] > y and t['y'] - y < 30000 and x - t['x'] < 45000]
    return max(c, key=lambda t: (t['x'], -(t['y'] - y)), default=None)


def _ray_shape(msp, cx, cy, far, layers, skip_small=False, flat_above=None):
    """중심(cx,cy)에서 1°마다 광선 → 레이어 선과 만나는 가장 먼(far)/가까운 점 (FL 기준 m 는 호출한 쪽에서)"""
    from ezdxf import path as EP
    S = []
    for e in msp.query('LINE LWPOLYLINE ARC POLYLINE CIRCLE'):
        if e.dxf.layer not in layers:
            continue
        try:
            pts = list(EP.make_path(e).flattening(2))
        except Exception:
            continue
        a = [(p.x - cx, p.y - cy) for p in pts]
        a = [q for q in a if abs(q[0]) < 8000 and -6500 < q[1] < 7500]
        if len(a) < 2:
            continue
        if skip_small and max(abs(q[0]) for q in a) < (4300 if skip_small is True else skip_small):   # 배수 홈
            continue
        if flat_above is not None:   # 상하반 분할선 등 S.L 아래 FL 위의 수평선은 굴착선이 아님
            a2 = list(zip(a, a[1:]))
            S += [(p, q) for p, q in a2 if not (flat_above < p[1] < -100 and flat_above < q[1] < -100 and abs(q[1] - p[1]) < 0.05 * abs(q[0] - p[0]))]
            continue
        S += list(zip(a, a[1:]))
    out = []
    for k in range(360):
        t = math.radians(k); d = (math.cos(t), math.sin(t)); best = None
        for (ax, ay), (bx, by) in S:
            dx, dy = bx - ax, by - ay
            den = d[0] * dy - d[1] * dx
            if abs(den) < 1e-12: continue
            r = (ax * dy - ay * dx) / den
            v = (ax * d[1] - ay * d[0]) / den
            if r > 1 and -1e-9 <= v <= 1 + 1e-9 and (best is None or (r > best if far else r < best)):
                best = r
        out.append(None if best is None else (d[0] * best, d[1] * best))
    return out


def fill_rays(P, most=24):
    """빈 광선(모서리 틈 등)을 앞뒤 반지름 사이로 채움 — most 개 넘게 비면 None"""
    if sum(1 for p in P if p is None) > most or all(p is None for p in P):
        return None
    n = len(P); r = [None if p is None else math.hypot(*p) for p in P]; out = list(P)
    for k in range(n):
        if P[k] is not None: continue
        a = next(j for j in range(1, n) if P[(k - j) % n] is not None); b = next(j for j in range(1, n) if P[(k + j) % n] is not None)
        rr = (r[(k - a) % n] * b + r[(k + b) % n] * a) / (a + b); t = math.radians(k)
        out[k] = (math.cos(t) * rr, math.sin(t) * rr)
    return out


def _pipes(msp, cx, cy, sl):
    """단면 안 배수관(CS-PIPE-MAJR 원): 맹암거(유공관)·측방배수관 등 — 지시선(LEADER) 끝 글자로 이름, 반대쪽은 좌우 대칭 짝의 이름"""
    # 도면마다 레이어가 다름(CS-PIPE-MAJR / CS-CONC-MAJR) → 지름 120~500mm 원을 배수관으로 (강재 CS-STEL 제외)
    P = [(e.dxf.center.x - cx, e.dxf.center.y - cy, e.dxf.radius) for e in msp.query('CIRCLE') if 60 <= e.dxf.radius <= 250 and 'STEL' not in e.dxf.layer.upper()]
    P = [p for p in P if abs(p[0]) < 6500 and -6500 < p[1] < 0]
    out = []
    for a, b, r in sorted(P, key=lambda p: -p[2]):          # 같은 중심 원은 바깥 것만
        if any(math.hypot(a - o[0], b - o[1]) < 30 for o in out): continue
        out.append([a, b, r, ''])
    LT = _leader_texts(msp, cx, cy)
    for o in out:
        a, b, r = o[:3]
        ld = [l for l in LT if math.hypot(l['at'][0] - a, l['at'][1] - b) < r + 400 and not re.fullmatch(r'[Φφ]\s*\d.*', l['text'])]
        if ld: o[3] = min(ld, key=lambda l: math.hypot(l['at'][0] - a, l['at'][1] - b))['text']
    for o in out:
        if not o[3]:
            m = [x for x in out if x[3] and abs(x[0] + o[0]) < 30 and abs(x[1] - o[1]) < 30 and abs(x[2] - o[2]) < 10]
            o[3] = m[0][3] if m else ('측방배수관' if abs(o[0]) > 4500 else '유공관')
    dia = {}
    for l in _leader_texts(msp, cx, cy):
        m = next((re.search(r'[Φφ]\s*(\d+)', t) for t in [l['text']] + l['sub'] if re.search(r'[Φφ]\s*(\d+)', t)), None)
        if m: dia[l['text']] = int(m[1])
    return [dict(name=o[3], u=round(o[0] / 1000, 4), v=round((o[1] + sl) / 1000, 4), r=round(o[2] / 1000, 4), d=dia.get(o[3])) for o in sorted(out, key=lambda o: o[0])]


def _leader_texts(msp, cx, cy):
    """지시선마다 (화살 끝 점, 가장 가까운 글자) — 글자는 지시선 끝에서 왼쪽/오른쪽으로 놓이므로 글자 상자 가운데까지 거리로 고름"""
    TX = []
    for e in msp.query('TEXT MTEXT'):
        x, y = e.dxf.insert.x - cx, e.dxf.insert.y - cy
        try: t = (e.dxf.text if e.dxftype() == 'TEXT' else e.plain_text()).strip()
        except Exception: continue
        if abs(x) < 12000 and -8000 < y < 8000 and t:
            h = (e.dxf.get('height', 100) if e.dxftype() == 'TEXT' else e.dxf.get('char_height', 100)) or 100
            if e.dxftype() == 'MTEXT': y -= h / 2   # MTEXT 삽입점은 글자 위쪽
            TX.append((x, y, x + len(t) * h * .9, t.split('\n')[0]))
    out = []
    LD = [[(p[0], p[1]) for p in e.vertices] for e in msp.query('LEADER')]
    LD += [poly_pts(e) for e in msp.query('LWPOLYLINE LINE') if 'LEAL' in e.dxf.layer.upper() and len(poly_pts(e)) >= 2]   # 선으로 그린 지시선
    for raw in LD:
        v = [(p[0] - cx, p[1] - cy) for p in raw]
        if len(v) < 2 or abs(v[0][0]) > 7000 or not -6500 < v[0][1] < 1000: continue
        ex, ey = v[-1]
        def dist(t):
            dx = 0 if t[0] <= ex <= t[2] else min(abs(t[0] - ex), abs(t[2] - ex))
            return math.hypot(dx, t[1] - ey)
        c = sorted(TX, key=dist)
        if c and dist(c[0]) < 700:
            sub = [t[3] for t in c[1:4] if abs(t[1] - c[0][1]) < 400 and dist(t) < 900]
            out.append(dict(at=v[0], text=c[0][3], sub=sub))
    return out


def _resample(P, n=28):
    """닫힌 다각형을 둘레 따라 n점으로 (측점마다 점 개수를 같게)"""
    P = list(P) + [P[0]]
    L = [0.0]
    for a, b in zip(P, P[1:]): L.append(L[-1] + math.dist(a, b))
    out, j = [], 0
    for k in range(n):
        s = L[-1] * k / n
        while L[j + 1] < s: j += 1
        f = (s - L[j]) / ((L[j + 1] - L[j]) or 1)
        out.append((P[j][0] + (P[j + 1][0] - P[j][0]) * f, P[j][1] + (P[j + 1][1] - P[j][1]) * f))
    return out


PARTS = [('공동구', '공동구'), ('보조도상', '보조도상 콘크리트'), ('채움', '채움 콘크리트'), ('기초콘크리트', '기초 콘크리트'), ('풍도슬래브', '풍도슬래브')]   # 채움 = 인버트단면의 FL 아래 콘크리트


def _parts(msp, cx, cy, sl, LT):
    """공동구·보조도상 콘크리트: 단면 선(콘크리트·굴착선)으로 면을 만들고 지시선 화살이 가리키는 면을 고름"""
    try:
        from shapely.geometry import LineString, Point
        from shapely.ops import unary_union, polygonize
    except Exception:
        return []
    segs = []
    from ezdxf import path as EP
    for e in msp.query('LINE LWPOLYLINE ARC'):
        L = e.dxf.layer.upper()
        if not ('CONC' in L or 'EXCV' in L or 'LIN2' in L): continue
        if e.dxftype() == 'ARC':
            c = e.dxf.center
            if abs(c.x - cx) > 60000 or abs(c.y - cy) > 60000: continue
            try: raw = [(v.x, v.y) for v in EP.make_path(e).flattening(5)]
            except Exception: continue
        else:
            raw = poly_pts(e)
        P = [(round(p[0] - cx), round(p[1] - cy)) for p in raw]   # mm 단위로 맞춰야 끝점끼리 이어짐
        if getattr(e, 'closed', False): P.append(P[0])
        if not any(abs(x) < 6500 and -4200 < y < -300 for x, y in P): continue
        for a, b in zip(P, P[1:]):
            if math.dist(a, b) > 1: segs.append(LineString([a, b]))
    if not segs: return []
    faces = [f for f in polygonize(unary_union(segs)) if 2e3 < f.area < 4e7]
    out = []
    for key, name in PARTS:
        lds = [l for l in LT if any(key in t.replace(' ', '') for t in [l['text']] + l['sub'][:1])]
        if not lds: continue
        pick = []
        for l in lds:
            for sx in (1, -1):
                pt = Point(l['at'][0] * sx, l['at'][1])
                c = sorted((f for f in faces if f.distance(pt) < 20), key=lambda f: f.area)
                if c and not any(c[0].equals(x) for x in pick): pick.append(c[0])
        if key == '보조도상' and pick:   # 와이어메쉬 선으로 나뉜 위쪽 면까지 FL(바닥)까지 합침
            fl = -sl
            for base in list(pick):
                x0, y0, x1, y1 = base.bounds
                for f in faces:
                    a0, b0, a1, b1 = f.bounds
                    if abs(a0 - x0) < 5 and abs(a1 - x1) < 5 and b0 >= y1 - 5 and b1 <= fl + 5 and not any(f.equals(x) for x in pick): pick.append(f)
            pick = [unary_union(pick)] if len(pick) > 1 else pick
            if pick and pick[0].geom_type != 'Polygon': pick = list(pick[0].geoms)
        size = next((t for l in lds for t in [l['text']] + l['sub'] if re.search(r'\d+\s*[Xx×]\s*\d+|T\s*=\s*\d+', t) and key not in t.replace(' ', '')), '')
        polys = [[[round(x / 1000, 4), round((y + sl) / 1000, 4)] for x, y in _resample(list(f.exterior.coords)[:-1])] for f in pick]
        polys.sort(key=lambda P: sum(p[0] for p in P))
        if polys: out.append(dict(name=name, size=size, polys=polys))
    return out


def one_key(name):
    """장 제목(일반 직선 4.4 …)이 없는 한 장짜리 표준단면도·지보패턴표의 이름"""
    return '경사갱' if re.search(r'경사', name or '') else '표준단면'


def extract_sections(doc, T, log, name=''):
    """표준단면도: 장마다 일반단면·인버트단면 굴착선/내공 (360점, m, FL=0) + 지보패턴별 치수표(T, ts)"""
    msp = doc.modelspace()
    titles = _titles(T)
    single = False
    if not titles:   # 장 제목이 없는 한 장짜리 표준단면도 (경사갱 등) — '표 준 단 면 도' 제목 하나
        t1 = [(x, y) for lay, x, y, t, r in T if re.sub(r'\s+', '', t) == '표준단면도']
        if not t1:
            return None
        single = True
        titles = [dict(x=-1e18, y=1e18, key=one_key(name), zone='', align='', gap='')]
    cen, q = {}, collections.defaultdict(set)
    for e in msp.query('ARC[layer=="CS-CONC-MAJR"]'):
        if not 3500 < e.dxf.radius < 8000: continue
        k = (round(e.dxf.center.x), round(e.dxf.center.y))
        if abs(e.dxf.start_angle) < 0.5 and abs(e.dxf.end_angle - 180) < 0.5:
            cen[k] = min(cen.get(k, 1e9), e.dxf.radius)
        elif single:   # 0~90°·90~180° 두 호로 그린 아치
            q[(k, round(e.dxf.radius))].add((round(e.dxf.start_angle), round(e.dxf.end_angle)))
    for (k, r), a in q.items():
        if {(0, 90), (90, 180)} <= a: cen[k] = min(cen.get(k, 1e9), r)
    els = [(e.dxf.insert.x, e.dxf.insert.y) for e in msp.query('INSERT') if 'ELEV' in e.dxf.name.upper()]
    by = collections.defaultdict(list)
    for (cx, cy), r1 in cen.items():
        t = titles[0] if single else _title_of(titles, cx, cy)
        if t: by[t['key']].append((cx, cy, r1, t))
    out = {}
    for key, L in by.items():
        L.sort()
        t = L[0][3]
        # 지보패턴별 치수표 (이 장)
        hdr = [(x, y) for lay, x, y, tt, r in T if tt.strip() == 'T' and t['x'] - 3000 < x < t['x'] + 34000 and t['y'] - 26000 < y < t['y']]
        tab = {}
        if hdr:
            hx, hy = hdr[0]
            tsx = next((x for lay, x, y, tt, r in T if tt.strip() == 'ts' and abs(y - hy) < 60 and 0 < x - hx < 1500), hx + 360)
            rows = [(x, y, pat_norm(tt)) for lay, x, y, tt, r in T if pat_norm(tt) and abs(x - (hx - 922)) < 400 and y < hy and hy - y < 6000]
            for px, py, pn in rows:
                cells = [(x, num(tt)) for lay, x, y, tt, r in T if abs(y - py) < 60 and num(tt) is not None and hx - 300 < x < tsx + 300]
                Tv = min(cells, key=lambda c: abs(c[0] - hx), default=(0, None))[1]
                tv = min(cells, key=lambda c: abs(c[0] - tsx), default=(0, None))[1]
                if Tv and tv: tab[pn] = [Tv, tv]
        sec = dict(sheet=key, T=tab)
        for (cx, cy, r1, _), kind in zip(L[:2], ('gen', 'inv')):
            sub = min([(abs(x - cx), tt) for lay, x, y, tt, r in T if tt.startswith('(') and ('단면' in tt) and 4000 < y - cy < 9000 and abs(x - cx) < 4500], default=(0, ''))[1]
            fl = [cy - y for x, y in els if abs(x - cx) < 60 and 1500 < cy - y < 3500]
            if not fl:   # EL 기호가 없으면 'FL' 글자 높이
                fl = [cy - y for lay, x, y, tt, r in T if re.match(r'FL\b', tt.strip()) and abs(x - cx) < 6000 and 1500 < cy - y < 6000]
                fl = [min(fl)] if fl else []
            sl = max(fl) if fl else 2300.0
            rl = sorted(set(round(v) for v in fl), reverse=True)
            rlv = (sl - rl[1]) / 1000 if len(rl) > 1 else 0.472
            ex = _ray_shape(msp, cx, cy, True, {'CS-EXCV'}, skip_small=1500 if single else True)
            inn = _ray_shape(msp, cx, cy, False, {'CS-CONC-MAJR'})
            ex, inn = fill_rays(ex, 24 if single else 3), fill_rays(inn, 24 if single else 3)
            if ex is None or inn is None:
                continue
            base = (max(p[1] for p in ex) - max(p[1] for p in inn)) / 1000
            pr = re.findall(r'(P[A-Z]*\s*-\s*\d+(?:\s*-\s*\d+)?)', sub)
            sec[kind] = dict(ex=[[round(p[0] / 1000, 4), round((p[1] + sl) / 1000, 4)] for p in ex],
                             **{'in': [[round(p[0] / 1000, 4), round((p[1] + sl) / 1000, 4)] for p in inn]},
                             base=round(base, 3), sub=sub, sl=round(sl / 1000, 3), rl=round(rlv, 3), r1=r1, pats=[pat_norm(x) for x in pr], pipes=_pipes(msp, cx, cy, sl),
                             parts=_parts(msp, cx, cy, sl, _leader_texts(msp, cx, cy)))
        if single and 'gen' in sec:
            out[key] = dict(sec, genPats=[]); continue
        if 'gen' in sec and sec['T']:
            ps = list(sec['T'])
            g = sec['gen']['pats']
            sec['genPats'] = ps[:ps.index(g[1]) + 1] if len(g) == 2 and g[1] in ps else [p for p in ps if p in g]
            out[key] = sec
    if out:
        log('표준단면도: ' + ', '.join(f"{k}({'일반' if 'gen' in v else ''}{'·인버트' if 'inv' in v else ''} · 치수표 {len(v['T'])}행)" for k, v in out.items()))
    return out or None


SPEC_ROWS = [('RMR', 0), ('Q-System', 9), ('굴착공법', 1), ('굴진장', 2), ('숏크리트', 3), ('길이', 4), ('종방향/횡방향', 5), ('규격/간격', 6), ('콘크리트라이닝', 7), ('보조공법', 8), ('인버트', 10)]


def extract_spec(doc, T, log, name=''):
    """표준지보패턴표: '구 분' 머리 줄의 패턴 칸 × 항목 줄 → {장 이름: {패턴: [10항목]}}"""
    titles = _titles(T)
    key0 = one_key(name)   # 아래 반복문이 name을 다른 뜻으로 씀
    heads = [(x, y) for lay, x, y, t, r in T if re.sub(r'\s+', '', t) == '구분']
    out = collections.defaultdict(dict)
    for hx, hy in heads:
        xr = min([x for x, y in heads if abs(y - hy) < 80 and x > hx + 3000], default=hx + 1e9)   # 같은 줄 다음 표
        cols = sorted((x, pat_norm(t)) for lay, x, y, t, r in T if abs(y - hy) < 80 and hx + 3000 < x < xr and pat_norm(t))
        if not cols:
            continue
        ti = _title_of([dict(tt, y=tt['y'] + (0 if tt['y'] > hy else 0)) for tt in titles], hx, hy) or (min(titles, key=lambda tt: abs(tt['x'] - hx + 15000)) if titles else None)
        key = ti['key'] if ti else key0
        xs = [c[0] for c in cols]
        step = (xs[-1] - xs[0]) / (len(xs) - 1) if len(xs) > 1 else 20000
        bnd = [xs[0] - step / 2] + [(a + b) / 2 for a, b in zip(xs, xs[1:])] + [xs[-1] + step / 2]
        labs = []
        for lay, x, y, t, r in T:
            if hx - 4000 < x < xs[0] - step / 2 and y < hy and hy - y < 32000 and len(t.strip()) > 1:
                tn = re.sub(r'\s+', '', t)
                for name, k in SPEC_ROWS:
                    if tn.startswith(re.sub(r'\s+', '', name)) or (name == '규격/간격' and tn.startswith('강지보재')):
                        labs.append((y, k))
        nxt = min([y for x, y in heads if y < hy - 100 and abs(x - hx) < 3000], default=hy - 32000)
        labs = sorted({(round(y), k) for y, k in labs if y > nxt}, reverse=True)
        if not labs:
            continue
        # 같은 항목 이름이 두 줄(강지보재 + 규격/간격)이면 아래쪽 하나만
        seen, L2 = {}, []
        for y, k in labs:
            if k in seen and abs(seen[k] - y) < 1000: continue
            seen[k] = y; L2.append((y, k))
        L2.sort(reverse=True)
        for ci, (cx, pn) in enumerate(cols):
            row = [''] * 11
            for j, (ly, k) in enumerate(L2):
                up = (L2[j - 1][0] + ly) / 2 if j else ly + 750
                dn = (L2[j + 1][0] + ly) / 2 if j + 1 < len(L2) else ly - 1100
                cell = sorted(((y, x, t.strip()) for lay, x, y, t, r in T if bnd[ci] <= x < bnd[ci + 1] and dn < y <= up and t.strip()), key=lambda c: (-c[0], c[1]))
                row[k] = ' '.join(c[2] for c in cell)
            out[key][pn] = row
    if out:
        log('표준지보패턴표: ' + ', '.join(f'{k} {len(v)}패턴' for k, v in out.items()))
    return dict(out) or None
