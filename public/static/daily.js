/* 작업일보 · 도급금액
   - 기성금액 = 도급금액 단가 묶음의 m당 단가 × 작업내용 입력의 시공 굴진량 (시공 TYPE → 단가 묶음)
   - 투입금액 = 투입 단가(일대 · 월대 ÷ 일수 · 금액 직접 · 식대) × 그날 수량
   - 금액 정보라 전체·공사·현장 관리자만 봅니다 (서버도 같은 권한으로 막음)
   app.html의 전역(S, dayCalc, staMap, dirTitle, esc, GTX, xlsxFromHtml …)을 함께 씁니다. */
(function () {
  const WK = [['exc', '굴착'], ['muck', '버력처리'], ['steel', '강지보'], ['sc', 'S/C'], ['rb', 'R/B']];
  const CATS = [['eq', '장비', '장\n비'], ['lab', '노무비', '노\n무\n비'], ['mat', '자재비', '자\n재\n비'], ['exp', '경비', '경\n비']];
  const MODES = { day: '일대 (1일 단가)', month: '월대 (월 금액 ÷ 일수)', lump: '금액 직접 입력', meal: '식대 (장비+노무 인원 자동)' };
  const MODES_LAB = { ...MODES, day: '일급 (1일 단가)', month: '월급 (월 금액 ÷ 일수)' };   // 노무비는 월급 · 일급
  const modesOf = cat => cat === 'lab' ? MODES_LAB : MODES;
  // 같은 구분 안에서 위·아래로 옮기기 (이름이 같은 항목은 붙어 있어야 한 칸으로 묶임)
  // 이름이 ‘기본(세부)’이고 규격이 비어 있으면 이름 = 기본, 규격 = 세부 → 같은 이름끼리 한 칸으로 묶이도록 붙여 둠
  function normItems(C) {
    const before = JSON.stringify(C.items);
    C.items.forEach(it => { const m = !it.spec && String(it.name).match(/^(.+?)\s*\((.+)\)\s*$/); if (m) { it.name = m[1].trim(); it.spec = m[2].trim().slice(0, 30); } });
    const out = [], used = new Set();
    C.items.forEach(it => { if (used.has(it)) return; C.items.forEach(x => { if (!used.has(x) && x.cat === it.cat && x.name.trim() === it.name.trim()) { out.push(x); used.add(x); } }); });
    C.items = out; return JSON.stringify(out) !== before;
  }
  // 끌어서 옮기기: list = it(투입 항목, 같은 구분 안) · etc(보조공법 및 기타) · grp(단가 묶음)
  function dragMove(list, srcId, dstId, after) {
    const L = list === 'it' ? DR.C.items : list === 'etc' ? DR.C.etc : DR.C.groups;
    const si = L.findIndex(x => x.id === srcId); let di = L.findIndex(x => x.id === dstId);
    if (si < 0 || di < 0 || si === di) return false;
    if (list === 'it' && L[si].cat !== L[di].cat) return false;
    const [x] = L.splice(si, 1); di = L.findIndex(y => y.id === dstId); L.splice(after ? di + 1 : di, 0, x); return true;
  }
  let DRAG = null;
  document.addEventListener('dragstart', e => { const h = e.target.closest && e.target.closest('[data-dh]'); if (!h) return;
    const [list, id, cat] = h.dataset.dh.split('|'); DRAG = { list, id, cat }; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', id);
    h.closest('tr').classList.add('dragging'); });
  const dropRow = e => { if (!DRAG) return null; const tr = e.target.closest && e.target.closest('tr[data-dl]'); if (!tr) return null;
    const [list, id, cat] = tr.dataset.dl.split('|'); return list === DRAG.list && (list !== 'it' || cat === DRAG.cat) ? { tr, id } : null; };
  document.addEventListener('dragover', e => { const d = dropRow(e); document.querySelectorAll('tr.drop-b,tr.drop-a').forEach(x => x.classList.remove('drop-b', 'drop-a')); if (!d) return;
    e.preventDefault(); const r = d.tr.getBoundingClientRect(); d.tr.classList.add(e.clientY > r.top + r.height / 2 ? 'drop-a' : 'drop-b'); });
  document.addEventListener('drop', e => { const d = dropRow(e); if (!d) return; e.preventDefault();
    const r = d.tr.getBoundingClientRect(), after = e.clientY > r.top + r.height / 2, inDaily = !!d.tr.closest('#drSheet');
    if (dragMove(DRAG.list, DRAG.id, d.id, after)) { saveContract(); inDaily ? renderDaily() : renderPrice(); } DRAG = null; });
  document.addEventListener('dragend', () => { DRAG = null; document.querySelectorAll('tr.dragging,tr.drop-b,tr.drop-a').forEach(x => x.classList.remove('dragging', 'drop-b', 'drop-a')); });
  const DH = (list, id, cat = '') => `<span class="dh noprint" draggable="true" data-dh="${list}|${id}|${cat}" title="끌어서 위치 옮기기 (같은 분류 안)">⠿</span>`;
  function moveItem(id, dir) {
    const L = DR.C.items, i = L.findIndex(x => x.id === id); if (i < 0) return false;
    let j = i + dir; while (j >= 0 && j < L.length && L[j].cat !== L[i].cat) j += dir;
    if (j < 0 || j >= L.length) return false;
    [L[i], L[j]] = [L[j], L[i]]; return true;
  }
  const SD = ['u', 'l', 'f'], SDN = { u: '상반', l: '하반', f: '전단면' }, SDN2 = { u: '상 부', l: '하 부', f: '전단면' };
  const DESC0 = '측량, 굴착, 발파, 버력처리및운반, S/C, R/B';
  const uid = () => Math.random().toString(36).slice(2, 10);
  const nv = v => (v === '' || v == null || isNaN(+v)) ? null : +v;
  const W = v => (v == null || v === '' || Math.round(v) === 0) ? '' : Math.round(v).toLocaleString('ko-KR');   // 원 (0은 빈칸)
  const Wz = v => v == null || v === '' ? '' : Math.round(v).toLocaleString('ko-KR');
  const Q = (v, d = 1) => (v == null || v === '' || Math.abs(v) < 1e-9) ? '' : (+v).toLocaleString('ko-KR', { minimumFractionDigits: d, maximumFractionDigits: d });
  const Qn = v => (v == null || v === '' || Math.abs(v) < 1e-9) ? '' : (+v).toLocaleString('ko-KR', { maximumFractionDigits: 3 });
  const PC = v => (v == null || !isFinite(v)) ? '' : (v * 100).toFixed(1) + '%';
  const P = s => { const t = String(s ?? '').replace(/[,\s원]/g, ''); return t === '' ? null : (isNaN(+t) ? null : +t); };
  const staTx = v => { if (v == null || !isFinite(v)) return '-'; const km = Math.floor(v / 1000), m = v - km * 1000; return `${km}+${m.toFixed(2).padStart(6, '0')}`; };

  const DR = window.DR = { loaded: false, C: null, R: {}, date: null, cyc: {} };   // cyc: 방향|날짜 → 사이클 타임 발파 스티커 수
  function defContract() {
    const it = (cat, name, mode, extra = {}) => ({ id: uid(), cat, name, spec: '', mode, price: null, days: mode === 'month' ? (cat === 'lab' ? 25 : 26) : 26, qty: null, memo: '', ...extra });
    return {
      rates: { ind: 7.2, hq: 6.5 }, siteDaily: 0, base: { gi: 0, tu: 0 }, design: {}, groups: [], typeDesc: {},
      etc: [['선진수평보링', 'm'], ['훠폴링 설치', '개'], ['강관다단', 'm'], ['TSP탐사', '회'], ['사토처리(암매각)', 'm³'], ['부대공', '일']].map(([name, unit]) => ({ id: uid(), name, unit, price: null })),
      items: [
        ...['J/D 2B', '페이로더', '차징카', '숏크리트머신', '콤프레셔', '백호'].map(n => it('eq', n, 'month')),
        ...['화약주임', '반장', '조장', '터널기공', '터널공'].map(n => it('lab', n, 'month')),
        it('mat', '유류', 'day', { spec: '경유' }), it('mat', '유류', 'day', { spec: '휘발유' }),   // 이름이 같으면 한 칸으로 묶임
        ...['골재', '부순모래', '급결재', '화약'].map(n => it('mat', n, n === '화약' ? 'lump' : 'day')),
        it('exp', '전기세', 'month', { days: 30, qty: 1 }), it('exp', '근로자 식대', 'meal'), it('exp', '4대보험료', 'month', { qty: 1 }),
      ],
    };
  }
  const dayPrice = it => it.mode === 'month' ? (nv(it.price) || 0) / (nv(it.days) || 26) : (nv(it.price) || 0);
  const canQty = it => it.mode === 'day' || it.mode === 'month';
  const carries = it => canQty(it) && it.cat !== 'mat';   // 장비·노무·경비 수량은 전날 그대로 이어받음

  /* ---------- 불러오기 · 저장 ---------- */
  async function load(force) {
    if (DR.loaded && !force) return;
    const r = await GTX.api('GET', '/api/daily/all');
    DR.C = r.contract || defContract(); DR.R = r.reports || {}; DR.loaded = true; DR.fresh = !r.contract;
    if (r.contract && normItems(DR.C)) saveContract();   // ‘신호수(장비)’ → 신호수 / 장비 로 나누고 같은 이름끼리 붙임
  }
  let cT = null, rT = {};
  // 단가 묶음 TYPE 이름을 작업내용 입력 목록(S.ptypes)에 바로 반영 (서버도 다음 불러오기부터 같은 목록을 줌)
  function syncPtypes() { const seen = new Set(); S.ptypes = DR.C.groups.map(g => ({ key: gKey(g), sp: String(gF(g).sp || '').trim() })).filter(x => x.key && !seen.has(x.key) && seen.add(x.key)); }
  function saveContract() {
    clearTimeout(cT); setSaveState('저장 중…');
    cT = setTimeout(async () => {
      try { const r = await GTX.api('PUT', '/api/daily/contract', { contract: DR.C }); DR.fresh = false; const pk0 = JSON.stringify(S.ptypes || []); syncPtypes(); if (JSON.stringify(S.ptypes) !== pk0 && typeof renderUnits === 'function') renderUnits();   // 단가 묶음 TYPE이 바뀌면 단위수량 표 줄도
        setSaveState('✅ 도급금액 저장됨 ' + new Date().toLocaleTimeString('ko-KR')); }
      catch (e) { setSaveState('⚠️ 도급금액 저장 실패 — ' + e.message, true); }
    }, 500);
  }
  function saveReport(date) {
    clearTimeout(rT[date]); setSaveState('저장 중…');
    rT[date] = setTimeout(async () => {
      try { await GTX.api('PUT', '/api/daily/report', { date, data: DR.R[date] || null }); setSaveState('✅ 작업일보 저장됨 ' + new Date().toLocaleTimeString('ko-KR')); }
      catch (e) { setSaveState('⚠️ 작업일보 저장 실패 — ' + e.message, true); }
    }, 400);
  }

  /* ---------- 계산 ---------- */
  const dirsOn = () => Object.keys(DIRS).filter(k => S.dirs[k] && S.dirs[k].enabled);
  // 단가 묶음 한 줄 = 지보 패턴 · 단면 · 발파 패턴 · 굴진방향 · 구분 · 선형 TYPE → TYPE 이름은 '_'로 이어 붙임 (예: PD-4-1_도심/곡선_B_일방향_본선-1_TYPE-2)
  const GF = [['sp', '지보 패턴'], ['sec', '단면'], ['bp', '발파 패턴'], ['dir', '굴진방향'], ['kind', '구분'], ['line', '선형 TYPE']];
  const gF = g => (g.f = g.f || {});
  const gKey = g => GF.map(([f]) => String(gF(g)[f] || '').trim()).filter(Boolean).join('_');
  const groupOf = t => { t = String(t || '').trim(); if (!t) return null; const G = DR.C.groups;
    return G.find(g => gKey(g) === t) || G.find(g => (g.types || []).some(x => x.trim() === t)) || G.find(g => String(gF(g).sp || '').trim() === t) || null; };
  const descOf = t => { const C = DR.C, g = groupOf(t); return C.typeDesc[t] || (g && C.typeDesc[gKey(g)]) || ''; };
  const prevRepDate = d => Object.keys(DR.R).filter(x => x < d).sort().pop();
  // 저장 안 된 날: 전날 작업일보의 장비·노무·경비 수량을 이어받은 미리보기
  function carryReport(d) {
    const pd = prevRepDate(d), pr = pd ? DR.R[pd] : null, q = {};
    DR.C.items.forEach(it => { if (!carries(it)) return; const v = pr && pr.q[it.id] != null ? pr.q[it.id] : nv(it.qty); if (v) q[it.id] = v; });   // 전날 수량, 전날에 없던 항목은 투입 단가의 수량
    const tm = {};
    return { weather: pr ? pr.weather : '', tm, note: '', note2: '', ex1: '', ex2: '', bl: {}, etc: {}, q, amt: {}, site: null };
  }
  const repOf = d => DR.R[d] || carryReport(d);
  // 명일 작업 STA 시작 = 그 날까지 마지막 STA (기록이 없으면 방향 설정의 시작 STA)
  function staLast(k, sd, d) {
    const m = staMap(k), ds = Object.keys(m).filter(x => x <= d).sort(), x = ds[ds.length - 1], s2 = sd === 'f' ? 'u' : sd;
    if (x) return m[x][s2][1];
    const v = nv((S.dirs[k].staStart || {})[s2]); return v;
  }
  async function loadCycle(dates) {   // 사이클 타임의 발파 스티커 수 → 금일 작업 발파 횟수
    const jobs = [];
    dates.forEach(d => dirsOn().forEach(k => { const key = `${k}|${d}`; if (key in DR.cyc) return; DR.cyc[key] = 0;
      jobs.push(GTX.api('GET', `/api/cycle/sheet?dir=${k}&date=${d}`).then(r => { DR.cyc[key] = ((r.data && r.data.blasts) || []).length; }).catch(() => {})); }));
    await Promise.all(jobs);
  }
  function periodStartOf(d) {   // 이 날짜가 속한 관리 기간의 첫날 (⚙️ 설정의 월 마감일 다음날)
    if (!S.periodStart) return d.slice(0, 8) + '01';
    return periodContaining(d).start;
  }
  // 하루 기성: 단가 묶음 · 공종 · 구분별 m와 금액
  function giDay(d, rep) {
    const m = {}, miss = {}, len = {}, bl = {};   // m[gid|work|side] = m · len[gid|side] = 굴진 m · bl[gid|dir] = 발파 횟수
    let direct = 0, etcAmt = 0;
    dirsOn().forEach(k => { const D = S.dirs[k]; if (!D.days[d]) return; const c = dayCalc(k, d);
      SD.forEach(sd => { const a = +c[sd].act || 0; if (!a) return; const g = groupOf(c[sd].type);
        if (!g) { const t = c[sd].type || '(TYPE 없음)'; miss[t] = (miss[t] || 0) + a; return; }
        len[`${g.id}|${sd}`] = (len[`${g.id}|${sd}`] || 0) + a;
        if (sd !== 'l' && c[sd].plan > 0) bl[`${g.id}|${k}`] = (bl[`${g.id}|${k}`] || 0) + a / c[sd].plan;
        WK.forEach(([w]) => { const u = nv(g.p[w][SD.indexOf(sd)]), key = `${g.id}|${w}|${sd}`; m[key] = (m[key] || 0) + a; if (u != null) direct += u * a; }); }); });   // 단가가 비어도 수량 누계는 관리
    const etc = {}; if (rep) DR.C.etc.filter(etcOn).forEach(e => { const q = nv(rep.etc[e.id]); if (q) { etc[e.id] = q; const v = (nv(e.price) || 0) * q; direct += v; etcAmt += v; } });
    const ind = Math.round(direct * (nv(DR.C.rates.ind) || 0) / 100);
    return { m, miss, len, bl, etc, etcAmt, direct, ind, total: direct + ind };
  }
  // 하루 투입
  function tuDay(d, rep, giTotal) {
    const amt = {}, qty = {}, cat = { eq: 0, lab: 0, mat: 0, exp: 0 };
    let heads = 0;
    DR.C.items.forEach(it => { if ((it.cat === 'eq' || it.cat === 'lab') && canQty(it)) heads += nv(rep.q[it.id]) || 0; });
    DR.C.items.forEach(it => {
      let q = null, a = 0;
      if (it.mode === 'lump') a = nv(rep.amt[it.id]) || 0;
      else if (it.mode === 'meal') { q = heads; a = Math.trunc((nv(it.price) || 0) * q); }
      else { q = nv(rep.q[it.id]) || 0; a = Math.trunc(dayPrice(it) * q); }
      qty[it.id] = q; amt[it.id] = a; cat[it.cat] += a; });
    const direct = cat.eq + cat.lab + cat.mat + cat.exp, site = nv(rep.site) ?? (nv(DR.C.siteDaily) || 0);
    const hq = Math.trunc((giTotal || 0) * (nv(DR.C.rates.hq) || 0) / 100);
    return { amt, qty, cat, heads, direct, site, hq, total: direct + site + hq };
  }
  // 날짜 d까지 전부 (기성: 작업내용이 있는 모든 날, 투입: 작업일보가 저장된 날 + 오늘)
  function calcAll(d) {
    const dates = new Set(Object.keys(DR.R).filter(x => x <= d));
    dirsOn().forEach(k => Object.keys(S.dirs[k].days).forEach(x => { if (x <= d) dates.add(x); }));
    dates.add(d);
    const ps = periodStartOf(d), A = { gi: { m: {}, mp: {}, mm: {}, len: {}, lenP: {}, etc: {}, etcP: {}, etcM: {}, etcAmt: 0, direct: 0, ind: 0, total: 0, directP: 0 }, tu: { qty: {}, amt: {}, cat: { eq: 0, lab: 0, mat: 0, exp: 0 }, direct: 0, site: 0, hq: 0, total: 0 } };
    let T = null;
    [...dates].sort().forEach(x => {
      const rep = x === d ? repOf(d) : DR.R[x], g = giDay(x, rep);
      Object.entries(g.m).forEach(([k, v]) => { A.gi.m[k] = (A.gi.m[k] || 0) + v; if (x < ps) A.gi.mp[k] = (A.gi.mp[k] || 0) + v; else if (x < d) A.gi.mm[k] = (A.gi.mm[k] || 0) + v; });
      Object.entries(g.etc).forEach(([k, v]) => { A.gi.etc[k] = (A.gi.etc[k] || 0) + v; if (x < ps) A.gi.etcP[k] = (A.gi.etcP[k] || 0) + v; else if (x < d) A.gi.etcM[k] = (A.gi.etcM[k] || 0) + v; });   // 전월누계 / 금월 전일까지
      A.gi.direct += g.direct; A.gi.etcAmt += g.etcAmt;
      Object.entries(g.len).forEach(([k, v]) => { A.gi.len[k] = (A.gi.len[k] || 0) + v; if (x >= ps) A.gi.lenP[k] = (A.gi.lenP[k] || 0) + v; });   // lenP: 이번 관리 기간(오늘 포함)
      if (!rep) return;
      const t = tuDay(x, rep, g.total);
      Object.entries(t.amt).forEach(([k, v]) => { A.tu.amt[k] = (A.tu.amt[k] || 0) + v; });
      Object.entries(t.qty).forEach(([k, v]) => { if (v != null) A.tu.qty[k] = (A.tu.qty[k] || 0) + v; });
      Object.keys(A.tu.cat).forEach(c => A.tu.cat[c] += t.cat[c]);
      A.tu.direct += t.direct; A.tu.site += t.site; A.tu.hq += t.hq; A.tu.total += t.total;
      if (x === d) T = { g, t };
    });
    if (!T) { const rep = repOf(d), g = giDay(d, rep); T = { g, t: tuDay(d, rep, g.total) }; }
    A.gi.ind = Math.round(A.gi.direct * (nv(DR.C.rates.ind) || 0) / 100); A.gi.total = A.gi.direct + A.gi.ind;
    return { A, T, ps };
  }

  /* ---------- 작업일보 그리기 ---------- */
  const tmDesc = typ => typ ? (descOf(typ) || (unitOf(typ) || groupOf(typ) ? DESC0 : '')) : '';   // TYPE → 작업내용 (단위수량 · 작업내용 표)
  const inp = (xl, key, val, txt, cls = '', ph = '') => xl ? esc(txt ?? val ?? '') : `<input class="dri ${cls}" data-dk="${key}" value="${esc(val == null || val === '' ? '' : cls === 'n' ? Qn(val) : val)}" placeholder="${esc(ph)}" autocomplete="off">`;   // 숫자 칸은 쉼표
  function buildDaily(xl) {
    // 엑셀 수식: 칸 이름(data-x) · 수식(data-f, {이름}) · 숫자 서식(data-nf) — 엑셀로 내보낼 때만
    const XA = (name, f, nf, v) => xl ? ` data-x="${name}"${f ? ` data-f="${esc(f)}"` : ''}${nf ? ` data-nf="${esc(nf)}"` : ''}${v != null ? ` data-v="${v}"` : ''}` : '';
    const NM = '#,##0.0"m";-#,##0.0"m";"-"', NM3 = '#,##0.0"m³";-#,##0.0"m³";"-"', NW = '#,##0;-#,##0;"-"', NQ = '#,##0.##;-#,##0.##;"-"', NP = '0.0%;-0.0%;"-"', NPR = '0.0%;[Red]-0.0%;[Red]0.0%;[Red]@';   // 투입률: 0% 이하·'-' 빨간색 (기성·투입 중 0/빈 값이면 '-')
    const sumF = list => list.length ? '=' + list.map(n => `{${n}}`).join('+') : '';
    const d = DR.date, C = DR.C, saved = !!DR.R[d], rep = repOf(d), { A, T, ps } = calcAll(d);
    const dt = parse(d), dLab = `${dt.getFullYear()}년 ${dt.getMonth() + 1}월 ${dt.getDate()}일 (${WD[dt.getDay()]})`;
    const giT = T.g.total, tuT = T.t.total, giC = A.gi.total + (nv(C.base.gi) || 0), tuC = A.tu.total + (nv(C.base.tu) || 0);
    const giP = giC - giT, tuP = tuC - tuT;
    const appr = (S.approvals && S.approvals.length ? S.approvals : ['담당', '공사', '관리', '공무', '소장']);
    const baseGi = nv(C.base.gi) || 0, baseTu = nv(C.base.tu) || 0;
    const SF = { p: ['={ycg}-{ytg}', '={yct}-{ytt}'], t: ['={gta}', '={tta}'], c: [`={gtb}${baseGi ? '+' + baseGi : ''}`, `={tty}${baseTu ? '+' + baseTu : ''}`] };
    const sumRow = (lab, a, b, cls = '', k = 'p') => { const y = { p: 'yp', t: 'yt', c: 'yc' }[k];
      return `<tr class="${cls}"><td class="lb">${lab}</td><td class="n b" colspan="3"${XA(y + 'g', SF[k][0], NW)}>${Wz(a)}</td><td class="n b" colspan="3"${XA(y + 't', SF[k][1], NW)}>${Wz(b)}</td>
      <td class="n b ${a - b < 0 ? 'neg' : ''}" colspan="3"${XA(y + 'd', `={${y}g}-{${y}t}`, NW)}>${Wz(a - b)}</td><td class="n${a && b ? (b / a <= 1e-12 ? ' neg b' : '') : (!a && b ? ' na' : ' c') + ' neg'}" colspan="2"${a || !b ? '' : ' title="기성금액이 0원이라 투입률을 계산할 수 없습니다 — 💰 도급금액의 단가 묶음 단가를 넣어 주세요"'}${XA(y + 'r', `=IF(OR(N({${y}g})=0,N({${y}t})=0),"-",{${y}t}/{${y}g})`, NPR)}>${a && b ? PC(b / a) : '-'}</td></tr>`; };
    // 결재란이 늘면 요약 칸을 줄여 전체 폭(1180px)에 맞춤
    const apW = appr.length <= 5 ? 70 : Math.max(48, Math.floor(420 / appr.length)), sumW = 1180 - 34 - apW * appr.length, labW = Math.max(56, Math.round(sumW * 0.07)), cW = (sumW - labW) / 11;
    let h = `<div class="dr-sheet">
    <table class="dr dr-top"><colgroup><col style="width:${labW}px">${`<col style="width:${cW.toFixed(2)}px">`.repeat(11)}<col style="width:34px">${`<col style="width:${apW}px">`.repeat(appr.length)}</colgroup>
      <tr><td class="dr-title" colspan="${13 + appr.length}">작 &nbsp; &nbsp; 업 &nbsp; &nbsp; 일 &nbsp; &nbsp; 보</td></tr>
      <tr class="meta"><td class="l" colspan="8">현장명 : ${esc(S.siteName || '')}</td><td class="r" colspan="2">날씨 :</td><td colspan="2" class="wx">${inp(xl, 'weather', rep.weather, null, 'c', '날씨')}</td><td class="r" colspan="${1 + appr.length}">${dLab}</td></tr>
      <tr><td class="hd">구 분</td><td class="hd" colspan="3">ⓐ 기 성 금 액</td><td class="hd" colspan="3">ⓑ 투 입 금 액</td><td class="hd" colspan="3">기성 대 투입 ( ⓐ − ⓑ )</td><td class="hd" colspan="2">투입률 ( ⓑ ÷ ⓐ )</td>
        <td class="hd ap" rowspan="4">결<br><br>재</td>${appr.map(a => `<td class="hd">${esc(a)}</td>`).join('')}</tr>
      ${sumRow('전 일', giP, tuP, '', 'p').replace('</tr>', appr.map(() => '<td class="sign" rowspan="3"></td>').join('') + '</tr>')}${sumRow('금 일', giT, tuT, 'today', 't')}${sumRow('누 계', giC, tuC, 'cum', 'c')}
    </table>`;

    // 굴진 현황 · 숏크리트
    const rows = [], SCR = [];
    dirsOn().forEach(k => { const D = S.dirs[k], ds = Object.keys(D.days).filter(x => x <= d), useF = ds.some(x => (+dayCalc(k, x).f.act || 0) > 0);
      const sides = useF ? ['u', 'l', 'f'] : ['u', 'l'];
      const sum = (pred, fn) => ds.filter(pred).reduce((s, x) => s + fn(dayCalc(k, x)), 0), b = D.base || {};
      const baseOf = sd => sd === 'u' ? (nv(b.actU) || 0) : sd === 'l' ? (nv(b.actL) || 0) : 0;
      const sD = c => c.u.scD + c.l.scD + c.f.scD, sA = c => c.u.scA + c.l.scA + c.f.scA;
      const sc = { dP: (nv(b.scD) || 0) + sum(x => x < ps, sD), dMp: sum(x => x >= ps && x < d, sD), dT: sum(x => x === d, sD),
        aP: (nv(b.scA) || 0) + sum(x => x < ps, sA), aMp: sum(x => x >= ps && x < d, sA), aT: sum(x => x === d, sA) };
      SCR.push({ k, sc });
      sides.forEach((sd, i) => { const prev = baseOf(sd) + sum(x => x < ps, c => +c[sd].act || 0), mPrev = sum(x => x >= ps && x < d, c => +c[sd].act || 0), today = D.days[d] ? (+dayCalc(k, d)[sd].act || 0) : 0;
        const design = nv(((C.design || {})[k] || {})[sd]); rows.push({ k, sd, i, n: sides.length, prev, mPrev, today, design, sc, name: D.name }); }); });
    // 굴진현황 (엑셀 A~L) · 숏크리트대비 (엑셀 M~AA: 설계량 · 타설량 · 대비 = 설계 − 타설, 맨 아래 대비율 = 타설 ÷ 설계)
    const scSum = f => SCR.reduce((t, r) => t + r.sc[f], 0);
    const scRows = SCR.map(r => ({ lb: dirTitle(r.k), v: r.sc })).concat([{ lb: '소계', v: { dP: scSum('dP'), dMp: scSum('dMp'), dT: scSum('dT'), aP: scSum('aP'), aMp: scSum('aMp'), aT: scSum('aT') } }, { lb: '대비율', ratio: true }]);
    const tot = scRows[scRows.length - 2].v;
    // 왼쪽(방향×상·하부) 줄과 오른쪽(방향 + 소계 + 대비율) 줄의 높이를 같게: 최소공배수만큼 칸을 나눠 각각 같은 수로 합침
    const gcd = (a, b) => b ? gcd(b, a % b) : a, R = rows.length, Sn = scRows.length, LCM = R ? R * Sn / gcd(R, Sn) : Sn;
    const N = LCM <= 36 ? LCM : Math.max(R, Sn), eq = LCM <= 36, spL = eq && R ? N / R : 1, spS = eq ? N / Sn : 1;
    const rowPx = Math.max(R, Sn) * 21 / N;
    const Q1 = v => Q(v, 1), P1 = (a, b) => b ? PC(a / b) : '';
    const P1r = (a, b) => b ? `<span class="${a / b > 1 + 1e-9 ? 'neg b' : ''}">${PC(a / b)}</span>` : '';   // 100% 넘으면 빨간색
    // 숫자 칸 뒤에 단위 (화면 ::after, 엑셀은 숫자 서식 "m" · "m³") — 비어 있거나 %인 칸은 빼고
    const addU = (html, u) => html.replace(/<td class="n([^"]*)"([^>]*)>([^]*?)<\/td>/g, (m0, c, at, inner) => { const t = inner.replace(/<[^>]+>/g, '').trim(); return t && !t.endsWith('%') ? `<td class="n${c}" data-unit="${u}"${at}>${inner}</td>` : m0; });
    h += `<table class="dr dr-adv"><colgroup><col style="width:30px"><col style="width:52px"><col style="width:38px">${'<col style="width:52px">'.repeat(8)}<col style="width:26px"><col style="width:44px">${'<col style="width:41px">'.repeat(8)}${'<col style="width:49px">'.repeat(4)}<col style="width:50px"></colgroup>
      <tr><td class="hd vt" rowspan="${N + 3}">굴<br>진<br>현<br>황</td><td class="hd" colspan="2" rowspan="3">구 분</td><td class="hd" rowspan="3">설계량</td><td class="hd" rowspan="3">전월누계</td><td class="hd" colspan="3" rowspan="2">금 월</td><td class="hd" rowspan="3">누 계</td><td class="hd" rowspan="3">설계<br>대비율</td><td class="hd" rowspan="3">잔 여</td>
        <td class="hd sc" colspan="2" rowspan="3">숏크리트대비</td><td class="hd sc" colspan="4">설계량</td><td class="hd sc" colspan="4">타설량</td><td class="hd sc" colspan="5">대비</td></tr>
      <tr>${'<td class="hd sc" rowspan="2">전월<br>누계</td><td class="hd sc" colspan="3">금 월</td>'.repeat(3)}<td class="hd sc" rowspan="2">누 계</td></tr>
      <tr><td class="hd">전일</td><td class="hd td">금일</td><td class="hd">누계</td>${'<td class="hd sc">전일</td><td class="hd sc td">금일</td><td class="hd sc">누계</td>'.repeat(3)}</tr>`;
    // 왼쪽(방향×상하반)과 오른쪽(방향 + 소계 + 대비율) 줄 수가 다르면 마지막 줄을 늘려 맞춤
    for (let g = 0; g < N; g++) {
      let tr = '';
      const li = g % spL === 0 ? g / spL : -1, r = li >= 0 ? rows[li] : null;
      if (r) { const span = eq ? spL : 1 + (li === R - 1 ? N - R : 0), mon = r.mPrev + r.today, cum = r.prev + mon, rs = span > 1 ? ` rowspan="${span}"` : '';
        if (r.i === 0) tr += `<td class="lb" rowspan="${eq ? r.n * spL : r.n + (r.k === rows[R - 1].k ? N - R : 0)}">${esc(dirTitle(r.k))}</td>`;
        const an = `a${r.k}${r.sd}`;
        tr += addU(`<td class="lb"${rs}>${SDN2[r.sd]}</td><td class="n"${rs}${XA(an + 'd', '', NM, r.design || 0)}>${Q(r.design)}</td><td class="n"${rs}${XA(an + 'p', '', NM, r.prev)}>${Q(r.prev)}</td><td class="n"${rs}${XA(an + 'm', '', NM, r.mPrev)}>${Q(r.mPrev)}</td><td class="n au td"${rs}${XA(an + 't', '', NM, r.today)}>${Q(r.today)}</td><td class="n"${rs}${XA(an + 'o', `={${an}m}+{${an}t}`, NM)}>${Q(mon)}</td><td class="n b"${rs}${XA(an + 'c', `={${an}p}+{${an}o}`, NM)}>${Q(cum)}</td><td class="n"${rs}${XA(an + 'r', r.design ? `={${an}c}/{${an}d}` : '', NP)}>${r.design ? PC(cum / r.design) : ''}</td><td class="n"${rs}${XA(an + 'z', r.design ? `={${an}d}-{${an}c}` : '', NM)}>${r.design ? Q(r.design - cum) : ''}</td>`, 'm'); }
      else if (!R && g === 0) tr += `<td colspan="10" rowspan="${N}" class="c hint">사용 중인 굴진방향이 없습니다 (⚙️ 설정에서 켜 주세요)</td>`;
      const x = g % spS === 0 ? scRows[g / spS] : null, si = g / spS;
      if (g === 0) tr += `<td class="lb sc vt" rowspan="${N}">설<br>계</td>`;
      if (x) { const span = eq ? spS : 1 + (si === Sn - 1 ? N - Sn : 0), rs = span > 1 ? ` rowspan="${span}"` : '', cls = x.lb === '소계' ? ' b' : '';
        const nD = scRows.length - 2, sn = x.ratio ? 'sr' : x.lb === '소계' ? 'ss' : `s${si}`;
        const base = f => x.lb === '소계' ? sumF([...Array(nD)].map((_, q) => `s${q}${f}`)) : '';   // 소계 = 방향 합
        if (x.ratio) { const t = tot, R2 = (a, b) => `=IFERROR(${a}/${b},"-")`;
          tr += `<td class="lb sc"${rs}>대비율</td>${`<td class="n"${rs}></td>`.repeat(8)}<td class="n b"${rs}${XA('sr1', R2('{ssaP}', '{ssdP}'), NP)}>${P1r(t.aP, t.dP)}</td><td class="n"${rs}${XA('sr2', R2('{ssaMp}', '{ssdMp}'), NP)}>${P1r(t.aMp, t.dMp)}</td><td class="n td"${rs}${XA('sr3', R2('{ssaT}', '{ssdT}'), NP)}>${P1r(t.aT, t.dT)}</td><td class="n"${rs}${XA('sr4', R2('{ssaM}', '{ssdM}'), NP)}>${P1r(t.aMp + t.aT, t.dMp + t.dT)}</td><td class="n b"${rs}${XA('sr5', R2('({ssaP}+{ssaM})', '({ssdP}+{ssdM})'), NP)}>${P1r(t.aP + t.aMp + t.aT, t.dP + t.dMp + t.dT)}</td>`; }
        else { const v = x.v, dM = v.dMp + v.dT, aM = v.aMp + v.aT, df = (a, b) => { const z = a - b; return `<span class="${z < 0 ? 'neg' : ''}">${Q1(z)}</span>`; };
          const c = (f, val, fx = '') => XA(sn + f, fx || base(f), NM3, fx || base(f) ? null : val);
          tr += addU(`<td class="lb sc${cls}"${rs}>${esc(x.lb)}</td><td class="n${cls}"${rs}${c('dP', v.dP)}>${Q1(v.dP)}</td><td class="n"${rs}${c('dMp', v.dMp)}>${Q1(v.dMp)}</td><td class="n td"${rs}${c('dT', v.dT)}>${Q1(v.dT)}</td><td class="n${cls}"${rs}${c('dM', 0, `={${sn}dMp}+{${sn}dT}`)}>${Q1(dM)}</td>
            <td class="n${cls}"${rs}${c('aP', v.aP)}>${Q1(v.aP)}</td><td class="n"${rs}${c('aMp', v.aMp)}>${Q1(v.aMp)}</td><td class="n td"${rs}${c('aT', v.aT)}>${Q1(v.aT)}</td><td class="n${cls}"${rs}${c('aM', 0, `={${sn}aMp}+{${sn}aT}`)}>${Q1(aM)}</td>
            <td class="n${cls}"${rs}${c('fP', 0, `={${sn}dP}-{${sn}aP}`)}>${df(v.dP, v.aP)}</td><td class="n"${rs}${c('fMp', 0, `={${sn}dMp}-{${sn}aMp}`)}>${df(v.dMp, v.aMp)}</td><td class="n td"${rs}${c('fT', 0, `={${sn}dT}-{${sn}aT}`)}>${df(v.dT, v.aT)}</td><td class="n${cls}"${rs}${c('fM', 0, `={${sn}dM}-{${sn}aM}`)}>${df(dM, aM)}</td><td class="n b"${rs}${c('fC', 0, `={${sn}fP}+{${sn}fM}`)}>${df(v.dP + dM, v.aP + aM)}</td>`, 'm³'); } }
      h += `<tr style="height:${rowPx.toFixed(2)}px">${tr}</tr>`;
    }
    h += `</table>`;

    // ---------- 왼쪽: 작업내용 (금일·명일 작업 — 엑셀 작업일보와 같은 칸) ----------
    // 엑셀 A~L열: A 방향 · B 상/하반 · C~J TYPE + STA (한 줄) · K~L 일/굴진장(시공 굴진) / 2째 줄 C~G 작업내용 · H~L ‘N회 발파’ (사이클 타임 발파 스티커 수)
    const CW = [62, 36, 40, 40, 40, 40, 40, 39, 39, 39, 60, 61];
    let L = `<table class="dr dr-work"><colgroup>${CW.map(w => `<col style="width:${w}px">`).join('')}</colgroup>
      <tr><td class="sec" colspan="12">1. 작 업 내 용</td></tr>
      <tr><td class="hd wh" colspan="12">금 &nbsp; 일 &nbsp; 작 &nbsp; 업</td></tr>`;
    const st = {}; dirsOn().forEach(k => { st[k] = staMap(k)[d]; });
    const staLine = (a, b) => `STA : ${staTx(a)} ~ ${staTx(b)}`;
    const blTx = n => n > 0 ? `${+n.toFixed(2)}회 발파` : '';
    // 작업내용 입력의 미달 사유 · 특기사항 (방향마다 상반 기록에 저장) — 여기서 고쳐도 작업내용 입력에 저장됨
    const recTx = (k, f2) => ((S.dirs[k].days[d] || {}).u || {})[f2] || '';
    // 미달 사유 · 특기사항: 여러 줄 (작업내용 입력의 메모장과 같은 내용)
    const recIn = (k, f2, ph) => xl ? esc(recTx(k, f2)).replace(/\n/g, ' ') : `<textarea class="dri drec" rows="1" data-rk="${k}|${f2}" placeholder="${esc(ph)}" autocomplete="off">${esc(recTx(k, f2))}</textarea>`;
    const multi = dirsOn().length > 1;
    dirsOn().forEach(k => { const D = S.dirs[k], has = !!D.days[d], c = has ? dayCalc(k, d) : null;
      const sides = has && sideUsed(D.days[d].f) ? ['u', 'l', 'f'] : ['u', 'l'];
      // 발파 횟수 = 사이클 타임의 발파 스티커 수 (방향·날짜마다 하나) → 그날 쓴 첫 굴착면(상반·하반·전단면) 줄에 표시
      const blN = DR.cyc[`${k}|${d}`] || 0, blSd = has ? ['u', 'l', 'f'].find(x => sides.includes(x) && sideUsed(D.days[d][x])) : null;
      sides.forEach((sd, i) => { const x = c ? c[sd] : null, a = x ? (+x.act || 0) : 0, used = has && sideUsed(D.days[d][sd]);
        const desc = x && x.type ? (descOf(x.type) || (unitOf(x.type) || groupOf(x.type) ? DESC0 : '')) : '';
        const aux = x && x.aux ? ` · 보조공법 ${esc(x.aux)}` : '';
        const n = sd === blSd ? blN : 0;
        L += `<tr>${i === 0 ? `<td class="lb" rowspan="${sides.length * 2}">-${esc(dirTitle(k))}</td>` : ''}<td class="lb" rowspan="2">${SDN[sd]}</td>
          <td class="au ty bx1" colspan="8">${used ? `${esc(x.type || '')}${st[k] && a ? ` &nbsp; &nbsp; ${staLine(st[k][sd][0], st[k][sd][1])}` : ''}` : ''}</td><td class="au b bx2" colspan="2" title="일/굴진장 = 시공 굴진">${used && a ? `일/굴진장(L=${Q(a, 2)}m)` : ''}</td></tr>
          <tr><td class="au wk bx3" colspan="8">${used ? esc(desc) + aux : ''}</td><td class="au b bx4" colspan="2" title="사이클 타임의 발파 스티커 수">${used ? blTx(n) : ''}</td></tr>`; }); });
    dirsOn().forEach(k => { L += `<tr><td class="lb memo" colspan="2">-미달사유${multi ? `<br><small>${esc(dirTitle(k))}</small>` : ''}</td><td class="ip memo rsn" colspan="10">${recIn(k, 'reason', '작업내용 입력의 미달 사유')}</td></tr>`; });
    L += `<tr><td class="hd wh" colspan="12">명 &nbsp; 일 &nbsp; 작 &nbsp; 업</td></tr>`;
    const tl = [...new Set([...(S.ptypes || []).map(x => x.key), ...S.units.map(u => u.type), ...(S.etcTypes || [])])];
    dirsOn().forEach(k => { const D = S.dirs[k], c = D.days[d] ? dayCalc(k, d) : null;
      ['u', 'l'].forEach((sd, i) => { const key = `${k}|${sd}`, t = rep.tm[key] || {}, ty = t.type ?? '', ph = c && c[sd].type ? c[sd].type : '';
        const typ = ty || '', un = unitOf(typ), adv = un ? nv(un.adv[SIDE_IDX[sd]]) : null, m = nv(t.m) ?? adv;
        const s0 = staLast(k, sd, d), s1 = s0 != null && m ? s0 + staSign(k) * m : null;
        const desc = tmDesc(typ);
        const staT = typ && s1 != null ? staLine(s0, s1) : '';
        const blA = typ && adv && m ? m / adv : null, blv = nv(t.bl) ?? blA;   // 명일 발파 횟수: 입력값, 비우면 자동(굴진장 ÷ 단위 굴진장)
        L += `<tr>${i === 0 ? `<td class="lb" rowspan="4">-${esc(dirTitle(k))}</td>` : ''}<td class="lb" rowspan="2">${SDN[sd]}</td>
          <td class="ip sp bx1" colspan="8">${xl ? `${esc(ty)}${staT ? ` &nbsp; &nbsp; ${staT}` : ''}` : `<input class="dri" list="drTypes" data-dk="tm|${key}|type" value="${esc(ty)}" placeholder="${esc(ph ? '오늘: ' + ph : '시공 TYPE')}" autocomplete="off"><span class="stx">${staT}</span>`}</td>
          <td class="ip bx2 lm" colspan="2">${xl ? (m ? `일/굴진장(L=${Q(m, 2)}m)` : '') : `<span>일/굴진장(L=</span>${inp(xl, `tm|${key}|m`, t.m ?? '', m ? Q(m, 2) : '', 'n', adv ? Q(adv, 2) : 'm')}<span>m)</span>`}</td></tr>
          <tr><td class="ip bx3" colspan="8" title="TYPE을 고르면 단위수량 · 작업내용 표의 작업내용이 들어갑니다 (고쳐 쓸 수 있음)">${inp(xl, `tm|${key}|work`, t.work || desc, t.work || desc, '', '작업내용')}</td><td class="ip b bx4 bl lm" colspan="2" title="명일 발파 횟수 — 비워 두면 굴진장 ÷ 단위 굴진장(회색), 입력하면 그 값">${xl ? (blv ? blTx(blv) : '') : `${inp(xl, `tm|${key}|bl`, t.bl ?? '', '', blA ? 'n au-ph' : 'n nil', blA ? String(+blA.toFixed(2)) : '-')}<span>회 발파</span>`}</td></tr>`; }); });
    dirsOn().forEach(k => { L += `<tr><td class="lb memo" colspan="2">-특기사항${multi ? `<br><small>${esc(dirTitle(k))}</small>` : ''}</td><td class="ip memo" colspan="10">${recIn(k, 'note', '작업내용 입력의 특기사항')}</td></tr>`; });
    L += `</table>`;
    if (!xl) L += `<datalist id="drTypes">${tl.map(t => `<option value="${esc(t)}">`).join('')}</datalist>`;

    // 기성금액 표
    L += `<table class="dr dr-gi"><colgroup><col style="width:56px"><col style="width:40px"><col style="width:30px"><col style="width:66px"><col style="width:52px"><col style="width:42px"><col style="width:42px"><col style="width:42px"><col style="width:76px"><col style="width:90px"></colgroup>
      <tr><td class="sec" colspan="10">2. 직 접 공 사 비 <span class="xh">(기성 — 도급금액 단가 × 시공 굴진량)</span></td></tr>
      <tr><td class="hd">공 종</td><td class="hd">규격</td><td class="hd">단위</td><td class="hd">단 가</td><td class="hd">전월누계</td><td class="hd" title="이번 관리 기간(월 마감일 다음날)부터 어제까지의 누계">전일<br>누계</td><td class="hd td">금 일</td><td class="hd">누 계</td><td class="hd">금일금액</td><td class="hd">누계금액</td></tr>`;
    // 오늘까지 하루라도 작업내용 입력으로 굴진한 굴진 구분은 모두 줄로 보여 줌 (누계 확인) — 한 번도 굴진하지 않은 구분은 숨김
    const gLen = (g, o) => SD.reduce((t, sd) => t + (o[`${g.id}|${sd}`] || 0), 0);
    const GN = [], EN = [];   // 엑셀 수식용 기성 줄 이름
    const active = C.groups.filter(g => gLen(g, A.gi.len) > 0), idle = C.groups.filter(g => !active.includes(g));   // 하루라도 굴진한 굴진 구분은 모두 (누계 확인)
    const gAmt = (g, o) => Object.entries(o).filter(([k]) => k.startsWith(g.id + '|')).reduce((t, [k, v]) => { const [, w, sd] = k.split('|'); return t + (nv(g.p[w][SD.indexOf(sd)]) || 0) * v; }, 0);
    active.forEach(g => {
      const anyP = SD.map((sd, si) => WK.some(([w]) => nv(g.p[w][si]) != null));   // 그 굴착면에 단가가 하나도 없으면(단가 미입력) 모든 공종 줄로 수량 누계를 보여 줌 (금액은 -)
      const lines = []; WK.forEach(([w, wn]) => SD.forEach((sd, si) => { const u = nv(g.p[w][si]); if (u != null || !anyP[si]) lines.push({ w, wn, sd, u }); }));
      // 엑셀처럼: 묶음 이름, 굴진장 ○M (연장 ○M) 방향-○회발파 — TYPE·굴진·발파는 작업내용 입력에서
      const useT = [...new Set(dirsOn().flatMap(k => Object.keys(S.dirs[k].days).filter(x => x <= d).flatMap(x => { const c = dayCalc(k, x); return SD.filter(sd => (+c[sd].act || 0) > 0 && groupOf(c[sd].type) === g).map(sd => c[sd].type); })))];
      const un = unitOf(useT[0]), advM = un ? (nv(un.adv[0]) ?? nv(un.adv[2])) : null, lenU = (A.gi.len[`${g.id}|u`] || 0) + (A.gi.len[`${g.id}|f`] || 0);
      const blt = dirsOn().map(k => `${dirTitle(k)}-${+((T.g.bl[`${g.id}|${k}`] || 0).toFixed(2))}회발파`).join(', ');
      L += `<tr class="grp"><td colspan="10">${esc(gKey(g) || g.name || '(이름 없는 묶음)')}${advM ? `, 굴진장 ${Q(advM, 1)}M` : ''}(연장 ${Q(lenU, 1) || 0}M) ${esc(blt)}${useT.filter(t => t !== gKey(g)).length ? ` <span class="gt">← 시공 TYPE ${useT.filter(t => t !== gKey(g)).map(esc).join(' · ')}</span>` : ''}</td></tr>`;
      WK.forEach(([w, wn]) => { const ls = lines.filter(x => x.w === w && ((A.gi.m[`${g.id}|${w}|${x.sd}`] || 0) > 0 || (T.g.m[`${g.id}|${w}|${x.sd}`] || 0) > 0));   // 굴진량이 없는 줄(빈 칸)은 숨김
        ls.forEach((x, i) => { const key = `${g.id}|${w}|${x.sd}`, today = T.g.m[key] || 0, cum = A.gi.m[key] || 0, mp = A.gi.mp[key] || 0, mm = A.gi.mm[key] || 0, gn = `g${GN.length}`; GN.push(gn);
          L += `<tr>${i === 0 ? `<td class="lb" rowspan="${ls.length}">${wn}</td>` : ''}<td class="c">${SDN[x.sd]}</td><td class="c">m</td><td class="n"${XA(gn + 'u', '', NW, x.u)}>${Wz(x.u)}</td>
            <td class="n"${XA(gn + 'p', '', '#,##0.0;-#,##0.0;', mp)}>${Q(mp)}</td><td class="n"${XA(gn + 'm', '', '#,##0.0;-#,##0.0;', mm)}>${Q(mm)}</td><td class="n au td"${XA(gn + 't', '', '#,##0.0;-#,##0.0;', today)}>${Q(today)}</td><td class="n"${XA(gn + 'c', `={${gn}p}+{${gn}m}+{${gn}t}`, '#,##0.0;-#,##0.0;')}>${Q(cum)}</td><td class="n b"${XA(gn + 'a', `={${gn}u}*{${gn}t}`, NW)}>${W((x.u || 0) * today)}</td><td class="n"${XA(gn + 'b', `={${gn}u}*{${gn}c}`, NW)}>${W((x.u || 0) * cum)}</td></tr>`; }); });
    });
    if (!active.length && C.groups.length) L += `<tr><td colspan="10" class="c hint">아직 굴진한 지보패턴이 없습니다 (작업내용 입력 기준)</td></tr>`;
    const idleAmt = idle.reduce((t, g) => t + gAmt(g, A.gi.m), 0);
    if (idle.length && idleAmt) L += `<tr class="grp idle"><td colspan="8">지난 TYPE ${idle.length}묶음 (이번 기간 시공 없음) — 누계만</td><td class="n"></td><td class="n"${XA('gidle', '', NW, idleAmt)}>${W(idleAmt)}</td></tr>`;
    const miss = Object.entries(T.g.miss);
    if (miss.length) L += `<tr class="warn"><td colspan="10">⚠️ 단가 묶음에 없는 시공 TYPE — 기성에서 빠졌습니다: ${miss.map(([t, m]) => `${esc(t)} (${Q(m)} m)`).join(', ')} → 💰 도급금액에서 묶음에 넣어 주세요</td></tr>`;
    if (!C.groups.length) L += `<tr class="warn"><td colspan="10">💰 도급금액에서 단가 묶음을 먼저 만들어 주세요.</td></tr>`;
    L += `<tr class="sub"><td colspan="8">TYPE별 기성 소계</td><td class="n"${XA('gsa', sumF(GN.map(x => x + 'a')) || '', NW, sumF(GN.map(x => x + 'a')) ? null : 0)}>${Wz(T.g.direct - T.g.etcAmt)}</td><td class="n"${XA('gsb', sumF([...GN.map(x => x + 'b'), ...(idle.length && idleAmt ? ['gidle'] : [])]) || '', NW, GN.length || idleAmt ? null : 0)}>${Wz(A.gi.direct - A.gi.etcAmt)}</td></tr>`;
    // 보조공법 및 기타 (선진수평보링 ~ 부대공) — 따로 관리
    L += `<tr class="grp sep"><td colspan="10">보조공법 및 기타 <span class="gt">— 작업내용 목록에 체크한 항목 (그날 수량 입력)</span></td></tr>`;
    C.etc.filter(etcOn).forEach((e, i) => { const today = nv(rep.etc[e.id]) || 0, cum = A.gi.etc[e.id] || 0, prev = A.gi.etcM[e.id] || 0, pm = A.gi.etcP[e.id] || 0, u = nv(e.price) || 0;
      const en = `e${i}`; EN.push(en);
      L += `<tr><td class="lb" colspan="2">${esc(e.name)}</td><td class="c">${esc(e.unit)}</td><td class="n"${XA(en + 'u', '', NW, u)}>${Wz(e.price)}</td><td class="n"${XA(en + 'p', '', NQ, pm)}>${Qn(pm)}</td><td class="n"${XA(en + 'm', '', NQ, prev)}>${Qn(prev)}</td>
        <td class="ip td n"${XA(en + 't', '', NQ, today)}>${inp(xl, `etc|${e.id}`, today || '', Qn(today), 'n')}</td><td class="n"${XA(en + 'c', `={${en}p}+{${en}m}+{${en}t}`, NQ)}>${Qn(cum)}</td><td class="n b"${XA(en + 'a', `={${en}u}*{${en}t}`, NW)}>${W(u * today)}</td><td class="n"${XA(en + 'b', `={${en}u}*{${en}c}`, NW)}>${W(u * cum)}</td></tr>`; });
    const rInd = nv(C.rates.ind) || 0;
    L += `<tr class="sub"><td colspan="8">보조공법 및 기타 소계</td><td class="n"${XA('esa', sumF(EN.map(x => x + 'a')), NW, EN.length ? null : 0)}>${Wz(T.g.etcAmt)}</td><td class="n"${XA('esb', sumF(EN.map(x => x + 'b')), NW, EN.length ? null : 0)}>${Wz(A.gi.etcAmt)}</td></tr>
      <tr class="sub"><td colspan="8">합 &nbsp; &nbsp; 계</td><td class="n"${XA('gda', '={gsa}+{esa}', NW)}>${Wz(T.g.direct)}</td><td class="n"${XA('gdb', '={gsb}+{esb}', NW)}>${Wz(A.gi.direct)}</td></tr>
      <tr class="sec2"><td colspan="10">간접공사비 ( ${rInd}% )</td></tr>
      <tr class="sub"><td colspan="8">소 &nbsp; &nbsp; 계</td><td class="n"${XA('gia', `=ROUND({gda}*${rInd}/100,0)`, NW)}>${Wz(T.g.ind)}</td><td class="n"${XA('gib', '', NW, A.gi.ind)}>${Wz(A.gi.ind)}</td></tr>
      <tr class="tot"><td colspan="8">ⓐ 기 성 금 액 &nbsp; 합 계</td><td class="n"${XA('gta', '={gda}+{gia}', NW)}>${Wz(T.g.total)}</td><td class="n"${XA('gtb', '={gdb}+{gib}', NW)}>${Wz(A.gi.total)}</td></tr></table>`;

    // ---------- 오른쪽: 투입금액 (규격 · 수량 · 단가는 💰 도급금액의 투입 단가와 같은 값 — 여기서 고치면 거기도 바뀜) ----------
    const master = canMaster() && !xl;
    const ck = (it, f2, txt, cls = '', ph = '') => master ? `<input class="dri dck ${cls}" data-ck="${f2}|${it.id}" value="${esc(txt ?? '')}" placeholder="${esc(ph)}" autocomplete="off">` : esc(txt ?? '');
    // 칸 폭: 항목 이름 · 규격은 가장 긴 글자에 맞추고, 남는 폭은 금액 칸에 (표 전체 폭 626px 그대로)
    const sp = document.createElement('span'); sp.style.cssText = `position:absolute;visibility:hidden;white-space:pre;font-size:11.5px;font-family:${getComputedStyle(document.body).fontFamily}`; document.body.appendChild(sp);
    const tw = (t, b) => { sp.style.fontWeight = b ? 700 : 400; sp.textContent = String(t || ''); return sp.offsetWidth; };
    const wName = Math.min(120, Math.max(56, ...C.items.map(it => tw(it.name, 1) + 12)));
    const wSpec = Math.min(72, Math.max(34, ...C.items.map(it => tw(it.spec, 0) + 12))); sp.remove();
    const wX = master ? 26 : 0, wFix = 34 + wX + wName + wSpec + 26 + 60 + 38 * 3, wAmt = Math.max(64, Math.floor((634 - wFix) / 3));
    let Rt = `<table class="dr dr-tu"><colgroup><col style="width:34px">${master ? `<col class="xcol" style="width:${wX}px">` : ''}<col class="ncol" style="width:${wName}px;--w:${wName}px"><col class="scol" style="width:${wSpec}px;--w:${wSpec}px"><col style="width:26px"><col style="width:60px">${'<col style="width:38px">'.repeat(3)}${`<col style="width:${wAmt}px">`.repeat(3)}</colgroup>
      <tr><td class="sec" colspan="${master ? 12 : 11}">3. 투 &nbsp; 입 &nbsp; 비 <span class="xh">— 규격·수량·단가는 💰 도급금액의 투입 단가와 연결</span></td></tr>
      <tr><td class="hd" rowspan="2">구분</td><td class="hd" rowspan="2"${master ? ' colspan="2"' : ''}>항 목</td><td class="hd" rowspan="2">규 격</td><td class="hd" rowspan="2">수량</td><td class="hd" rowspan="2">단 가</td><td class="hd" colspan="3">투 입 수 량</td><td class="hd" colspan="3">투 입 금 액</td></tr>
      <tr><td class="hd">전일</td><td class="hd td">금일</td><td class="hd">누계</td><td class="hd">전 일</td><td class="hd td">금 일</td><td class="hd">누 계</td></tr>`;
    const TN = [];   // 엑셀 수식용 투입 줄 이름
    CATS.forEach(([cat, cn, cv]) => {
      const its = C.items.filter(it => it.cat === cat), n = Math.max(its.length, 1) + (master ? 2 : 1);
      Rt += `<tr><td class="lb vt" rowspan="${n}">${cv.replace(/\n/g, '<br>')}</td>${its.length ? '' : `<td colspan="${master ? 11 : 10}" class="hint c">항목 없음</td></tr>`}`;
      its.forEach((it, i) => { const qT = T.t.qty[it.id], aT = T.t.amt[it.id] || 0, qC = A.tu.qty[it.id], aC = A.tu.amt[it.id] || 0;
        // 이름이 같은 항목(예: 유류 — 경유·휘발유·등유)은 사이클 타임 구분처럼 한 칸으로 묶음
        const same = (a, b) => a && b && a.name.trim() === b.name.trim(), head = !same(its[i - 1], it);
        let span = 1; if (head) while (same(its[i + span], it)) span++;
        const tn = `t${TN.length}`; TN.push({ tn, it });
        const qtyCell = it.mode === 'lump' ? '<td class="n z"></td>' : it.mode === 'meal' ? `<td class="n au td"${XA(tn + 'q', '', NQ, qT || 0)} data-meal="1">${Qn(qT)}</td>` : `<td class="ip td n"${XA(tn + 'q', '', NQ, qT || 0)}>${inp(xl, `q|${it.id}`, nv(rep.q[it.id]) ?? '', Qn(qT), 'n')}</td>`;
        const amtCell = it.mode === 'lump' ? `<td class="ip td n"${XA(tn + 'a', '', NW, aT)}>${inp(xl, `amt|${it.id}`, nv(rep.amt[it.id]) ?? '', W(aT), 'n')}</td>` : `<td class="n b td"${XA(tn + 'a', `=TRUNC({${tn}u}*{${tn}q})`, NW)}>${W(aT)}</td>`;
        const priceTx = it.mode === 'lump' ? '' : Wz(it.mode === 'meal' ? it.price : dayPrice(it));
        const pv = it.mode === 'lump' ? null : (it.mode === 'meal' ? nv(it.price) || 0 : dayPrice(it));
        const priceCell = it.mode === 'day' || it.mode === 'meal' ? `<td class="${master ? 'ipm ' : ''}n"${XA(tn + 'u', '', '#,##0.####;-#,##0.####;', pv)}>${ck(it, 'price', master ? (nv(it.price) == null ? '' : Wz(it.price)) : priceTx, 'n', '단가')}</td>`
          : `<td class="n" title="${it.mode === 'month' ? `월 ${Wz(it.price)}원 ÷ ${it.days}일 — 💰 도급금액에서 변경` : '그날 금액을 직접 입력'}"${it.mode === 'month' ? XA(tn + 'u', `=${nv(it.price) || 0}/${nv(it.days) || 1}`, NW) : ''}>${priceTx}</td>`;
        const nameCell = !head ? '' : `<td class="nm"${span > 1 ? ` rowspan="${span}"` : ''}>${master ? `<input class="dri dck nm" data-ck="name|${it.id}" data-grp="${span}" value="${esc(it.name)}" autocomplete="off">` : esc(it.name)}</td>`;
        const trA = master ? ` data-dl="it|${it.id}|${it.cat}"` : '';
        if (i === 0) Rt = Rt.replace(/<tr><td class="lb vt" rowspan="(\d+)">([^]*?)<\/td>$/, `<tr${trA}><td class="lb vt" rowspan="$1">$2</td>`);
        Rt += `${i === 0 ? '' : `<tr${trA}>`}${master ? `<td class="x noprint">${DH('it', it.id, it.cat)}<button class="drx" data-ddel="${it.id}" title="이 항목 삭제 (투입 단가에서도 삭제)">✕</button></td>` : ''}${nameCell}
          <td class="${master ? 'ipm ' : ''}c">${ck(it, 'spec', it.spec, 'c', '')}</td><td class="${master ? 'ipm ' : ''}c">${it.mode === 'lump' || it.mode === 'meal' ? '' : ck(it, 'qty', nv(it.qty) == null ? '' : Qn(it.qty), 'c', '')}</td>${priceCell}
          <td class="n"${it.mode === 'lump' ? '' : XA(tn + 'p', '', NQ, qC == null ? 0 : qC - (qT || 0))}>${it.mode === 'lump' ? '' : Qn(qC == null ? null : qC - (qT || 0))}</td>${qtyCell}<td class="n"${it.mode === 'lump' ? '' : XA(tn + 'c', `={${tn}p}+{${tn}q}`, NQ)}>${it.mode === 'lump' ? '' : Qn(qC)}</td>
          <td class="n"${XA(tn + 'x', '', NW, aC - aT)}>${W(aC - aT)}</td>${amtCell}<td class="n"${XA(tn + 'y', `={${tn}x}+{${tn}a}`, NW)}>${W(aC)}</td></tr>`; });
      if (master) Rt += `<tr class="noprint add"><td colspan="5"><input class="drNew" data-dnew="${cat}" placeholder="+ 새 ${cn} 항목 — 이름 쓰고 Enter" title="💰 투입 단가에도 추가됩니다" autocomplete="off"></td>${'<td></td>'.repeat(6)}</tr>`;
      const cn2 = TN.filter(x => x.it.cat === cat).map(x => x.tn);
      Rt += `<tr class="sub"><td colspan="${master ? 8 : 7}">소 &nbsp; &nbsp; 계</td><td class="n"${XA(`c${cat}x`, sumF(cn2.map(x => x + 'x')), NW, cn2.length ? null : 0)}>${Wz(A.tu.cat[cat] - T.t.cat[cat])}</td><td class="n"${XA(`c${cat}a`, sumF(cn2.map(x => x + 'a')), NW, cn2.length ? null : 0)}>${Wz(T.t.cat[cat])}</td><td class="n"${XA(`c${cat}y`, sumF(cn2.map(x => x + 'y')), NW, cn2.length ? null : 0)}>${Wz(A.tu.cat[cat])}</td></tr>`;
    });
    const cs = master ? 9 : 8;
    const CK = CATS.map(c => c[0]), rHq = nv(C.rates.hq) || 0;
    Rt += `<tr class="sub"><td colspan="${cs}">직접공사비 계</td><td class="n"${XA('tdx', sumF(CK.map(c => `c${c}x`)), NW)}>${Wz(A.tu.direct - T.t.direct)}</td><td class="n"${XA('tda', sumF(CK.map(c => `c${c}a`)), NW)}>${Wz(T.t.direct)}</td><td class="n"${XA('tdy', sumF(CK.map(c => `c${c}y`)), NW)}>${Wz(A.tu.direct)}</td></tr>
      <tr class="sec2"><td colspan="${cs}">현 장 관 리 비 (간접공사비)</td><td class="n"${XA('tsx', '', NW, A.tu.site - T.t.site)}>${Wz(A.tu.site - T.t.site)}</td><td class="ip td n"${XA('tsa', '', NW, T.t.site)}>${inp(xl, 'site', nv(rep.site) ?? '', Wz(T.t.site), 'n', Wz(C.siteDaily))}</td><td class="n"${XA('tsy', '={tsx}+{tsa}', NW)}>${Wz(A.tu.site)}</td></tr>
      <tr class="sec2"><td colspan="${cs}">본 사 관 리 비 ( 금일 기성 × ${rHq}% )</td><td class="n"${XA('thx', '', NW, A.tu.hq - T.t.hq)}>${Wz(A.tu.hq - T.t.hq)}</td><td class="n"${XA('tha', `=TRUNC({gta}*${rHq}/100)`, NW)}>${Wz(T.t.hq)}</td><td class="n"${XA('thy', '={thx}+{tha}', NW)}>${Wz(A.tu.hq)}</td></tr>
      <tr class="tot"><td colspan="${cs}">ⓑ 투 입 금 액 &nbsp; 합 계</td><td class="n"${XA('ttx', '={tdx}+{tsx}+{thx}', NW)}>${Wz(A.tu.total - T.t.total)}</td><td class="n"${XA('tta', '={tda}+{tsa}+{tha}', NW)}>${Wz(T.t.total)}</td><td class="n"${XA('tty', '={tdy}+{tsy}+{thy}', NW)}>${Wz(A.tu.total)}</td></tr></table>`;

    if (xl) { const hf = sumF(TN.filter(x => (x.it.cat === 'eq' || x.it.cat === 'lab') && canQty(x.it)).map(x => x.tn + 'q'));   // 식대 인원 = 장비 + 노무 금일 수량
      Rt = Rt.replace(/(data-x="(t\d+)q") data-nf="([^"]*)" data-v="[^"]*" data-meal="1"/g, (m0, a1, nm, nf) => hf ? `${a1} data-f="${esc(hf)}" data-nf="${nf}"` : m0); }
    h += `<div class="dr-cols"><div class="dr-l">${L}</div><div class="dr-r">${Rt}</div></div>`;
    if (nv(C.base.gi) || nv(C.base.tu)) h += `<div class="dr-foot">※ 누계에 앱 사용 전 금액 포함 — 기성 ${Wz(C.base.gi)}원 · 투입 ${Wz(C.base.tu)}원 (💰 도급금액에서 변경)</div>`;
    h += `</div>`;
    return { html: h, saved };
  }

  async function renderDaily() {
    const host = document.getElementById('drSheet');
    if (!canMaster()) { host.innerHTML = '<div class="card">🔒 작업일보는 관리자만 볼 수 있습니다.</div>'; return; }
    if (!DR.loaded) { host.innerHTML = '<div class="hint" style="padding:20px">불러오는 중…</div>'; try { await load(); } catch (e) { host.innerHTML = `<div class="card">⚠️ ${esc(e.message)}</div>`; return; } }
    if (!DR.date) DR.date = iso(new Date());
    Object.keys(DR.cyc).forEach(x => { if (x.endsWith('|' + DR.date)) delete DR.cyc[x]; });   // 사이클 타임에서 스티커를 고쳤을 수 있으니 이 날짜는 다시 읽음
    await loadCycle([DR.date]);
    const dEl = document.getElementById('drDate'); dEl.value = DR.date; periodLabelFor(DR.date, document.getElementById('drMon'), document.getElementById('drPC'));
    document.getElementById('drToday').classList.toggle('on', DR.date === iso(new Date()));
    const _ae = document.activeElement, keep = (_ae && _ae.dataset) ? (_ae.dataset.dk || _ae.dataset.rk || null) : null;
    const { html, saved } = buildDaily(false);
    document.getElementById('drState').innerHTML = saved ? '✅ 저장된 작업일보' : `📝 아직 저장 안 된 날짜 — 장비·노무·경비 수량은 <b>${prevRepDate(DR.date) ? '전날 작업일보' : '도급금액의 기본 수량'}</b>에서 미리 채워 보여줍니다. 아무 칸이나 고치면 저장됩니다.`;
    document.getElementById('drDel').hidden = !saved;
    host.innerHTML = html; dashNil(host);
    if ([...host.querySelectorAll('.dr-top td.na')].some(t => t.textContent.trim() === '-'))   // 투입은 있는데 기성이 0원
      document.getElementById('drState').insertAdjacentHTML('beforeend', ' <span class="dr-warn">⚠️ 기성금액이 0원이라 투입률을 계산할 수 없습니다 — 💰 도급금액 및 단위수량의 <b>단가 묶음</b>에 m당 단가를 넣어 주세요.</span>');
    host.querySelectorAll('textarea.drec').forEach(t => { if (t.__autoH) return; t.__autoH = 1;
      t.addEventListener('input', () => fitMemo(t)); });
    fitSheet(host); fitNums(host); outlineToday(host); autoHeights(host);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => fitNums(host));
    if (keep) { const el = host.querySelector(`[data-dk="${CSS.escape(keep)}"], [data-rk="${CSS.escape(keep)}"]`); if (el) el.focus(); }
    autoHeights(host);
  }
  // 입력 → 작업일보 (저장 안 된 날은 미리보기 값을 그대로 저장하면서 시작)
  // 메모장 높이: 내용에 맞춰 늘림 (줄어들지는 않게, 너무 길어지면 안에서 스크롤)
  function fitMemo(t) { t.style.height = '21px'; const h = Math.min(Math.max(t.scrollHeight, 21), 200);
    t.style.height = h + 'px'; t.style.overflowY = t.scrollHeight > 200 ? 'auto' : 'hidden'; }
  function autoHeights(root) { (root || document).querySelectorAll('textarea.drec').forEach(fitMemo); }
  // 타이핑하는 동안 높이 맞추기 (다시 그리면 입력 칸이 사라지므로)
  document.addEventListener('input', e => { if (e.target && e.target.classList && e.target.classList.contains('drec')) autoHeights(e.target.closest('#drSheet')); });
  function setField(key, raw) {
    const d = DR.date; if (!DR.R[d]) DR.R[d] = carryReport(d);
    const r = DR.R[d], [a, b, c] = key.split('|');
    if (a === 'weather') r.weather = String(raw).slice(0, 20);
    else if (['note', 'note2', 'ex1', 'ex2'].includes(a)) r[a] = String(raw).slice(0, 500);
    else if (a === 'bl') { r.bl = r.bl || {}; const v = P(raw); if (v == null) delete r.bl[`${b}|${c}`]; else r.bl[`${b}|${c}`] = v; }
    else if (a === 'tm') { const k = `${b}|${c}`, f2 = key.split('|')[3], o = r.tm[k] = r.tm[k] || {};
      if (f2 === 'type' && (!o.work || o.work === tmDesc(o.type))) delete o.work;   // TYPE을 바꾸면 자동으로 들어간 작업내용도 새 TYPE 것으로
      if (f2 === 'work' && String(raw).trim() === tmDesc(o.type)) { delete o.work; }   // TYPE 작업내용과 같으면 자동 값으로 둠
      else o[f2] = (f2 === 'm' || f2 === 'bl') ? P(raw) : String(raw); }
    else if (a === 'site') r.site = P(raw);
    else { const v = P(raw), o = a === 'etc' ? r.etc : a === 'q' ? r.q : r.amt; if (v == null) delete o[b]; else o[b] = v; }
    saveReport(d); renderDaily();
  }
  function moveDate(n) { DR.date = n === 0 ? iso(new Date()) : addDays(DR.date, n); renderDaily(); }
  // 작업일보의 규격·수량·단가·이름 = 투입 단가 (같은 항목)
  function setItem(key, raw) {
    const [f2, id] = key.split('|'), it = DR.C.items.find(x => x.id === id); if (!it) return;
    if (f2 === 'name') { const v = String(raw).trim().slice(0, 60); if (!v) return renderDaily();
      // 묶인 칸의 이름을 고치면 묶음 전체 이름이 같이 바뀜
      const L = DR.C.items.filter(x => x.cat === it.cat), i = L.indexOf(it), old = it.name.trim();
      for (let j = i; j < L.length && L[j].name.trim() === old; j++) L[j].name = v; }
    else if (f2 === 'spec') it.spec = String(raw).trim().slice(0, 30);
    else it[f2] = P(raw);
    saveContract(); renderDaily();
  }
  function newItem(cat, name) {
    name = String(name || '').trim(); if (!name) return;
    const it = { id: uid(), cat, name: name.slice(0, 60), spec: '', mode: cat === 'exp' ? 'month' : 'day', price: null, days: cat === 'lab' ? 25 : 26, qty: null, memo: '' };
    const L = DR.C.items; let at = -1; L.forEach((x, j) => { if (x.cat === cat && x.name.trim() === it.name) at = j; });
    if (at >= 0) { L.splice(at + 1, 0, it); it.mode = L[at].mode; it.days = L[at].days; } else L.push(it);   // 같은 이름 뒤에 붙여 한 칸으로 묶음
    saveContract(); renderDaily();
    toast(`‘${it.name}’ 항목을 추가했습니다 — 💰 도급금액 투입 단가에도 들어갔습니다.`);
    setTimeout(() => document.querySelector(`[data-ck="spec|${it.id}"]`)?.focus(), 0);
  }
  function addItem(cat) {
    const name = prompt(`새 ${CATS.find(c => c[0] === cat)[1]} 항목 이름`); if (!name || !name.trim()) return;
    DR.C.items.push({ id: uid(), cat, name: name.trim().slice(0, 60), spec: '', mode: cat === 'mat' ? 'day' : 'month', price: null, days: cat === 'lab' ? 25 : 26, qty: null, memo: '' });
    saveContract(); renderDaily(); toast('항목을 추가했습니다 — 단가는 💰 도급금액에서 넣어 주세요.');
  }
  function delItem(id) {
    const it = DR.C.items.find(x => x.id === id); if (!it) return;
    if (!confirm(`‘${it.name}’ 항목을 삭제할까요?\n지난 날짜 작업일보의 투입금액·누계에서도 빠집니다.`)) return;
    DR.C.items = DR.C.items.filter(x => x.id !== id); saveContract(); render();
  }

  /* ---------- 도급금액 그리기 ---------- */
  // 요율 · 기본값 — ⚙️ 설정 · 백업 탭에 표시
  function renderRates() {
    const host = document.getElementById('prRates'); if (!host) return;
    if (!canMaster()) { host.innerHTML = ''; return; }
    if (!DR.loaded) { load().then(renderRates).catch(() => {}); return; }
    const C = DR.C, I = (key, v, w = 90) => `<input class="pri" data-pk="${key}" value="${esc(v == null ? '' : (typeof v === 'number' ? v.toLocaleString('ko-KR', { maximumFractionDigits: 4 }) : v))}" style="width:${w}px" autocomplete="off">`;
    host.innerHTML = `<div class="card"><h2>⚙️ 요율 · 기본값 <span class="hint">작업일보 · 도급금액 계산에 씀</span></h2><div class="pr-rates">
      <label>간접공사비 ${I('rates|ind', C.rates.ind, 60)} %</label><label>본사관리비 ${I('rates|hq', C.rates.hq, 60)} % <span class="hint">(금일 기성 합계 ×)</span></label>
      <label>현장관리비 1일 ${I('siteDaily', C.siteDaily, 110)} 원</label>
      <label>앱 사용 전 누계 — 기성 ${I('base|gi', C.base.gi, 130)} 원 · 투입 ${I('base|tu', C.base.tu, 130)} 원</label></div></div>`;
  }
  // 도급금액 및 단위수량: 표로 펼쳐 보기 — 맨 위 목차(제목 + 특이사항)를 누르면 그 표로 이동
  function prCards() {
    const tab = document.getElementById('tab-price'); if (!tab) return;
    const cards = [...document.querySelectorAll('#prSheet > .card:not(.warnc), #prSheet .two-c > .card'), ...tab.querySelectorAll(':scope > .card')];
    tab.querySelectorAll('.pr-index, .pr-sub').forEach(x => x.remove());
    const nav = document.createElement('div'); nav.className = 'pr-index';
    // 기성 · 투입 하위 탭: 투입 단가(작업일보 투입금액)는 투입, 나머지는 기성
    const pgOf = c => c.closest('.two-c') || /^\s*🧾/.test((c.querySelector('h2') || {}).textContent || '') ? 'tp' : 'gs';
    cards.forEach(c => { c.dataset.pg = pgOf(c); });
    document.querySelectorAll('#prSheet .two-c').forEach(w => { w.dataset.pg = [...w.children].every(c => c.dataset.pg === 'tp') ? 'tp' : ''; });
    const hasTp = canMaster() && cards.some(c => c.dataset.pg === 'tp');
    let sub = hasTp ? (DR.prSub || localStorage.getItem('gtx.prSub') || 'gs') : 'gs'; if (sub !== 'tp') sub = 'gs';
    tab.dataset.sub = sub;
    const sb = document.createElement('div'); sb.className = 'pr-sub noprint'; sb.setAttribute('role', 'tablist');
    sb.innerHTML = `<button type="button" data-prsub="gs" role="tab" class="${sub === 'gs' ? 'on' : ''}">💹 기성 <span class="hint">방향 · 설계량 · 단가 묶음 · 단위수량 · 기타 작업 · 보조공법</span></button>${hasTp ? `<button type="button" data-prsub="tp" role="tab" class="${sub === 'tp' ? 'on' : ''}">🧾 투입 <span class="hint">투입 단가 · 작업일보 투입금액</span></button>` : ''}`;
    cards.forEach((c, i) => { const key = c.dataset.prk || (c.dataset.prk = `s${i}`), h2 = c.querySelector('h2');
      c.classList.add('pr-sec'); c.id = `pr-${key}`;
      const title = h2 ? [...h2.childNodes].filter(n => !(n.classList && (n.classList.contains('hint') || n.classList.contains('prn')))).map(n => n.textContent).join('').split(' — ')[0].trim() : key;
      const note = c.dataset.note || '';
      if (h2) { h2.querySelector('.prn')?.remove(); if (note) h2.insertAdjacentHTML('beforeend', `<span class="prn">${esc(note)}</span>`); }
      nav.insertAdjacentHTML('beforeend', `<a href="#pr-${key}" data-prgo="${key}" data-pg="${c.dataset.pg}"${note ? ' class="has"' : ''}>${esc(title)}${note ? `<i>${esc(note)}</i>` : ''}</a>`); });
    tab.prepend(nav); tab.prepend(sb);
    cards.forEach(tidyCard);
  }
  // 카드 정리: 제목 옆엔 짧은 부제만, 긴 설명은 ‘ℹ️ 설명’(접힘)으로, CSV 열 안내는 마우스를 올리면 보이게
  const SUBT = [[/방향 설정/, '굴진방향 · 공종 · 설계 연장 · 기초값'], [/단가 묶음/, 'TYPE별 연장 · m당 기성 단가'], [/단위수량/, 'TYPE별 1회 굴진 기준'],
    [/기타 작업/, '작업내용 입력의 TYPE 목록에 추가'], [/보조공법/, '작업내용 입력 목록 · 기성 단가'], [/투입 단가/, '작업일보 투입금액 항목']];
  function tidyCard(c) {
    const h2 = c.querySelector(':scope > h2'); if (!h2) return;
    let more = c.querySelector(':scope > details.pr-more');
    const add = html => { if (!html || !html.trim()) return; if (!more) { more = document.createElement('details'); more.className = 'pr-more noprint'; more.innerHTML = '<summary>ℹ️ 설명</summary><div></div>'; h2.after(more); } more.lastElementChild.insertAdjacentHTML('beforeend', `<p>${html}</p>`); };
    if (!h2.dataset.tidy) { h2.dataset.tidy = 1;
      // 제목 글 중 ‘ — ’ 뒤 설명과 .hint 를 접힌 설명으로
      const tn = [...h2.childNodes].find(n => n.nodeType === 3 && n.textContent.includes(' — '));
      if (tn) { const [a0, ...b] = tn.textContent.split(' — '); tn.textContent = a0 + ' '; add(esc(b.join(' — '))); }
      h2.querySelectorAll(':scope > .hint').forEach(x => { add(x.innerHTML.replace(/^\s*[—-]\s*/, '')); x.remove(); });
      const tt = h2.textContent, st = (SUBT.find(([re]) => re.test(tt)) || [])[1];
      if (st) h2.querySelector('.prn') ? h2.querySelector('.prn').insertAdjacentHTML('beforebegin', `<span class="hint pr-st">${st}</span>`) : h2.insertAdjacentHTML('beforeend', `<span class="hint pr-st">${st}</span>`);
    }
    // 카드 안 긴 안내문(표 밖)도 접힌 설명으로
    c.querySelectorAll('p.hint, .row > span.hint, .row > .hint').forEach(x => { if (x.closest('table, details, .csvbar') || x.id || x.textContent.trim().length < 36) return; add(x.innerHTML); x.remove(); });
    c.querySelectorAll('.csvbar > .hint').forEach(x => { x.closest('.csvbar').title = x.textContent.trim(); x.remove(); });
  }
  document.addEventListener('click', e => { const b = e.target.closest('[data-prsub]'); if (!b) return;
    DR.prSub = b.dataset.prsub; try { localStorage.setItem('gtx.prSub', DR.prSub); } catch (_) {}
    prCards(); document.querySelector('main')?.scrollTo({ top: 0 }); });
  document.addEventListener('click', e => { const a = e.target.closest('[data-prgo]'); if (!a) return; e.preventDefault();
    document.getElementById(`pr-${a.dataset.prgo}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }); });
  // 작업일보에 쓰는 보조공법 및 기타 = 도급금액 및 단위수량 › 보조공법 및 기타에서 ‘작업내용 목록’에 체크한 항목만
  function etcOn(e) { const n = String(e && e.name || '').trim(); return !!n && (S.aux || []).some(a => String(a[0] || '').trim() === n); }
  // 보조공법 및 기타 — 보조공법(작업내용 입력 목록 · 약어)과 보조공법 및 기타(작업일보 기성 단위 · 단가)를 한 표에서
  function auxRows() {
    const C = DR.C, nm = x => String(x || '').trim(), rows = [], usedA = new Set();
    (C ? C.etc : []).forEach(e => { const ai = S.aux.findIndex((a, i) => !usedA.has(i) && nm(a[0]) && nm(a[0]) === nm(e.name)); if (ai >= 0) usedA.add(ai); rows.push({ e, ai }); });
    S.aux.forEach((a, i) => { if (!usedA.has(i)) rows.push({ e: null, ai: i }); });
    return rows;
  }
  function renderAux() {
    const tb = document.getElementById('auxTable'); if (!tb) return;
    const m = canMaster() && DR.loaded && DR.C;
    if (canMaster() && !DR.loaded) { load().then(renderAux).catch(() => {}); }
    const rows = auxRows(), X = (rk, f2, v, cls = '', ph = '') => `<input class="${cls}" data-xk="${rk}|${f2}" value="${esc(v == null ? '' : (typeof v === 'number' ? v.toLocaleString('ko-KR') : v))}" placeholder="${esc(ph)}" autocomplete="off">`;
    tb.innerHTML = `<thead><tr><th title="체크하면 작업내용 입력의 보조공법 목록에 나옴">작업내용<br>목록</th><th>공법 · 항목 이름</th><th>약어</th>${m ? '<th>단위</th><th>단가 (원)</th>' : ''}<th></th></tr></thead><tbody>${rows.map(r => {
      const rk = r.e ? `e:${r.e.id}` : `a:${r.ai}`, a = r.ai >= 0 ? S.aux[r.ai] : null, name = r.e ? r.e.name : a[0];
      return `<tr><td class="c ck"><input type="checkbox" data-xk="${rk}|list" ${a ? 'checked' : ''}></td><td>${X(rk, 'name', name, 't')}</td><td>${a ? X(rk, 'abbr', a[1], 'a') : '<span class="hint">—</span>'}</td>
        ${m ? `<td>${X(rk, 'unit', r.e ? r.e.unit : '', 'u', '단위')}</td><td>${X(rk, 'price', r.e ? r.e.price : null, 'p n', '단가')}</td>` : ''}<td><button class="btn g s" data-xdel="${rk}">삭제</button></td></tr>`; }).join('')}</tbody>`;
    auxCsv();
  }
  function auxFind(rk) {
    const [t, id] = rk.split(':'), nm = x => String(x || '').trim();
    if (t === 'e') { const e = DR.C.etc.find(x => x.id === id), ai = auxRows().find(r => r.e === e)?.ai ?? -1; return { e, ai }; }
    const ai = +id, e = DR.C ? DR.C.etc.find(x => nm(x.name) === nm(S.aux[ai][0])) || null : null; return { e, ai };
  }
  function setAux(key, t) {
    const [rk, f2] = [key.slice(0, key.lastIndexOf('|')), key.slice(key.lastIndexOf('|') + 1)], { e, ai } = auxFind(rk), v = t.type === 'checkbox' ? t.checked : String(t.value).trim();
    let sA = false, sC = false;
    if (f2 === 'name') { if (!v) return renderAux(); if (e) { e.name = v.slice(0, 60); sC = true; } if (ai >= 0) { S.aux[ai][0] = v.slice(0, 60); sA = true; } }
    else if (f2 === 'abbr') { if (ai >= 0) { S.aux[ai][1] = v.slice(0, 20); sA = true; } }
    else if (f2 === 'list') { if (v && ai < 0) { S.aux.push([e ? e.name : '', '']); sA = true; } else if (!v && ai >= 0) { S.aux.splice(ai, 1); sA = true; } }
    else if (f2 === 'unit' || f2 === 'price') { const val = f2 === 'price' ? P(v) : v.slice(0, 10);
      if (e) e[f2] = val; else if (DR.C) { DR.C.etc.push({ id: uid(), name: S.aux[ai][0], unit: f2 === 'unit' ? val : '', price: f2 === 'price' ? val : null }); }
      sC = true; }
    if (sA) save(); if (sC) saveContract();
    renderAux(); if (DR.loaded) renderPrice();
  }
  document.addEventListener('change', e => { const t = e.target; if (t.dataset && t.dataset.xk) setAux(t.dataset.xk, t); });
  document.addEventListener('click', e => { const b = e.target.closest('[data-xdel]'); if (!b) return;
    const { e: it, ai } = auxFind(b.dataset.xdel), nmv = it ? it.name : S.aux[ai][0];
    if (!confirm(`‘${nmv || '(이름 없음)'}’을(를) 삭제할까요?${it ? '\n지난 날짜 작업일보 기성(보조공법 및 기타)에서도 빠집니다.' : ''}`)) return;
    if (ai >= 0) { S.aux.splice(ai, 1); save(); } if (it) { DR.C.etc.splice(DR.C.etc.indexOf(it), 1); saveContract(); }
    renderAux(); if (DR.loaded) renderPrice(); });
  DR.addAux = () => { if (canMaster() && DR.C) { DR.C.etc.push({ id: uid(), name: '새 항목', unit: '', price: null }); saveContract(); } else { S.aux.push(['새 공법', '']); save(); } renderAux(); };
  // ---------- CSV 내보내기 · 불러오기 (도급금액 및 단위수량) ----------
  const MODE_CSV = { day: '일대', month: '월대', lump: '금액 직접', meal: '식대' };
  const modeOfCsv = (v, cat) => { const t = String(v || '').replace(/\s/g, '');
    if (/^(일대|일급|day)/i.test(t)) return 'day'; if (/^(월대|월급|month)/i.test(t)) return 'month'; if (/^(금액|직접|lump)/i.test(t)) return 'lump'; if (/^(식대|meal)/i.test(t)) return 'meal';
    if (!t) return cat === 'exp' ? 'month' : 'day'; throw new Error(`계산 방식 '${v}'을 알 수 없습니다 (일대·월대·일급·월급·금액 직접·식대).`); };
  const catOfCsv = v => { const t = String(v || '').replace(/\s/g, ''); const c = CATS.find(([k, n]) => t === n || t === k || n.startsWith(t) && t); if (!c) throw new Error(`구분 '${v}'을 알 수 없습니다 (장비·노무비·자재비·경비).`); return c[0]; };
  const sideOfCsv = v => { const t = String(v || '').replace(/\s/g, ''); if (/^(상반|상부|상|u)$/i.test(t)) return 0; if (/^(하반|하부|하|l)$/i.test(t)) return 1; if (/^(전단면|전|f)$/i.test(t)) return 2; throw new Error(`구분 '${v}'은 상반·하반·전단면 중 하나여야 합니다.`); };
  function priceCsv(host) {
    const C = DR.C, card = t => [...host.querySelectorAll('.card')].find(c => (c.querySelector('h2') || {}).textContent?.includes(t));
    const done = msg => { saveContract(); renderPrice(); return msg; };
    const G_HEAD = [...GF.map(([, n]) => n), '총연장 (m)', '굴착단면', ...WK.map(([, n]) => n + ' (원/m)'), 'm당 합계', '비고'];
    csvTools(card('단가 묶음'), { key: 'groups', file: '단가묶음_패턴별연장', head: G_HEAD, hint: '패턴별 연장 엑셀과 같은 열 · 한 묶음 = 상반·하반·전단면 세 줄 (패턴 칸은 첫 줄에만)',
      rows: () => C.groups.flatMap(g => SD.map((sd, si) => [...GF.map(([f]) => si === 0 ? gF(g)[f] || (f === 'sp' && !gF(g).sp ? (g.types || []).join('; ') : '') : ''), si === 0 ? nv(g.len) ?? '' : '', SDN[sd],
        ...WK.map(([w]) => g.p[w][si] ?? ''), WK.reduce((s, [w]) => s + (nv(g.p[w][si]) || 0), 0) || '', si === 0 ? g.name || '' : ''])),
      apply: rows => {
        const NG = GF.length, out = []; let cur = null;
        rows.forEach((r, i) => { const ln = `${i + 2}행`, head = GF.some((_, j) => r[j]) || r[NG];
          if (!r[NG + 1] && !head && !WK.some((_, j) => r[NG + 2 + j])) return;   // 빈 줄
          const si = r[NG + 1] ? sideOfCsv(r[NG + 1]) : (cur ? cur.seen.size : 0);
          if (head || !cur || cur.seen.has(si)) { if (head && !r[0]) throw new Error(`${ln}: 지보 패턴이 비어 있습니다.`);
            cur = { f: Object.fromEntries(GF.map(([f], j) => [f, (r[j] || (cur && !head ? cur.f[f] : '') || '').slice(0, 40)])), len: csvNum(r[NG], `${ln} 총연장`), name: (r[NG + 2 + WK.length + 1] || '').slice(0, 120), p: Object.fromEntries(WK.map(([w]) => [w, [null, null, null]])), seen: new Set() }; out.push(cur); }
          cur.seen.add(si); WK.forEach(([w, wn], j) => { cur.p[w][si] = csvNum(r[NG + 2 + j], `${ln} ${wn}`); });
          if (!cur.name && r[NG + 2 + WK.length + 1]) cur.name = r[NG + 2 + WK.length + 1].slice(0, 120); });
        if (!out.length) throw new Error('단가 묶음이 한 줄도 없습니다.');
        if (!confirm(`단가 묶음을 CSV의 ${out.length}줄로 바꿀까요?\n같은 TYPE 이름(지보 패턴_단면_…)의 묶음은 그대로 이어지고, TYPE별 작업내용도 유지됩니다.`)) return '취소되었습니다.';
        const usedG = new Set(); C.groups = out.map(g => { const k = GF.map(([f]) => g.f[f]).filter(Boolean).join('_'); const o = C.groups.find(x => !usedG.has(x.id) && gKey(x) === k); const id = o ? o.id : uid(); usedG.add(id);
          return { id, name: g.name, types: o ? o.types || [] : [], f: g.f, len: g.len, p: g.p }; });
        C.groups.forEach(g => { const k = gKey(g); if (k && C.typeDesc[k] == null) C.typeDesc[k] = DESC0; });   // 새 TYPE의 작업내용은 기본 글
        return done(`단가 묶음 ${out.length}줄을 불러왔습니다.`); } });
    csvTools(card('투입 단가'), { key: 'items', file: '투입단가', head: ['구분', '항목 이름', '규격', '수량', '계산 방식', '단가 / 월 금액 (원)', '일수'], hint: '계산 방식: 일대·월대(노무비는 일급·월급)·금액 직접·식대',
      rows: () => C.items.map(it => [CATS.find(c => c[0] === it.cat)[1], it.name, it.spec || '', it.qty ?? '', it.cat === 'lab' && (it.mode === 'day' || it.mode === 'month') ? MODE_CSV[it.mode].replace('대', '급') : MODE_CSV[it.mode], it.price ?? '', it.mode === 'month' ? it.days ?? '' : '']),
      apply: rows => {
        const used = new Set(), L = rows.map((r, i) => { const ln = `${i + 2}행`, cat = catOfCsv(r[0]); if (!r[1]) throw new Error(`${ln}: 항목 이름이 비어 있습니다.`);
          const mode = modeOfCsv(r[4], cat), spec = (r[2] || '').slice(0, 30), name = r[1].slice(0, 60);
          const old = C.items.find(x => !used.has(x.id) && x.cat === cat && x.name.trim() === name && (x.spec || '') === spec) || C.items.find(x => !used.has(x.id) && x.cat === cat && x.name.trim() === name);
          const id = old ? old.id : uid(); used.add(id);
          return { id, cat, name, spec, qty: csvNum(r[3], `${ln} 수량`), mode, price: csvNum(r[5], `${ln} 단가`), days: csvNum(r[6], `${ln} 일수`) ?? (old ? old.days : (cat === 'lab' ? 25 : 26)), memo: old ? old.memo || '' : '' }; });
        const lost = C.items.filter(x => !used.has(x.id));
        if (!confirm(`투입 단가를 CSV의 ${L.length}개 항목으로 바꿀까요?${lost.length ? `\n\n⚠️ CSV에 없는 ${lost.length}개 항목(${lost.slice(0, 5).map(x => x.name).join(', ')}${lost.length > 5 ? ' …' : ''})은 지워지고, 지난 작업일보 투입금액에서도 빠집니다.` : ''}`)) return '취소되었습니다.';
        C.items = L; normItems(C); return done(`투입 단가 ${L.length}개 항목을 불러왔습니다.`); } });
  }
  function auxCsv() {
    const card = document.getElementById('auxTable')?.closest('.card'); if (!card) return;
    const m = canMaster() && DR.C;
    csvTools(card, { key: 'aux', file: '보조공법및기타', head: ['작업내용 목록 (O/X)', '공법 · 항목 이름', '약어', ...(m ? ['단위', '단가 (원)'] : [])], hint: '단위·단가를 넣으면 작업일보 기성 보조공법 및 기타에 들어감',
      rows: () => auxRows().map(r => { const a = r.ai >= 0 ? S.aux[r.ai] : null; return [a ? 'O' : 'X', r.e ? r.e.name : a[0], a ? a[1] : '', ...(m ? [r.e ? r.e.unit || '' : '', r.e ? r.e.price ?? '' : ''] : [])]; }),
      apply: rows => {
        const L = rows.map((r, i) => { if (!r[1]) throw new Error(`${i + 2}행: 이름이 비어 있습니다.`); return { list: csvOX(r[0]), name: r[1].slice(0, 60), abbr: (r[2] || '').slice(0, 20), unit: m ? (r[3] || '').slice(0, 10) : null, price: m ? csvNum(r[4], `${i + 2}행 단가`) : null }; });
        if (!confirm(`보조공법 및 기타를 CSV의 ${L.length}줄로 바꿀까요?`)) return '취소되었습니다.';
        S.aux = L.filter(x => x.list).map(x => [x.name, x.abbr]); save();
        if (m) { const usedE = new Set(); DR.C.etc = L.filter(x => x.unit || x.price != null).map(x => { const o = DR.C.etc.find(e => e.name === x.name && !usedE.has(e.id)); const id = o ? o.id : uid(); usedE.add(id); return { id, name: x.name, unit: x.unit, price: x.price }; }); saveContract(); }
        renderAux(); if (DR.loaded) renderPrice(); return `보조공법 및 기타 ${L.length}줄을 불러왔습니다.`; } });
  }
  function renderPrice() {
    const host = document.getElementById('prSheet');
    { const uc = document.querySelector('[data-ucard]'), dc = document.querySelector('[data-dcard]'); if (uc && host.contains(uc)) host.after(uc); if (dc && host.contains(dc)) host.before(dc); }   // 다시 그리기 전에 단위수량 카드를 꺼내 둠 (innerHTML로 지워지지 않게)
    if (!canMaster()) { host.innerHTML = ''; prCards(); return; }   // 작업자: 단위수량만 보임
    if (!DR.loaded) { host.innerHTML = '<div class="hint" style="padding:20px">불러오는 중…</div>'; load().then(renderPrice).catch(e => { host.innerHTML = `<div class="card">⚠️ ${esc(e.message)}</div>`; }); return; }
    const C = DR.C, I = (key, v, w = 90, ph = '') => `<input class="pri" data-pk="${key}" value="${esc(v == null ? '' : (typeof v === 'number' ? v.toLocaleString('ko-KR', { maximumFractionDigits: 4 }) : v))}" style="width:${w}px" placeholder="${esc(ph)}" autocomplete="off">`;
    // 전단면에 값이 있으면 같은 줄(열)의 상반·하반 칸은 잠금
    const LK = (lock, html) => lock ? html.replace('<input ', '<input disabled data-lk="1" title="전단면 입력 중 — 상반·하반 잠김" ') : html;
    const types = S.units.map(u => u.type).filter(Boolean), free = types.filter(t => !groupOf(t));
    let h = '';
    if (DR.fresh) h += `<div class="card warnc">🆕 아직 저장된 도급금액이 없습니다 — 기본 항목 이름만 넣어 두었습니다. 단가를 넣으면 바로 저장됩니다.</div>`;
    // 굴진 설계량(연장, m)은 📏 방향 설정 · 굴진 설계량 · 기초값 표(app.html renderSettings)의 공종 옆 칸에서 입력
    const onDirs = dirsOn();
    // 단가 묶음 (패턴별 연장 엑셀과 같은 칸)
    const gTypes = [...new Set(C.groups.map(gKey).filter(Boolean))];
    h += `<div class="card"><h2>💰 단가 묶음 — 패턴별 연장 · m당 기성 단가 <span class="hint">지보 패턴 · 단면 · 발파 패턴 · 굴진방향 · 구분 · 선형 TYPE을 '_'로 이은 이름이 TYPE이 됩니다 · 작업내용 입력의 시공 TYPE이 이 이름(또는 지보 패턴)과 같으면 굴진 m × 단가가 기성금액 · 전단면 단가를 넣으면 상반·하반은 잠깁니다</span></h2>
      ${free.length ? `<div class="pr-free">⚠️ 단가 묶음에 없는 단위수량 TYPE ${free.length}개: ${free.map(t => `<span>${esc(t)}</span>`).join('')}</div>` : ''}
      <datalist id="prSpL">${[...new Set([...types, ...C.groups.map(g => gF(g).sp).filter(Boolean)])].map(t => `<option value="${esc(t)}">`).join('')}</datalist>
      ${GF.slice(1).map(([f]) => `<datalist id="prGL_${f}">${[...new Set(C.groups.map(g => gF(g)[f]).filter(Boolean))].map(t => `<option value="${esc(t)}">`).join('')}</datalist>`).join('')}
      <div class="scroll"><table class="in pr-t pr-g"><tr><th></th>${GF.map(([, n]) => `<th>${n}</th>`).join('')}<th>총연장<br><span class="hint">m</span></th><th>굴착단면</th>${WK.map(([, n]) => `<th>${n}<br><span class="hint">원/m</span></th>`).join('')}<th>m당 합계</th><th>비고</th><th></th></tr>`;
    C.groups.forEach((g, gi) => {
      const F = gF(g), key = gKey(g), legacy = !F.sp && (g.types || []).length;
      SD.forEach((sd, si) => {
        const tot = WK.reduce((s, [w]) => s + (nv(g.p[w][si]) || 0), 0);
        h += `<tr class="pg ${gi % 2 ? 'pg-b' : 'pg-a'}${si === 0 ? ' gtop' : ''}${si === 2 ? ' gend' : ''}" data-dl="grp|${g.id}">${si === 0 ? `<td rowspan="3" class="dhc">${DH('grp', g.id)}</td>
          ${GF.map(([f], fi) => `<td rowspan="3" class="gf">${`<input class="pri" data-pk="g|${gi}|f|${f}" value="${esc(F[f] || '')}" list="${fi ? 'prGL_' + f : 'prSpL'}" style="width:${({ sp: 76, sec: 86, bp: 52, dir: 62, kind: 66, line: 70 })[f]}px;text-align:center" placeholder="${fi ? '' : '지보 패턴'}" autocomplete="off">`}${fi === 0 && legacy ? `<div class="hint gold" title="예전 단가 묶음의 TYPE — 그대로 기성에 연결됨">${g.types.map(esc).join(', ')}</div>` : ''}</td>`).join('')}
          <td rowspan="3">${I(`g|${gi}|len`, g.len, 52)}</td>` : ''}
          <td class="c">${SDN[sd]}</td>${WK.map(([w]) => `<td>${LK(si < 2 && nv(g.p[w][2]) != null, I(`g|${gi}|p|${w}|${si}`, g.p[w][si], 80))}</td>`).join('')}<td class="n"><b>${W(tot)}</b></td>
          ${si === 0 ? `<td rowspan="3">${I(`g|${gi}|name`, g.name, 110)}</td><td rowspan="3"><button class="btn g s" data-gdel="${gi}">삭제</button></td>` : ''}</tr>`; });
      h += `<tr class="pg gkey ${gi % 2 ? 'pg-b' : 'pg-a'}" data-dl="grp|${g.id}"><td></td><td colspan="${GF.length + 5 + WK.length}" class="gk">TYPE: <b>${key ? esc(key) : '<span class="hint">지보 패턴을 넣어 주세요</span>'}</b>${key && C.groups.filter(x => gKey(x) === key).length > 1 ? ` <span class="hint">· 같은 TYPE ${C.groups.filter(x => gKey(x) === key).length}줄 — 기성 단가는 첫 줄을 씁니다</span>` : ''}</td></tr>`; });
    const totLen = C.groups.reduce((s, g) => s + (nv(g.len) || 0), 0);
    h += `</table></div><div class="row" style="margin-top:8px"><button class="btn g" id="prAddG">+ 단가 묶음 추가</button><span class="hint">총연장 합계 ${Q(totLen, 1)} m · 상반·하반·전단면 중 쓰지 않는 칸은 비워 두세요 (강지보는 상반만 넣는 식) · 새 줄은 위 줄의 단면·발파 패턴 등을 이어받습니다</span></div></div>`;
    // TYPE별 작업내용은 단위수량 표(📐 단위수량 · 작업내용)에서 함께 입력 — app.html renderUnits
    h += `<div class="two-c">`;
    // 투입 단가
    h += `<div class="card"><h2>🧾 투입 단가 <span class="hint">작업일보 투입금액의 항목 — 여기서 추가·삭제하면 작업일보에도 바로 반영</span></h2>`;
    CATS.forEach(([cat, cn]) => {
      const its = C.items.map((it, i) => [it, i]).filter(([it]) => it.cat === cat);
      h += `<h3 class="pr-h3">${cn}</h3><table class="in pr-t pr-it"><tr><th></th><th>항목 이름</th><th>규격</th><th>수량</th><th>계산 방식</th><th>단가 / 월 금액 (원)</th><th>일수</th><th>1일 단가</th><th></th></tr>
        ${its.map(([it, i], j) => { const same = (a, b) => a && b && a[0].name.trim() === b[0].name.trim(), head = !same(its[j - 1], its[j]); let span = 1; if (head) while (same(its[j + span], its[j])) span++;
          return `<tr data-dl="it|${it.id}|${it.cat}"><td class="nowrap dhc">${DH('it', it.id, it.cat)}</td>${head ? `<td${span > 1 ? ` rowspan="${span}" class="grpn"` : ''}>${I(`i|${i}|name`, it.name, 130)}</td>` : ''}<td>${I(`i|${i}|spec`, it.spec, 60)}</td><td>${canQty(it) ? I(`i|${i}|qty`, it.qty, 54) : ''}</td>
          <td><select data-pk="i|${i}|mode">${Object.entries(modesOf(cat)).map(([m, l]) => `<option value="${m}"${it.mode === m ? ' selected' : ''}>${l}</option>`).join('')}</select></td>
          <td>${it.mode === 'lump' ? '<span class="hint">그날 금액을 작업일보에 직접</span>' : I(`i|${i}|price`, it.price, 120, it.mode === 'month' ? '월 금액' : it.mode === 'meal' ? '1인 식대' : '1일 단가')}</td>
          <td>${it.mode === 'month' ? I(`i|${i}|days`, it.days, 44) : ''}</td><td class="n">${canQty(it) ? Wz(dayPrice(it)) : it.mode === 'meal' ? Wz(it.price) + ' × 인원' : ''}</td>
          <td class="nowrap"><button class="btn g s" data-pmv="${it.id}|-1" title="위로">▲</button><button class="btn g s" data-pmv="${it.id}|1" title="아래로">▼</button><button class="btn g s" data-idel="${i}">✕</button></td></tr>`; }).join('')}</table>
        <button class="btn g s" data-iadd="${cat}" style="margin:6px 0 4px">+ ${cn} 항목 추가</button>`; });
    h += `<p class="hint">· <b>일대 · 일급</b>: 1일 단가 × 그날 수량 · <b>월대 · 월급</b>: 월 금액 ÷ 일수(장비 26일·노무 25일 등) × 그날 수량 (노무비는 월급 · 일급) · <b>금액 직접</b>: 화약·외주처럼 그날 들어간 금액을 바로 입력 · <b>식대</b>: 1인 식대 × (그날 장비 + 노무 수량) · 이름이 같은 항목(예: 유류 — 경유 · 휘발유 · 등유, 신호수 — 장비 · 교통/주)은 한 칸으로 묶입니다 · <b>⠿</b>를 끌거나 ▲▼로 같은 분류 안에서 위치를 옮깁니다 (작업일보와 같은 순서)<br>· <b>규격 · 수량 · 단가 · 이름은 작업일보 투입 칸과 같은 값</b>입니다 (어느 쪽에서 고쳐도 같이 바뀜). 작업일보에서 새 항목을 넣으면 여기에도 추가됩니다.<br>· 수량은 새 항목이 작업일보에 처음 들어갈 때의 금일 수량이 되고, 그 뒤로는 전날 작업일보의 금일 수량을 이어받습니다 (자재는 매일 0에서 시작).</p></div></div>`;
    host.innerHTML = h;
    // 카드 특이사항 (있을 때만 제목 옆에)
    const cardOf = t => [...host.querySelectorAll('.card')].find(c => (c.querySelector('h2') || {}).textContent?.includes(t));
    const setN = (t, n) => { const c = cardOf(t); if (c && n) c.dataset.note = n; };
    const noDesign = onDirs.filter(k => !SD.some(sd => nv(((C.design || {})[k] || {})[sd])));
    setN('방향 설정', noDesign.length ? `설계량 없는 방향: ${noDesign.map(dirTitle).join(', ')}` : '');
    const noSp = C.groups.filter(g => !gF(g).sp).length;
    setN('단가 묶음', [`${C.groups.length}줄`, free.length ? `⚠️ 단가 묶음에 없는 단위수량 TYPE ${free.length}개` : '', noSp ? `지보 패턴 빈 줄 ${noSp}개` : ''].filter(Boolean).join(' · '));
    const noP = C.items.filter(it => it.mode !== 'lump' && nv(it.price) == null);
    setN('투입 단가', noP.length ? `단가 없는 항목 ${noP.length}개` : '');
    const noE = C.etc.filter(e => nv(e.price) == null);
    priceCsv(host); renderRates(); if (typeof renderUnits === 'function') renderUnits();
    // 📐 단위수량 · 작업내용 카드를 💰 단가 묶음 바로 밑으로
    const uc = document.querySelector('[data-ucard]'), gc = [...host.querySelectorAll(':scope > .card')].find(c => /단가 묶음/.test(c.querySelector('h2')?.textContent || ''));
    if (uc && gc) gc.after(uc);
    const dc = document.querySelector('[data-dcard]');   // 📏 방향 설정 · 굴진 설계량 · 기초값은 맨 위 (단가 묶음 바로 앞)
    if (dc && gc) gc.before(dc);
    if (typeof renderSettings === 'function') renderSettings();   // 공종 옆 굴진 설계량 칸 (도급금액을 불러온 뒤)
    prCards();   // 단위수량 표의 작업내용 칸은 도급금액을 불러온 뒤에 나옴
  }
  function setPrice(key, raw) {
    const C = DR.C, k = key.split('|'), num = P(raw), txt = String(raw ?? '').trim();
    if (k[0] === 'rates') C.rates[k[1]] = num ?? 0;
    else if (k[0] === 'siteDaily') C.siteDaily = num ?? 0;
    else if (k[0] === 'base') C.base[k[1]] = num ?? 0;
    else if (k[0] === 'design') { C.design[k[1]] = C.design[k[1]] || {}; C.design[k[1]][k[2]] = num; }
    else if (k[0] === 'desc') { if (txt) C.typeDesc[k.slice(1).join('|')] = txt; else delete C.typeDesc[k.slice(1).join('|')]; }
    else if (k[0] === 'g') { const g = C.groups[+k[1]];
      if (k[2] === 'name') g.name = txt;   // 비고
      else if (k[2] === 'len') g.len = num;
      else if (k[2] === 'f') { const old = gKey(g); gF(g)[k[3]] = txt.slice(0, 40); const nk = gKey(g);
        if (old && nk && old !== nk && C.typeDesc[old] != null && C.typeDesc[nk] == null) { C.typeDesc[nk] = C.typeDesc[old]; delete C.typeDesc[old]; } }   // 이름이 바뀌면 작업내용도 따라감
      else g.p[k[3]][+k[4]] = num; }
    else if (k[0] === 'e') { const e = C.etc[+k[1]]; e[k[2]] = k[2] === 'price' ? num : txt; }
    else if (k[0] === 'i') { const it = C.items[+k[1]], f2 = k[2];
      if (f2 === 'name') { if (!txt) return renderPrice(); const L = C.items.filter(x => x.cat === it.cat), j = L.indexOf(it), old = it.name.trim(); for (let x = j; x < L.length && L[x].name.trim() === old; x++) L[x].name = txt.slice(0, 60); }
      else it[f2] = ['price', 'days', 'qty'].includes(f2) ? num : txt; }
    saveContract(); renderPrice();
  }

  /* ---------- 이벤트 ---------- */
  document.addEventListener('change', e => {
    const t = e.target;
    if (t.dataset.dk) return setField(t.dataset.dk, t.value);
    if (t.dataset.ck) return setItem(t.dataset.ck, t.value);
    if (t.dataset.dsk) { const [k, f2] = t.dataset.dsk.split('|'); S.dirs[k][f2] = t.value.trim().slice(0, f2 === 'title' ? 20 : 60) || (f2 === 'title' ? DIRS[k] : ''); save(); return renderPrice(); }
    if (t.dataset.rk) {   // 미달 사유 · 특기사항 → 작업내용 입력 기록 (상반 줄에 저장)
      const [k, f2] = t.dataset.rk.split('|'), D = S.dirs[k];
      if (!D.days[DR.date]) D.days[DR.date] = blankDay();
      D.days[DR.date].u[f2] = t.value.replace(/\u0000/g, '').slice(0, 2000); save(); autoHeights(t.closest('#drSheet')); return renderDaily();
    }
    if (t.dataset.pk) return setPrice(t.dataset.pk, t.value);
    if (t.dataset.gtadd != null && t.value) { const g = DR.C.groups[+t.dataset.gtadd];
      DR.C.groups.forEach(x => { if (x !== g) x.types = x.types.filter(y => y !== t.value); });   // TYPE 하나는 묶음 하나에만
      g.types.push(t.value); saveContract(); renderPrice(); }
    if (t.id === 'drDate' && t.value) { DR.date = t.value; renderDaily(); }
  });
  document.addEventListener('keydown', e => {   // Enter → 아래 칸
    const t = e.target;
    if (e.key === 'Enter' && t.dataset && t.dataset.dnew) { e.preventDefault(); return newItem(t.dataset.dnew, t.value); } if (e.key !== 'Enter' || !t.classList || !t.classList.contains('dri') || t.tagName === 'TEXTAREA') return;   // 메모장은 Enter = 줄바꿈
    e.preventDefault(); const all = [...document.querySelectorAll('#drSheet input.dri')], i = all.indexOf(t);
    t.blur(); setTimeout(() => { const n = [...document.querySelectorAll('#drSheet input.dri')][i + 1]; if (n) n.focus(); }, 0);
  });
  document.addEventListener('click', e => {
    const t = e.target.closest('button'); if (!t) return;
    const ds = t.dataset;
    if (ds.dadd) return addItem(ds.dadd);
    if (ds.ddel) return delItem(ds.ddel);
    if (ds.dmv) { const [id, dv] = ds.dmv.split('|'); if (moveItem(id, +dv)) { saveContract(); renderDaily(); } return; }
    if (ds.pdadd) { const k = ds.pdadd, D = S.dirs[k]; const nm = prompt('새 방향 이름 (예: 종점방향)', D.title && !/^방향 \d$/.test(D.title) ? D.title : ''); if (nm == null) return;
      D.enabled = true; if (nm.trim()) D.title = nm.trim().slice(0, 20); save(); toast(`‘${dirTitle(k)}’ 방향을 추가했습니다.`); return renderPrice(); }
    if (ds.pdoff) { const k = ds.pdoff; if (!confirm(`‘${dirTitle(k)}’ 방향 사용을 끌까요?\n입력한 기록은 지워지지 않고, 다시 추가하면 그대로 나옵니다.`)) return; S.dirs[k].enabled = false; save(); return renderPrice(); }
    if (t.id === 'prAddDesc') { const nm = document.getElementById('prNewDT').value.trim().slice(0, 100), ds2 = document.getElementById('prNewDD').value.trim().slice(0, 200);
      if (!nm) return toast('TYPE 이름을 넣어 주세요.'); DR.C.typeDesc[nm] = ds2 || DESC0; saveContract(); return renderPrice(); }
    if (ds.ddesc) { if (confirm(`‘${ds.ddesc}’ 작업내용을 삭제할까요?`)) { delete DR.C.typeDesc[ds.ddesc]; saveContract(); renderPrice(); } return; }
    if (ds.pmv) { const [id, dv] = ds.pmv.split('|'); if (moveItem(id, +dv)) { saveContract(); renderPrice(); } return; }
    if (ds.iadd) { DR.C.items.push({ id: uid(), cat: ds.iadd, name: '새 항목', spec: '', mode: ds.iadd === 'mat' ? 'day' : 'month', price: null, days: ds.iadd === 'lab' ? 25 : 26, qty: null, memo: '' }); saveContract(); return renderPrice(); }
    if (ds.idel != null) { const it = DR.C.items[+ds.idel]; if (confirm(`‘${it.name}’ 항목을 삭제할까요?\n지난 날짜 작업일보의 투입금액·누계에서도 빠집니다.`)) { DR.C.items.splice(+ds.idel, 1); saveContract(); renderPrice(); } return; }
    if (ds.edel != null) { if (confirm('이 보조공법 및 기타 항목을 삭제할까요? 지난 날짜 기성에서도 빠집니다.')) { DR.C.etc.splice(+ds.edel, 1); saveContract(); renderPrice(); } return; }
    if (ds.gdel != null) { if (confirm('이 단가 묶음을 삭제할까요? 이 묶음의 TYPE은 기성에서 빠집니다.')) { DR.C.groups.splice(+ds.gdel, 1); saveContract(); renderPrice(); } return; }
    if (ds.gtdel) { const [gi, ti] = ds.gtdel.split('|').map(Number); DR.C.groups[gi].types.splice(ti, 1); saveContract(); return renderPrice(); }
    if (t.id === 'prAddG') { DR.C.groups.push({ id: uid(), name: '', types: [], f: { ...gF(DR.C.groups[DR.C.groups.length - 1] || {}) , sp: '' }, len: null, p: Object.fromEntries(WK.map(([w]) => [w, [null, null, null]])) }); saveContract(); return renderPrice(); }
    if (t.id === 'prAddE') { DR.C.etc.push({ id: uid(), name: '새 항목', unit: '', price: null }); saveContract(); return renderPrice(); }
    if (t.id === 'drPrev') return moveDate(-1);
    if (t.id === 'drNext') return moveDate(1);
    if (t.id === 'drToday') return moveDate(0);
    if (t.id === 'drPM' || t.id === 'drPN') { DR.date = periodJump(DR.date, t.id === 'drPM' ? -1 : 1); return renderDaily(); }
    if (t.id === 'drPC') { DR.date = periodNowDate(); return renderDaily(); }
    if (t.id === 'drPrint') { document.body.classList.add('pr-daily'); window.print(); return; }
    if (t.id === 'drXlsOpen') return openXls();
    if (t.id === 'dxClose') return closeXls();
    if (t.id === 'drXls') return exportDay();
    if (t.id === 'drXlsM') return exportMonth();
    if (t.id === 'drXlsSel') { const ps = document.getElementById('dxMonth').value; if (ps) return exportMonth(ps, document.getElementById('drXlsSel')); return; }
    if (t.id === 'drDel') { if (confirm(`${DR.date} 작업일보(투입 수량·명일 작업·기타 기성 수량)를 지울까요?\n작업내용 입력의 굴진 기록은 그대로 남습니다.`)) { delete DR.R[DR.date]; saveReport(DR.date); renderDaily(); } return; }
  });
  window.addEventListener('afterprint', () => document.body.classList.remove('pr-daily'));

  /* ---------- 엑셀 ---------- */
  // 금일 칸 전체를 빨간 테두리로: 머리글 ‘금일’ 칸과 같은 열에 있는 칸을 모두 금일 칸으로 보고, 위·아래 끝에 빨간 선
  // 왼쪽(작업내용·기성)과 오른쪽(투입) 아래 끝을 맞춤: 기성 표 소계 위에 빈 줄을 넣음
  function evenCols(root) {
    root.querySelectorAll('tr.pad').forEach(x => x.remove());
    const l = root.querySelector('.dr-l'), r = root.querySelector('.dr-r'), gi = root.querySelector('table.dr-gi'); if (!l || !r || !gi) return;
    const at = gi.querySelector('tr.sub'), n = gi.querySelector('colgroup').children.length; let guard = 0;
    while (r.offsetHeight - l.offsetHeight >= 21 && guard++ < 60) { const tr = document.createElement('tr'); tr.className = 'pad'; tr.innerHTML = '<td></td>'.repeat(n); gi.querySelector('tbody').insertBefore(tr, at); }
    const left = r.offsetHeight - l.offsetHeight; if (left > 1) { const tr = document.createElement('tr'); tr.className = 'pad'; tr.innerHTML = `<td style="height:${left - 1}px"></td>`.repeat(n); gi.querySelector('tbody').insertBefore(tr, at); }
  }
  // 방향키로 칸 이동 (작업일보): 위·아래 = 바로 위·아래 칸, 왼쪽·오른쪽 = 글자 끝에서 옆 칸 (화면 위치 기준이라 표가 달라도 이어짐)
  function drNav(e) {
    const el = e.target;
    if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !el.matches('#drSheet input:not([type=checkbox]):not([type=file]), #drSheet textarea.drec')) return;
    const k = e.key; if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(k)) return;
    if (el.tagName === 'TEXTAREA') {   // 여러 줄 칸: 첫 줄에서 ↑, 마지막 줄에서 ↓ 일 때만 옆 칸으로
      const v = el.value, a0 = el.selectionStart, a1 = el.selectionEnd;
      if (k === 'ArrowUp' && v.slice(0, a0).includes('\n')) return;
      if (k === 'ArrowDown' && v.slice(a1).includes('\n')) return;
    }
    const all = el.selectionStart === 0 && el.selectionEnd === el.value.length;
    if (k === 'ArrowRight' && !all && el.selectionStart !== el.value.length) return;
    if (k === 'ArrowLeft' && !all && el.selectionEnd !== 0) return;
    const R = x => x.getBoundingClientRect(), a = R(el), ax = (a.left + a.right) / 2, ay = (a.top + a.bottom) / 2;
    const L = [...document.querySelectorAll('#drSheet input:not([type=checkbox]):not([type=file]), #drSheet textarea.drec')].filter(x => x !== el && x.offsetParent && !x.disabled && !x.readOnly)
      .map(x => { const b = R(x); return { x, b, cx: (b.left + b.right) / 2, cy: (b.top + b.bottom) / 2, t: x.closest('table') === el.closest('table'), col: x.closest('.dr-l, .dr-r') === el.closest('.dr-l, .dr-r') }; });
    let best = null, sc = Infinity;
    const take = (c, s) => { if (s < sc) { sc = s; best = c.x; } };
    if (k === 'ArrowDown' || k === 'ArrowUp') {
      const dn = k === 'ArrowDown';
      L.forEach(c => { const dy = dn ? c.cy - ay : ay - c.cy; if (dy < a.height / 2 || !c.col) return;   // 왼쪽(작업내용·직접공사비)·오른쪽(투입비) 열 안에서만
        const over = Math.min(a.right, c.b.right) - Math.max(a.left, c.b.left);   // 같은 열(가로로 겹침)을 먼저
        take(c, (over > 0 ? 0 : 100000) + (c.t ? 0 : 50000) + dy * 10 + Math.abs(c.cx - ax)); });
    } else {
      const rt = k === 'ArrowRight';
      L.forEach(c => { const dx = rt ? c.cx - ax : ax - c.cx, same = Math.abs(c.cy - ay) < a.height * 0.6;
        if (same && dx > 0 && c.t) take(c, dx); });
      if (!best) L.forEach(c => { const dy = rt ? c.cy - ay : ay - c.cy; if (dy < a.height / 2 || !c.t) return; take(c, 1e6 + dy * 10 + (rt ? c.cx : -c.cx)); });   // 줄 끝 → 다음(이전) 줄 처음(끝)
    }
    if (!best) return;
    e.preventDefault(); el.dispatchEvent(new Event('change', { bubbles: true }));
    const id = best.dataset.k || best.dataset.ck || best.dataset.dk || best.dataset.rk;
    setTimeout(() => { let t = best; if (!t.isConnected && id) t = [...document.querySelectorAll('#drSheet input, #drSheet textarea.drec')].find(x => (x.dataset.k || x.dataset.ck || x.dataset.dk || x.dataset.rk) === id);   // 저장 후 다시 그려졌으면 같은 칸을 다시 찾음
      if (t) { t.focus(); t.select && t.select(); } }, 0);
  }
  document.addEventListener('keydown', drNav, true);
  // 화면 폭에 맞춰 작업일보를 키움 (1180px 양식 기준, 인쇄·엑셀은 그대로)
  function fitSheet(host) {
    const sh = host && host.querySelector('.dr-sheet'); if (!sh || !host.clientWidth) return;
    const cs = getComputedStyle(host), avail = host.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 2;
    sh.style.zoom = Math.max(0.5, Math.min(1.6, avail / 1180)).toFixed(3);
  }
  let fitT = 0; window.addEventListener('resize', () => { clearTimeout(fitT); fitT = setTimeout(() => fitSheet(document.getElementById('drSheet')), 120); });
  // 굴진현황 · 숏크리트 숫자: 칸에 들어가는 가장 큰 글자 (12px → 최소 8.5px)
  function fitNums(root) {
    root.querySelectorAll('table.dr-adv td.n').forEach(td => { if (!td.textContent.trim()) return;
      const cs = getComputedStyle(td), room = td.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 1, u = (td.dataset.unit || '').length;
      const z = (td.getBoundingClientRect().width / td.offsetWidth) || 1;   // 화면 확대(zoom) 보정
      const need = () => { const r = document.createRange(); r.selectNodeContents(td); return r.getBoundingClientRect().width / z + u * fs * 0.45 + 0.5; };
      let fs = 12; td.style.fontSize = fs + 'px';
      while (need() > room && fs > 8.5) { fs -= 0.5; td.style.fontSize = fs + 'px'; } });
  }
  function outlineToday(root) {
    root.querySelectorAll('table.dr').forEach(t => {
      const cells = [...t.querySelectorAll('td')], R = c => c.getBoundingClientRect();
      const cols = []; t.querySelectorAll('td.hd.td').forEach(h => { const r = R(h); if (!cols.some(c => Math.abs(c.l - r.left) < 1.5 && Math.abs(c.r - r.right) < 1.5)) cols.push({ l: r.left, r: r.right }); });
      cols.forEach(col => {
        const inCol = cells.filter(c => { const r = R(c); return r.width > 0 && Math.abs(r.left - col.l) < 1.5 && Math.abs(r.right - col.r) < 1.5; }).sort((a, b) => R(a).top - R(b).top);
        let prev = null;
        inCol.forEach(c => { c.classList.add('td'); const r = R(c);
          if (!prev || r.top - R(prev).bottom > 1.5) { c.classList.add('tdt'); if (prev) prev.classList.add('tdb'); }
          prev = c; });
        if (prev) prev.classList.add('tdb');
      });
    });
  }
  // 작업일보 표: 입력·계산 값이 0이거나 없으면 '-' (제목·이름·결재란·빈 줄은 그대로)
  const NIL_SKIP = '.hd,.sec,.lb,.sign,.ap,.x,.noprint,.dr-title,.nm,.memo,.vt';
  function dashNil(root) {
    root.querySelectorAll('table.dr tr').forEach(tr => {
      if (tr.matches('.meta') || tr.querySelector('.drNew')) return;
      const val = td => { const i = td.querySelector('input,textarea,select'); return (i ? i.value : td.textContent).trim(); };
      const cells = [...tr.cells].filter(td => !td.querySelector('table'));
      if (!cells.some(td => val(td) !== '')) return;   // 빈 줄(간격)
      cells.forEach(td => {
        if (!td.className || td.matches(NIL_SKIP) || td.querySelector('textarea')) return;
        const i = td.querySelector('input.dri');
        if (i) { if (!i.value.trim() && !i.placeholder) { i.placeholder = '-'; i.classList.add('nil'); } return; }
        const t = td.textContent.trim();
        if (t === '' || /^-?0([.,]0+)?%?$/.test(t)) { td.textContent = '-'; td.classList.add('nil'); }
      });
    });
  }
  const drCollect = root => { dashNil(root); fitNums(root); outlineToday(root); return [...root.querySelectorAll('td,th')].filter(el => !el.querySelector('table') && !el.closest('.noprint')); };
  const sheetName = d => d.slice(5, 7) + d.slice(8, 10);
  function exportDay() {
    return xlsxFromHtml({ btn: document.getElementById('drXls'), hostClass: 'dr-host', html: buildDaily(true).html, root: '.dr-sheet', collect: drCollect, orientation: 'portrait', onePage: true,
      sheet: sheetName(DR.date), file: `작업일보_${safeName(S.siteName)}_${DR.date}.xlsx` });
  }
  // 관리 기간(월 마감일 다음날 ~ 다음 마감일)마다 저장된 작업일보 날짜
  // 엑셀로 내보낼 날짜: 첫 기록일(작업일보 저장 또는 작업내용 입력)부터 오늘까지 매일 — 기성금액이 0원이거나 아직 저장 안 한 날도 한 장씩
  function repDates() {   // 관리 기간마다: 기간 첫날(또는 첫 기록일)부터 기간 끝(지금 기간은 오늘 또는 마지막 기록일)까지 매일
    const rec = [...new Set([...Object.keys(DR.R), ...dirsOn().flatMap(k => Object.keys(S.dirs[k].days || {}))])].sort();
    if (!rec.length) return [];
    const today = iso(new Date()), first = rec[0], P = {}, out = new Set();
    rec.forEach(x => { const p = periodContaining(x); P[p.start] = p; });
    Object.values(P).forEach(p => { const pe = addDays(p.start, p.days - 1), inP = rec.filter(x => x >= p.start && x <= pe), last = inP[inP.length - 1];
      const from = first > p.start ? first : p.start, to = pe < today ? pe : (last > today ? last : today);
      for (let x = from; x <= to; x = addDays(x, 1)) out.add(x); });
    return [...out].sort();
  }
  function repPeriods() {
    const G = {}; repDates().forEach(x => { const p = periodContaining(x); (G[p.start] = G[p.start] || { start: p.start, end: addDays(p.start, p.days - 1), month: periodMonth(p.start, p.days), dates: [] }).dates.push(x); });
    return G;
  }
  const fdm = d => d.slice(5).replace('-', '/');
  function openXls() {
    const G = repPeriods(), cur = periodStartOf(DR.date), c = G[cur], keys = Object.keys(G).sort().reverse();
    const pc = periodContaining(DR.date), ce = addDays(pc.start, pc.days - 1);
    document.getElementById('dxDay').textContent = `${DR.date} (${WD[parse(DR.date).getDay()]}) 한 장`;
    document.getElementById('dxMon').textContent = `${monthLabel(periodMonth(pc.start, pc.days))} (${fdm(pc.start)}~${fdm(ce)}) — ${c ? `${c.dates.length}일 (저장 ${c.dates.filter(x => DR.R[x]).length}일 · 기성 0원·미저장 날도 포함), 시트 ${c.dates.length}장` : '작업일보 기록 없음'}`;
    document.getElementById('drXlsM').disabled = !c;
    const sel = document.getElementById('dxMonth'), prev = keys.find(k => k < cur);
    sel.innerHTML = keys.length ? keys.map(k => `<option value="${k}"${k === (prev || (G[cur] ? cur : keys[0])) ? ' selected' : ''}>${monthLabel(G[k].month)}${k === cur ? ' (당월)' : k === prev ? ' (전월)' : ''} · ${fdm(G[k].start)}~${fdm(G[k].end)} · ${G[k].dates.length}일</option>`).join('') : '<option value="">작업일보 기록 없음</option>';
    sel.disabled = !keys.length; document.getElementById('drXlsSel').disabled = !keys.length;
    document.getElementById('dxState').textContent = '';
    xlsNameReset('drXlsModal', `작업일보_${safeName(S.siteName)}_${DR.date}.xlsx 처럼 자동`);
    document.getElementById('drXlsModal').hidden = false;
  }
  function closeXls() { document.getElementById('drXlsModal').hidden = true; }
  document.addEventListener('click', e => { if (e.target && e.target.id === 'drXlsModal') closeXls(); });
  document.addEventListener('keydown', e => { const m = document.getElementById('drXlsModal'); if (e.key === 'Escape' && m && !m.hidden && document.getElementById('modal').hidden) closeXls(); });
  async function exportMonth(start, btn) {
    const ps = start || periodStartOf(DR.date), dates = repDates().filter(x => periodStartOf(x) === ps);
    if (!dates.length) { toast('이 관리 기간에 작업일보 기록이 없습니다.'); return; }
    const keep = DR.date;
    await loadCycle(dates);
    return xlsxFromHtml({ btn: btn || document.getElementById('drXlsM'), hostClass: 'dr-host', root: '.dr-sheet', collect: drCollect, orientation: 'portrait', onePage: true,
      pages: dates.map(x => ({ sheet: sheetName(x), html: () => { DR.date = x; try { return buildDaily(true).html; } finally { DR.date = keep; } } })),
      file: `작업일보_${safeName(S.siteName)}_${dates[0]}~${dates[dates.length - 1]}.xlsx` });
  }

  DR.DESC0 = DESC0; DR.saveContract = saveContract; DR.renderDaily = renderDaily; DR.renderPrice = renderPrice; DR.renderRates = renderRates; DR.renderAux = renderAux; DR.prCards = prCards; DR.calcAll = calcAll; DR.load = load;
})();
