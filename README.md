# ⛏️ exec — 굴착관리도 웹 서비스

터널 굴진 실적(굴진량·숏크리트·락볼트·보조공법)을 날짜별로 입력하면 **월간 굴착관리도가 자동으로 만들어지는** 웹 프로그램입니다.
현장별 로그인과 MySQL 저장을 지원합니다.


샘플페이지: https://exec.bigpi.io

소개 페이지: https://exec.bigpi.io/about
> 만든이 : 박순환

## 주요 기능

| 구분 | 내용 |
|---|---|
| 📊 굴착관리도 | 원본 엑셀과 같은 양식의 월간 관리도 자동 작성, 결재란, 발파계획 미달 사유 표, ◀ 전월 · 당월 · 다음월 ▶ 보기, A3 가로 인쇄·PDF, 엑셀(.xlsx) 내보내기 창 — 당월분 · 연도별(여러 해, 해마다 파일) · 전체(달마다 시트), 화면과 같은 선·색·병합 |
| 📝 작업내용 입력 | 첫 화면 = 오늘 하루치 입력(상반·하반·전단면 세 줄, 시공 TYPE·계획/시공 굴진·S/C·R/B 시공·보조공법·미달 사유). 단위수량 기준 자동 계산, 전날 복사, 자동 저장. 📋 전체 작업내용 창 — 입력된 날짜만 보기 전용, ✏️ 작업내용 수정, CSV 내보내기/불러오기 |
| ⏱️ 사이클 타임 | 엑셀 「Tunnel Cycle Time」 양식. 방향·날짜별 작업 1~4회 시작·종료 → 07시~다음날 07시 1분 단위 막대, 확인시간, 주간·야간 담당자(현장 직원 여러 명 선택), 작업내용 입력의 지보패턴·굴진장·STA 자동 연결, 방향키 이동·여러 칸 붙여넣기, 엑셀(.xlsx) 내보내기 창 — 당일분 · 전월분(달 선택) · 전체분(날짜마다 시트), CSV 내보내기/불러오기, 현장별 작업 항목 설정, 💥 발파 스티커, 🙈 시작·종료시간 숨기기 |
| 📐 단위수량 | TYPE별 1회 굴진 기준 굴진장·숏크리트·락볼트(상반·하반·전단면), 기타 작업(굴진 0), 보조공법 범례 |
| ⚙️ 설정 | 현장 정보, 결재란, 👷 현장 직원(성명·직위·직책·연락처·E-mail, CSV), 방향 설정·기초값(굴진방향·공종), 사이클 타임 작업 항목, JSON 백업/복원(현장 직원 포함), CSV 내보내기, 초기화 |
| 👷 직원 등록 | 로그인 화면에서 이름·전화번호·E-mail·현장으로 등록 → 임시 비밀번호 발급(아이디 = 전화번호) → 관리자 승인 후 사용. 승인하면 그 현장의 현장 직원 목록에 자동 추가 |
| 🔔 텔레그램 알림 | 직원 등록(승인 대기)·직원 승인·로그인 실패 잠금을 텔레그램으로 알림. 봇 1개로 여러 사람·그룹에 보내고 사람마다 받을 알림 선택, 개별/전체 테스트, 대화방 찾기 |
| 🧙 초기 설정 마법사 | 현장 관리자 첫 로그인 시 공사명 → 방향 → 단위수량 → 기간·결재란 4단계 |
| 🛡️ 전체 관리자 | 로그인하면 통합 현황이 첫 화면(전 현장 요약 — 상반·하반·전단면, 미니 관리도·A4 인쇄, 승인 대기 알림), 전체 데이터 조회·CSV, 현장·사용자 관리(아이디·비밀번호 변경, 임시 비밀번호, 직원 등록 승인, 텔레그램 알림 설정), 작업 이력 |
| ❓ 사용법 | `/help` — 로그인 없이 누구나 볼 수 있는 상세 사용법 |
| 📱 화면 | 상단 메뉴 고정·그 아래만 스크롤, PC에서는 굴착관리도·작업내용 입력·사이클 타임이 화면 폭에 맞게 크게 보임(길면 아래로 스크롤), 폰·태블릿 자동 맞춤(폰에서는 날짜별 카드 입력) |

## 권한

| 역할 | 할 수 있는 일 |
|---|---|
| `worker` 작업자 | 소속 현장 작업내용 입력·사이클 타임 (단위수량·설정은 보기만) |
| `manager` 현장 관리자 | 소속 현장의 작업내용 입력·사이클 타임·단위수량·설정 편집 |
| `pmanager` 공사 관리자 | 소속 공사의 모든 현장 편집, 그 현장들의 현장 관리자·작업자 추가·승인·비밀번호, 자기 공사 통합 현황 |
| `admin` 전체 관리자 | 모든 권한 (공사명·현장·사용자 관리, 텔레그램) |

자료 구조: **공사명 → 현장 → 공종**. 공사명 하나에 현장 여러 개, 현장 하나에 공종(방향, 최대 4개) 여러 개. 1.1.0으로 올리면 기존 현장 이름이 ‘…공구’ 앞뒤로 공사명/현장명으로 자동 분리됩니다(기존 사용자 역할·소속은 바뀌지 않음).

## 구조

```
compose.yaml         앱 + MySQL 설치 구성 (기본)
compose.external-db.yaml  기존 MySQL 사용 구성
install.sh           설치 스크립트
.github/workflows/   1.0 브랜치·태그 → Docker 이미지 자동 빌드(GHCR)
server.js            Express 서버 (인증·API·페이지)
db.js                MySQL 연결 풀, 테이블 생성/마이그레이션
public/
  app.html           현장관리 (작업내용 입력·사이클 타임·굴착관리도·단위수량·설정)
  login.html         로그인 / 첫 비밀번호 변경 / 직원 등록
  admin.html         현장·사용자 관리, 작업 이력
  overview.html      전 현장 통합 현황
  data.html          전체 데이터 조회
  help.html          사용법
  static/            공통 JS(common.js, calc.js), CSS, 아이콘, vendor/ExcelJS 4.4.0(MIT, 엑셀 내보내기)
legacy/index.html    DB 없이 브라우저(localStorage)에만 저장하는 단일 HTML 버전
assets/favicon/      아이콘 원본 SVG (A안 터널 갱구 채택)
```

### DB 테이블 (`gtx_excavation`, 모두 현장별 `site_id`)

| 화면 | 테이블 |
|---|---|
| 일일 입력 | `daily_records` (현장·방향·날짜·상하반 PK) |
| 단위수량 | `unit_types`, `etc_types`, `aux_methods` |
| 설정 | `site_settings`, `site_approvals`, `directions`, `site_staff` |
| 사이클 타임 | `cycle_settings` (현장별 작업 항목), `cycle_sheets` (현장·방향·날짜별 시간표) |
| 계정·관리 | `sites`, `users` (승인 여부·전화번호·E-mail 포함), `audit_log`, `sessions`, `app_settings` (텔레그램 알림 설정) |

서버가 시작할 때 테이블을 자동으로 만들고 필요한 마이그레이션을 적용합니다.

## 설치 (Docker Compose) — v1.1.1

앱과 MySQL을 한 번에 설치합니다. Docker와 Docker Compose 플러그인만 있으면 됩니다.

### 방법 1. 설치 스크립트 (권장)

```bash
# 릴리스 묶음 받기 (또는 git clone -b 1.0 https://github.com/angelcom11/exec.git)
curl -LO https://github.com/angelcom11/exec/releases/download/v1.1.1/exec-1.1.1-docker.tar.gz
tar -xzf exec-1.1.1-docker.tar.gz && cd exec-1.1.1
./install.sh
```

`install.sh` 가 하는 일

| 단계 | 내용 |
|---|---|
| 1 | `.env` 가 없으면 `.env.example` 로 만들고 MySQL·세션·관리자 비밀번호를 무작위로 채움 (권한 600) |
| 2 | 이미지 `ghcr.io/angelcom11/exec:1.0` 받기 (실패하면 소스에서 빌드) |
| 3 | `exec-db`(MySQL 8.4) → 준비되면 `exec-app` 실행 |
| 4 | `/healthz` 응답을 확인하고 접속 주소·관리자 아이디 안내 |

설치가 끝나면 `http://<서버 주소>:8095` 에 접속해 `admin` / `.env` 의 `ADMIN_PASSWORD` 로 로그인합니다. 첫 로그인 때 비밀번호를 바꿉니다.

### 방법 2. 직접 실행

```bash
cp .env.example .env      # 비밀번호 값 바꾸기, chmod 600 .env
docker compose up -d      # 이미지 받아서 실행
# 또는 소스에서 빌드:  docker compose up -d --build
curl http://localhost:8095/healthz   # {"ok":true,"version":"1.1.1"}
```

### 구성 파일

| 파일 | 용도 |
|---|---|
| `compose.yaml` | **기본** — 앱 + MySQL 8.4 (데이터는 도커 볼륨 `exec_db-data`) |
| `compose.external-db.yaml` | 이미 있는 MySQL 에 붙일 때 (`docker compose -f compose.external-db.yaml up -d`) |
| `.env.example` | 환경 변수 견본 (포트 `APP_PORT`, 이미지 버전 `EXEC_VERSION`, 비밀번호 등) |
| `install.sh` | 설치 스크립트 |

외부 MySQL 을 쓸 때는 먼저 DB와 계정을 만듭니다.

```sql
CREATE DATABASE gtx_excavation CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'gtx_app'@'%' IDENTIFIED BY '<DB 비밀번호>';
GRANT ALL PRIVILEGES ON gtx_excavation.* TO 'gtx_app'@'%';
```

### 운영

| 작업 | 명령 |
|---|---|
| 상태 · 로그 | `docker compose ps` · `docker compose logs -f app` |
| 업데이트 | `docker compose pull && docker compose up -d` |
| DB 백업 | `docker exec exec-db sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" gtx_excavation' > backup.sql` |
| 중지 / 삭제 | `docker compose down` (데이터 유지) · `docker compose down -v` (**데이터까지 삭제**) |

`SEED_SITE_*` 값을 넣으면 첫 실행 때 예시 현장(원본 엑셀 데이터)과 현장 관리자 계정을 만듭니다.

### 도커 없이 실행

```bash
npm ci
DB_HOST=127.0.0.1 DB_USER=gtx_app DB_PASSWORD=... SESSION_SECRET=... ADMIN_PASSWORD=... node server.js
```

## 버전

| 버전 | 브랜치 / 태그 | 이미지 |
|---|---|---|
| 1.1.1 | `1.1` / `v1.1.1` | `ghcr.io/angelcom11/exec:1.1`, `:1.1.1`, `:latest` (amd64·arm64) — 관리 화면 카드(공사명 ✏️ 수정·현장 펼치기·사용자 수정 창), ⚙️ 공종 설정 바로가기, 공종 목록에서 고르기, 화면 폭 맞춤, 사이클 타임 📝 입력상자 |
| 1.1.0 | `v1.1.0` | `ghcr.io/angelcom11/exec:1.1.0` — 🏢 공사명 → 🏗️ 현장 → 공종 3단계(기존 현장 이름 자동 분리), 공사 관리자 역할(같은 공사의 모든 현장 관리), 사용자 추가: 공사 → 현장·공사 관리자 → 역할, 직원 등록: 공사명 → 현장명, 통합 현황 공사명별 묶음 |
| 1.0.5 | `1.0` / `v1.0.5` | `ghcr.io/angelcom11/exec:1.0`, `:1.0.5` — 📝 작업내용 입력 개편(오늘 하루치가 첫 화면, 📋 전체 작업내용 창: 입력된 날만 보기 전용·✏️ 수정), 관리 기간 시작·일수를 설정 · 백업으로·관리도 제목 연월 자동(기간 가운데 달), 📊 굴착관리도 ◀ 전월·당월·다음월 ▶·엑셀 당월분/연도별/전체(월별 시트), ⏱️ 사이클 타임 엑셀 당일분/전월분/전체분·CSV 내보내기/불러오기·방향키 이동·여러 칸 붙여넣기, 상단 메뉴 고정·PC 화면 맞춤(스크롤 없이 한 화면), 텔레그램 받는 사람 폰 카드 |
| 1.0.4 | `v1.0.4` | `ghcr.io/angelcom11/exec:1.0.4` — 👷 로그인 화면 직원 등록·관리자 승인, 🔔 텔레그램 알림(여러 사람·그룹), 관리자 첫 화면 = 통합 현황(승인 대기 알림), 승인 시 현장 직원 자동 추가, ⛏️ 전단면(단위수량·작업내용 입력·관리도·통합 현황·CSV·엑셀), 메뉴 이름 정리(현장관리·작업내용 입력·공사명·굴진방향·공종), 당일 입력 창·사이클 타임 툴바 폰 정렬, 사이클 타임 💥 발파 스티커·🙈 시작·종료시간 숨기기 |
| 1.0.3 | `v1.0.3` | `ghcr.io/angelcom11/exec:1.0.3` — ⏱️ 사이클 타임 탭(방향·날짜별 1~4회 시간표, 1분 단위 막대, 엑셀 내보내기, 현장별 작업 항목), 📝 당일 데이터 입력 창, 👷 현장 직원 목록(CSV·JSON 백업), 엑셀 테두리 누락 수정, 버튼 배치 정리 |
| 1.0.2 | `v1.0.2` | `ghcr.io/angelcom11/exec:1.0.2` — 일일 입력 CSV 내보내기/불러오기(중복 날짜 합산), 방향 3·4 추가, 시점방향 STA 감소 계산, 전월까지=총누계 기준, 전체 데이터를 관리 페이지로 이동, 사용법 갱신, 굴착관리도 엑셀(.xlsx) 내보내기 — 화면과 같은 선·색·병합 |
| 1.0.1 | `v1.0.1` | `ghcr.io/angelcom11/exec:1.0.1` — 대비(%) 색 표시, 단위수량 CSV 내보내기/불러오기, 날짜 정렬, 모바일 카드 보기·화면 정렬 |
| 1.0.0 | `v1.0.0` | `ghcr.io/angelcom11/exec:1.0.0` — 첫 배포 |

## 보안

- 비밀번호 bcrypt 저장, 로그인 시 세션 재발급, httpOnly·SameSite 쿠키
- 상태 변경 API는 `X-Requested-With: fetch` 헤더 필수 (CSRF 방어)
- 같은 IP·아이디 15분에 10회 실패 시 로그인 잠금
- 임시 비밀번호는 한 번만 표시, 첫 로그인 때 변경 강제
- 직원 등록 계정은 관리자 승인 전에는 어떤 기능도 못 씀. 같은 IP 1시간 5건·승인 대기 200건 한도
- 텔레그램 봇 토큰은 서버 DB에만 저장, 화면에는 끝 4자리만 표시, JSON 백업에 포함 안 됨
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
