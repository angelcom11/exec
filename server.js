'use strict';
/* GTX 굴착관리도 웹 서비스 — Express + MySQL
   - 현장(site)별 데이터 분리, 세션 로그인
   - 역할: admin(전체 관리자) / manager(현장 관리자) / worker(일일 입력) */
const path = require('path');
const crypto = require('crypto');
const express = require('express');
const session = require('express-session');
const MySQLStore = require('express-mysql-session')(session);
const bcrypt = require('bcryptjs');
const { pool, dbConfig, migrate, tx } = require('./db');

const env = process.env;
const PORT = +env.PORT || 3000;
if (!env.SESSION_SECRET || env.SESSION_SECRET.length < 32) {
  console.error('SESSION_SECRET(32자 이상) 환경 변수가 필요합니다.'); process.exit(1);
}

/* ------------------------------------------------------------------ 공통 유틸 */
const DIR_KEYS = ['s', 'e'];
const SPARE_KEYS = ['3', '4'];   // 방향 3·4: 예비 데이터 (설정에만 저장, 일일 입력·관리도에는 쓰지 않음)
const SIDE_KEYS = ['u', 'l'];
const RE_DATE = /^\d{4}-\d{2}-\d{2}$/;
const RE_MONTH = /^\d{4}-\d{2}$/;
const str = (v, max) => String(v ?? '').trim().slice(0, max);
const dec = v => {
  if (v === '' || v == null) return null;
  const n = Number(v);
  return Number.isFinite(n) && Math.abs(n) < 1e9 ? n : null;
};
const out = v => (v == null ? '' : v);           // DB NULL → 화면 빈칸
const isDate = s => RE_DATE.test(s) && !isNaN(Date.parse(s));
const ip = req => (req.ip || '').slice(0, 45);
const genPassword = () => crypto.randomBytes(9).toString('base64url');   // 12자

class HttpError extends Error { constructor(status, msg, extra) { super(msg); this.status = status; this.extra = extra; } }
const wrap = fn => (req, res, next) => Promise.resolve(fn(req, res, next)).catch(next);

async function audit(req, action, detail = '', siteId, who) {
  const u = who || req.user || {};
  try {
    await pool.query('INSERT INTO audit_log (site_id, user_id, username, action, detail, ip) VALUES (?,?,?,?,?,?)',
      [siteId ?? req.siteId ?? null, u.id ?? null, u.username ?? '', action, String(detail).slice(0, 1000), ip(req)]);
  } catch (e) { console.error('audit 실패', e.message); }
}

/* ------------------------------------------------------------------ 앱 */
const app = express();
app.set('trust proxy', 1);
app.disable('x-powered-by');
app.use((req, res, next) => {
  res.set({ 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'SAMEORIGIN', 'Referrer-Policy': 'same-origin' });
  next();
});
app.use(express.json({ limit: '8mb' }));

const store = new MySQLStore({ ...dbConfig, createDatabaseTable: true, clearExpired: true,
  checkExpirationInterval: 15 * 60e3, schema: { tableName: 'sessions' } });
app.use(session({
  name: 'gtx.sid', secret: env.SESSION_SECRET, store, resave: false, saveUninitialized: false, rolling: true,
  cookie: { httpOnly: true, sameSite: 'lax', secure: 'auto', maxAge: 12 * 3600e3 },
}));

// CSRF 방어: 상태를 바꾸는 API 요청은 fetch 전용 헤더를 요구 (폼 위조 요청 차단)
app.use('/api', (req, res, next) => {
  if (req.method !== 'GET' && req.get('X-Requested-With') !== 'fetch') return res.status(403).json({ error: '잘못된 요청입니다.' });
  next();
});

const APP_VERSION = require('./package.json').version;
app.get('/healthz', wrap(async (req, res) => { await pool.query('SELECT 1'); res.json({ ok: true, version: APP_VERSION }); }));
app.get('/api/version', (req, res) => res.json({ version: APP_VERSION }));

/* ------------------------------------------------------------------ 인증 */
async function currentUser(req) {
  if (!req.session.uid) return null;
  const [r] = await pool.query(
    `SELECT u.id, u.site_id, u.username, u.display_name, u.role, u.is_active, u.must_change_pw, s.is_active AS site_active
       FROM users u LEFT JOIN sites s ON s.id = u.site_id WHERE u.id = ?`, [req.session.uid]);
  const u = r[0];
  if (!u || !u.is_active || (u.site_id && !u.site_active)) return null;
  return u;
}
// roles: 허용 역할 목록 / opts.allowPwChange: 비밀번호 변경 전이라도 허용
const auth = (roles, opts = {}) => wrap(async (req, res, next) => {
  const u = await currentUser(req);
  if (!u) throw new HttpError(401, '로그인이 필요합니다.');
  req.user = u;
  if (u.must_change_pw && !opts.allowPwChange) throw new HttpError(403, '비밀번호를 먼저 변경하세요.', { mustChangePassword: true });
  if (roles && !roles.includes(u.role)) throw new HttpError(403, '권한이 없습니다.');
  next();
});
// 작업 대상 현장: 일반 사용자는 소속 현장, 전체 관리자는 선택한 현장
const needSite = wrap(async (req, res, next) => {
  const sid = req.user.role === 'admin' ? req.session.siteId : req.user.site_id;
  if (!sid) throw new HttpError(409, '현장을 먼저 선택하세요.', { needSite: true });
  const [[site]] = await pool.query('SELECT id, code, name, template, initialized, setup_done, is_active FROM sites WHERE id = ?', [sid]);
  if (!site) { delete req.session.siteId; throw new HttpError(409, '현장을 찾을 수 없습니다.', { needSite: true }); }
  req.siteId = site.id; req.site = site;
  next();
});

// 로그인 시도 제한: 같은 IP+아이디 15분에 10회 실패 시 잠금
const fails = new Map();
const failKey = (req, u) => `${ip(req)}|${String(u).toLowerCase()}`;
function checkLock(key) {
  const f = fails.get(key);
  if (f && f.n >= 10 && Date.now() - f.t < 15 * 60e3) throw new HttpError(429, '로그인 실패가 많습니다. 15분 후 다시 시도하세요.');
}
function addFail(key) { const f = fails.get(key); fails.set(key, f && Date.now() - f.t < 15 * 60e3 ? { n: f.n + 1, t: f.t } : { n: 1, t: Date.now() }); }

app.post('/api/login', wrap(async (req, res) => {
  const username = str(req.body.username, 40), password = String(req.body.password ?? '');
  if (!username || !password) throw new HttpError(400, '아이디와 비밀번호를 입력하세요.');
  const key = failKey(req, username); checkLock(key);
  const [r] = await pool.query(
    `SELECT u.*, s.is_active AS site_active, s.name AS site_name FROM users u LEFT JOIN sites s ON s.id = u.site_id WHERE u.username = ?`, [username]);
  const u = r[0];
  const ok = u && await bcrypt.compare(password, u.password_hash);
  if (!ok) { addFail(key); await audit(req, 'login_fail', '', u?.site_id ?? null, { username }); throw new HttpError(401, '아이디 또는 비밀번호가 올바르지 않습니다.'); }
  if (!u.is_active) throw new HttpError(403, '사용이 중지된 계정입니다.');
  if (u.site_id && !u.site_active) throw new HttpError(403, '사용이 중지된 현장입니다.');
  fails.delete(key);
  await new Promise((ok2, no) => req.session.regenerate(e => e ? no(e) : ok2()));
  req.session.uid = u.id;
  await pool.query('UPDATE users SET last_login_at = NOW() WHERE id = ?', [u.id]);
  req.user = u; await audit(req, 'login', '', u.site_id);
  res.json({ ok: true, role: u.role, mustChangePassword: !!u.must_change_pw });
}));

app.post('/api/logout', (req, res) => { req.session.destroy(() => { res.clearCookie('gtx.sid'); res.json({ ok: true }); }); });

app.get('/api/me', auth(null, { allowPwChange: true }), wrap(async (req, res) => {
  const u = req.user;
  const sid = u.role === 'admin' ? req.session.siteId : u.site_id;
  let site = null;
  if (sid) [[site]] = await pool.query('SELECT id, code, name FROM sites WHERE id = ?', [sid]);
  res.json({ user: { id: u.id, username: u.username, displayName: u.display_name, role: u.role, mustChangePassword: !!u.must_change_pw }, site: site || null });
}));

app.post('/api/password', auth(null, { allowPwChange: true }), wrap(async (req, res) => {
  const cur = String(req.body.current ?? ''), next = String(req.body.next ?? '');
  if (next.length < 8) throw new HttpError(400, '새 비밀번호는 8자 이상이어야 합니다.');
  if (next === cur) throw new HttpError(400, '현재 비밀번호와 다른 비밀번호를 사용하세요.');
  const [[row]] = await pool.query('SELECT password_hash FROM users WHERE id = ?', [req.user.id]);
  if (!await bcrypt.compare(cur, row.password_hash)) throw new HttpError(400, '현재 비밀번호가 올바르지 않습니다.');
  await pool.query('UPDATE users SET password_hash = ?, must_change_pw = 0 WHERE id = ?', [await bcrypt.hash(next, 11), req.user.id]);
  await audit(req, 'password_change', '', req.user.site_id);
  res.json({ ok: true });
}));

/* ------------------------------------------------------------------ 데이터 조회 */
const blankSide = () => ({ type: '', design: '', plan: '', act: '', sc: '', rb: '', aux: '', reason: '' });
const blankDir = k => ({ title: '', name: '', enabled: k === 's', staStart: { u: '', l: '' },
  base: { planU: '', planL: '', actU: '', actL: '', scD: '', scA: '' }, days: {} });
const blankSpare = () => ({ title: '', name: '', staStart: { u: '', l: '' }, base: { planU: '', planL: '', actU: '', actL: '', scD: '', scA: '' } });

async function loadState(siteId) {
  const q = (sql) => pool.query(sql, [siteId]).then(r => r[0]);
  const [st, ap, dirs, units, etc, aux, days] = await Promise.all([
    q('SELECT * FROM site_settings WHERE site_id = ?'),
    q('SELECT label FROM site_approvals WHERE site_id = ? ORDER BY seq'),
    q('SELECT * FROM directions WHERE site_id = ?'),
    q('SELECT * FROM unit_types WHERE site_id = ? ORDER BY seq'),
    q('SELECT name FROM etc_types WHERE site_id = ? ORDER BY seq'),
    q('SELECT name, code FROM aux_methods WHERE site_id = ? ORDER BY seq'),
    q('SELECT * FROM daily_records WHERE site_id = ? ORDER BY work_date, dir_key, side'),
  ]);
  const s = st[0] || {};
  const S = {
    siteName: s.site_name || '', month: s.title_month || '', periodStart: s.period_start || '', periodDays: s.period_days || 31,
    approvals: ap.map(a => a.label),
    units: units.map(u => ({ type: u.type_name, adv: [out(u.adv_u), out(u.adv_l)], sc: [out(u.sc_u), out(u.sc_l)], rb: [out(u.rb_u), out(u.rb_l)] })),
    etcTypes: etc.map(e => e.name),
    aux: aux.map(a => [a.name, a.code]),
    dirs: { s: blankDir('s'), e: blankDir('e') },
    spareDirs: Object.fromEntries(SPARE_KEYS.map(k => [k, blankSpare()])),
  };
  dirs.forEach(d => {
    if (SPARE_KEYS.includes(d.dir_key)) {
      Object.assign(S.spareDirs[d.dir_key], { title: d.title, name: d.block_name, staStart: { u: out(d.sta_start_u), l: out(d.sta_start_l) },
        base: { planU: out(d.base_plan_u), planL: out(d.base_plan_l), actU: out(d.base_act_u), actL: out(d.base_act_l), scD: out(d.base_sc_design), scA: out(d.base_sc_actual) } });
      return;
    }
    if (!S.dirs[d.dir_key]) return;
    Object.assign(S.dirs[d.dir_key], {
      title: d.title, name: d.block_name, enabled: !!d.enabled,
      staStart: { u: out(d.sta_start_u), l: out(d.sta_start_l) },
      base: { planU: out(d.base_plan_u), planL: out(d.base_plan_l), actU: out(d.base_act_u), actL: out(d.base_act_l),
              scD: out(d.base_sc_design), scA: out(d.base_sc_actual) },
    });
  });
  days.forEach(r => {
    const D = S.dirs[r.dir_key]; if (!D || !SIDE_KEYS.includes(r.side)) return;
    const day = D.days[r.work_date] || (D.days[r.work_date] = { u: blankSide(), l: blankSide() });
    day[r.side] = { type: r.work_type, design: r.design_type, plan: out(r.plan_m), act: out(r.act_m), sc: out(r.sc_m3),
                    rb: out(r.rb_ea), aux: r.aux, reason: r.reason };
  });
  return S;
}

app.get('/api/state', auth(), needSite, wrap(async (req, res) => {
  const { id, code, name, template, initialized, setup_done } = req.site;
  res.json({ site: { id, code, name, template, initialized: !!initialized, setupDone: !!setup_done },
             state: initialized ? await loadState(req.siteId) : null,
             role: req.user.role });
}));

/* ------------------------------------------------------------------ 데이터 저장 */
const canEditMaster = auth(['admin', 'manager']);
const canEditDaily = auth(['admin', 'manager', 'worker']);

// 설정 (현장 정보 · 결재란 · 방향 설정/기초값)
app.put('/api/state/settings', canEditMaster, needSite, wrap(async (req, res) => {
  const b = req.body || {};
  const month = RE_MONTH.test(b.month) ? b.month : '';
  const start = isDate(b.periodStart) ? b.periodStart : null;
  const days = Math.min(Math.max(parseInt(b.periodDays, 10) || 31, 1), 62);
  const appr = (Array.isArray(b.approvals) ? b.approvals : []).map(a => str(a, 30)).filter(Boolean).slice(0, 12);
  await tx(async c => {
    await c.query(`INSERT INTO site_settings (site_id, site_name, title_month, period_start, period_days, updated_by) VALUES (?,?,?,?,?,?)
      ON DUPLICATE KEY UPDATE site_name=VALUES(site_name), title_month=VALUES(title_month), period_start=VALUES(period_start),
      period_days=VALUES(period_days), updated_by=VALUES(updated_by)`, [req.siteId, str(b.siteName, 200), month, start, days, req.user.id]);
    await c.query('DELETE FROM site_approvals WHERE site_id = ?', [req.siteId]);
    if (appr.length) await c.query('INSERT INTO site_approvals (site_id, seq, label) VALUES ?', [appr.map((a, i) => [req.siteId, i + 1, a])]);
    // 예비 방향(3·4)은 보낸 경우에만 저장 (예전 화면에서 저장해도 지워지지 않게)
    const spare = b.spareDirs && typeof b.spareDirs === 'object' ? SPARE_KEYS : [];
    for (const k of [...DIR_KEYS, ...spare]) {
      const isSpare = SPARE_KEYS.includes(k);
      const d = (isSpare ? b.spareDirs : (b.dirs || {}))[k] || {}; const base = d.base || {}; const sta = d.staStart || {};
      await c.query(`REPLACE INTO directions (site_id, dir_key, title, block_name, enabled, sta_start_u, sta_start_l,
        base_plan_u, base_plan_l, base_act_u, base_act_l, base_sc_design, base_sc_actual) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)`,
        [req.siteId, k, str(d.title, 100), str(d.name, 200), !isSpare && d.enabled ? 1 : 0, dec(sta.u), dec(sta.l),
         dec(base.planU), dec(base.planL), dec(base.actU), dec(base.actL), dec(base.scD), dec(base.scA)]);
    }
    await c.query('UPDATE sites SET initialized = 1 WHERE id = ?', [req.siteId]);
    // 현장정보의 현장명 = 현장·사용자 관리의 현장 이름 (항상 일치)
    const nm = str(b.siteName, 200);
    if (nm) await c.query('UPDATE sites SET name = ? WHERE id = ?', [nm, req.siteId]);
    else await c.query('UPDATE site_settings t JOIN sites s ON s.id = t.site_id SET t.site_name = s.name WHERE t.site_id = ?', [req.siteId]);
  });
  await audit(req, 'save_settings');
  res.json({ ok: true });
}));

// 단위수량 (TYPE · 기타 작업 · 보조공법)
app.put('/api/state/units', canEditMaster, needSite, wrap(async (req, res) => {
  const b = req.body || {};
  const units = (Array.isArray(b.units) ? b.units : []).slice(0, 200);
  const etc = (Array.isArray(b.etcTypes) ? b.etcTypes : []).slice(0, 200);
  const aux = (Array.isArray(b.aux) ? b.aux : []).slice(0, 200);
  const g = (a, i) => dec(Array.isArray(a) ? a[i] : null);
  await tx(async c => {
    for (const t of ['unit_types', 'etc_types', 'aux_methods']) await c.query(`DELETE FROM ${t} WHERE site_id = ?`, [req.siteId]);
    if (units.length) await c.query('INSERT INTO unit_types (site_id, seq, type_name, adv_u, adv_l, sc_u, sc_l, rb_u, rb_l) VALUES ?',
      [units.map((u, i) => [req.siteId, i + 1, str(u.type, 100), g(u.adv, 0), g(u.adv, 1), g(u.sc, 0), g(u.sc, 1), g(u.rb, 0), g(u.rb, 1)])]);
    if (etc.length) await c.query('INSERT INTO etc_types (site_id, seq, name) VALUES ?', [etc.map((e, i) => [req.siteId, i + 1, str(e, 100)])]);
    if (aux.length) await c.query('INSERT INTO aux_methods (site_id, seq, name, code) VALUES ?',
      [aux.map((a, i) => [req.siteId, i + 1, str(a?.[0], 100), str(a?.[1], 30)])]);
    await c.query('UPDATE sites SET initialized = 1 WHERE id = ?', [req.siteId]);
  });
  await audit(req, 'save_units', `TYPE ${units.length} / 기타 ${etc.length} / 보조 ${aux.length}`);
  res.json({ ok: true });
}));

// 일일 입력: 바뀐 날짜만 전송 [{dir, date, u, l} | {dir, date, deleted:true}]
const SIDE_FIELDS = ['type', 'design', 'plan', 'act', 'sc', 'rb', 'aux', 'reason'];
const sideBlank = s => !s || SIDE_FIELDS.every(f => s[f] === '' || s[f] == null);
app.put('/api/state/days', canEditDaily, needSite, wrap(async (req, res) => {
  const changes = Array.isArray(req.body?.changes) ? req.body.changes : [];
  if (changes.length > 5000) throw new HttpError(413, '한 번에 저장할 수 있는 양을 넘었습니다.');
  let up = 0, del = 0;
  await tx(async c => {
    for (const ch of changes) {
      if (!DIR_KEYS.includes(ch.dir) || !isDate(ch.date)) throw new HttpError(400, `잘못된 날짜/방향: ${ch.dir} ${ch.date}`);
      for (const sd of SIDE_KEYS) {
        const s = ch.deleted ? null : ch[sd];
        if (sideBlank(s)) {
          const [r] = await c.query('DELETE FROM daily_records WHERE site_id=? AND dir_key=? AND work_date=? AND side=?', [req.siteId, ch.dir, ch.date, sd]);
          del += r.affectedRows; continue;
        }
        await c.query(`INSERT INTO daily_records (site_id, dir_key, work_date, side, work_type, design_type, plan_m, act_m, sc_m3, rb_ea, aux, reason, updated_by)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE work_type=VALUES(work_type), design_type=VALUES(design_type),
          plan_m=VALUES(plan_m), act_m=VALUES(act_m), sc_m3=VALUES(sc_m3), rb_ea=VALUES(rb_ea), aux=VALUES(aux), reason=VALUES(reason), updated_by=VALUES(updated_by)`,
          [req.siteId, ch.dir, ch.date, sd, str(s.type, 100), str(s.design, 100), dec(s.plan), dec(s.act), dec(s.sc), dec(s.rb),
           str(s.aux, 50), str(s.reason, 2000), req.user.id]);
        up++;
      }
    }
    await c.query('UPDATE sites SET initialized = 1 WHERE id = ?', [req.siteId]);
  });
  if (changes.length) await audit(req, 'save_days', `${changes.slice(0, 5).map(c => `${c.dir}:${c.date}`).join(', ')}${changes.length > 5 ? ` 외 ${changes.length - 5}건` : ''} (저장 ${up}, 삭제 ${del})`);
  res.json({ ok: true, upserted: up, deleted: del });
}));

// 초기 설정 마법사 완료 표시
app.post('/api/state/setup-done', canEditMaster, needSite, wrap(async (req, res) => {
  await pool.query('UPDATE sites SET setup_done = 1, initialized = 1 WHERE id = ?', [req.siteId]);
  await audit(req, 'setup_done');
  res.json({ ok: true });
}));

/* ------------------------------------------------------------------ 관리자 */
const admin = auth(['admin']);
const RE_CODE = /^[a-z0-9][a-z0-9_-]{1,39}$/;
const RE_USER = /^[A-Za-z0-9][A-Za-z0-9._-]{2,39}$/;
const ROLES = ['admin', 'manager', 'worker'];

app.get('/api/admin/sites', admin, wrap(async (req, res) => {
  const [r] = await pool.query(`SELECT s.id, s.code, s.name, s.template, s.initialized, s.setup_done, s.is_active, s.created_at,
      (SELECT COUNT(*) FROM users u WHERE u.site_id = s.id) AS users,
      (SELECT COUNT(DISTINCT work_date) FROM daily_records d WHERE d.site_id = s.id) AS record_days,
      (SELECT MAX(work_date) FROM daily_records d WHERE d.site_id = s.id) AS last_date
    FROM sites s ORDER BY s.id`);
  res.json({ sites: r, currentSiteId: req.session.siteId || null });
}));
app.post('/api/admin/sites', admin, wrap(async (req, res) => {
  const code = str(req.body.code, 40).toLowerCase(), name = str(req.body.name, 200);
  const template = req.body.template === 'sample' ? 'sample' : 'empty';
  if (!RE_CODE.test(code)) throw new HttpError(400, '현장 코드는 영문 소문자/숫자/-/_ 2~40자입니다.');
  if (!name) throw new HttpError(400, '현장 이름을 입력하세요.');
  try {
    const [r] = await pool.query('INSERT INTO sites (code, name, template, setup_done) VALUES (?,?,?,?)', [code, name, template, template === 'sample' ? 1 : 0]);
    await pool.query('INSERT INTO site_settings (site_id, site_name) VALUES (?,?)', [r.insertId, name]);
    await audit(req, 'site_create', `${code} ${name}`, r.insertId);
    res.json({ ok: true, id: r.insertId });
  } catch (e) { if (e.code === 'ER_DUP_ENTRY') throw new HttpError(409, '이미 있는 현장 코드입니다.'); throw e; }
}));
app.put('/api/admin/sites/:id', admin, wrap(async (req, res) => {
  const id = +req.params.id, name = str(req.body.name, 200);
  if (!name) throw new HttpError(400, '현장 이름을 입력하세요.');
  await tx(async c => {
    await c.query('UPDATE sites SET name = ?, is_active = ? WHERE id = ?', [name, req.body.isActive ? 1 : 0, id]);
    await c.query('UPDATE site_settings SET site_name = ? WHERE site_id = ?', [name, id]);   // 현장정보 현장명과 일치
  });
  await audit(req, 'site_update', `${name} active=${req.body.isActive ? 1 : 0}`, id);
  res.json({ ok: true });
}));
app.delete('/api/admin/sites/:id', admin, wrap(async (req, res) => {
  const id = +req.params.id;
  const [[s]] = await pool.query('SELECT code FROM sites WHERE id = ?', [id]);
  if (!s) throw new HttpError(404, '현장이 없습니다.');
  if (req.body?.confirmCode !== s.code) throw new HttpError(400, '삭제하려면 현장 코드를 정확히 입력하세요.');
  await pool.query('DELETE FROM sites WHERE id = ?', [id]);     // 사용자·데이터는 FK CASCADE 로 함께 삭제
  if (req.session.siteId === id) delete req.session.siteId;
  await audit(req, 'site_delete', s.code, null);
  res.json({ ok: true });
}));
app.post('/api/admin/select-site', admin, wrap(async (req, res) => {
  const id = +req.body.siteId;
  const [[s]] = await pool.query('SELECT id FROM sites WHERE id = ?', [id]);
  if (!s) throw new HttpError(404, '현장이 없습니다.');
  req.session.siteId = id;
  res.json({ ok: true });
}));

app.get('/api/admin/users', admin, wrap(async (req, res) => {
  const [r] = await pool.query(`SELECT u.id, u.username, u.display_name, u.role, u.site_id, s.name AS site_name, u.is_active,
    u.must_change_pw, u.last_login_at, u.created_at FROM users u LEFT JOIN sites s ON s.id = u.site_id ORDER BY u.site_id IS NOT NULL, u.site_id, u.id`);
  res.json({ users: r });
}));
function checkUserBody(b) {
  const role = ROLES.includes(b.role) ? b.role : 'worker';
  const siteId = role === 'admin' ? null : (+b.siteId || null);
  if (role !== 'admin' && !siteId) throw new HttpError(400, '현장 관리자/작업자는 현장을 지정해야 합니다.');
  return { role, siteId, displayName: str(b.displayName, 60) };
}
app.post('/api/admin/users', admin, wrap(async (req, res) => {
  const username = str(req.body.username, 40);
  if (!RE_USER.test(username)) throw new HttpError(400, '아이디는 영문/숫자/._- 3~40자입니다.');
  const { role, siteId, displayName } = checkUserBody(req.body);
  const temp = genPassword();
  try {
    const [r] = await pool.query('INSERT INTO users (site_id, username, password_hash, display_name, role, must_change_pw) VALUES (?,?,?,?,?,1)',
      [siteId, username, await bcrypt.hash(temp, 11), displayName, role]);
    await audit(req, 'user_create', `${username} (${role})`, siteId);
    res.json({ ok: true, id: r.insertId, tempPassword: temp });
  } catch (e) { if (e.code === 'ER_DUP_ENTRY') throw new HttpError(409, '이미 있는 아이디입니다.'); throw e; }
}));
app.put('/api/admin/users/:id', admin, wrap(async (req, res) => {
  const id = +req.params.id;
  const { role, siteId, displayName } = checkUserBody(req.body);
  const active = req.body.isActive ? 1 : 0;
  const [[old]] = await pool.query('SELECT username FROM users WHERE id = ?', [id]);
  if (!old) throw new HttpError(404, '사용자가 없습니다.');
  const username = req.body.username == null ? old.username : str(req.body.username, 40);
  if (!RE_USER.test(username)) throw new HttpError(400, '아이디는 영문/숫자/._- 3~40자입니다.');
  if (id === req.user.id && (role !== 'admin' || !active)) throw new HttpError(400, '자기 자신의 관리자 권한/사용은 해제할 수 없습니다.');
  try {
    await pool.query('UPDATE users SET username = ?, display_name = ?, role = ?, site_id = ?, is_active = ? WHERE id = ?', [username, displayName, role, siteId, active, id]);
  } catch (e) { if (e.code === 'ER_DUP_ENTRY') throw new HttpError(409, '이미 있는 아이디입니다.'); throw e; }
  await audit(req, 'user_update', `id=${id} ${old.username !== username ? `아이디 ${old.username}→${username} ` : ''}${role} active=${active}`, siteId);
  res.json({ ok: true });
}));
// 관리자가 비밀번호를 직접 지정 (mustChange=true 면 다음 로그인 때 변경 요구)
app.post('/api/admin/users/:id/password', admin, wrap(async (req, res) => {
  const id = +req.params.id, pw = String(req.body.password ?? '');
  if (pw.length < 8) throw new HttpError(400, '비밀번호는 8자 이상이어야 합니다.');
  const must = req.body.mustChange ? 1 : 0;
  const [r] = await pool.query('UPDATE users SET password_hash = ?, must_change_pw = ? WHERE id = ?', [await bcrypt.hash(pw, 11), must, id]);
  if (!r.affectedRows) throw new HttpError(404, '사용자가 없습니다.');
  await audit(req, 'user_set_pw', `id=${id}${must ? ' (다음 로그인 시 변경)' : ''}`, null);
  res.json({ ok: true });
}));
// 전체 현장 데이터 (통합 현황 페이지용)
app.get('/api/admin/all-states', admin, wrap(async (req, res) => {
  const [sites] = await pool.query('SELECT id, code, name, is_active, initialized FROM sites ORDER BY id');
  const list = [];
  for (const s of sites) list.push({ site: { id: s.id, code: s.code, name: s.name, isActive: !!s.is_active }, state: s.initialized ? await loadState(s.id) : null });
  res.json({ sites: list });
}));
app.post('/api/admin/users/:id/reset-password', admin, wrap(async (req, res) => {
  const id = +req.params.id, temp = genPassword();
  const [r] = await pool.query('UPDATE users SET password_hash = ?, must_change_pw = 1 WHERE id = ?', [await bcrypt.hash(temp, 11), id]);
  if (!r.affectedRows) throw new HttpError(404, '사용자가 없습니다.');
  await audit(req, 'user_reset_pw', `id=${id}`, null);
  res.json({ ok: true, tempPassword: temp });
}));
app.delete('/api/admin/users/:id', admin, wrap(async (req, res) => {
  const id = +req.params.id;
  if (id === req.user.id) throw new HttpError(400, '자기 자신은 삭제할 수 없습니다.');
  await pool.query('DELETE FROM users WHERE id = ?', [id]);
  await audit(req, 'user_delete', `id=${id}`, null);
  res.json({ ok: true });
}));
app.get('/api/admin/audit', admin, wrap(async (req, res) => {
  const [r] = await pool.query(`SELECT a.created_at, a.username, a.action, a.detail, a.ip, s.code AS site
    FROM audit_log a LEFT JOIN sites s ON s.id = a.site_id ORDER BY a.id DESC LIMIT 200`);
  res.json({ logs: r });
}));

/* ------------------------------------------------------------------ 페이지 */
app.get('/', wrap(async (req, res) => {
  const u = await currentUser(req);
  if (!u) return res.redirect('/login');
  if (u.must_change_pw) return res.redirect('/login?change=1');
  if (u.role === 'admin' && !req.session.siteId) return res.redirect('/admin');
  res.sendFile(path.join(__dirname, 'public', 'app.html'));
}));
app.get('/overview', wrap(async (req, res) => {
  const u = await currentUser(req);
  if (!u) return res.redirect('/login');
  if (u.role !== 'admin') return res.redirect('/');
  res.sendFile(path.join(__dirname, 'public', 'overview.html'));
}));
app.get('/data', wrap(async (req, res) => {
  const u = await currentUser(req);
  if (!u) return res.redirect('/login');
  if (u.role !== 'admin') return res.redirect('/');
  res.sendFile(path.join(__dirname, 'public', 'data.html'));
}));
app.get('/help', (req, res) => res.sendFile(path.join(__dirname, 'public', 'help.html')));   // 로그인 없이 누구나
app.get('/login', (req, res) => res.sendFile(path.join(__dirname, 'public', 'login.html')));
app.get('/admin', wrap(async (req, res) => {
  const u = await currentUser(req);
  if (!u) return res.redirect('/login');
  if (u.role !== 'admin') return res.redirect('/');
  res.sendFile(path.join(__dirname, 'public', 'admin.html'));
}));
app.get('/favicon.ico', (req, res) => res.sendFile(path.join(__dirname, 'public', 'static', 'icons', 'favicon.ico'), { maxAge: '7d' }));
app.use('/static', express.static(path.join(__dirname, 'public', 'static'), { maxAge: '1h' }));

app.use('/api', (req, res) => res.status(404).json({ error: '없는 API 입니다.' }));
app.use((err, req, res, next) => {   // eslint-disable-line no-unused-vars
  if (err instanceof HttpError) return res.status(err.status).json({ error: err.message, ...(err.extra || {}) });
  if (err.type === 'entity.too.large') return res.status(413).json({ error: '요청이 너무 큽니다.' });
  if (err.type === 'entity.parse.failed') return res.status(400).json({ error: '요청 형식이 올바르지 않습니다.' });
  console.error(err);
  res.status(500).json({ error: '서버 오류가 발생했습니다.' });
});

/* ------------------------------------------------------------------ 초기 계정 */
async function bootstrap() {
  const [[{ n }]] = await pool.query("SELECT COUNT(*) AS n FROM users WHERE role = 'admin'");
  if (!n) {
    const name = env.ADMIN_USERNAME || 'admin', pw = env.ADMIN_PASSWORD;
    if (!pw) { console.error('관리자 계정이 없습니다. ADMIN_PASSWORD 를 설정하세요.'); process.exit(1); }
    await pool.query("INSERT INTO users (username, password_hash, display_name, role, must_change_pw) VALUES (?,?,?,'admin',1)",
      [name, await bcrypt.hash(pw, 11), '전체 관리자']);
    console.log(`관리자 계정 생성: ${name}`);
  }
  const [[{ c }]] = await pool.query('SELECT COUNT(*) AS c FROM sites');
  if (!c && env.SEED_SITE_CODE) {
    const [r] = await pool.query("INSERT INTO sites (code, name, template, setup_done) VALUES (?,?,'sample',1)", [env.SEED_SITE_CODE, env.SEED_SITE_NAME || env.SEED_SITE_CODE]);
    console.log(`예시 현장 생성: ${env.SEED_SITE_CODE}`);
    if (env.SEED_SITE_USER && env.SEED_SITE_PASSWORD) {
      await pool.query("INSERT INTO users (site_id, username, password_hash, display_name, role, must_change_pw) VALUES (?,?,?,?,'manager',1)",
        [r.insertId, env.SEED_SITE_USER, await bcrypt.hash(env.SEED_SITE_PASSWORD, 11), '현장 관리자']);
      console.log(`현장 관리자 계정 생성: ${env.SEED_SITE_USER}`);
    }
  }
}

migrate().then(bootstrap).then(() => {
  app.listen(PORT, () => console.log(`굴착관리도 서비스 v${APP_VERSION} 시작: :${PORT}`));
}).catch(e => { console.error('시작 실패', e); process.exit(1); });
