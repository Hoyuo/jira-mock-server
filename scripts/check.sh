#!/usr/bin/env bash
# 태그를 달기 전에 돌리는 검사 모음. CI 는 없고, 이 스크립트를 손으로 돌린다.
#
#   scripts/check.sh            # 전부
#   scripts/check.sh --quick    # Flutter 패키지와 Bruno 를 뺀다
#
# 어디서 불러도 저장소 루트로 옮겨 가서 돈다. bash 3.2(macOS 기본)에서도 돈다.
# 포트는 늘 빈 포트(PORT=0)를 쓰고, 끝나면 띄운 서버와 임시 폴더를 지운다.

set -uo pipefail
# CDPATH 가 export 되어 있으면 상대 경로 cd 가 다른 폴더로 가고 그 경로를 stdout 에 찍는다.
unset CDPATH
# 셸에 export 된 서버 설정이 단계의 결과를 바꾸지 않게 모두 지운다(없으면 기본값). PORT 는 서버를 띄우는 곳마다 직접 준다.
unset MOCK_HOST MOCKS_DIR TICKET_HEADER SOCKET_TIMEOUT MAX_BODY_BYTES ADMIN_ORIGINS STRICT DEFAULT_TICKET E2E_STRICT_LOG

# npx 로 bru 를 받을 때의 버전. 이 버전과 4.2.1 로 컬렉션을 돌려 봤다.
BRU_NPX_VERSION=4.4.0

usage() {
  cat <<EOF
사용: scripts/check.sh [--quick]

태그를 달기 전에 저장소 루트에서 아래를 차례로 돌린다. 하나가 실패해도 나머지를 돌리고 끝에 표로 모은다.

  1. 서버 테스트          python3 -B -m unittest
  2. 샘플 목 검사         python3 -B server.py --check mocks (저장소의 mocks/ 를 서버 규칙으로 검사)
  3. mock_server_client   dart pub get, dart analyze --fatal-infos, dart format 검사, dart test
  4. mock_server_flutter  flutter pub get, flutter analyze --fatal-infos, dart format 검사, flutter test
  5. Bruno 계약           빈 포트로 server.py 를 띄우고 bruno/ 컬렉션을 두 번 돌린다(같은 서버에서)
  6. 문서 링크            README.md 와 docs/ 아래 .md 의 상대 링크와 앵커 (scripts/check_links.py)
  7. 셸 문법              scripts/*.sh 에 bash -n
  8. shellcheck           scripts/*.sh 에 shellcheck -S warning

옵션
  --quick     4번과 5번을 건너뛴다.
  -h, --help  이 도움말.

환경 변수
  PYTHON        기본 python3. 여러 단어 명령도 된다(예: "uv run --python 3.8 python").
                그 명령이 가리키는 인터프리터 경로를 찾아 모든 단계에 쓴다(3번의 dart test 가 띄우는 서버도).
  DART          dart 를 부르는 명령. 기본은 PATH 의 dart, 없으면 fvm dart.
  FLUTTER       flutter 를 부르는 명령. 기본은 PATH 의 flutter, 없으면 fvm flutter.
  BRU           bru(Bruno CLI)를 부르는 명령. 기본은 PATH 의 bru.
                여러 단어면 공백으로 나눈다(예: "fvm dart"). 경로에 공백이 있으면 안 된다.
  CHECK_BRU_NPX 1 이면 bru 가 없을 때 npx -y -p @usebruno/cli@$BRU_NPX_VERSION bru 로 받아 쓴다.
  CHECK_STRICT  1 이면 도구가 없어 건너뛴 단계도 실패로 친다. --quick 으로 뺀 단계는 치지 않는다.

도구가 없으면 그 단계는 건너뛴다(건너뜀). DART·FLUTTER·BRU 를 줬는데 그 명령이 없으면 실패다.
bru 설치: npm i -g @usebruno/cli

종료 코드: 실패한 단계가 없으면 0, 있으면 1(CHECK_STRICT=1 이면 건너뛴 단계도). 인자 오류는 2.
EOF
}

QUICK=0
for arg in "$@"; do
  case "$arg" in
    --quick) QUICK=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "check: 모르는 인자: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

ROOT="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2

PYTHON="${PYTHON:-python3}"
read -r -a PY_CMD <<<"$PYTHON"
# dart test 와 flutter-e2e.sh 는 PYTHON 을 실행 파일 하나로 부른다. 여러 단어 명령이어도 되게, 그 명령이 가리키는
# 인터프리터의 경로로 바꿔 export 한다. 찾지 못하면(명령이 없으면) 그대로 두고 1번 단계가 실패로 알린다.
if PY_EXE="$("${PY_CMD[@]}" -c 'import sys; print(sys.executable)' 2>/dev/null)" && [ -n "$PY_EXE" ]; then
  PY_CMD=("$PY_EXE")
  PYTHON="$PY_EXE"
fi
export PYTHON
echo "python: $PYTHON ($("${PY_CMD[@]}" -V 2>&1))"

# ---------- 정리 ----------

TMP_DIR=""
SERVER_PID=""

stop_server() {
  if [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
    SERVER_PID=""
  fi
}

cleanup() {
  stop_server
  if [ -n "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
    TMP_DIR=""
  fi
}
trap cleanup EXIT
trap 'cleanup; trap - INT; kill -INT $$' INT
trap 'cleanup; exit 143' TERM

# ---------- 도움 함수 ----------

# 단계 함수의 반환값: 0 통과, 1 실패, 3 건너뜀(SKIP_WHY 에 이유).
SKIP_WHY=""
skip() { SKIP_WHY="$1"; return 3; }

# 명령을 보여 주고 돌린다. $1 은 돌릴 폴더(저장소 루트 기준), 나머지는 명령.
run_in() {
  local dir="$1"
  shift
  if [ "$dir" = . ]; then echo "\$ $*"; else echo "\$ (cd $dir && $*)"; fi
  (cd "$dir" && "$@")
}

# 명령 하나를 찾는다. find_cmd <환경 변수 값> <PATH 에서 찾을 이름> <대신 쓸 명령(빈 문자열이면 없음)>
# 찾으면 FOUND 에 명령 문자열을 넣고 0, 없으면 1. 환경 변수를 줬는데 명령이 없으면 2.
FOUND=""
find_cmd() {
  local given="$1" name="$2" fallback="$3" first
  FOUND=""
  if [ -n "$given" ]; then
    first="${given%% *}"
    command -v "$first" >/dev/null 2>&1 || return 2
    FOUND="$given"
    return 0
  fi
  if command -v "$name" >/dev/null 2>&1; then
    FOUND="$name"
    return 0
  fi
  if [ -n "$fallback" ] && command -v "${fallback%% *}" >/dev/null 2>&1; then
    FOUND="$fallback"
    return 0
  fi
  return 1
}

# DART_CMD 를 채운다. 반환값은 단계 함수와 같다.
resolve_dart() {
  find_cmd "${DART:-}" dart "fvm dart"
  case $? in
    0) read -r -a DART_CMD <<<"$FOUND"; return 0 ;;
    2) echo "DART 명령을 찾지 못함: ${DART}" >&2; return 1 ;;
    *) skip "dart 가 없음. PATH 에 넣거나 DART=<dart 경로>, 또는 fvm 을 설치한다" ;;
  esac
}

resolve_flutter() {
  find_cmd "${FLUTTER:-}" flutter "fvm flutter"
  case $? in
    0) read -r -a FLUTTER_CMD <<<"$FOUND"; return 0 ;;
    2) echo "FLUTTER 명령을 찾지 못함: ${FLUTTER}" >&2; return 1 ;;
    *) skip "flutter 가 없음. PATH 에 넣거나 FLUTTER=<flutter 경로>, 또는 fvm 을 설치한다" ;;
  esac
}

resolve_bru() {
  local npx=""
  if [ "${CHECK_BRU_NPX:-}" = 1 ]; then
    npx="npx -y -p @usebruno/cli@$BRU_NPX_VERSION bru"
  fi
  find_cmd "${BRU:-}" bru "$npx"
  case $? in
    0) read -r -a BRU_CMD <<<"$FOUND"; return 0 ;;
    2) echo "BRU 명령을 찾지 못함: ${BRU}" >&2; return 1 ;;
    *) skip "bru 가 없음. npm i -g @usebruno/cli 로 설치하거나 CHECK_BRU_NPX=1 로 npx 를 쓴다(npx -y -p @usebruno/cli@$BRU_NPX_VERSION bru)" ;;
  esac
}

# ---------- 단계 ----------

step_server() {
  run_in . "${PY_CMD[@]}" -B -m unittest
}

# 경로를 직접 준다. 환경 변수 MOCKS_DIR 이 있어도 저장소의 mocks/ 를 본다.
step_mocks() {
  run_in . "${PY_CMD[@]}" -B server.py --check mocks
}

step_client() {
  resolve_dart || return $?
  local d=packages/mock_server_client
  run_in "$d" "${DART_CMD[@]}" pub get || return 1
  run_in "$d" "${DART_CMD[@]}" analyze --fatal-infos || return 1
  run_in "$d" "${DART_CMD[@]}" format --output=none --set-exit-if-changed . || return 1
  run_in "$d" "${DART_CMD[@]}" test
}

step_flutter() {
  [ "$QUICK" = 1 ] && { skip "--quick"; return; }
  resolve_flutter || return $?
  # 포맷 검사는 dart 로 한다(flutter format 은 없어졌다).
  resolve_dart || return $?
  local d=packages/mock_server_flutter
  run_in "$d" "${FLUTTER_CMD[@]}" pub get || return 1
  run_in "$d" "${FLUTTER_CMD[@]}" analyze --fatal-infos || return 1
  run_in "$d" "${DART_CMD[@]}" format --output=none --set-exit-if-changed . || return 1
  run_in "$d" "${FLUTTER_CMD[@]}" test
}

# 서버 로그에서 기동 출력(첫 4줄)을 뺀 줄 수. 요청이 이 서버에 닿았는지 본다.
log_lines() {
  local n
  n=$(wc -l <"$1")
  echo $((n > 4 ? n - 4 : 0))
}

step_bruno() {
  [ "$QUICK" = 1 ] && { skip "--quick"; return; }
  resolve_bru || return $?

  local tmp_base="${TMPDIR:-/tmp}"
  TMP_DIR="$(mktemp -d "${tmp_base%/}/jira-mock-check.XXXXXX")" || return 1
  local log="$TMP_DIR/server.log" port="" i run before after

  # 설정은 기본값으로 띄운다(맨 위에서 설정 변수를 지웠다). 티켓 헤더는 컬렉션이 쓰는 X-Jira-Ticket 이다.
  # 바인딩은 루프백이다(bru 는 127.0.0.1 로 부른다).
  echo "\$ PORT=0 MOCK_HOST=127.0.0.1 MOCKS_DIR=$ROOT/mocks ${PY_CMD[*]} -B server.py"
  PORT=0 MOCK_HOST=127.0.0.1 MOCKS_DIR="$ROOT/mocks" "${PY_CMD[@]}" -B server.py >"$log" 2>&1 &
  SERVER_PID=$!
  for i in $(seq 1 50); do
    port="$(sed -n '1s/^mock-server: http:\/\/localhost:\([0-9][0-9]*\)$/\1/p' "$log")"
    [ -n "$port" ] && break
    kill -0 "$SERVER_PID" 2>/dev/null || break
    sleep 0.2
  done
  if [ -z "$port" ]; then
    echo "서버가 포트를 알리지 않음(10초 안에 첫 줄이 없거나 오류로 끝남). 서버 출력:" >&2
    cat "$log" >&2
    return 1
  fi
  if [ "$port" = 3000 ]; then
    echo "빈 포트를 달라고 했는데 3000 이 나옴. 멈춘다" >&2
    return 1
  fi
  echo "서버: http://127.0.0.1:$port (pid $SERVER_PID)"
  echo "bru: ${BRU_CMD[*]} ($("${BRU_CMD[@]}" --version 2>/dev/null | head -1))"

  # 같은 서버에 두 번 돌린다. 4번 폴더가 맨 앞에서 ATT-104 를 초기화하므로 두 번째도 같아야 한다.
  for run in 1 2; do
    echo "--- ${run}회차"
    before="$(log_lines "$log")"
    run_in bruno "${BRU_CMD[@]}" run -r --noproxy --env-var "baseUrl=http://127.0.0.1:$port" || return 1
    after="$(log_lines "$log")"
    if [ "$after" -le "$before" ]; then
      echo "bru 가 이 서버에 요청을 보내지 않음(baseUrl 덮어쓰기가 먹지 않음)" >&2
      return 1
    fi
  done
}

step_links() {
  run_in . "${PY_CMD[@]}" -B scripts/check_links.py
}

step_bash_syntax() {
  local f rc=0
  for f in scripts/*.sh; do
    # 이 스크립트를 돌리는 bash 로 본다(/bin/bash 로 부르면 3.2).
    echo "\$ $BASH -n $f"
    "$BASH" -n "$f" || rc=1
  done
  return "$rc"
}

step_shellcheck() {
  command -v shellcheck >/dev/null 2>&1 || { skip "shellcheck 가 없음(brew install shellcheck)"; return; }
  run_in . shellcheck -S warning scripts/*.sh
}

# ---------- 실행 ----------

STEP_FUNCS=(step_server step_mocks step_client step_flutter step_bruno step_links step_bash_syntax step_shellcheck)
STEP_NAMES=("서버 테스트" "샘플 목 검사" "mock_server_client" "mock_server_flutter" "Bruno 계약" "문서 링크" "셸 문법" "shellcheck")
RESULTS=()
TIMES=()
NOTES=()
FAILED=0

total=${#STEP_FUNCS[@]}
i=0
while [ "$i" -lt "$total" ]; do
  name="${STEP_NAMES[$i]}"
  echo
  echo "==> [$((i + 1))/$total] $name"
  SKIP_WHY=""
  start=$SECONDS
  "${STEP_FUNCS[$i]}"
  rc=$?
  # 단계가 중간에 멈춰도 서버와 임시 폴더는 여기서 치운다.
  cleanup
  elapsed=$((SECONDS - start))
  note=""
  # 표에서 칸이 맞도록 화면 폭 6칸으로 맞춘다.
  if [ "$rc" = 0 ]; then
    result="통과  "
  elif [ "$rc" = 3 ]; then
    result="건너뜀"
    note="$SKIP_WHY"
    echo "건너뜀: $SKIP_WHY"
    if [ "${CHECK_STRICT:-}" = 1 ] && [ "$SKIP_WHY" != "--quick" ]; then
      FAILED=1
      note="$note (CHECK_STRICT=1 이라 실패로 침)"
    fi
  else
    result="실패  "
    FAILED=1
  fi
  RESULTS[i]="$result"
  TIMES[i]="${elapsed}s"
  NOTES[i]="$note"
  i=$((i + 1))
done

echo
echo "==> 요약"
# 한글은 printf 폭 맞추기가 바이트 기준이라 어긋난다. 길이가 고정인 칸을 앞에 두고 이름을 뒤에 둔다.
echo "  시간  결과    단계"
i=0
while [ "$i" -lt "$total" ]; do
  line="$(printf '%6s  %s  %s' "${TIMES[$i]}" "${RESULTS[$i]}" "${STEP_NAMES[$i]}")"
  [ -n "${NOTES[$i]}" ] && line="$line — ${NOTES[$i]}"
  echo "$line"
  i=$((i + 1))
done

if [ "$FAILED" = 0 ]; then
  echo "check: 모두 통과"
  exit 0
fi
echo "check: 실패한 단계가 있음" >&2
exit 1
