'use strict';
// MySQL 연결 풀 + 스키마 생성
const mysql = require('mysql2/promise');

const env = process.env;
const dbConfig = {
  host: env.DB_HOST || 'MySQL',
  port: +env.DB_PORT || 3306,
  user: env.DB_USER,
  password: env.DB_PASSWORD,
  database: env.DB_NAME || 'gtx_excavation',
  // MySQL 8+ 기본 인증(caching_sha2_password)은 TLS 연결이 필요함 → 서버 자체 인증서로 암호화 연결
  // (같은 도커 네트워크 안이라 인증서 검증은 생략, DB_SSL=0 이면 비활성)
  ...(env.DB_SSL === '0' ? {} : { ssl: { rejectUnauthorized: false } }),
};

const pool = mysql.createPool({
  ...dbConfig,
  connectionLimit: 10,
  dateStrings: true,      // DATE/DATETIME 을 문자열 그대로 (시간대 변환 없음)
  decimalNumbers: true,   // DECIMAL → number
  charset: 'utf8mb4',
  timezone: '+09:00',
});

const T = 'ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci';
const D = 'DECIMAL(14,4) NULL';

const SCHEMA = [
  // 공사명 (한 공사 안에 여러 현장, 현장 안에 여러 공종 = directions)
  `CREATE TABLE IF NOT EXISTS projects (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(200) NOT NULL UNIQUE COMMENT '공사명 (예: GTX B2-2공구)',
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
  ) ${T} COMMENT='공사명'`,
  // 현장 — name = 공사명 + 현장명 (관리도·목록 표시용, 자동)
  `CREATE TABLE IF NOT EXISTS sites (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(40) NOT NULL UNIQUE COMMENT '현장 코드(로그인/URL 식별용)',
    name VARCHAR(200) NOT NULL COMMENT '현장 이름(관리용)',
    template VARCHAR(20) NOT NULL DEFAULT 'empty' COMMENT 'empty | sample (첫 접속 시 초기 데이터)',
    initialized TINYINT(1) NOT NULL DEFAULT 0 COMMENT '첫 데이터 저장 여부',
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
  ) ${T} COMMENT='현장'`,
  // 사용자
  `CREATE TABLE IF NOT EXISTS users (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    site_id INT UNSIGNED NULL COMMENT 'NULL = 전체 관리자',
    username VARCHAR(40) NOT NULL UNIQUE,
    password_hash VARCHAR(100) NOT NULL,
    display_name VARCHAR(60) NOT NULL DEFAULT '',
    role ENUM('admin','manager','worker') NOT NULL DEFAULT 'worker' COMMENT 'admin=전체관리자, manager=현장관리자, worker=일일입력',
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    must_change_pw TINYINT(1) NOT NULL DEFAULT 1,
    last_login_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_users_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='사용자'`,
  // ---- 설정 ----
  `CREATE TABLE IF NOT EXISTS site_settings (
    site_id INT UNSIGNED PRIMARY KEY,
    site_name VARCHAR(200) NOT NULL DEFAULT '' COMMENT '관리도 상단 현장명',
    title_month CHAR(7) NOT NULL DEFAULT '' COMMENT '관리도 제목 연월 YYYY-MM',
    period_start DATE NULL COMMENT '시공 기간 시작일',
    period_days SMALLINT UNSIGNED NOT NULL DEFAULT 31,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    updated_by INT UNSIGNED NULL,
    CONSTRAINT fk_settings_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='설정 - 현장 정보'`,
  `CREATE TABLE IF NOT EXISTS site_approvals (
    site_id INT UNSIGNED NOT NULL,
    seq SMALLINT UNSIGNED NOT NULL,
    label VARCHAR(30) NOT NULL,
    PRIMARY KEY (site_id, seq),
    CONSTRAINT fk_appr_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='설정 - 결재란'`,
  `CREATE TABLE IF NOT EXISTS directions (
    site_id INT UNSIGNED NOT NULL,
    dir_key CHAR(1) NOT NULL COMMENT 's=방향1(시점) e=방향2(종점)',
    title VARCHAR(100) NOT NULL DEFAULT '' COMMENT '방향 제목',
    block_name VARCHAR(200) NOT NULL DEFAULT '' COMMENT '관리도 제목',
    enabled TINYINT(1) NOT NULL DEFAULT 0,
    sta_start_u ${D}, sta_start_l ${D},
    base_plan_u ${D}, base_plan_l ${D}, base_act_u ${D}, base_act_l ${D},
    base_sc_design ${D}, base_sc_actual ${D},
    PRIMARY KEY (site_id, dir_key),
    CONSTRAINT fk_dir_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='설정 - 방향 설정 / 기초값'`,
  // ---- 단위수량 ----
  `CREATE TABLE IF NOT EXISTS unit_types (
    site_id INT UNSIGNED NOT NULL,
    seq SMALLINT UNSIGNED NOT NULL,
    type_name VARCHAR(100) NOT NULL DEFAULT '',
    adv_u ${D}, adv_l ${D}, adv_f ${D}, sc_u ${D}, sc_l ${D}, sc_f ${D}, rb_u ${D}, rb_l ${D}, rb_f ${D},
    PRIMARY KEY (site_id, seq),
    CONSTRAINT fk_unit_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='단위수량 - TYPE별 굴진장(m)/숏크리트(m3/m)/락볼트(개/일)'`,
  `CREATE TABLE IF NOT EXISTS etc_types (
    site_id INT UNSIGNED NOT NULL,
    seq SMALLINT UNSIGNED NOT NULL,
    name VARCHAR(100) NOT NULL DEFAULT '',
    PRIMARY KEY (site_id, seq),
    CONSTRAINT fk_etc_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='단위수량 - 기타 작업(굴진 0)'`,
  `CREATE TABLE IF NOT EXISTS aux_methods (
    site_id INT UNSIGNED NOT NULL,
    seq SMALLINT UNSIGNED NOT NULL,
    name VARCHAR(100) NOT NULL DEFAULT '',
    code VARCHAR(30) NOT NULL DEFAULT '',
    PRIMARY KEY (site_id, seq),
    CONSTRAINT fk_aux_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='단위수량 - 보조공법 범례'`,
  // ---- 일일 입력 ----
  `CREATE TABLE IF NOT EXISTS daily_records (
    site_id INT UNSIGNED NOT NULL,
    dir_key CHAR(1) NOT NULL,
    work_date DATE NOT NULL,
    side CHAR(1) NOT NULL COMMENT 'u=상반 l=하반 f=전단면',
    work_type VARCHAR(100) NOT NULL DEFAULT '' COMMENT '시공 TYPE',
    design_type VARCHAR(100) NOT NULL DEFAULT '' COMMENT '설계 TYPE',
    plan_m DECIMAL(10,3) NULL COMMENT '계획 굴진(m) NULL=단위수량 자동',
    act_m DECIMAL(10,3) NULL COMMENT '시공 굴진(m) NULL=계획과 동일',
    sc_m3 DECIMAL(12,3) NULL COMMENT '숏크리트 시공(m3)',
    rb_ea DECIMAL(10,2) NULL COMMENT '락볼트 시공(개)',
    aux VARCHAR(50) NOT NULL DEFAULT '' COMMENT '보조공법 약어',
    reason VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '미달 사유',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    updated_by INT UNSIGNED NULL,
    PRIMARY KEY (site_id, dir_key, work_date, side),
    KEY idx_date (site_id, work_date),
    CONSTRAINT fk_daily_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='일일 입력'`,
  // ---- 작업 이력 ----
  `CREATE TABLE IF NOT EXISTS audit_log (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    site_id INT UNSIGNED NULL,
    user_id INT UNSIGNED NULL,
    username VARCHAR(40) NOT NULL DEFAULT '',
    action VARCHAR(40) NOT NULL,
    detail VARCHAR(1000) NOT NULL DEFAULT '',
    ip VARCHAR(45) NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_site_time (site_id, created_at)
  ) ${T} COMMENT='작업 이력'`,
  // ---- 전체 설정 (텔레그램 알림 등) ----
  `CREATE TABLE IF NOT EXISTS app_settings (
    k VARCHAR(50) NOT NULL PRIMARY KEY,
    v TEXT NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
  ) ${T} COMMENT='전체 설정'`,
  // ---- 현장 직원 (사이클 타임 주간·야간 담당자 목록) ----
  `CREATE TABLE IF NOT EXISTS site_staff (
    site_id INT UNSIGNED NOT NULL,
    seq SMALLINT UNSIGNED NOT NULL,
    name VARCHAR(50) NOT NULL COMMENT '성명',
    position VARCHAR(50) NOT NULL DEFAULT '' COMMENT '직위',
    duty VARCHAR(50) NOT NULL DEFAULT '' COMMENT '직책',
    phone VARCHAR(40) NOT NULL DEFAULT '' COMMENT '연락처',
    email VARCHAR(120) NOT NULL DEFAULT '' COMMENT 'E-mail',
    PRIMARY KEY (site_id, seq),
    CONSTRAINT fk_staff_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='현장 직원'`,
  // ---- 사이클 타임 ----
  `CREATE TABLE IF NOT EXISTS cycle_settings (
    site_id INT UNSIGNED NOT NULL PRIMARY KEY,
    jobs MEDIUMTEXT NOT NULL COMMENT '작업 항목 목록 JSON [{id,name,memo}]',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    updated_by INT UNSIGNED NULL,
    CONSTRAINT fk_cys_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='사이클 타임 - 현장별 작업 항목'`,
  `CREATE TABLE IF NOT EXISTS cycle_sheets (
    site_id INT UNSIGNED NOT NULL,
    dir_key CHAR(1) NOT NULL,
    work_date DATE NOT NULL,
    data MEDIUMTEXT NOT NULL COMMENT '시간표 JSON {rows:{작업id:{t:[[시작,종료]×4],memo}},day,night}',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    updated_by INT UNSIGNED NULL,
    PRIMARY KEY (site_id, dir_key, work_date),
    CONSTRAINT fk_cyc_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='사이클 타임 - 방향·날짜별 시간표'`,
  // ---- 작업일보 · 도급금액 ----
  `CREATE TABLE IF NOT EXISTS contract_settings (
    site_id INT UNSIGNED NOT NULL PRIMARY KEY,
    data MEDIUMTEXT NOT NULL COMMENT '도급금액 JSON {rates,base,design,groups,typeDesc,etc,items,siteDaily}',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    updated_by INT UNSIGNED NULL,
    CONSTRAINT fk_cts_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='작업일보 - 현장별 도급금액·투입 단가'`,
  `CREATE TABLE IF NOT EXISTS daily_reports (
    site_id INT UNSIGNED NOT NULL,
    work_date DATE NOT NULL,
    data MEDIUMTEXT NOT NULL COMMENT '작업일보 JSON {weather,tm,note,etc,q,amt,site}',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    updated_by INT UNSIGNED NULL,
    PRIMARY KEY (site_id, work_date),
    CONSTRAINT fk_drp_site FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
  ) ${T} COMMENT='작업일보 - 날짜별 투입 수량·명일 작업'`,
];

async function waitForDb(tries = 30) {
  for (let i = 1; ; i++) {
    try { await pool.query('SELECT 1'); return; }
    catch (e) {
      if (i >= tries) throw e;
      console.log(`DB 연결 대기 중 (${i}/${tries}): ${e.code || e.message}`);
      await new Promise(r => setTimeout(r, 2000));
    }
  }
}

async function hasColumn(table, col) {
  const [r] = await pool.query('SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = ? AND column_name = ?', [table, col]);
  return r.length > 0;
}
async function migrate() {
  await waitForDb();
  for (const sql of SCHEMA) await pool.query(sql);
  // v2: 초기 설정 마법사 완료 여부
  if (!await hasColumn('sites', 'setup_done')) {
    await pool.query("ALTER TABLE sites ADD COLUMN setup_done TINYINT(1) NOT NULL DEFAULT 0 COMMENT '현장 관리자 초기 설정 마법사 완료' AFTER initialized");
    // 이미 현장명과 단위수량이 들어 있는 현장은 완료로 처리
    await pool.query(`UPDATE sites s SET setup_done = 1 WHERE EXISTS (SELECT 1 FROM unit_types u WHERE u.site_id = s.id)
      AND EXISTS (SELECT 1 FROM site_settings t WHERE t.site_id = s.id AND t.site_name <> '')`);
    console.log('마이그레이션: sites.setup_done 추가');
  }
  // v4: 전단면 — 단위수량에 전단면 굴진장·숏크리트·락볼트 (일일 기록은 side='f')
  for (const c of ['adv_f', 'sc_f', 'rb_f']) {
    if (!await hasColumn('unit_types', c)) {
      await pool.query(`ALTER TABLE unit_types ADD COLUMN ${c} DECIMAL(14,4) NULL COMMENT '전단면' AFTER ${c.replace('_f', '_l')}`);
      console.log(`마이그레이션: unit_types.${c} 추가`);
    }
  }
  // v3: 직원 등록(로그인 화면) — 관리자 승인 여부, 연락처
  if (!await hasColumn('users', 'approved')) {
    await pool.query("ALTER TABLE users ADD COLUMN approved TINYINT(1) NOT NULL DEFAULT 1 COMMENT '0 = 직원 등록 후 관리자 승인 대기' AFTER is_active");
    console.log('마이그레이션: users.approved 추가');
  }
  if (!await hasColumn('users', 'phone')) await pool.query("ALTER TABLE users ADD COLUMN phone VARCHAR(40) NOT NULL DEFAULT '' COMMENT '전화번호' AFTER display_name");
  if (!await hasColumn('users', 'email')) await pool.query("ALTER TABLE users ADD COLUMN email VARCHAR(120) NOT NULL DEFAULT '' COMMENT 'E-mail' AFTER phone");
  // v8: 작업내용 입력 특기사항 (미달 사유 아래, 작업일보에 표시)
  if (!await hasColumn('daily_records', 'note')) {
    await pool.query("ALTER TABLE daily_records ADD COLUMN note VARCHAR(2000) NOT NULL DEFAULT '' COMMENT '특기사항' AFTER reason");
    console.log('마이그레이션: daily_records.note(특기사항) 추가');
  }
  // v6: 공사 관리자 — 같은 공사의 모든 현장 관리
  if (!await hasColumn('users', 'project_id')) {
    await pool.query("ALTER TABLE users MODIFY role ENUM('admin','pmanager','manager','worker') NOT NULL DEFAULT 'worker' COMMENT 'admin=전체관리자, pmanager=공사관리자, manager=현장관리자, worker=일일입력'");
    await pool.query("ALTER TABLE users ADD COLUMN project_id INT UNSIGNED NULL COMMENT '공사 관리자의 공사명' AFTER site_id");
    await pool.query('ALTER TABLE users ADD CONSTRAINT fk_users_project FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL');
    console.log('마이그레이션: 공사 관리자(users.project_id) 추가');
  }
  // v5: 공사명 → 공종 구조. 기존 현장 이름을 '…공구' 앞뒤로 나눠 공사명/현장명으로 분리
  if (!await hasColumn('sites', 'project_id')) {
    await pool.query("ALTER TABLE sites ADD COLUMN project_id INT UNSIGNED NULL COMMENT '공사명' AFTER id, ADD COLUMN part_name VARCHAR(200) NOT NULL DEFAULT '' COMMENT '현장명 (예: 환기구#10)' AFTER name");
    await pool.query('ALTER TABLE sites ADD CONSTRAINT fk_sites_project FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT');
    console.log('마이그레이션: sites.project_id, part_name 추가');
  }
  const [orphans] = await pool.query('SELECT id, name FROM sites WHERE project_id IS NULL');
  for (const s of orphans) {
    const { project, part } = splitSiteName(s.name);
    await pool.query('INSERT IGNORE INTO projects (name) VALUES (?)', [project]);
    const [[p]] = await pool.query('SELECT id FROM projects WHERE name = ?', [project]);
    await pool.query('UPDATE sites SET project_id = ?, part_name = ? WHERE id = ?', [p.id, part, s.id]);
    console.log(`공사명/현장명 분리: '${s.name}' → '${project}' / '${part}'`);
  }
  await syncSiteNames(pool);
  // 현장 이름 일치: 관리 화면의 현장 이름(sites.name)을 기준으로 현장정보 현장명 맞춤
  const [r] = await pool.query('UPDATE site_settings t JOIN sites s ON s.id = t.site_id SET t.site_name = s.name WHERE t.site_name <> s.name');
  if (r.affectedRows) console.log(`현장명 동기화: ${r.affectedRows}개 현장`);
}

// 기존 현장 이름 → 공사명 / 현장명. 'GTX_B2-2공구_작업구 #3' → 'GTX B2-2공구' / '작업구 #3'
function splitSiteName(name) {
  const n = String(name || '').replace(/_/g, ' ').replace(/\s+/g, ' ').trim();
  const m = n.match(/^(.*?공구)\s*(.*)$/);
  if (m && m[2]) return { project: m[1].trim(), part: m[2].trim() };
  return { project: n || '공사명 없음', part: '' };
}
// sites.name(표시용) = 공사명 + 현장명, 관리도 상단 공사명(site_settings.site_name)도 같게
async function syncSiteNames(c, siteId) {
  const w = siteId ? ' WHERE s.id = ?' : '';
  await c.query(`UPDATE sites s JOIN projects p ON p.id = s.project_id
    SET s.name = TRIM(CONCAT(p.name, IF(s.part_name = '', '', CONCAT(' ', s.part_name))))${w}`, siteId ? [siteId] : []);
  await c.query(`UPDATE site_settings t JOIN sites s ON s.id = t.site_id SET t.site_name = s.name${w}`, siteId ? [siteId] : []);
}

// 트랜잭션 헬퍼
async function tx(fn) {
  const c = await pool.getConnection();
  try {
    await c.beginTransaction();
    const r = await fn(c);
    await c.commit();
    return r;
  } catch (e) {
    await c.rollback().catch(() => {});
    throw e;
  } finally {
    c.release();
  }
}

module.exports = { pool, dbConfig, migrate, tx, syncSiteNames, splitSiteName };
