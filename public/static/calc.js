/* 굴착관리도 계산 (app.html 의 calcSide/totals 와 같은 규칙) — 상태 객체 S 를 인자로 받음 */
(function () {
  const num = v => (v === '' || v == null || isNaN(+v)) ? null : +v;
  const pad = n => String(n).padStart(2, '0');
  const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = s => { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); };
  const addDays = (s, n) => { const d = parse(s); d.setDate(d.getDate() + n); return iso(d); };
  const WD = ['일', '월', '화', '수', '목', '금', '토'];
  const DIRS = { s: '시점방향', e: '종점방향', c: '방향 3', d: '방향 4' };

  function make(S) {
    const unitOf = t => (S.units || []).find(u => String(u.type).trim() === String(t || '').trim());
    function side(sd, r) {
      r = r || {};
      const u = unitOf(r.type), i = { u: 0, l: 1, f: 2 }[sd] ?? 0;
      const autoPlan = u ? (num(u.adv[i]) || 0) : 0;
      const plan = num(r.plan) ?? autoPlan;
      const act = num(r.act) ?? plan;
      const scD = (u ? (num(u.sc[i]) || 0) : 0) * plan;
      const scA = num(r.sc) || 0;
      const rbD = (u && plan > 0) ? (num(u.rb[i]) || 0) : 0;
      const rbA = num(r.rb) || 0;
      return { type: r.type || '', design: r.design || r.type || '', plan, act, scD, scA, rbD, rbA, aux: r.aux || '', reason: r.reason || '' };
    }
    const day = (k, d) => { const rec = S.dirs[k].days[d] || {}; return { u: side('u', rec.u), l: side('l', rec.l), f: side('f', rec.f) }; };
    const zero = () => ({ planU: 0, planL: 0, planF: 0, actU: 0, actL: 0, actF: 0, scD: 0, scA: 0, rbD: 0, rbA: 0, short: 0 });
    // from~to (포함) 사이 기록 합계
    function sum(k, from, to) {
      const t = zero();
      Object.keys(S.dirs[k].days).forEach(d => {
        if ((from && d < from) || (to && d > to)) return;
        const c = day(k, d);
        t.planU += c.u.plan; t.planL += c.l.plan; t.planF += c.f.plan; t.actU += c.u.act; t.actL += c.l.act; t.actF += c.f.act;
        t.scD += c.u.scD + c.l.scD + c.f.scD; t.scA += c.u.scA + c.l.scA + c.f.scA; t.rbD += c.u.rbD + c.l.rbD + c.f.rbD; t.rbA += c.u.rbA + c.l.rbA + c.f.rbA;
        if (['u', 'l', 'f'].some(s => c[s].act < c[s].plan - 1e-9)) t.short++;
      });
      return t;
    }
    function withBase(k, t) {
      const b = S.dirs[k].base || {}, o = { ...t };
      ['planU', 'planL', 'actU', 'actL', 'scD', 'scA'].forEach(x => { o[x] += num(b[x]) || 0; });
      return o;
    }
    const before = (k, from) => withBase(k, sum(k, null, addDays(from, -1)));
    const upto = (k, to) => withBase(k, sum(k, null, to));
    function sta(k, to) {
      const D = S.dirs[k];
      const t = sum(k, null, to);
      // 방향 제목이 '시점방향'이면 STA가 줄어드는 방향 → 시작 STA에서 누적 시공을 뺌
      const sg = String(dirTitle(k) || '').replace(/\s+/g, '') === '시점방향' ? -1 : 1;
      // 전단면 굴진은 상반·하반 STA를 모두 같은 길이만큼 전진시킴
      return { u: (num(D.staStart.u) || 0) + sg * (t.actU + t.actF), l: (num(D.staStart.l) || 0) + sg * (t.actL + t.actF) };
    }
    const lastDate = k => Object.keys(S.dirs[k].days).filter(d => { const c = S.dirs[k].days[d];
      return ['u', 'l', 'f'].some(s => c[s] && Object.values(c[s]).some(v => v !== '' && v != null)); }).sort().pop() || '';
    const period = () => S.periodStart ? [S.periodStart, addDays(S.periodStart, (S.periodDays || 1) - 1)] : ['', ''];
    const dirTitle = k => (S.dirs[k] && S.dirs[k].title) || DIRS[k];
    return { side, day, sum, before, upto, sta, lastDate, period, dirTitle };
  }
  // 통합 현황 등 상반/하반 두 칸으로 보여 주는 곳: 전단면 굴진을 상반·하반 양쪽에 더함
  const fold = t => t ? { ...t, planU: t.planU + (t.planF || 0), planL: t.planL + (t.planF || 0), actU: t.actU + (t.actF || 0), actL: t.actL + (t.actF || 0) } : t;
  window.ExCalc = { make, num, iso, parse, addDays, WD, DIRS, pad, fold };
})();
