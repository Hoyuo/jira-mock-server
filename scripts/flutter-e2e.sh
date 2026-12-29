#!/usr/bin/env bash
# Flutter 앱 저장소의 루트에서 그대로 실행한다. 복사하거나 고치지 않는다.
#
#   PLATFORM=android DEVICE=emulator-5554 tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104
#   PLATFORM=web CHROMEDRIVER=<chromedriver 경로> tool/mock-server/scripts/flutter-e2e.sh
#
# 하는 일: 기기 확인 → 빈 포트로 server.py 를 띄움 → 배너에서 포트를 읽음 → jira-mock-server 인지 확인
#   → (Android) adb reverse → flutter test(웹은 flutter drive) --dart-define=MOCK_BASE_URL=... → 정리.
# macOS·웹에서 테스트 파일을 하나로 묶는 진입 파일과 웹 드라이버 파일은 이 스크립트가 만들고 끝나면 지운다.
# bash 3.2(macOS 기본)에서도 돈다.

set -euo pipefail
# CDPATH 가 export 되어 있으면 상대 경로 cd 가 다른 폴더로 가고 그 경로를 stdout 에 찍는다.
unset CDPATH

usage() {
  cat <<'EOF'
사용: PLATFORM=android|ios|macos|web [DEVICE=<id>] <이 스크립트> [integration_test 경로] [flutter 인자...]

앱 루트(pubspec.yaml 이 있는 곳)에서 실행한다. 경로를 빼면 integration_test 전체.
경로 뒤의 인자는 flutter test 로 넘긴다(웹은 flutter drive).

환경 변수
  PLATFORM        android | ios | macos | web (필수). Android 만 adb reverse 를 건다.
  DEVICE          flutter -d 로 넘기는 기기. 빌드 전에 있는지 확인하고, 없으면 종료 코드 2.
                  android  adb devices 의 serial. 빼면 연결된 기기가 하나일 때 그것을 쓴다.
                  ios      켜진(Booted) 시뮬레이터의 UDID 나 이름. 빼면 켜진 시뮬레이터가 하나일 때 그것.
                           실기기는 안 된다(127.0.0.1 이 Mac 이 아니다).
                  macos    macos 만 된다. 빼도 macos.
                  web      web-server(기본) 또는 chrome. chrome 은 확인하지 않음(docs/flutter/web.md 에서는 멈췄다).
  MOCKS_DIR       목 폴더. 기본 <앱>/e2e/mocks. 없으면 실패한다.
  FLUTTER         flutter 를 부르는 명령. 기본은 PATH 의 flutter, 없으면 fvm flutter.
                  여러 단어면 공백으로 나눈다(예: "fvm flutter"). 경로에 공백이 있으면 안 된다.
  PYTHON          기본 python3.
  TICKET_HEADER   서버 티켓 헤더를 바꿀 때. 앱에도 --dart-define=MOCK_TICKET_HEADER 로 넘긴다.
  E2E_STRICT_LOG  1 이면 서버 로그에 목 파일이 없는 요청(200 {}, STRICT=1 이면 404)이 있을 때 종료 코드 3.
  E2E_LOG_OUT     서버 로그를 남길 곳. 기본 <앱>/build/mock-server.log.
  SOCKET_TIMEOUT, MAX_BODY_BYTES, ADMIN_ORIGINS, STRICT
                  서버 설정. 그대로 서버에 넘긴다(저장소 README 의 환경 변수 표).
                  STRICT=1 이면 목 없는 요청이 200 {} 대신 404 오류가 된다.
                  PORT 는 늘 0(빈 포트), MOCK_HOST 는 늘 0.0.0.0 으로 스크립트가 정한다.
                  DEFAULT_TICKET 은 늘 비운다. 티켓은 테스트마다 헤더로 붙인다.
  CHROMEDRIVER    (웹) chromedriver 경로. 빼면 PATH 의 chromedriver. 빈 포트로 띄우고 끝나면 끈다.
  WEB_HEADLESS    (웹) 0 이면 브라우저 창을 띄운다. 기본 1(headless).
  CHROME_EXECUTABLE (웹) chromedriver 버전을 맞춰 볼 Chrome 실행 파일. 빼면 흔한 설치 위치에서 찾는다.

여러 테스트 파일
  macos  폴더에 테스트 파일이 둘 이상이면 integration_test/.flutter_e2e_macos_<pid>.dart 에
         모두 묶어 한 번에 돌린다(macOS 는 파일마다 앱을 다시 띄우면 두 번째 파일부터 실패한다).
  web    늘 integration_test/.flutter_e2e_web_<pid>.dart 로 묶는다(flutter drive 는 파일 하나만 받는다).
         드라이버 파일은 build/flutter_e2e/driver_<pid>.dart 에 만든다.
  묶은 macOS 실행의 테스트 이름 앞에는 파일 경로(예: att_104/clock_out_test.dart)가 붙는다.
  웹의 실패 줄(Failure in method: ...)에는 붙지 않는다.
  만든 파일은 끝날 때 지운다. 남아 있으면 지워도 된다.

테스트가 실패하면 서버가 만든 오류 응답 줄(응답 파일 오류 500, STRICT=1 의 404, 관리 endpoint 오류, 400·403·405·413 등)을
끝에 몇 줄 보여 준다. 응답 파일이 정한 상태(5xx 포함)는 뺀다. 요약에 나온 줄은 빠진 목 경고에서 다시 찍지 않는다.

종료 코드: flutter test(웹은 flutter drive)의 코드, 설정 오류는 2, 엄격 모드에서 빠진 목은 3.
EOF
}

die() { echo "flutter-e2e: $*" >&2; exit 2; }
say() { echo "flutter-e2e: $*" >&2; }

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
  android|ios|macos|web) ;;
  *) usage >&2; die "PLATFORM=android|ios|macos|web 가 필요함 (지금: '${PLATFORM:-}'). Android 만 주소가 달라서 꼭 정한다";;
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

E2E_LOG_OUT="${E2E_LOG_OUT:-$APP_DIR/build/mock-server.log}"

adb_cmd() {
  if [ -n "${DEVICE:-}" ]; then adb -s "$DEVICE" "$@"; else adb "$@"; fi
}

# ---------- 기기 확인 (빌드 전에) ----------

# adb devices 의 기기 줄: "<serial><탭><상태>". 첫 줄(List of devices attached)과 빈 줄은 뺀다.
adb_lines() {
  adb devices 2>/dev/null | awk -F'\t' 'NF >= 2 { print $1 " (" $2 ")" }' || true
}

check_android_device() {
  command -v adb >/dev/null 2>&1 || die "adb 가 없음 (Android SDK platform-tools 를 PATH 에)"
  local lines ready count
  lines="$(adb_lines)"
  # 상태가 device 인 것만 쓸 수 있다. offline, unauthorized 는 뺀다.
  ready="$(printf '%s\n' "$lines" | sed -n 's/^\(.*\) (device)$/\1/p')"
  count="$(printf '%s\n' "$ready" | grep -c . || true)"
  if [ -n "${DEVICE:-}" ]; then
    # 파이프로 넘기지 않는다. grep -q 가 먼저 끝나면 pipefail 때문에 있는 기기를 없다고 볼 수 있다(SC2337)
    if grep -Fxq -- "$DEVICE" <<<"$ready"; then return 0; fi
    die "DEVICE=$DEVICE 가 adb devices 에 쓸 수 있는 상태(device)로 없음. 지금 목록:
${lines:-  (없음)}"
  fi
  if [ "$count" -eq 1 ]; then
    DEVICE="$ready"
    say "DEVICE 를 주지 않아 연결된 기기 하나를 씀: $DEVICE"
    return 0
  fi
  if [ "$count" -eq 0 ]; then
    die "adb 에 쓸 수 있는 기기가 없음. 에뮬레이터를 켜거나 기기를 연결한다. 지금 목록:
${lines:-  (없음)}"
  fi
  die "adb 에 기기가 ${count}개라 고르지 못함. DEVICE=<serial> 로 준다. 지금 목록:
$lines"
}

# iOS 시뮬레이터 목록. 한 줄에 "UDID|상태|이름". iOS 런타임 절만 본다(watchOS 등은 뺀다).
ios_sims() {
  xcrun simctl list devices 2>/dev/null \
    | awk '/^-- /{ ios = ($0 ~ /^-- iOS /); next } ios' \
    | sed -nE 's/^[[:space:]]+(.*) \(([0-9A-Fa-f-]{36})\) \(([^()]*)\)[[:space:]]*$/\2|\3|\1/p' || true
}

check_ios_device() {
  command -v xcrun >/dev/null 2>&1 || die "xcrun 이 없음 (Xcode 가 필요하다)"
  local all booted count match n
  all="$(ios_sims)"
  booted="$(printf '%s\n' "$all" | awk -F'|' '$2 == "Booted"')"
  count="$(printf '%s\n' "$booted" | grep -c . || true)"
  if [ -n "${DEVICE:-}" ]; then
    # UDID 는 대소문자를 가리지 않는다. 이름은 그대로 맞아야 한다.
    match="$(printf '%s\n' "$booted" | awk -F'|' -v d="$DEVICE" 'toupper($1) == toupper(d) || $3 == d')"
    n="$(printf '%s\n' "$match" | grep -c . || true)"
    if [ "$n" -eq 1 ]; then
      DEVICE="${match%%|*}"
      return 0
    fi
    [ "$n" -eq 0 ] || die "DEVICE=$DEVICE 이름의 켜진 시뮬레이터가 ${n}개. UDID 로 준다:
$(printf '%s\n' "$match" | awk -F'|' '{ print "  " $3 " " $1 }')"
    match="$(printf '%s\n' "$all" | awk -F'|' -v d="$DEVICE" 'toupper($1) == toupper(d) || $3 == d { print $1 " (" $2 ")"; exit }')"
    if [ -n "$match" ]; then
      die "DEVICE=$DEVICE 시뮬레이터가 켜져 있지 않음: $match. 켜고 기다린다: xcrun simctl bootstatus ${match%% *} -b"
    fi
    die "DEVICE=$DEVICE 는 iOS 시뮬레이터에 없음(실기기는 안 된다). 켜진 시뮬레이터:
$(printf '%s\n' "$booted" | awk -F'|' 'NF { print "  " $3 " " $1; n++ } END { if (!n) print "  (없음)" }')"
  fi
  if [ "$count" -eq 1 ]; then
    DEVICE="${booted%%|*}"
    say "DEVICE 를 주지 않아 켜진 시뮬레이터 하나를 씀: $DEVICE"
    return 0
  fi
  if [ "$count" -eq 0 ]; then
    die "켜진 iOS 시뮬레이터가 없음. xcrun simctl list devices available 에서 고르고 xcrun simctl bootstatus <UDID> -b 로 켠다"
  fi
  die "켜진 iOS 시뮬레이터가 ${count}개라 고르지 못함. DEVICE=<UDID> 로 준다:
$(printf '%s\n' "$booted" | awk -F'|' '{ print "  " $3 " " $1 }')"
}

case "$PLATFORM" in
  android) check_android_device;;
  ios) check_ios_device;;
  macos)
    [ "$(uname -s)" = Darwin ] || die "PLATFORM=macos 는 macOS 에서만 돈다"
    DEVICE="${DEVICE:-macos}"
    [ "$DEVICE" = macos ] || die "PLATFORM=macos 의 DEVICE 는 macos 만 된다 (지금: $DEVICE)"
    ;;
  web)
    DEVICE="${DEVICE:-web-server}"
    case "$DEVICE" in
      web-server|chrome) ;;
      *) die "PLATFORM=web 의 DEVICE 는 web-server 또는 chrome 만 된다 (지금: $DEVICE)";;
    esac
    ;;
esac

# ---------- 웹: chromedriver ----------

# 줄에서 처음 나오는 a.b.c.d 꼴 버전
first_version() { grep -Eo '[0-9]+(\.[0-9]+)+' | head -n 1 || true; }

find_chrome() {
  local c
  for c in "${CHROME_EXECUTABLE:-}" \
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
           google-chrome google-chrome-stable chromium chromium-browser; do
    [ -n "$c" ] || continue
    case "$c" in
      /*) [ -x "$c" ] && { printf '%s\n' "$c"; return 0; } ;;
      *) command -v "$c" 2>/dev/null && return 0 ;;
    esac
  done
  return 0
}

CHROMEDRIVER_BIN=""
WEB_HEADLESS="${WEB_HEADLESS:-1}"
if [ "$PLATFORM" = web ]; then
  case "$WEB_HEADLESS" in 0|1) ;; *) die "WEB_HEADLESS 는 0 또는 1 (지금: $WEB_HEADLESS)";; esac
  chrome_bin="$(find_chrome)"
  chrome_ver=""
  if [ -n "$chrome_bin" ]; then
    chrome_ver="$("$chrome_bin" --version 2>/dev/null | first_version)"
  fi
  install_hint="npx -y @puppeteer/browsers install chromedriver@${chrome_ver:-<Chrome 버전>}"
  if [ -n "${CHROMEDRIVER:-}" ]; then
    [ -f "$CHROMEDRIVER" ] && [ -x "$CHROMEDRIVER" ] || die "CHROMEDRIVER 가 실행 파일이 아님: $CHROMEDRIVER"
    CHROMEDRIVER_BIN="$CHROMEDRIVER"
  else
    CHROMEDRIVER_BIN="$(command -v chromedriver 2>/dev/null || true)"
  fi
  if [ -z "$CHROMEDRIVER_BIN" ]; then
    die "chromedriver 를 찾지 못함. Chrome 과 같은 버전을 받아 CHROMEDRIVER 로 준다:
  $install_hint
  CHROMEDRIVER=<위 명령이 마지막 줄에 찍은 경로> PLATFORM=web <이 스크립트>"
  fi
  driver_ver="$("$CHROMEDRIVER_BIN" --version 2>/dev/null | first_version)"
  [ -n "$driver_ver" ] || die "chromedriver 버전을 읽지 못함: $CHROMEDRIVER_BIN --version"
  if [ -z "$chrome_ver" ]; then
    say "경고: Chrome 버전을 알 수 없어 chromedriver($driver_ver)와 맞춰 보지 못함 (CHROME_EXECUTABLE 로 줄 수 있다)"
  elif [ "${chrome_ver%%.*}" != "${driver_ver%%.*}" ]; then
    die "chromedriver $driver_ver 가 Chrome $chrome_ver 과 주 버전이 다름. 같은 버전을 받아 CHROMEDRIVER 로 준다:
  $install_hint"
  fi
fi

# ---------- 대상 ----------

# integration_test 의 실제 경로. 대상이 그 안에 있는지 볼 때 쓴다(/tmp 와 /private/tmp 처럼 갈리지 않게 -P).
IT_DIR=""
if [ -d "$APP_DIR/integration_test" ]; then
  IT_DIR="$(cd -P -- "$APP_DIR/integration_test" && pwd)"
fi

# 대상의 실제 절대 경로. 없으면 빈 값.
TARGET_ABS=""
if [ -d "$TARGET" ]; then
  TARGET_ABS="$(cd -P -- "$TARGET" && pwd)"
elif [ -f "$TARGET" ]; then
  TARGET_ABS="$(cd -P -- "$(dirname "$TARGET")" && pwd)/$(basename "$TARGET")"
fi

# flutter test 가 폴더에서 고르는 것과 같게: *_test.dart 파일, 심볼릭 링크 폴더는 따라가지 않는다.
TEST_FILES=""
TEST_COUNT=0
if [ -d "$TARGET" ]; then
  TEST_FILES="$(find "$TARGET_ABS" \( -type f -o -type l \) -name '*_test.dart' 2>/dev/null | LC_ALL=C sort |
    while IFS= read -r f; do [ -f "$f" ] && printf '%s\n' "$f"; done || true)"
  TEST_COUNT="$(printf '%s\n' "$TEST_FILES" | grep -c . || true)"
  [ "$TEST_COUNT" -gt 0 ] || die "테스트 파일(*_test.dart)이 없음: $TARGET"
elif [ -f "$TARGET" ]; then
  TEST_FILES="$TARGET_ABS"
  TEST_COUNT=1
elif [ "$PLATFORM" = web ]; then
  die "대상이 없음: $TARGET"
fi

# 묶을지 정한다. macOS 는 폴더에 파일이 둘 이상일 때만, 웹은 늘.
AGGREGATE=""
if [ "$PLATFORM" = web ]; then
  AGGREGATE=1
elif [ "$PLATFORM" = macos ] && [ -d "$TARGET" ] && [ "$TEST_COUNT" -ge 2 ]; then
  AGGREGATE=1
fi

if [ -n "$AGGREGATE" ]; then
  [ -n "$IT_DIR" ] || die "integration_test 폴더가 없음: $APP_DIR/integration_test"
  while IFS= read -r f; do
    case "$f" in
      "$IT_DIR"/*) ;;
      *) die "integration_test 밖의 파일은 묶지 못함: $f";;
    esac
  done <<EOF
$TEST_FILES
EOF
fi

# ---------- 정리 ----------

LOG="$(mktemp "${TMPDIR:-/tmp}/mock-server.XXXXXX")"
SERVER_PID=""
PORT=""
REVERSED=""
DRIVER_PID=""
DRIVER_LOG=""
GEN_ENTRY=""
GEN_DRIVER=""

# EXIT 에서 한 번만 돈다. INT·TERM 은 exit 로 바꿔 여기로 오게 한다.
cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  if [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  if [ -n "$DRIVER_PID" ]; then
    kill "$DRIVER_PID" 2>/dev/null || true
    wait "$DRIVER_PID" 2>/dev/null || true
  fi
  # 이번에 건 규칙만 지운다. 개발자가 직접 건 adb reverse 는 그대로 둔다.
  if [ -n "$REVERSED" ]; then
    adb_cmd reverse --remove "tcp:$PORT" >/dev/null 2>&1 || true
  fi
  [ -z "$GEN_ENTRY" ] || rm -f "$GEN_ENTRY"
  [ -z "$GEN_DRIVER" ] || rm -f "$GEN_DRIVER"
  rmdir "$APP_DIR/build/flutter_e2e" 2>/dev/null || true
  [ -z "$DRIVER_LOG" ] || rm -f "$DRIVER_LOG"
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

# ---------- 진입 파일 ----------

# Dart 작은따옴표 문자열 안에 넣을 수 있게 \ ' $ 를 이스케이프한다.
dart_str() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g" -e 's/\$/\\$/g'; }

if [ -n "$AGGREGATE" ]; then
  # 강제 종료로 남은 지난 실행의 파일을 지운다(이름의 pid 가 살아 있지 않은 것만).
  for old in "$IT_DIR"/.flutter_e2e_*_*.dart; do
    [ -f "$old" ] || continue
    old_pid="${old##*_}"
    old_pid="${old_pid%.dart}"
    case "$old_pid" in *[!0-9]*|'') continue;; esac
    kill -0 "$old_pid" 2>/dev/null || rm -f "$old"
  done

  # integration_test 바로 아래에 둔다. flutter test 는 integration_test 안의 파일만 기기에서 돌리고,
  # 웹 debug 빌드는 대상 파일의 폴더 밖을 읽지 못해 ../support/app.dart 같은 import 가 깨진다.
  GEN_ENTRY="$IT_DIR/.flutter_e2e_${PLATFORM}_$$.dart"
  {
    echo "// flutter-e2e.sh 가 만든 파일. 실행이 끝나면 지운다. 남아 있으면 지워도 된다. 커밋하지 않는다."
    echo "// 파일마다 main() 을 group 안에서 불러 setUp·tearDown 이 다른 파일로 새지 않게 한다."
    echo "// 바인딩은 group 밖에서 먼저 만든다. 바인딩이 만들어질 때 거는 tearDownAll(결과 보고)이 첫 group 에 붙으면"
    echo "// flutter drive(웹)는 첫 파일이 끝나자마자 결과를 받고 끝난다. 뒤 파일은 돌지 않거나 실패해도 통과로 보고된다."
    echo "import 'package:flutter_test/flutter_test.dart';"
    echo "import 'package:integration_test/integration_test.dart';"
    echo
    i=0
    while IFS= read -r f; do
      i=$((i + 1))
      echo "import '$(dart_str "${f#"$IT_DIR"/}")' as t$i;"
    done <<EOF
$TEST_FILES
EOF
    echo
    echo "void main() {"
    echo "  IntegrationTestWidgetsFlutterBinding.ensureInitialized();"
    i=0
    while IFS= read -r f; do
      i=$((i + 1))
      echo "  group('$(dart_str "${f#"$IT_DIR"/}")', () {"
      echo "    t$i.main();"
      echo "  });"
    done <<EOF
$TEST_FILES
EOF
    echo "}"
  } >"$GEN_ENTRY"
  TARGET="integration_test/${GEN_ENTRY##*/}"
  say "테스트 파일 ${TEST_COUNT}개를 $TARGET 로 묶어 돌림"
fi

if [ "$PLATFORM" = web ]; then
  mkdir -p "$APP_DIR/build/flutter_e2e"
  GEN_DRIVER="$APP_DIR/build/flutter_e2e/driver_$$.dart"
  cat >"$GEN_DRIVER" <<'EOF'
// flutter-e2e.sh 가 만든 flutter drive 드라이버. 실행이 끝나면 지운다.
import 'package:integration_test/integration_test_driver.dart';

Future<void> main() => integrationDriver();
EOF
fi

# ---------- 서버 ----------

# stdout 은 파일로 받는다. 파일이면 파이썬이 출력을 모아 두므로 PYTHONUNBUFFERED 로
# 배너와 요청 로그가 바로 파일에 써지게 한다(배너를 기다리는 아래 루프, 빠진 목 검사가 이것에 기댄다).
# MOCK_HOST 는 직접 정한다. 셸에 export 된 값(127.0.0.1 등)이 있으면 Android 실기기·에뮬레이터가 붙지 못할 수 있다.
# DEFAULT_TICKET 은 비운다. 헤더 없이 나간 요청(인터셉터를 빠뜨린 클라이언트)이 기본 티켓의 응답으로 가려지지 않게.
PORT=0 MOCK_HOST=0.0.0.0 DEFAULT_TICKET='' MOCKS_DIR="$MOCKS_DIR" PYTHONUNBUFFERED=1 "$PYTHON" "$SERVER_PY" >"$LOG" 2>&1 &
SERVER_PID=$!

# 배너 첫 줄은 server.py 의 main() 이 찍는 "mock-server: http://localhost:<포트>".
for _ in $(seq 100); do
  PORT="$(sed -n 's#^mock-server: http://localhost:\([0-9][0-9]*\)$#\1#p' "$LOG")"
  [ -n "$PORT" ] && break
  kill -0 "$SERVER_PID" 2>/dev/null || break
  sleep 0.1
done
if [ -z "$PORT" ]; then
  # 설정이 틀리거나 포트를 못 쓰면 서버는 표준 오류에 "server.py: <환경 변수>=<값>: <문제>" 한 줄을 남기고 끝난다.
  echo "flutter-e2e: 서버가 뜨지 않음. 서버 출력:" >&2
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
# Android(adb reverse), iOS 시뮬레이터, macOS 데스크톱, 같은 컴퓨터의 Chrome 모두 같은 주소다.
# localhost 가 아니라 127.0.0.1: 서버는 IPv4 로만 연다.
BASE="http://127.0.0.1:$PORT"

echo "flutter-e2e: 목 서버 $BASE (mocks: $MOCKS_DIR)" >&2

# ---------- 웹: chromedriver 띄우기 ----------

if [ "$PLATFORM" = web ]; then
  # 빈 포트를 하나 받는다. 3000 은 손으로 띄운 서버가 쓰는 자리라 피한다.
  DRIVER_PORT=""
  for _ in 1 2 3 4 5; do
    DRIVER_PORT="$("$PYTHON" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
    [ "$DRIVER_PORT" != 3000 ] && break
  done
  DRIVER_LOG="$(mktemp "${TMPDIR:-/tmp}/chromedriver.XXXXXX")"
  "$CHROMEDRIVER_BIN" --port="$DRIVER_PORT" >"$DRIVER_LOG" 2>&1 &
  DRIVER_PID=$!
  ready=""
  for _ in $(seq 100); do
    case "$(curl -q --noproxy '*' -s --max-time 2 "http://127.0.0.1:$DRIVER_PORT/status" 2>/dev/null || true)" in
      *'"ready":true'*) ready=1; break;;
    esac
    kill -0 "$DRIVER_PID" 2>/dev/null || break
    sleep 0.1
  done
  if [ -z "$ready" ]; then
    echo "flutter-e2e: chromedriver 가 10초 안에 준비되지 않음 (포트 $DRIVER_PORT). 출력:" >&2
    cat "$DRIVER_LOG" >&2
    exit 2
  fi
  say "chromedriver $driver_ver 포트 $DRIVER_PORT"
fi

# ---------- 테스트 ----------

if [ -n "${TICKET_HEADER:-}" ]; then
  set -- "--dart-define=MOCK_TICKET_HEADER=$TICKET_HEADER" "$@"
fi
set -- -d "$DEVICE" "$@"

set +e
if [ "$PLATFORM" = web ]; then
  if [ "$WEB_HEADLESS" = 0 ]; then headless=--no-headless; else headless=--headless; fi
  "${FLUTTER_CMD[@]}" drive "--driver=build/flutter_e2e/${GEN_DRIVER##*/}" "--target=$TARGET" \
    "--driver-port=$DRIVER_PORT" --browser-name=chrome "$headless" \
    "--dart-define=MOCK_BASE_URL=$BASE" "$@"
else
  "${FLUTTER_CMD[@]}" test "$TARGET" "--dart-define=MOCK_BASE_URL=$BASE" "$@"
fi
STATUS=$?
set -e

# 서버 로그는 줄마다 응답을 보내기 전에 파일에 써진다(server.py 의 say). 그래서 flutter 가 끝난 지금 읽어도 빠지는 줄이 없다.

# 테스트가 실패하면 서버가 만든 오류 응답 줄을 몇 줄 보여 준다: 응답 파일 오류 500, STRICT=1 의 404, 관리 endpoint 오류
# (시나리오 이름 오타 404 등), 400·403·405·413 등. 앱이 500 을 화면 문구로 바꿔 삼켜도 원인을 볼 수 있게.
# 테스트가 통과하면 보이지 않는다. 응답 파일이 정한 상태(5xx 포함)의 줄은 뺀다. 그 줄의 꼴은
# "<상태> <METHOD> <경로> ticket=<티켓>[ scenario=<이름>] -> <파일>" 이고(경로·티켓·시나리오에는 공백이 없다),
# 서버가 만든 줄은 넷째 칸 뒤가 " -> <파일>" 이 아니다("ticket=<티켓>: <메시지>", "-> (없음, 404 STRICT)" 등).
FROM_FILE='^[0-9]{3} [^ ]+ [^ ]+ ticket=[^ :]+( scenario=[^ :]+)? -> [^(]'
SHOWN=""
if [ "$STATUS" -ne 0 ]; then
  errors="$(grep -E '^[45][0-9][0-9] ' "$LOG" 2>/dev/null | grep -vE "$FROM_FILE" || true)"
  if [ -n "$errors" ]; then
    n="$(printf '%s\n' "$errors" | grep -c .)"
    SHOWN="$(printf '%s\n' "$errors" | tail -n 20)"
    echo "flutter-e2e: 테스트가 실패함. 서버 로그의 오류 응답 ${n}줄 (전체: $E2E_LOG_OUT):" >&2
    printf '%s\n' "$SHOWN" | sed 's/^/  /' >&2
    if [ "$n" -gt 20 ]; then echo "  (앞의 $((n - 20))줄은 뺐다)" >&2; fi
  fi
fi

# 두 번째 그물: Dio 를 거치지 않은 요청(이미지, 다른 HTTP 클라이언트)의 빠진 목.
# 서버가 목 파일이 없을 때 남기는 줄이다: "-> (없음, {})", STRICT=1 이면 "-> (없음, 404 STRICT)".
# 테스트의 allowMissing 은 여기서 모르므로 기본은 경고만 하고, E2E_STRICT_LOG=1 일 때만 실패로 본다.
# 위 실패 요약에 이미 찍은 줄(STRICT=1 의 404)은 다시 찍지 않는다.
missing="$(grep -F -- '-> (없음, ' "$LOG" 2>/dev/null || true)"
if [ -n "$missing" ]; then
  if [ -n "$SHOWN" ]; then
    printf '%s\n' "$missing" | grep -vxF -f <(printf '%s\n' "$SHOWN") >&2 || true
  else
    printf '%s\n' "$missing" >&2
  fi
  echo "flutter-e2e: 경고: 목 파일이 없는 요청이 있음 (위 줄. 서버는 200 {} 를, STRICT=1 이면 404 오류를 준다)" >&2
  if [ "${E2E_STRICT_LOG:-0}" = 1 ] && [ "$STATUS" -eq 0 ]; then STATUS=3; fi
fi
exit "$STATUS"
