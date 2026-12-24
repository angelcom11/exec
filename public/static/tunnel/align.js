// 터널관리 — 선형 계산 (평면 IP·좌표표, 종단 VIP·종단곡선, DXF 읽기). 의존성 없음.
// 좌표 순서는 측량식: X = 북(N), Y = 동(E). 방위각은 북에서 시계방향.
const D2R = Math.PI / 180, R2D = 180 / Math.PI;

export function parseSta(v) {
  if (v == null) return NaN;
  v = String(v).trim().replace(/^STA\.?\s*/i, '').replace(/,/g, '');
  if (!v) return NaN;
  const m = v.match(/^(-?)(\d+)\s*\+\s*(\d+(?:\.\d+)?)$/);
  if (m) return (m[1] ? -1 : 1) * (+m[2] * 1000 + +m[3]);
  return Number(v);
}
export function fmtSta(s, d = 3) {
  if (!isFinite(s)) return '';
  const neg = s < 0; s = Math.abs(s);
  let k = Math.floor(s / 1000), ms = (s - k * 1000).toFixed(d);
  if (+ms >= 1000) { k++; ms = (0).toFixed(d); }
  const [i, f] = ms.split('.');
  return (neg ? '-' : '') + k + '+' + i.padStart(3, '0') + (f ? '.' + f : '');
}
export function fmtAz(rad) {   // 방위각 → 도°분′초″
  let a = ((rad * R2D) % 360 + 360) % 360, d = Math.floor(a), m = Math.floor((a - d) * 60), s = Math.round(((a - d) * 60 - m) * 60);
  if (s === 60) { s = 0; m++; } if (m === 60) { m = 0; d++; }
  return `${d % 360}°${String(m).padStart(2, '0')}′${String(s).padStart(2, '0')}″`;
}
const num = v => { const n = Number(String(v ?? '').replace(/,/g, '').trim()); return String(v ?? '').trim() === '' ? NaN : n; };
const normA = a => { while (a > Math.PI) a -= 2 * Math.PI; while (a <= -Math.PI) a += 2 * Math.PI; return a; };

// 붙여넣은 표(쉼표·탭, 없으면 공백 구분)를 줄 배열로. #로 시작하는 줄과 숫자가 없는 제목줄은 건너뜀.
export function parseTable(text) {
  return String(text || '').split(/\r?\n/).map(l => l.trim()).filter(l => l && !l.startsWith('#'))
    .map(l => (/[,\t]/.test(l) ? l.split(/\s*[,\t]\s*/) : l.split(/\s+/)).map(c => c.trim()))
    .filter(c => c.some((x, i) => i > 0 && isFinite(parseSta(x))));   // 둘째 칸부터 숫자나 STA가 하나라도 있어야 데이터 줄
}

/* ---------- 평면 선형 ---------- */
// mode 'ip' : [IP이름, X(N), Y(E), R, 완화곡선 X]   — 처음·끝 줄이 BP·EP, 가운데가 IP(원곡선 R, 0이면 꺾임; 완화곡선 X는 3차 포물선의 횡거 길이, 0이면 없음)
// mode 'pts': [STA, X(N), Y(E)]          — 측점 좌표표(STA를 비우면 거리로 계산)
export function buildPlan(mode, rows, sta0 = 0) {
  const errs = [];
  if (mode === 'pts') {
    const P = rows.map(r => ({ s: parseSta(r[0]), N: num(r[1]), E: num(r[2]) })).filter(p => isFinite(p.N) && isFinite(p.E));
    if (P.length < 2) return { errs: ['좌표표에 점이 2개 이상 있어야 합니다.'] };
    if (!isFinite(P[0].s)) P[0].s = sta0;
    for (let i = 1; i < P.length; i++) if (!isFinite(P[i].s)) P[i].s = P[i - 1].s + Math.hypot(P[i].N - P[i - 1].N, P[i].E - P[i - 1].E);
    for (let i = 1; i < P.length; i++) if (!(P[i].s > P[i - 1].s)) errs.push(`${i + 1}번째 점의 STA가 앞 점보다 크지 않습니다.`);
    const els = [];
    for (let i = 1; i < P.length; i++) els.push({ type: 'seg', s0: P[i - 1].s, L: P[i].s - P[i - 1].s, N0: P[i - 1].N, E0: P[i - 1].E, N1: P[i].N, E1: P[i].E });
    return { mode, els, s0: P[0].s, s1: P[P.length - 1].s, ips: [], key: P.map((p, i) => ({ s: p.s, name: i === 0 ? 'BP' : i === P.length - 1 ? 'EP' : '' })), errs };
  }
  const IP = rows.map((r, i) => ({ name: r[0] || (i ? 'IP' + i : 'BP'), N: num(r[1]), E: num(r[2]), R: Math.abs(num(r[3])) || 0, X: Math.abs(num(r[4])) || 0 })).filter(p => isFinite(p.N) && isFinite(p.E));
  if (IP.length < 2) return { errs: ['IP 제원표에 BP·EP를 포함해 2줄 이상 있어야 합니다.'] };
  const n = IP.length, az = [], len = [];
  for (let i = 0; i < n - 1; i++) { az.push(Math.atan2(IP[i + 1].E - IP[i].E, IP[i + 1].N - IP[i].N)); len.push(Math.hypot(IP[i + 1].E - IP[i].E, IP[i + 1].N - IP[i].N)); }
  const T = new Array(n).fill(0), I = new Array(n).fill(0), C = new Array(n).fill(null);
  for (let i = 1; i < n - 1; i++) {
    const p = IP[i]; I[i] = normA(az[i] - az[i - 1]); const aI = Math.abs(I[i]);
    if (!p.R) continue;
    if (p.X && p.X >= 2 * p.R) { errs.push(`${p.name}: 완화곡선 X(${p.X})가 2R보다 깁니다.`); p.X = 0; }
    // 3차 포물선 완화곡선(철도): y = x³/(6RX). 끝 접선각 τ = atan(X/2R), 이정량 F, 접선 쪽 q
    const tau = p.X ? Math.atan(p.X / (2 * p.R)) : 0, Y = p.X ? p.X * p.X / (6 * p.R) : 0;
    const F = Y - p.R * (1 - Math.cos(tau)), q = p.X - p.R * Math.sin(tau);
    if (aI - 2 * tau < -1e-12) errs.push(`${p.name}: 교각(${(aI * R2D).toFixed(3)}°)이 두 완화곡선 각(${(2 * tau * R2D).toFixed(3)}°)보다 작습니다 — X를 줄여 주세요.`);
    T[i] = (p.R + F) * Math.tan(aI / 2) + q;
    C[i] = { tau, F, q, Ls: p.X ? parabLen(p.R, p.X, p.X) : 0, Lc: p.R * Math.max(0, aI - 2 * tau) };
  }
  for (let i = 0; i < n - 1; i++) if (T[i] + T[i + 1] > len[i] + 1e-6) errs.push(`${IP[i].name}~${IP[i + 1].name} 사이(${len[i].toFixed(1)}m)가 두 접선장 합(${(T[i] + T[i + 1]).toFixed(1)}m)보다 짧습니다 — R(또는 완화곡선)을 줄여 주세요.`);
  const els = [], ips = [], key = [{ s: sta0, name: IP[0].name }];
  let PN = IP[0].N, PE = IP[0].E, s = sta0;
  const line = (N1, E1, a) => { const L = Math.hypot(N1 - PN, E1 - PE); if (L > 1e-9) els.push({ type: 'line', s0: s, L, N0: PN, E0: PE, az0: a }); s += L; PN = N1; PE = E1; };
  for (let i = 1; i < n - 1; i++) {
    const p = IP[i], a0 = az[i - 1], a1 = az[i], dir = Math.sign(I[i]) || 1;
    const spN = p.N - T[i] * Math.cos(a0), spE = p.E - T[i] * Math.sin(a0);
    line(spN, spE, a0);
    const sp = s, c = C[i];
    if (!c) { ips.push({ name: p.name, N: p.N, E: p.E, I: I[i], R: 0, X: 0, T: 0, CL: 0, Ls: 0, Lc: 0, sp: s, pc: s, cp: s, ps: s }); key.push({ s, name: p.name }); continue; }
    if (c.Ls) {   // 들어가는 완화곡선
      els.push({ type: 'tr', s0: s, L: c.Ls, N0: PN, E0: PE, az0: a0, R: p.R, X: p.X, dir, name: p.name });
      s += c.Ls; const y = p.X * p.X / (6 * p.R); PN += p.X * Math.cos(a0) + dir * y * Math.cos(a0 + Math.PI / 2); PE += p.X * Math.sin(a0) + dir * y * Math.sin(a0 + Math.PI / 2);
    }
    const pc = s;
    if (c.Lc > 1e-9) els.push({ type: 'arc', s0: s, L: c.Lc, N0: PN, E0: PE, az0: a0 + dir * c.tau, R: p.R, dir, name: p.name });
    s += c.Lc;
    const cp = s, psN = p.N + T[i] * Math.cos(a1), psE = p.E + T[i] * Math.sin(a1);
    if (c.Ls) { els.push({ type: 'tr', out: true, s0: s, L: c.Ls, N1: psN, E1: psE, az1: a1, R: p.R, X: p.X, dir, name: p.name }); s += c.Ls; }
    PN = psN; PE = psE;
    ips.push({ name: p.name, N: p.N, E: p.E, I: I[i], R: p.R, X: p.X, T: T[i], CL: c.Lc + 2 * c.Ls, Ls: c.Ls, Lc: c.Lc, sp, pc, cp, ps: s, bc: sp, ec: s });
    if (c.Ls) key.push({ s: sp, name: 'SP ' + p.name }, { s: pc, name: 'PC ' + p.name }, { s: cp, name: 'CP ' + p.name }, { s, name: 'PS ' + p.name });
    else key.push({ s: pc, name: 'BC ' + p.name }, { s, name: 'EC ' + p.name });
  }
  line(IP[n - 1].N, IP[n - 1].E, az[n - 2]);
  key.push({ s, name: IP[n - 1].name });
  return { mode, els, s0: sta0, s1: s, ips, key, errs };
}
// 3차 포물선 y = x³/(6RX)의 0~x 곡선 길이 (Simpson 64칸)
export function parabLen(R, X, x) {
  const f = t => Math.sqrt(1 + (t * t / (2 * R * X)) ** 2), m = 64, h = x / m; let a = f(0) + f(x);
  for (let k = 1; k < m; k++) a += (k % 2 ? 4 : 2) * f(k * h);
  return a * h / 3;
}
function parabX(R, X, sLen) {   // 곡선 길이 → x (뉴턴)
  let x = sLen;
  for (let k = 0; k < 8; k++) { const d = parabLen(R, X, x) - sLen; x -= d / Math.sqrt(1 + (x * x / (2 * R * X)) ** 2); if (Math.abs(d) < 1e-10) break; }
  return x;
}
export function planAt(plan, s) {
  const els = plan.els; let e = els[0];
  for (const x of els) { if (s >= x.s0 - 1e-9) e = x; else break; }
  const ds = s - e.s0;
  if (e.type === 'seg') { const f = e.L ? ds / e.L : 0, az = Math.atan2(e.E1 - e.E0, e.N1 - e.N0); return { N: e.N0 + (e.N1 - e.N0) * f, E: e.E0 + (e.E1 - e.E0) * f, az, R: 0 }; }
  if (e.type === 'line') return { N: e.N0 + ds * Math.cos(e.az0), E: e.E0 + ds * Math.sin(e.az0), az: e.az0, R: 0 };
  if (e.type === 'tr') {
    const l = e.out ? Math.max(0, e.L - ds) : Math.min(e.L, Math.max(0, ds)), x = parabX(e.R, e.X, l), y = x ** 3 / (6 * e.R * e.X), th = Math.atan(x * x / (2 * e.R * e.X));
    const a = e.out ? e.az1 : e.az0, sg = e.out ? -1 : 1, bN = e.out ? e.N1 : e.N0, bE = e.out ? e.E1 : e.E0;
    const rr = x > 1e-9 ? 2 * e.R * e.X / x : Infinity;   // 곡률반지름(근사 표시용)
    return { N: bN + sg * x * Math.cos(a) + e.dir * y * Math.cos(a + Math.PI / 2), E: bE + sg * x * Math.sin(a) + e.dir * y * Math.sin(a + Math.PI / 2), az: a + sg * e.dir * th, R: e.R, dir: e.dir, name: e.name, tr: true, rr };
  }
  const ph = ds / e.R, ch = 2 * e.R * Math.sin(ph / 2), a = e.az0 + e.dir * ph / 2;
  return { N: e.N0 + ch * Math.cos(a), E: e.E0 + ch * Math.sin(a), az: e.az0 + e.dir * ph, R: e.R, dir: e.dir, name: e.name };
}

/* ---------- 종단 선형 ---------- */
// [STA, EL(계획고), L(종단곡선 길이, 0=꺾임), GL(지반고, 선택)] — EL을 비우고 GL만 쓴 줄은 지반고 표로만 씀
export function buildProfile(rows) {
  const all = rows.map(r => ({ s: parseSta(r[0]), EL: num(r[1]), L: Math.abs(num(r[2])) || 0, GL: num(r[3]) })).filter(v => isFinite(v.s)).sort((a, b) => a.s - b.s);
  const V = all.filter(v => isFinite(v.EL)), G = all.filter(v => isFinite(v.GL));   // EL 없이 GL만 있는 줄 = 지반고 표
  const errs = [];
  if (V.length < 2) return { errs: ['종단 표에 점이 2개 이상 있어야 합니다.'] };
  const g = []; for (let i = 0; i < V.length - 1; i++) g.push((V[i + 1].EL - V[i].EL) / (V[i + 1].s - V[i].s));
  V[0].L = 0; V[V.length - 1].L = 0;
  for (let i = 1; i < V.length - 1; i++) {
    const h = V[i].L / 2;
    if (V[i].s - h < V[i - 1].s + V[i - 1].L / 2 - 1e-6 || V[i].s + h > V[i + 1].s - V[i + 1].L / 2 + 1e-6) errs.push(`${fmtSta(V[i].s, 0)}의 종단곡선 L=${V[i].L}m가 옆 VIP의 곡선과 겹칩니다.`);
  }
  return { V, g, errs, G };
}
export function profAt(pr, s) {
  const { V, g } = pr, n = V.length;
  for (let i = 1; i < n - 1; i++) {
    const v = V[i], b = v.s - v.L / 2;
    if (v.L && s >= b && s <= v.s + v.L / 2) { const x = s - b; return { EL: v.EL - g[i - 1] * v.L / 2 + g[i - 1] * x + (g[i] - g[i - 1]) / (2 * v.L) * x * x, gr: g[i - 1] + (g[i] - g[i - 1]) * x / v.L, vc: true }; }
  }
  let i = 0; while (i < n - 2 && s > V[i + 1].s) i++;
  return { EL: V[i].EL + g[i] * (s - V[i].s), gr: g[i], vc: false };
}
export function glAt(pr, s) {
  const G = pr.G; if (!G.length) return NaN; if (G.length === 1) return G[0].GL;
  let lo = 0, hi = G.length - 2; while (lo < hi) { const m = (lo + hi + 1) >> 1; if (G[m].s <= s) lo = m; else hi = m - 1; }
  const i = lo; return G[i].GL + (G[i + 1].GL - G[i].GL) * (s - G[i].s) / (G[i + 1].s - G[i].s);
}
// 지보패턴 구간 [시작 STA, 끝 STA, 패턴]
export function parsePatterns(rows) {
  return rows.map(r => ({ a: parseSta(r[0]), b: parseSta(r[1]), p: String(r[2] || '').trim(), extra: r.slice(3).map(v => String(v ?? '').trim()) })).filter(x => isFinite(x.a) && isFinite(x.b) && x.p).map(x => x.a > x.b ? { ...x, a: x.b, b: x.a } : x).sort((x, y) => x.a - y.a);
}
export function patAt(P, s) { let lo = 0, hi = P.length - 1; while (lo <= hi) { const m = (lo + hi) >> 1; if (s < P[m].a) hi = m - 1; else if (s > P[m].b) lo = m + 1; else return P[m]; } return null; }

/* ---------- 단면 ---------- */
// 터널 바닥(EL) 기준 [가로 u, 세로 v] 닫힌 모양
export function sectionShape(kind, W, H, n = 36) {
  const P = [], r = W / 2;
  if (kind === 'box') return [[-r, 0], [r, 0], [r, H], [-r, H]];
  if (kind === 'circle') { for (let k = 0; k < n; k++) { const a = -Math.PI / 2 + 2 * Math.PI * k / n; P.push([r * Math.cos(a), r + r * Math.sin(a)]); } return P; }
  const hw = Math.max(0, H - r);   // 마제형: 벽 + 반원 아치
  P.push([-r, 0], [r, 0]);
  for (let k = 0; k <= n / 2; k++) { const a = Math.PI * k / (n / 2); P.push([r * Math.cos(a), hw + r * Math.sin(a)]); }
  return P;
}

/* ---------- DXF ---------- */
// ASCII DXF의 LWPOLYLINE · POLYLINE/VERTEX · LINE을 레이어별 선으로 읽음 (x = CAD X, y = CAD Y)
export function parseDxf(text) {
  const L = String(text).split(/\r?\n/), out = [];
  let i = 0, inEnt = false, cur = null, poly = null;
  const pair = () => { const c = +L[i]; const v = (L[i + 1] ?? '').trim(); i += 2; return [c, v]; };
  const flush = () => { if (cur && cur.pts.length >= 2) out.push(cur); cur = null; };
  while (i < L.length - 1) {
    const [c, v] = pair();
    if (c === 2 && v === 'ENTITIES') { inEnt = true; continue; }
    if (!inEnt) continue;
    if (c === 0) {
      if (v === 'ENDSEC') { flush(); if (poly) { out.push(poly); poly = null; } inEnt = false; continue; }
      if (v === 'VERTEX' && poly) { cur = { vtx: true }; continue; }
      if (v === 'SEQEND' && poly) { if (poly.pts.length >= 2) out.push(poly); poly = null; cur = null; continue; }
      flush();
      if (v === 'LWPOLYLINE') cur = { kind: v, layer: '0', pts: [], closed: false };
      else if (v === 'LINE') cur = { kind: v, layer: '0', pts: [[NaN, NaN], [NaN, NaN]] };
      else if (v === 'POLYLINE') { poly = { kind: v, layer: '0', pts: [], closed: false }; cur = { head: true }; }
      else cur = null;
      continue;
    }
    if (!cur) continue;
    if (cur.head) { if (c === 8) poly.layer = v; if (c === 70) poly.closed = !!(+v & 1); continue; }
    if (cur.vtx) { if (c === 10) poly.pts.push([+v, NaN]); if (c === 20) poly.pts[poly.pts.length - 1][1] = +v; continue; }
    if (c === 8) cur.layer = v;
    if (cur.kind === 'LWPOLYLINE') { if (c === 70) cur.closed = !!(+v & 1); if (c === 10) cur.pts.push([+v, NaN]); if (c === 20 && cur.pts.length) cur.pts[cur.pts.length - 1][1] = +v; }
    if (cur.kind === 'LINE') { if (c === 10) cur.pts[0][0] = +v; if (c === 20) cur.pts[0][1] = +v; if (c === 11) cur.pts[1][0] = +v; if (c === 21) cur.pts[1][1] = +v; }
  }
  flush();
  const ok = out.filter(e => e.pts.every(p => isFinite(p[0]) && isFinite(p[1])));
  // 같은 레이어의 LINE은 끝점끼리 이어 붙여 하나의 선으로
  const lines = ok.filter(e => e.kind === 'LINE'), rest = ok.filter(e => e.kind !== 'LINE');
  const byL = {}; lines.forEach(e => (byL[e.layer] = byL[e.layer] || []).push(e.pts));
  for (const [layer, segs] of Object.entries(byL)) {
    const left = segs.slice(); const eq = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-3;
    while (left.length) { let ch = left.shift().slice(), grew = true;
      while (grew) { grew = false; for (let k = 0; k < left.length; k++) { const s = left[k];
        if (eq(ch[ch.length - 1], s[0])) ch.push(s[1]); else if (eq(ch[ch.length - 1], s[1])) ch.push(s[0]); else if (eq(ch[0], s[1])) ch.unshift(s[0]); else if (eq(ch[0], s[0])) ch.unshift(s[1]); else continue;
        left.splice(k, 1); grew = true; break; } }
      rest.push({ kind: 'LINE', layer, pts: ch, closed: false }); }
  }
  rest.forEach(e => { e.len = 0; for (let k = 1; k < e.pts.length; k++) e.len += Math.hypot(e.pts[k][0] - e.pts[k - 1][0], e.pts[k][1] - e.pts[k - 1][1]); });
  return rest.sort((a, b) => b.len - a.len);
}
// CAD 좌표 선 → 좌표표 줄 [STA, X(N), Y(E)]
export function dxfToRows(ent, sta0 = 0, rev = false, cadXisE = true) {
  const pts = rev ? ent.pts.slice().reverse() : ent.pts;
  let s = sta0; return pts.map((p, k) => { if (k) s += Math.hypot(p[0] - pts[k - 1][0], p[1] - pts[k - 1][1]);
    const N = cadXisE ? p[1] : p[0], E = cadXisE ? p[0] : p[1]; return [fmtSta(s), N.toFixed(3), E.toFixed(3)]; });
}
export function writeDxf(polys) {   // polys: [{layer, pts:[[cadX,cadY]], closed}] → R12 ASCII DXF
  const o = ['0', 'SECTION', '2', 'ENTITIES'];
  for (const p of polys) {
    o.push('0', 'POLYLINE', '8', p.layer, '66', '1', '10', '0', '20', '0', '30', '0', '70', p.closed ? '1' : '0');
    for (const [x, y] of p.pts) o.push('0', 'VERTEX', '8', p.layer, '10', x.toFixed(4), '20', y.toFixed(4), '30', '0');
    o.push('0', 'SEQEND', '8', p.layer);
  }
  o.push('0', 'ENDSEC', '0', 'EOF');
  return o.join('\r\n') + '\r\n';
}

/* ---------- 가상 샘플 (GTX 대심도 터널 2.2km) ---------- */
export const SAMPLE = {
  name: '가상 샘플 · 대심도 터널 본선 (약 2.2km)',
  sta0: '10+000', mode: 'ip',
  plan: `# IP, X(북), Y(동), R(원곡선 반지름 m)
BP, 546000.000, 195000.000, 0
IP1, 546350.000, 195600.000, 1200
IP2, 546300.000, 196400.000, 1000
EP, 546700.000, 197100.000, 0`,
  prof: `# STA, EL(계획고·터널 바닥), L(종단곡선 길이), GL(지반고)
10+000, 5.000, 0, 45.0
10+600, -8.000, 300, 52.0
11+500, -2.000, 400, 38.0
12+300, -12.000, 0, 41.0`,
  acc: `# 이름, STA, 종류(수직구/환기구/횡갱), 지름 m
작업구 #3, 10+450, 수직구, 14
환기구 #10, 11+300, 환기구, 10
작업구 #5, 11+900, 수직구, 14`,
  dig: `# 굴착 완료 구간: 시작 STA, 끝 STA, 이름
10+300, 10+450, 작업구 #3 시점부
10+450, 10+780, 작업구 #3 종점부`,
  sec: { kind: 'horse', W: 11.6, H: 9.0 },
};
export { D2R, R2D };
