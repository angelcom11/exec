#!/bin/sh
# exec — GTX 굴착관리도 설치 스크립트
#   ./install.sh            : .env 가 없으면 무작위 비밀번호로 만들고 앱 + MySQL 실행
#   ./install.sh --build    : 이미지를 받지 않고 소스에서 직접 빌드
set -eu
cd "$(dirname "$0")"

command -v docker >/dev/null 2>&1 || { echo "❌ docker 가 필요합니다: https://docs.docker.com/engine/install/"; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "❌ docker compose 플러그인이 필요합니다."; exit 1; }

rand() { # $1 길이
  if command -v openssl >/dev/null 2>&1; then openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-"$1"
  else tr -dc 'A-Za-z0-9' </dev/urandom | head -c "$1"; fi
}

if [ ! -f .env ]; then
  [ -f .env.example ] || { echo "❌ .env.example 이 없습니다."; exit 1; }
  umask 077
  sed -e "s|^MYSQL_ROOT_PASSWORD=.*|MYSQL_ROOT_PASSWORD=$(rand 24)|" \
      -e "s|^DB_PASSWORD=.*|DB_PASSWORD=$(rand 24)|" \
      -e "s|^SESSION_SECRET=.*|SESSION_SECRET=$(rand 48)|" \
      -e "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=$(rand 12)|" \
      .env.example > .env
  chmod 600 .env
  echo "✅ .env 를 만들었습니다 (무작위 비밀번호, 권한 600)."
else
  echo "ℹ️  기존 .env 를 사용합니다."
fi

PORT=$(grep -E '^APP_PORT=' .env | cut -d= -f2); PORT=${PORT:-8095}

if [ "${1:-}" = "--build" ]; then
  docker compose up -d --build
else
  docker compose pull app 2>/dev/null || { echo "⚠️  이미지를 받지 못해 소스에서 빌드합니다."; docker compose build app; }
  docker compose pull tunnel-conv 2>/dev/null || { echo "⚠️  터널관리 도면 서비스 이미지를 받지 못해 소스에서 빌드합니다 (LibreDWG 컴파일, 몇 분 걸림)."; docker compose build tunnel-conv; }
  docker compose up -d
fi

printf "⏳ 서비스 시작을 기다리는 중"
i=0
until curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 90 ] && { echo; echo "❌ 시작되지 않았습니다. 로그: docker compose logs app"; exit 1; }
  printf "."; sleep 2
done
echo
echo "✅ 설치 완료: $(curl -fsS "http://127.0.0.1:$PORT/healthz")"
echo "   접속 주소 : http://<이 서버 주소>:$PORT"
echo "   관리자    : $(grep -E '^ADMIN_USERNAME=' .env | cut -d= -f2)  (비밀번호는 .env 의 ADMIN_PASSWORD, 첫 로그인 때 변경)"
