# ⛏️ exec — GTX 굴착관리도 웹 서비스

터널 굴진 실적(굴진량·숏크리트·락볼트·보조공법)을 날짜별로 입력하면 **월간 굴착관리도가 자동으로 만들어지는** 웹 프로그램입니다.
엑셀 양식 `GTX_B2-2공구_작업구#3 굴착관리도(연결통로).xlsx` 를 웹으로 옮겼고, 현장별 로그인과 MySQL 저장을 지원합니다.

> 만든이 : 박순환

## 주요 기능

| 구분 | 내용 |
|---|---|
| 📊 굴착관리도 | 원본 엑셀과 같은 양식의 월간 관리도 자동 작성, 결재란, 발파계획 미달 사유 표, A3 가로 인쇄·PDF, 엑셀(.xls) 내보내기 |
| 📝 일일 입력 | 방향·상반/하반별 시공 TYPE, 계획/시공 굴진, S/C·R/B 시공, 보조공법, 미달 사유. 단위수량 기준 자동 계산, 전날 복사, 자동 저장 |
| 📐 단위수량 | TYPE별 굴진장·숏크리트·락볼트, 기타 작업(굴진 0), 보조공법 범례 |
| ⚙️ 설정 | 현장 정보, 결재란, 방향 설정·기초값, JSON 백업/복원, CSV 내보내기, 초기화 |
| 🧙 초기 설정 마법사 | 현장 관리자 첫 로그인 시 현장명 → 방향 → 단위수량 → 기간·결재란 4단계 |
| 🛡️ 전체 관리자 | 통합 현황(전 현장 요약·미니 관리도·A4 인쇄), 전체 데이터 조회·CSV, 현장·사용자 관리(아이디·비밀번호 변경, 임시 비밀번호), 작업 이력 |
| ❓ 사용법 | `/help` — 로그인 없이 누구나 볼 수 있는 상세 사용법 |
| 📱 반응형 | 폰·태블릿·PC 자동 맞춤 (폰에서는 날짜별 카드 입력) |

## 권한

| 역할 | 할 수 있는 일 |
|---|---|
| `worker` 작업자 | 소속 현장 일일 입력 (단위수량·설정은 보기만) |
| `manager` 현장 관리자 | 소속 현장의 일일 입력·단위수량·설정 편집 |
| `admin` 전체 관리자 | 모든 권한 |

## 구조

```
server.js            Express 서버 (인증·API·페이지)
db.js                MySQL 연결 풀, 테이블 생성/마이그레이션
public/
  app.html           현장 관리도 (굴착관리도·일일 입력·단위수량·설정)
  login.html         로그인 / 첫 비밀번호 변경
  admin.html         현장·사용자 관리, 작업 이력
  overview.html      전 현장 통합 현황
  data.html          전체 데이터 조회
  help.html          사용법
  static/            공통 JS(common.js, calc.js), CSS, 아이콘
legacy/index.html    DB 없이 브라우저(localStorage)에만 저장하는 단일 HTML 버전
assets/favicon/      아이콘 원본 SVG (A안 터널 갱구 채택)
```

### DB 테이블 (`gtx_excavation`, 모두 현장별 `site_id`)

| 화면 | 테이블 |
|---|---|
| 일일 입력 | `daily_records` (현장·방향·날짜·상하반 PK) |
| 단위수량 | `unit_types`, `etc_types`, `aux_methods` |
| 설정 | `site_settings`, `site_approvals`, `directions` |
| 계정·관리 | `sites`, `users`, `audit_log`, `sessions` |

서버가 시작할 때 테이블을 자동으로 만들고 필요한 마이그레이션을 적용합니다.

## 설치 · 실행 (Docker)

1. MySQL 8 이상에 DB와 전용 계정을 만듭니다.

   ```sql
   CREATE DATABASE gtx_excavation CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   CREATE USER 'gtx_app'@'%' IDENTIFIED BY '<DB 비밀번호>';
   GRANT ALL PRIVILEGES ON gtx_excavation.* TO 'gtx_app'@'%';
   ```

2. `.env.example` 을 `.env` 로 복사하고 값을 채웁니다 (`chmod 600 .env`).

   ```bash
   cp .env.example .env
   openssl rand -hex 32   # SESSION_SECRET 용
   ```

3. `compose.yaml` 의 `DB_HOST` 와 네트워크를 환경에 맞게 고친 뒤 실행합니다.
   기본값은 같은 도커 호스트의 `MySQL` 컨테이너(외부 네트워크 `mysql_default`)에 붙습니다.

   ```bash
   docker compose -p gtx-excavation up -d --build
   curl http://localhost:8095/healthz   # {"ok":true}
   ```

4. `http://<서버>:8095` 접속 → `.env` 의 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 로 로그인 (첫 로그인 때 비밀번호 변경).

`SEED_SITE_*` 값을 넣으면 첫 실행 때 예시 현장(원본 엑셀 데이터)과 현장 관리자 계정을 만듭니다.

### 도커 없이 실행

```bash
npm ci
DB_HOST=127.0.0.1 DB_USER=gtx_app DB_PASSWORD=... SESSION_SECRET=... ADMIN_PASSWORD=... node server.js
```

## 보안

- 비밀번호 bcrypt 저장, 로그인 시 세션 재발급, httpOnly·SameSite 쿠키
- 상태 변경 API는 `X-Requested-With: fetch` 헤더 필수 (CSRF 방어)
- 같은 IP·아이디 15분에 10회 실패 시 로그인 잠금
- 임시 비밀번호는 한 번만 표시, 첫 로그인 때 변경 강제
- MySQL 연결은 TLS (`DB_SSL=0` 으로 끌 수 있음)
- 인터넷에 공개할 때는 HTTPS 리버스 프록시(Caddy, Cloudflare Tunnel 등) 뒤에 두세요.

## 계산 규칙

| 항목 | 계산 |
|---|---|
| 계획 굴진 | 직접 입력, 비우면 단위수량 굴진장 (기타 작업은 0) |
| 시공 굴진 | 직접 입력, 비우면 계획과 같음 |
| STA | 시작 STA + 누적 시공 굴진 |
| 숏크리트 설계 | 단위수량 숏크리트(m³/m) × 계획 굴진 |
| 락볼트 설계 | 단위수량 락볼트(개/일), 계획 굴진이 있는 날만 |
| 전월까지 | 기초 누계 + 관리 기간 이전 일일 기록 합계 |
