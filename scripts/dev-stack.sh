#!/usr/bin/env bash
# The whole app on one machine with made-up data: Postgres, MinIO, the API and
# the built web app behind one HTTPS origin. No Docker, no secrets, no access
# to the live server. Runs on a Linux cloud container and on a macOS runner.
#
#   scripts/dev-stack.sh up       install what is missing, start, seed, print the URL
#   scripts/dev-stack.sh login    print a link that signs a browser in as the made-up moderator
#   scripts/dev-stack.sh test     run the backend tests against it (args go to pytest)
#   scripts/dev-stack.sh down     stop what `up` started
#   scripts/dev-stack.sh reset    stop, and delete the made-up database and photos
#
# See docs/cloud-development.md.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# Fixed, not configurable: `reset` deletes inside it.
STATE=/tmp/indiedex-dev
PG_PORT=5433 S3_PORT=9010 API_PORT=8400 PORT=8443
ORIGIN="https://localhost:$PORT"
# Same commit CI builds; public MinIO images are no longer available.
MINIO_COMMIT=9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a
PGVECTOR_VERSION=0.8.6   # Ubuntu's own package is too old for halfvec

mkdir -p /tmp/indiedex-dev/bin /tmp/indiedex-dev/log /tmp/indiedex-dev/pgvector-src

export DATABASE_URL="postgresql://postgres@127.0.0.1:$PG_PORT/indiedex_dev"
export DATABASE_URL_SYNC="postgresql+psycopg://postgres@127.0.0.1:$PG_PORT/indiedex_dev"
export TEST_DATABASE_URL="postgresql://postgres@127.0.0.1:$PG_PORT/indiedex_test"
export TEST_DATABASE_URL_SYNC="postgresql+psycopg://postgres@127.0.0.1:$PG_PORT/indiedex_test"
export S3_ENDPOINT="http://127.0.0.1:$S3_PORT"

say() { printf '==> %s\n' "$*"; }
fail() { echo "$1" >&2; tail -30 "$STATE/log/$2.log" >&2; exit 1; }

pg_bin() {
  if [ "$(uname)" = Darwin ]; then echo "$(brew --prefix postgresql@17)/bin"
  else echo /usr/lib/postgresql/16/bin; fi
}

# Postgres refuses to run as root, which is what a cloud container is.
as_pg() { if [ "$(id -u)" = 0 ]; then su postgres -s /bin/bash -c "$(printf '%q ' "$@")"; else "$@"; fi; }

install_postgres() {
  if [ "$(uname)" = Darwin ]; then
    brew list postgresql@17 postgis pgvector >/dev/null 2>&1 && return
    say "installing Postgres 17, PostGIS and pgvector"
    HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK=1 \
      brew install --quiet postgresql@17 postgis pgvector
    return
  fi
  local ext=/usr/share/postgresql/16/extension sudo=""
  [ "$(id -u)" = 0 ] || sudo=sudo
  if [ ! -f "$ext/postgis.control" ] || [ ! -x "$(pg_bin)/initdb" ]; then
    say "installing Postgres 16 and PostGIS"
    { $sudo apt-get update -qq && $sudo apt-get install -y -qq --no-install-recommends \
        postgresql-16 postgresql-16-postgis-3 postgresql-16-postgis-3-scripts; } \
      >"$STATE/log/apt.log" 2>&1 || fail "could not install Postgres" apt
  fi
  if ! grep -qs "default_version = '$PGVECTOR_VERSION'" "$ext/vector.control"; then
    say "building pgvector $PGVECTOR_VERSION"
    $sudo apt-get install -y -qq --no-install-recommends postgresql-server-dev-16 make gcc \
      >"$STATE/log/apt.log" 2>&1 || fail "could not install the Postgres headers" apt
    curl -fsSL "https://codeload.github.com/pgvector/pgvector/tar.gz/refs/tags/v$PGVECTOR_VERSION" |
      tar xz -C "$STATE/pgvector-src" --strip-components=1
    { make -C "$STATE/pgvector-src" -j4 OPTFLAGS="" PG_CONFIG="$(pg_bin)/pg_config" &&
      $sudo make -C "$STATE/pgvector-src" install PG_CONFIG="$(pg_bin)/pg_config"; } \
      >"$STATE/log/pgvector.log" 2>&1 || fail "could not build pgvector" pgvector
  fi
}

running() { [ -s "$STATE/$1.pid" ] && kill -0 "$(cat "$STATE/$1.pid")" 2>/dev/null; }

start() { # name, command...
  local name="$1"; shift
  if running "$name"; then return; fi
  nohup "$@" >"$STATE/log/$name.log" 2>&1 </dev/null &
  echo $! >"$STATE/$name.pid"
}

stop() {
  if running "$1"; then
    local pid; pid="$(cat "$STATE/$1.pid")"
    kill "$pid"
    for _ in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
  fi
  : >"$STATE/$1.pid"
}

wait_for() { # name, url
  for _ in $(seq 1 60); do
    if curl -fsk -o /dev/null --noproxy localhost,127.0.0.1 "$2"; then return; fi
    running "$1" || break
    sleep 0.5
  done
  fail "$1 did not start:" "$1"
}

start_postgres() {
  local bin; bin="$(pg_bin)"
  if [ ! -d "$STATE/pg" ]; then
    mkdir "$STATE/pg"; touch "$STATE/log/postgres.log"
    if [ "$(id -u)" = 0 ]; then chown postgres "$STATE/pg" "$STATE/log/postgres.log"; fi
    as_pg "$bin/initdb" -D "$STATE/pg" -U postgres -A trust -E UTF8 --locale=C >/dev/null
  fi
  as_pg "$bin/pg_ctl" -D "$STATE/pg" status >/dev/null ||
    as_pg "$bin/pg_ctl" -w -D "$STATE/pg" -l "$STATE/log/postgres.log" \
      -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=" start >/dev/null ||
    fail "Postgres did not start:" postgres
  local q=("$bin/psql" -h 127.0.0.1 -p "$PG_PORT" -U postgres -XAtq -v ON_ERROR_STOP=1)
  [ "$("${q[@]}" -c "SELECT 1 FROM pg_roles WHERE rolname='app_rw'")" ] || "${q[@]}" -c "CREATE ROLE app_rw NOLOGIN"
  [ "$("${q[@]}" -c "SELECT 1 FROM pg_database WHERE datname='indiedex_dev'")" ] || "${q[@]}" -c "CREATE DATABASE indiedex_dev"
}

start_minio() {
  if [ ! -x "$STATE/bin/minio" ]; then
    say "building MinIO (about a minute, first time only)"
    GOBIN="$STATE/bin" go install "github.com/minio/minio@$MINIO_COMMIT" >"$STATE/log/minio-build.log" 2>&1 ||
      fail "could not build MinIO" minio-build
  fi
  export MINIO_ROOT_USER=minio MINIO_ROOT_PASSWORD=minio123
  start minio "$STATE/bin/minio" server "$STATE/s3" --address "127.0.0.1:$S3_PORT"
  wait_for minio "http://127.0.0.1:$S3_PORT/minio/health/live"
}

make_cert() {
  if [ -f "$STATE/ca.crt" ]; then return; fi
  # A throwaway authority made on this machine. The simulator is told to trust
  # it; nothing else ever is.
  (
    cd /tmp/indiedex-dev
    printf '[v3]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' >leaf.cnf
    printf '[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\nCN=IndieDex dev\n[v3]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n' >ca.cnf
    openssl req -x509 -newkey rsa:2048 -nodes -days 365 -config ca.cnf -keyout ca.key -out ca.crt.tmp
    openssl req -newkey rsa:2048 -nodes -subj "/CN=localhost" -keyout dev.key -out dev.csr
    openssl x509 -req -in dev.csr -CA ca.crt.tmp -CAkey ca.key -CAcreateserial -days 365 -extfile leaf.cnf -extensions v3 -out dev.crt
    mv ca.crt.tmp ca.crt
  ) >"$STATE/log/openssl.log" 2>&1 || fail "could not make a certificate" openssl
}

up() {
  install_postgres
  say "starting Postgres"
  start_postgres
  start_minio
  make_cert
  say "installing the backend and building the web app"
  (cd "$ROOT/backend" && uv sync --frozen --quiet)
  [ -d "$ROOT/frontend/node_modules" ] || (cd "$ROOT/frontend" && npm ci --no-audit --no-fund --silent)
  # Always rebuilt: the API serves this folder, and a stale one hides your change.
  (cd "$ROOT/frontend" && npm run build) >"$STATE/log/web-build.log" 2>&1 || fail "the web build failed:" web-build
  (cd "$ROOT/backend" && ALEMBIC_DB_URL="$DATABASE_URL_SYNC" uv run alembic upgrade head) \
    >"$STATE/log/migrate.log" 2>&1 || fail "the migrations failed:" migrate
  (cd "$ROOT/backend" && uv run python scripts/seed_dev.py)
  # Restarted every time so it picks up backend changes.
  stop api
  # No place lookups: they would send made-up points to a public service.
  # No screening: without the model weights every upload would be held.
  export S3_PUBLIC_ENDPOINT="$ORIGIN" PUBLIC_BASE_URL="$ORIGIN" PLACE_LABELS_ENABLED=false \
    SCREENING_ENABLED=false EMAIL_SENDER=console JOIN_PASSCODE=dev-join
  cd "$ROOT/backend"
  start api .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT"
  wait_for api "http://127.0.0.1:$API_PORT/health"
  start proxy env API_PORT="$API_PORT" S3_PORT="$S3_PORT" PORT="$PORT" CERT_DIR="$STATE" node "$ROOT/scripts/dev-proxy.mjs"
  wait_for proxy "$ORIGIN/health"
  say "running at $ORIGIN (passcode dev-join, or scripts/dev-stack.sh login)"
}

down() {
  stop proxy; stop api; stop minio
  if [ -d "$STATE/pg" ]; then as_pg "$(pg_bin)/pg_ctl" -D "$STATE/pg" -m fast stop >/dev/null || true; fi
}

case "${1:-}" in
  up) up ;;
  login) cd "$ROOT/backend" && PUBLIC_BASE_URL="$ORIGIN" exec uv run python scripts/seed_dev.py --login ;;
  adopt) cd "$ROOT/backend" && exec uv run python scripts/seed_dev.py --adopt ;;  # used by the simulator run
  test)
    shift
    install_postgres; start_postgres; start_minio
    cd "$ROOT/backend" && S3_PUBLIC_ENDPOINT="" exec uv run pytest -q -rs -n auto "$@" ;;
  down) down ;;
  reset) down; rm -rf /tmp/indiedex-dev/pg /tmp/indiedex-dev/s3 ;;
  *) sed -n '2,12s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
