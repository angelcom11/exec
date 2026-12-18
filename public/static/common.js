/* 공통: API 호출 · 비밀번호 변경 · 로그아웃 */
(function () {
  async function api(method, url, body) {
    const opt = { method, headers: { 'X-Requested-With': 'fetch' } };
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    let r;
    try { r = await fetch(url, opt); } catch (e) { throw Object.assign(new Error('서버에 연결할 수 없습니다.'), { network: true }); }
    const j = await r.json().catch(() => ({}));
    if (r.status === 401) { location.href = '/login'; throw new Error(j.error || '로그인이 필요합니다.'); }
    if (j.mustChangePassword) { location.href = '/login?change=1'; throw new Error(j.error); }
    if (j.needSite) { location.href = '/admin'; throw new Error(j.error); }
    if (!r.ok) throw Object.assign(new Error(j.error || `요청 실패 (${r.status})`), { status: r.status });
    return j;
  }
  async function logout() { try { await api('POST', '/api/logout'); } finally { location.href = '/login'; } }

  const css = `.pw-bg{position:fixed;inset:0;background:rgba(15,25,45,.45);display:flex;align-items:center;justify-content:center;z-index:200}
  .pw-box{background:#fff;border-radius:10px;padding:22px 24px;width:min(360px,92vw);box-shadow:0 12px 40px rgba(0,0,0,.25);color:#1d2533}
  .pw-box h3{margin:0 0 12px;font-size:16px}.pw-box label{display:block;font-size:12px;font-weight:700;margin:10px 0 4px}
  .pw-box input{width:100%;height:36px;border:1px solid #d5dbe3;border-radius:5px;padding:0 8px;font-size:14px;box-sizing:border-box}
  .pw-box .e{color:#c62828;font-size:12px;min-height:16px;margin-top:8px}
  .pw-box .b{display:flex;gap:8px;justify-content:flex-end;margin-top:12px}
  .pw-box button{height:34px;padding:0 16px;border-radius:5px;border:1px solid #d5dbe3;background:#fff;cursor:pointer;font-weight:700;font-family:inherit}
  .pw-box button.p{background:#1f5fbf;color:#fff;border-color:#1f5fbf}`;
  function openPwDialog() {
    if (!document.getElementById('pwcss')) { const s = document.createElement('style'); s.id = 'pwcss'; s.textContent = css; document.head.appendChild(s); }
    const bg = document.createElement('div'); bg.className = 'pw-bg';
    bg.innerHTML = `<form class="pw-box"><h3>🔒 비밀번호 변경</h3>
      <label>현재 비밀번호</label><input type="password" name="c" autocomplete="current-password" required>
      <label>새 비밀번호 (8자 이상)</label><input type="password" name="n" autocomplete="new-password" minlength="8" required>
      <label>새 비밀번호 확인</label><input type="password" name="n2" autocomplete="new-password" minlength="8" required>
      <div class="e"></div><div class="b"><button type="button" data-x>취소</button><button class="p">변경</button></div></form>`;
    document.body.appendChild(bg);
    const f = bg.querySelector('form'), e = bg.querySelector('.e');
    const close = () => bg.remove();
    bg.querySelector('[data-x]').onclick = close;
    bg.onclick = ev => { if (ev.target === bg) close(); };
    f.onsubmit = async ev => {
      ev.preventDefault(); e.textContent = '';
      if (f.n.value !== f.n2.value) { e.textContent = '새 비밀번호가 서로 다릅니다.'; return; }
      try { await api('POST', '/api/password', { current: f.c.value, next: f.n.value }); close(); alert('비밀번호가 변경되었습니다.'); }
      catch (err) { e.textContent = err.message; }
    };
    f.c.focus();
  }
  const ROLE_NAME = { admin: '전체 관리자', pmanager: '공사 관리자', manager: '현장 관리자', worker: '작업자(작업내용 입력)' };

  /* ---- 전체 관리자 공통 상단 (머리글 + 탭 메뉴) — 모든 관리자 화면에서 같은 모양 ---- */
  const TABS = [
    { id: 'overview', href: '/overview', label: '📊 통합 현황' },
    { id: 'site', href: '/', label: '🏗️ 현장관리' },
    { id: 'admin', href: '/admin', label: '⚙️ 공사·현장·사용자 관리' },
    { id: 'help', href: '/help', label: '❓ 사용법' },
  ];
  const shellCss = `
  .g-head{background:#13294b;color:#fff;padding:12px 20px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
  .g-head h1{font-size:18px;margin:0;font-weight:700}
  .g-head .g-sub{opacity:.75;font-size:13px}
  .g-head .g-sp{flex:1}
  .g-user{display:flex;align-items:center;gap:8px;font-size:13px;flex-wrap:wrap}
  .g-user .g-who{opacity:.9}
  .g-user button{color:#fff;background:#ffffff1a;border:1px solid #ffffff40;border-radius:5px;height:28px;padding:0 10px;font-size:12px;cursor:pointer;font-family:inherit}
  .g-user button:hover{background:#ffffff33}
  .g-tabs{display:flex;gap:2px;background:#0e1f3a;padding:0 16px;flex-wrap:wrap;border-bottom:1px solid #0a172b}
  .g-tabs a{color:#c9d6ea;text-decoration:none;padding:10px 18px;font-size:14px;font-weight:700;border-bottom:3px solid transparent;display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
  .g-tabs a:hover{color:#fff;background:#ffffff0d}
  .g-tabs a.on{color:#fff;border-bottom-color:#ffd54a;background:#ffffff12}
  .g-tabs a.off{opacity:.45;pointer-events:none}
  .g-tabs .g-site{font-weight:400;font-size:12px;opacity:.8;max-width:240px;overflow:hidden;text-overflow:ellipsis}
  .g-tabs .g-role{margin-left:auto;align-self:center;font-size:11px;color:#ffd54a;font-weight:700;letter-spacing:1px}
  html{-webkit-text-size-adjust:100%;text-size-adjust:100%}
  .g-tabs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch}
  .g-tabs::-webkit-scrollbar{display:none}
  .g-tabs a{flex:0 0 auto}
  @media (max-width:760px){
    .g-head{padding:8px 12px;gap:8px}
    .g-head h1{font-size:16px}
    .g-head .g-sub{display:none}
    .g-user .g-who{display:none}
    .g-user button{font-size:0;width:34px;height:30px;padding:0;display:inline-flex;align-items:center;justify-content:center}
    .g-user [data-g=pw]::before{content:'🔑';font-size:15px}
    .g-user [data-g=out]::before{content:'⏻';font-size:15px}
    .g-tabs{padding:0 6px}
    .g-tabs a{padding:10px 12px;font-size:13px}
    .g-tabs .g-role{display:none}
    .g-tabs .g-site{max-width:110px}
  }
  @media print{.g-head,.g-tabs{display:none!important}}`;
  function injectCss() { if (!document.getElementById('gshell')) { const s = document.createElement('style'); s.id = 'gshell'; s.textContent = shellCss; document.head.appendChild(s); } }
  const escH = v => String(v ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  let ROLE = 'admin';
  function tabsHtml(active, site) {
    return TABS.map(t => {
      if (t.id === 'admin' && ROLE === 'pmanager') t = { ...t, label: '⚙️ 현장·사용자 관리' };
      const extra = t.id === 'site' ? (site ? ` <span class="g-site">· ${escH(site.projectName ? site.projectName + ' › ' + (site.partName || '') : site.name)}</span>` : ' <span class="g-site">· 현장 선택 필요</span>') : '';
      return `<a href="${t.href}" class="${t.id === active ? 'on' : ''}${t.id === 'site' && !site ? ' off' : ''}" data-tab="${t.id}">${t.label}${extra}</a>`;
    }).join('') + `<span class="g-role">${ROLE_NAME[ROLE] || ''}</span>`;
  }
  // 관리자 전용 화면: <div id="shell"></div> 에 머리글 + 탭 생성
  function mountShell(active, me, site) {
    injectCss(); ROLE = me.role || 'admin';
    const el = document.getElementById('shell');
    el.innerHTML = `<header class="g-head"><div><h1>⛏️ 굴착관리도</h1><div class="g-sub">${ROLE === 'pmanager' && me.project ? '🏢 ' + escH(me.project.name) + ' · 공사 관리' : '전체 현장 관리'}</div></div><div class="g-sp"></div>
      <div class="g-user"><span class="g-who"></span><button type="button" data-g="pw">비밀번호 변경</button><button type="button" data-g="out">로그아웃</button></div></header>
      <nav class="g-tabs">${tabsHtml(active, site)}</nav>`;
    el.querySelector('.g-who').textContent = `👤 ${me.displayName || me.username} (${ROLE_NAME[me.role]})`;
    el.querySelector('[data-g=pw]').onclick = openPwDialog;
    el.querySelector('[data-g=out]').onclick = logout;
    el.querySelector('[data-g=pw]').title = '비밀번호 변경'; el.querySelector('[data-g=out]').title = '로그아웃';
    el.querySelector('.g-tabs .on')?.scrollIntoView({ inline: 'center', block: 'nearest' });
  }
  // 현장 관리도 화면(app)에서 관리자일 때: 머리글 바로 아래에 같은 탭 줄 삽입
  function mountAdminTabs(afterEl, site, role) {
    injectCss(); ROLE = role || 'admin';
    const nav = document.createElement('nav'); nav.className = 'g-tabs'; nav.innerHTML = tabsHtml('site', site);
    afterEl.insertAdjacentElement('afterend', nav);
    nav.querySelector('.on')?.scrollIntoView({ inline: 'center', block: 'nearest' });
  }
  window.GTX = { api, logout, openPwDialog, ROLE_NAME, mountShell, mountAdminTabs };
})();
