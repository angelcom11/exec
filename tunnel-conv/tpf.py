"""터널 설정 파일(.tpf, 머리 'V1.5') 읽기 — 평면 선형(요소 여러 개) + 종단 + 설계 단면

구조(#3HK.tpf 작업구 연결터널 1요소, GTX2-2*.tpf 본선 9요소로 확인, 리틀엔디언):
  0x00 'V1.5' · 0x48 평면 요소 수(int32)
  0x50부터 평면 요소가 이어짐(길이는 종류마다 다름: 직선 68 · 원곡선 80 · 완화곡선 88바이트):
    +0 시작 STA · +8 시작 X(북) · +16 시작 Y(동) · +24 끝 STA · +32 끝 X · +40 끝 Y · +48 시작 방위각(라디안, 북 기준 시계)
    +56 반지름 R(+ 오른쪽으로 굽음, − 왼쪽; 직선은 1.0 근처 값) …  다음 요소는 '시작 STA·X·Y = 앞 요소 끝'으로 찾음
  평면 요소 뒤: 종단 구간 수(int32) + 구간마다 52바이트 [시작 STA, 시작 EL, 끝 STA, 끝 EL, 시작 구배 %, 끝 구배 %, int]
    종단곡선은 포물선: EL(x) = EL0 + g0·x + a·x², a = (EL1 − EL0 − g0·L) / L² (양 끝 EL과 시작 구배를 그대로 맞춤)
  설계 단면: [천단 H, −반폭 W, 아치 시작 높이 S, 0, S, +W] 묶음(상부 아치 반지름 = W, 중심 (0, S)) — 여러 개면 모두
  평면 계산: 요소마다 곡률을 앞 요소 끝 곡률에서 선형으로 바꿈(직선 0, 원곡선 1/R, 완화곡선 그 사이) →
    시작점·방위각에서 적분한 끝점을 파일의 끝점과 대조(closure)
  검산: #3HK 중심선 = TMF 22개 선형중심 X·Y·H (0.03mm 이내)
"""
import math
import struct


def _el_chain(data, d, i32):
    els, o = [], 0x50
    n = i32(0x48)
    while o + 56 <= len(data) and len(els) < max(n, 1) + 2:
        s0, n0, e0, s1, n1, e1, az = (d(o + 8 * k) for k in range(7))
        if not (all(map(math.isfinite, (s0, n0, e0, s1, n1, e1, az))) and s1 > s0 and abs(n0) < 1e8 and abs(e0) < 1e8):
            break
        r = d(o + 56) if o + 64 <= len(data) else 0
        X = d(o + 68) if o + 76 <= len(data) else 0
        els.append(dict(o=o, s0=s0, N0=n0, E0=e0, s1=s1, N1=n1, E1=e1, az=az, R=r if math.isfinite(r) and abs(r) >= 5 else 0.0,
                        X=X if math.isfinite(X) and 0 < X < 5000 else 0.0))
        nxt = None
        for q in range(o + 56, min(len(data) - 24, o + 0x100), 4):
            if abs(d(q) - s1) < 1e-9 and abs(d(q + 8) - n1) < 1e-6 and abs(d(q + 16) - e1) < 1e-6:
                nxt = q
                break
        if nxt is None:
            break
        o = nxt
    return els


def _vertical(data, d, i32, start):
    best = []
    for q in range(start, min(len(data) - 56, start + 0x100), 4):
      for skip in (4, 8):   # 개수 다음에 int 하나가 더 있는 파일(본선)과 없는 파일
        n = i32(q)
        if not (1 <= n <= 2000) or q + skip + 52 * n > len(data):
            continue
        V = []
        for k in range(n):
            b = q + skip + 52 * k
            s0, e0, s1, e1, g0, g1 = (d(b + 8 * j) for j in range(6))
            if not (all(map(math.isfinite, (s0, e0, s1, e1, g0, g1))) and s1 > s0 and abs(e0) < 5000 and abs(e1) < 5000 and abs(g0) < 30):
                V = None
                break
            if V and abs(V[-1]['s1'] - s0) > 1e-6:
                V = None
                break
            V.append(dict(s0=s0, EL0=e0, s1=s1, EL1=e1, g0=g0, g1=g1))
        if V and len(V) > len(best):
            best = V
    return best


def _sections(data, d):
    out, seen = [], set()
    for o in range(0, len(data) - 48, 4):
        H, wl, S, z, S2, wr = (d(o + 8 * k) for k in range(6))
        if not all(map(math.isfinite, (H, wl, S, z, S2, wr))):
            continue
        if 0.5 < wr < 30 and abs(wl + wr) < 1e-6 and z == 0 and abs(S - S2) < 1e-6 and -5 <= S < H < 40 and abs(H - S - wr) < 0.05:
            k = (round(H, 4), round(wr, 4), round(S, 4))
            if k not in seen:
                seen.add(k)
                out.append(dict(W=wr, S=S, H=H, R=H - S))
    return out


def el_at(V, s):
    if not V:
        return None
    if s <= V[0]['s0']:
        v = V[0]
        return v['EL0'] + (s - v['s0']) * v['g0'] / 100
    for v in V:
        if s <= v['s1']:
            L, x = v['s1'] - v['s0'], s - v['s0']
            g = v['g0'] / 100
            a = (v['EL1'] - v['EL0'] - g * L) / (L * L)
            return v['EL0'] + g * x + a * x * x
    v = V[-1]
    L = v['s1'] - v['s0']
    g = v['g0'] / 100
    a = (v['EL1'] - v['EL0'] - g * L) / (L * L)
    return v['EL1'] + (s - v['s1']) * (g + 2 * a * L)


def _sp_x(u, R, X):
    """3차 포물선 y = x³/(6RX): 곡선 길이 u → 횡거 x (뉴턴)"""
    x = u
    for _ in range(30):
        f = x + x ** 5 / (40 * R * R * X * X) - u
        x -= f / (1 + x ** 4 / (8 * R * R * X * X))
    return x


def _prep(e):
    """요소마다 위치 계산 준비 — 파일의 시작·끝점을 그대로 지나게 함"""
    dN, dE = e['N1'] - e['N0'], e['E1'] - e['E0']
    ch, caz = math.hypot(dN, dE), math.atan2(dE, dN)
    if e['kind'] == 'line':
        e['t0'] = caz
    elif e['kind'] == 'arc':   # 반지름 |R|, R>0 오른쪽(시계)으로 굽음 — 시작 접선 = 현 방향 − 중심각/2
        R = e['R']; half = math.asin(min(1, ch / (2 * abs(R))))
        e['t0'] = caz - math.copysign(half, R)
    else:   # 완화곡선(3차 포물선): 들어가면 시작점(TS)에서, 나가면 끝점(ST)에서 거꾸로
        R, X = abs(e['R']), e['X'] or (e['s1'] - e['s0'])
        al = math.atan2(X * X / (6 * R), X)   # 국부 현 각
        sg = 1 if e['R'] > 0 else -1
        if e['dir'] == 'in':
            e['t0'] = caz - sg * al
        else:   # 끝점에서 거꾸로: 진행 반대 방향 접선, 굽는 쪽도 반대
            e['tb'] = (caz + math.pi) + sg * al
            e['t0'] = None
        e['Xp'], e['Ra'], e['sg'] = X, R, sg


def _pos(e, x):
    """요소 시작에서 곡선 길이 x(m) 간 위치(N, E)와 접선 방위각"""
    if e['kind'] == 'line':
        L = e['s1'] - e['s0']
        return e['N0'] + (e['N1'] - e['N0']) * x / L, e['E0'] + (e['E1'] - e['E0']) * x / L, e['t0']
    if e['kind'] == 'arc':
        R = e['R']; th = e['t0'] + x / R   # R 부호대로 돌아감
        c = e['t0'] + math.copysign(math.pi / 2, R)   # 시작점 → 중심 방향
        cN, cE = e['N0'] + abs(R) * math.cos(c), e['E0'] + abs(R) * math.sin(c)
        b = c + math.pi + x / R   # 중심 → 현재점
        return cN + abs(R) * math.cos(b), cE + abs(R) * math.sin(b), th
    R, X, sg = e['Ra'], e['Xp'], e['sg']
    if e['dir'] == 'in':
        u, P0, t = x, (e['N0'], e['E0']), e['t0']
    else:
        u, P0, t = (e['s1'] - e['s0']) - x, (e['N1'], e['E1']), e['tb']
        sg = -sg
    xx = _sp_x(u, R, X); yy = xx ** 3 / (6 * R * X)
    n = t + sg * math.pi / 2
    N = P0[0] + xx * math.cos(t) + yy * math.cos(n)
    E = P0[1] + xx * math.sin(t) + yy * math.sin(n)
    ang = t + sg * math.atan(xx * xx / (2 * R * X))
    return N, E, (ang + math.pi if e['dir'] == 'out' else ang)


def read_tpf(data):
    if not data.startswith(b'V1.') or len(data) < 0xc0:
        raise ValueError("터널 설정 파일(TPF) 머리('V1.x')가 아니거나 너무 짧습니다.")
    d = lambda o: struct.unpack_from('<d', data, o)[0]
    i32 = lambda o: struct.unpack_from('<i', data, o)[0]
    els = _el_chain(data, d, i32)
    if not els:
        raise ValueError('평면 선형 요소를 읽지 못했습니다.')
    V = _vertical(data, d, i32, els[-1]['o'] + 56)
    secs = _sections(data, d)
    # 요소 종류: R 없음 = 직선, 기록 길이 80바이트 = 원곡선, 그 밖(88) = 완화곡선(3차 포물선, +68 = 횡거 X)
    # 완화곡선은 앞이 직선이면 들어감(TS→SC), 아니면 나감(CS→ST). 파일의 방위각 칸(직선 쪽 접선·원곡선은 현 방향)은 대조에만 씀
    prev = 'line'
    for i, e in enumerate(els):
        ln = els[i + 1]['o'] - e['o'] if i + 1 < len(els) else 0
        e['kind'] = 'line' if not e['R'] else 'arc' if ln == 80 else 'spiral'
        e['dir'] = ('in' if prev == 'line' else 'out') if e['kind'] == 'spiral' else ''
        e['k0'] = 0.0 if e['kind'] == 'line' or e['dir'] == 'in' else 1 / e['R']
        e['k1'] = 0.0 if e['kind'] == 'line' or e['dir'] == 'out' else 1 / e['R']
        e['L'] = e['s1'] - e['s0']
        _prep(e)
        prev = e['kind']
    # 검산: 요소 경계에서 앞 요소 끝 접선 = 뒤 요소 시작 접선(꺾임), 완화곡선 곡선 길이 = STA 길이
    brk, slen, clo = 0.0, 0.0, 0.0
    for i, e in enumerate(els):
        N, E, a1 = _pos(e, e['L'])
        clo = max(clo, math.hypot(N - e['N1'], E - e['E1']))
        if e['kind'] == 'spiral':
            slen = max(slen, abs(e['Xp'] + e['Xp'] ** 5 / (40 * e['Ra'] ** 2 * e['Xp'] ** 2) - e['L']))
        if i + 1 < len(els):
            a2 = _pos(els[i + 1], 0)[2]
            brk = max(brk, abs((a2 - a1 + math.pi) % (2 * math.pi) - math.pi))
        e['err'] = 0.0
        e['az'] = _pos(e, 0)[2]
    s_first, s_last = els[0]['s0'], els[-1]['s1']
    nm = data[0x12c:0x13c].split(b'\0')[0] if len(els) == 1 else b''
    name = nm.decode('ascii', 'replace') if nm and all(32 <= c < 127 for c in nm) else ''
    cnt = {k: sum(1 for e in els if e['kind'] == k) for k in ('line', 'arc', 'spiral')}
    return dict(ver=data[:8].split(b'\0')[0].decode('ascii', 'replace'), name=name, s0=s_first, s1=s_last, L=s_last - s_first,
                start=dict(N=els[0]['N0'], E=els[0]['E0'], EL=el_at(V, s_first)),
                end=dict(N=els[-1]['N1'], E=els[-1]['E1'], EL=el_at(V, s_last)),
                az=els[0]['az'], azDeg=math.degrees(els[0]['az']) % 360,
                grade=V[0]['g0'] if V else 0.0, sec=secs[0] if secs else None, secs=secs,
                els=[{k: e.get(k) for k in ('kind', 'dir', 's0', 's1', 'N0', 'E0', 'N1', 'E1', 'R', 'X', 'k0', 'k1')} for e in els],
                prof=V, nEl=len(els), elCnt=cnt, nV=len(V), closure=round(clo, 4),
                kink=round(math.degrees(brk) * 3600, 2), spLen=round(slen, 4),
                vRange=[V[0]['s0'], V[-1]['s1']] if V else None)


def _els(t):
    if '_els' not in t:
        L = []
        for e in t['els']:
            e = dict(e); _prep(e); L.append(e)
        t['_els'] = L
    return t['_els']


def at(t, s):
    """스테이션 s(m)의 중심선 X·Y·계획고"""
    E_ = _els(t)
    e = next((e for e in E_ if s <= e['s1']), E_[-1])
    N, E, _ = _pos(e, s - e['s0'])
    return dict(N=N, E=E, EL=el_at(t['prof'], s))


def sample(t, step=None):
    """중심선 점 [STA, X(북), Y(동), EL, 방위각] — 요소 경계 포함, 2,500점 안팎"""
    step = step or (1.0 if t['L'] <= 600 else max(1.0, t['L'] / 2500))
    out = []
    for e in _els(t):
        Le = e['s1'] - e['s0']
        n = max(1, int(math.ceil(Le / step)))
        if not out:
            out.append([e['s0'], e['N0'], e['E0'], el_at(t['prof'], e['s0']), _pos(e, 0)[2]])
        for j in range(1, n + 1):
            x = Le * j / n
            N, E, a = _pos(e, x)
            out.append([e['s0'] + x, N, E, el_at(t['prof'], e['s0'] + x), a])
    return out


if __name__ == '__main__':
    import json, sys
    t = read_tpf(open(sys.argv[1], 'rb').read())
    print(json.dumps({k: v for k, v in t.items() if k not in ('els', 'prof')}, ensure_ascii=False))
    for e in t['els']:
        print(f"  {e['kind']:6s} {e['dir']:3s} {e['s0']:10.4f}~{e['s1']:10.4f} R {e['R']:8.1f} X {e['X']:.3f}")
    for v in t['prof']:
        print('  V', v)
    print(' pts', len(sample(t)))
