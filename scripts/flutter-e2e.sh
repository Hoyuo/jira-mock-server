#!/usr/bin/env bash
# Flutter 앱 저장소의 루트에서 그대로 실행한다. 복사하거나 고치지 않는다.
#
#   PLATFORM=android DEVICE=emulator-5554 tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104
#
# 하는 일: 빈 포트로 server.py 를 띄움 → 배너에서 포트를 읽음 → jira-mock-server 인지 확인
#   → (Android) adb reverse → flutter test --dart-define=MOCK_BASE_URL=... → 서버 종료·정리.
# bash 3.2(macOS 기본)에서도 돈다.

set -euo pipefail
# CDPATH 가 export 되어 있으면 상대 경로 cd 가 다른 폴더로 가고 그 경로를 stdout 에 찍는다.
unset CDPATH

usage() {
  cat <<'EOF'
사용: PLATFORM=android|ios|macos [DEVICE=<id>] <이 스크립트> [integration_test 경로] [flutter test 인자...]

앱 루트(pubspec.yaml 이 있는 곳)에서 실행한다. 경로를 빼면 integration_test 전체.

환경 변수
  PLATFORM        android | ios | macos (필수). Android 만 adb reverse 를 건다.
                  ios 는 시뮬레이터만 된다(실기기는 127.0.0.1 이 Mac 이 아니다).
  DEVICE          flutter test -d 로 넘긴다. Android 면 adb -s 에도 쓴다.
  MOCKS_DIR       목 폴더. 기본 <앱>/e2e/mocks. 없으면 실패한다.
  FLUTTER         flutter 를 부르는 명령. 기본은 PATH 의 flutter, 없으면 fvm flutter.
                  여러 단어면 공백으로 나눈다(예: "fvm flutter"). 경로에 공백이 있으면 안 된다.
  PYTHON          기본 python3.
  TICKET_HEADER   서버 티켓 헤더를 바꿀 때. 앱에도 --dart-define=MOCK_TICKET_HEADER 로 넘긴다.
  E2E_STRICT_LOG  1 이면 서버 로그에 목 없이 {} 를 준 요청이 있을 때 종료 코드 3.
  E2E_LOG_OUT     서버 로그를 남길 곳. 기본 <앱>/build/mock-server.log.

종료 코드: flutter test 의 코드, 설정 오류는 2, 엄격 모드에서 빠진 목은 3.
EOF
}

die() { echo "flutter-e2e: $*" >&2; exit 2; }

case "${1:-}" in -h|--help) usage; exit 0;; esac

# ---------- 경로 ----------

# 이 스크립트의 실제 위치. 심볼릭 링크를 따라간다(오래된 macOS 에는 readlink -f 가 없다).
src="${BASH_SOURCE[0]}"
while [ -L "$src" ]; do
  link_dir="$(cd -P -- "$(dirname "$src")" && pwd)"
  src="$(readlink "$src")"
  case "$src" in /*) ;; *) src="$link_dir/$src";; esac
done
SCRIPT_DIR="$(cd -P -- "$(dirname "$src")" && pwd)"
SERVER_PY="$SCRIPT_DIR/../server.py"
[ -f "$SERVER_PY" ] || die "server.py 를 찾지 못함: $SERVER_PY"

APP_DIR="$(pwd -P)"
[ -f "$APP_DIR/pubspec.yaml" ] || die "pubspec.yaml 이 없음: $APP_DIR (앱 루트에서 실행한다)"

TARGET="${1:-integration_test}"
if [ $# -gt 0 ]; then shift; fi

# ---------- 설정 확인 ----------

case "${PLATFORM:-}" in
  android|ios|macos) ;;
  *) usage >&2; die "PLATFORM=android|ios|macos 가 필요함 (지금: '${PLATFORM:-}'). Android 만 주소가 달라서 꼭 정한다";;
esac

MOCKS_DIR="${MOCKS_DIR:-$APP_DIR/e2e/mocks}"
# 서버는 없는 폴더로도 조용히 뜨고 모든 요청에 {} 를 준다. 여기서 막는다.
[ -d "$MOCKS_DIR" ] || die "목 폴더가 없음: $MOCKS_DIR (MOCKS_DIR 로 바꿀 수 있다)"

if [ -z "${FLUTTER:-}" ]; then
  if command -v flutter >/dev/null 2>&1; then
    FLUTTER=flutter
  elif command -v fvm >/dev/null 2>&1; then
    FLUTTER="fvm flutter"
  else
    die "flutter 를 찾지 못함. PATH 에 넣거나 FLUTTER=<flutter 경로> 로 준다"
  fi
fi
read -r -a FLUTTER_CMD <<<"$FLUTTER"
[ "${#FLUTTER_CMD[@]}" -gt 0 ] || die "FLUTTER 가 비어 있음"
command -v "${FLUTTER_CMD[0]}" >/dev/null 2>&1 || die "FLUTTER 명령을 찾지 못함: ${FLUTTER_CMD[0]}"

PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null 2>&1 || die "$PYTHON 이 없음 (PYTHON 으로 바꿀 수 있다)"
command -v curl >/dev/null 2>&1 || die "curl 이 없음"
if [ "$PLATFORM" = android ]; then
  command -v adb >/dev/null 2>&1 || die "adb 가 없음 (Android SDK platform-tools 를 PATH 에)"
fi

E2E_LOG_OUT="${E2E_LOG_OUT:-$APP_DIR/build/mock-server.log}"

adb_cmd() {
  if [ -n "${DEVICE:-}" ]; then adb -s "$DEVICE" "$@"; else adb "$@"; fi
}

# ---------- 정리 ----------

LOG="$(mktemp "${TMPDIR:-/tmp}/mock-server.XXXXXX")"
SERVER_PID=""
PORT=""
REVERSED=""

# EXIT 에서 한 번만 돈다. INT·TERM 은 exit 로 바꿔 여기로 오게 한다.
cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  if [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  # 이번에 건 규칙만 지운다. 개발자가 직접 건 adb reverse 는 그대로 둔다.
  if [ -n "$REVERSED" ]; then
    adb_cmd reverse --remove "tcp:$PORT" >/dev/null 2>&1 || true
  fi
  if mkdir -p "$(dirname "$E2E_LOG_OUT")" 2>/dev/null && cp "$LOG" "$E2E_LOG_OUT" 2>/dev/null; then
    echo "flutter-e2e: 서버 로그 $E2E_LOG_OUT" >&2
  else
    echo "flutter-e2e: 서버 로그를 $E2E_LOG_OUT 에 남기지 못함" >&2
  fi
  rm -f "$LOG"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ---------- 서버 ----------

# stdout 은 파일로 받는다. 파일이면 파이썬이 출력을 모아 두므로 PYTHONUNBUFFERED 로
# 배너와 요청 로그가 바로 파일에 써지게 한다(배너를 기다리는 아래 루프, 빠진 목 검사가 이것에 기댄다).
PORT=0 MOCKS_DIR="$MOCKS_DIR" PYTHONUNBUFFERED=1 "$PYTHON" "$SERVER_PY" >"$LOG" 2>&1 &
SERVER_PID=$!

# 배너 첫 줄은 server.py 의 main() 이 찍는 "mock-server: http://localhost:<포트>".
for _ in $(seq 100); do
  PORT="$(sed -n 's#^mock-server: http://localhost:\([0-9][0-9]*\)$#\1#p' "$LOG")"
  [ -n "$PORT" ] && break
  kill -0 "$SERVER_PID" 2>/dev/null || break
  sleep 0.1
done
if [ -z "$PORT" ]; then
  echo "flutter-e2e: 서버가 10초 안에 뜨지 않음. 서버 출력:" >&2
  cat "$LOG" >&2
  exit 2
fi

# 방금 띄운 루프백 서버에 바로 묻는다. http_proxy 같은 프록시 설정과 ~/.curlrc(-q, 맨 앞이어야 한다)는 무시한다.
headers="$(curl -q --noproxy '*' -sS --max-time 5 -D - -o /dev/null "http://127.0.0.1:$PORT/_mock/routes" 2>&1 || true)"
case "$(printf '%s' "$headers" | tr 'A-Z' 'a-z')" in
  *"server: jira-mock-server"*) ;;
  *)
    echo "flutter-e2e: 127.0.0.1:$PORT 이 jira-mock-server 로 답하지 않음:" >&2
    printf '%s\n' "$headers" >&2
    cat "$LOG" >&2
    exit 2
    ;;
esac

if [ "$PLATFORM" = android ]; then
  # 기기 쪽도 같은 포트를 쓴다. 기기 3000 은 개발자가 따로 걸어 둔 규칙일 수 있어 건드리지 않는다.
  adb_cmd reverse "tcp:$PORT" "tcp:$PORT" >/dev/null || die "adb reverse tcp:$PORT 실패 (DEVICE=${DEVICE:-없음})"
  REVERSED=1
fi
# Android(adb reverse), iOS 시뮬레이터, macOS 데스크톱 모두 기기에서 같은 주소다.
BASE="http://127.0.0.1:$PORT"

echo "flutter-e2e: 목 서버 $BASE (mocks: $MOCKS_DIR)" >&2

# ---------- 테스트 ----------

if [ -n "${TICKET_HEADER:-}" ]; then
  set -- "--dart-define=MOCK_TICKET_HEADER=$TICKET_HEADER" "$@"
fi
if [ -n "${DEVICE:-}" ]; then
  set -- -d "$DEVICE" "$@"
fi

set +e
"${FLUTTER_CMD[@]}" test "$TARGET" "--dart-define=MOCK_BASE_URL=$BASE" "$@"
STATUS=$?
set -e

# 두 번째 그물: Dio 를 거치지 않은 요청(이미지, 다른 HTTP 클라이언트)의 빠진 목.
# 서버 _handle 이 목 파일이 없을 때 남기는 줄이다. 테스트의 allowMissing 은 여기서 모르므로
# 기본은 경고만 하고, E2E_STRICT_LOG=1 일 때만 실패로 본다.
if grep -F -- '-> (없음, {})' "$LOG" >&2; then
  echo "flutter-e2e: 경고: 목 파일 없이 {} 를 받은 요청이 있음 (위 줄)" >&2
  if [ "${E2E_STRICT_LOG:-0}" = 1 ] && [ "$STATUS" -eq 0 ]; then STATUS=3; fi
fi
exit "$STATUS"
