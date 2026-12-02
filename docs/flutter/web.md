# Flutter 앱: 웹(Chrome)

> 이 문서는 **Flutter 웹 앱**(Dart 코드, Dio, `integration_test`, `scripts/flutter-e2e.sh`)을 Chrome에서 돌리는 방법입니다. Flutter가 아닌 웹 앱(React 등)은 연동 방법이 다릅니다. [저장소 README의 앱 종류별 연동](../../README.md#앱-종류별-연동)을 봅니다.

Flutter 웹 앱을 Chrome에서 이 목 서버에 붙일 때 따라 하는 문서입니다. 손으로 띄워 확인하는 법과 E2E 테스트를 돌리는 법을 함께 다룹니다.
여러 플랫폼이 같이 쓰는 단계는 [Flutter 공통 문서](README.md)(아래에서 "공통 문서")로 링크합니다. 여기에는 웹에서 다른 점만 자세히 씁니다.
다른 OS 문서는 [공통 문서의 OS별 안내](README.md#os별-안내)에 있습니다.

웹도 다른 OS와 같은 `scripts/flutter-e2e.sh`를 `PLATFORM=web`으로 부릅니다. 웹의 integration_test는 `flutter test`로 돌지 않고 `flutter drive`와 chromedriver로만 돌기 때문에, 스크립트가 웹에서는 chromedriver를 띄우고 `flutter drive`를 부릅니다. 앱 저장소에 둘 파일은 없습니다.

## 1. 한눈에

- **대상**: Flutter 웹 앱(`web-javascript`)을 Google Chrome에서 돌립니다. 에뮬레이터나 시뮬레이터는 없습니다.
- **기기 종류**:
  - E2E는 `-d web-server`로 돌립니다(스크립트의 `DEVICE` 기본값). flutter가 웹 서버만 띄우고, 브라우저는 chromedriver가 띄웁니다. 기본은 headless입니다.
  - `-d chrome`으로 `flutter drive`를 돌리면 이 Mac에서는 멈췄습니다([6. 문제 해결](#6-문제-해결)). 스크립트는 `DEVICE=chrome`도 받지만 스크립트로는 **확인하지 않음**입니다.
  - 손으로 확인할 때는 `flutter run -d web-server`로 띄우고 아무 Chrome 창에서 엽니다.
- **앱 주소**: `http://127.0.0.1:<포트>`입니다.
  - 브라우저와 목 서버가 같은 컴퓨터에서 돕니다. 그래서 Android의 `adb reverse` 같은 일이 없습니다.
  - 앱 페이지(`http://localhost:<웹 포트>`)와 목 서버는 포트가 달라서 origin이 다릅니다. 브라우저는 CORS 요청으로 보내고, 서버가 CORS를 허용합니다([저장소 README의 확인용 절](../../README.md#확인용)).
  - `localhost`도 이 Mac의 Chrome 157에서는 됐습니다. 그래도 `127.0.0.1`을 씁니다. 서버는 IPv4(`0.0.0.0`)로만 열리고, `curl -6 http://localhost:<포트>`는 실패했습니다.
- **웹에서만 하는 설정**: 앱 저장소에는 없습니다. 테스트를 돌리는 컴퓨터에 Chrome과 같은 주 버전의 chromedriver를 받아 둡니다([2. 준비물](#chromedriver-받기)).
- **스크립트가 실행하는 동안 만드는 파일**: 테스트 파일을 묶는 진입 파일과 `flutter drive`용 드라이버 파일입니다. 끝나면 지웁니다([3-2](#3-2-스크립트가-만드는-파일)).
- **release 빌드는 건드리지 않습니다**: 목 관련 코드는 테스트 쪽에만 있습니다. `lib/`에서 목 주소를 읽게 할 때는 `kReleaseMode`로 막습니다([3-3](#3-3-선택-손으로-띄울-때-libmaindart)).

### 이 Mac에서 확인한 것

환경: macOS 27.2.1 (arm64), Flutter 3.47.9 (Dart 3.13.7), Google Chrome 157.0.8103.81, ChromeDriver 157.0.8103.81, Python 3.15.2.

**v0.3.0 스크립트로 여러 파일을 묶어 돌린 것(2026-12-03).** v0.2.x 스크립트로 폴더째 돌리면 첫 파일만 돌고 통과로 끝나는 결함(E17)을 고치며 다시 돌렸습니다. 아래의 2026-12-02 확인은 서버 로그의 `reset: ATT-104` 줄 3개를 근거로 썼습니다. `reset:` 줄은 테스트가 시작했다는 것만 보여 주고 그 테스트의 요청이 뒤따랐다는 근거가 아닙니다. 그래서 이번에는 파일마다의 요청 줄을 셌습니다.

같은 Flutter·Chrome·chromedriver로 `flutter create --platforms=web,macos --project-name my_app`을 해서 새 앱을 만들고, 이 저장소의 작업 트리를 `tool/mock-server`에 복사해 공통 문서대로 설정했습니다. 테스트 파일은 넷이고 파일마다 다른 티켓과 endpoint를 부릅니다. `att_101/alpha_test.dart`(테스트 2개), `att_102/beta_test.dart`(2개, 하나는 `scenario: 'later'`), `att_103/gamma_test.dart`(1개), 일부러 실패하는 `att_199/zz_fail_test.dart`(`expect(1, 2)`)입니다. 파일마다 `setUp`·`tearDown`이 `GET /mark/f<번호>-setup`·`-teardown`을 부르고, 둘째·셋째 파일의 테스트는 화면을 기다리는 테스트처럼 2초 기다린 뒤 요청합니다. 모두 `PLATFORM=web CHROMEDRIVER=<경로> tool/mock-server/scripts/flutter-e2e.sh`(경로 없음)입니다. 줄 수는 서버 로그에서 기동 줄을 뺀 요청·초기화·시나리오 줄입니다.

| 한 일 | 결과 |
|---|---|
| 고치기 전 스크립트(진입 파일을 만드는 부분이 v0.2.0~v0.2.2와 같음), 실패 파일 있음 | `All tests passed.`, 종료 코드 0. 서버 로그 11줄: 첫 파일 8줄, 둘째 파일은 첫 테스트가 요청하기 전의 `f2-setup`, `reset: ATT-102`, `scenario: ATT-102 -> later` 3줄뿐(`GET /beta` 없음). 셋째·넷째 파일 0줄 |
| 고치기 전 스크립트, 실패 파일 뺌 | 같음(종료 코드 0, 11줄) |
| 고치기 전 스크립트, 2초 기다림 없이 | 실패 파일이 있어도 `All tests passed.`, 종료 코드 0(2번). 이때는 뒤 파일의 요청이 모두 서버 로그에 있었다. 결과는 첫 파일이 끝날 때 정해지고, 뒤 파일이 끝나기 전에 앱이 닫히는지는 시간에 달렸다 |
| 고친 스크립트, 실패 파일 있음, 3번 | 3번 모두 `Failure Details:` 다음 `Failure in method: ATT-199 일부러 실패`, `Expected: <2>`, 종료 코드 1. 서버 로그 24줄: 파일별 8, 9, 4, 3줄 |
| 고친 스크립트, 실패 파일 뺌, 3번 | 3번 모두 `All tests passed.`, 종료 코드 0. 서버 로그 21줄: 파일별 8, 9, 4줄 |
| 위 6번의 서버 로그 순서 | 파일 순서대로 나오고, 테스트마다 `setUp`의 줄 → `reset:` → (`scenario:`) → 요청 → `tearDown`의 줄이다. 다른 파일의 줄이 끼지 않았다 |
| 고친 스크립트, `E2E_STRICT_LOG=1`, 실패 파일 뺌 | 종료 코드 0, 21줄([5. CI](#5-ci)의 스크립트 줄과 같은 꼴) |
| 고친 스크립트, 파일 하나(`integration_test/att_103/gamma_test.dart`) | `테스트 파일 1개를 … 묶어 돌림`, `All tests passed.`, 종료 코드 0, 4줄 |
| 고친 스크립트, 응답 파일이 정한 500, 목 없는 요청, 시나리오 이름 오타가 든 파일 | 종료 코드 1. 실패 요약에는 `404 POST /_mock/scenario/clocked_out …` 한 줄만 나오고 응답 파일이 정한 `500 GET /boom … -> ATT-150/boom.GET.json`은 나오지 않음. 목 없는 요청 줄은 경고에 한 번([6. 문제 해결](#증상별-정리)) |

macOS(`PLATFORM=macos`)로도 같은 네 파일을 한 번씩 돌렸습니다. 고치기 전에도 실패 파일이 있으면 종료 코드 1이었고, 고친 뒤 실패 파일이 있으면 1(24줄), 없으면 0(21줄)이었습니다. 순서도 위와 같았습니다.

**2026-12-02에 한 것.** 2026-12-02에 Flutter 3.47.9 (stable, Dart 3.13.7)로 `flutter create --platforms=web --project-name my_app`을 해서 새 앱을 만들었습니다. 이 저장소의 작업 트리를 `tool/mock-server`에 복사해 `git init`과 커밋을 한 뒤 공통 문서와 이 문서대로 설정했습니다. 기기는 `web-server`(스크립트 기본값), 브라우저는 Chrome 157.0.8103.81 headless입니다. chromedriver는 [2. 준비물](#chromedriver-받기)의 명령으로 앱 밖 폴더에 받아 `CHROMEDRIVER`로 넘겼습니다.
`integration_test/att_104/`에는 공통 문서 예시의 `clock_out_test.dart`(테스트 2개)와 확인용 `second_test.dart`(테스트 1개)를 두었습니다. 앱 저장소에 실행 스크립트, 진입 파일, 드라이버 파일은 두지 않았습니다.

| 한 일 | 결과 |
|---|---|
| `flutter analyze`, `dart run mock_server_client:check_e2e_mocks` | `No issues found!`, `ok`(종료 코드 0) |
| `PLATFORM=web CHROMEDRIVER=<경로> tool/mock-server/scripts/flutter-e2e.sh`(경로 없음) | `테스트 파일 2개를 integration_test/.flutter_e2e_web_<pid>.dart 로 묶어 돌림`이 찍히고 `All tests passed.`, 종료 코드 0. 그때 스크립트에는 E17이 있어서 이 결과는 첫 파일만 돈 것일 수 있다. 다시 확인한 것은 위의 표 |
| 하위 폴더의 파일 하나(`integration_test/att_104/clock_out_test.dart`)를 debug로 실행 | 1개 파일로 묶어 `All tests passed.`, 종료 코드 0. `v0.1.0` 때 컴파일이 실패하던 경우 |
| 모든 실행이 끝난 뒤 | `integration_test/`에 진입 파일이 남지 않고 `build/flutter_e2e/`가 없음. `tool/mock-server`의 파일 체크섬이 그대로. chromedriver와 headless Chrome 프로세스가 남지 않음 |
| chromedriver 없이, `DEVICE=edge`, `CHROMEDRIVER=/nonexistent` | 모두 빌드 전에 종료 코드 2. 문구는 [6. 문제 해결](#6-문제-해결) |
| 가짜 flutter와 가짜 chromedriver로: 스크립트가 만드는 파일과 `flutter drive` 인자, 주 버전이 다른 chromedriver, 없는 대상 파일 | 파일과 인자는 [3-2](#3-2-스크립트가-만드는-파일)의 내용 그대로. 버전 불일치와 없는 대상 파일은 빌드 전에 종료 코드 2 |
| 가짜 flutter와 가짜 chromedriver로 실행 중 Ctrl-C(INT), TERM | 종료 코드 130, 143. 진입 파일, 드라이버 파일, `build/flutter_e2e/`가 지워지고 chromedriver와 서버가 남지 않음 |

- 실제 빌드로는 다음을 돌리지 않았습니다(**확인하지 않음**): v0.3.0 스크립트의 `WEB_HEADLESS=0`(창 띄움), Ctrl-C, `WEB_HEADLESS=yes` 같은 틀린 값. 일부러 실패하는 테스트와 `E2E_STRICT_LOG=1`은 위의 2026-12-03 표에서 돌렸습니다.

**`v0.1.0` 때 한 것.** 이 저장소 `v0.1.0`과 앱 저장소에 손으로 둔 실행 스크립트·진입 파일·드라이버 파일로 돌렸습니다. 아래는 스크립트와 관계없는 결과라 그대로 둡니다. dio 5.11.1 (dio_web_adapter 2.2.2), http 1.6.0.

| 한 일 | 결과 |
|---|---|
| `flutter create --platforms web`로 새 앱을 만들고 공통 문서대로 설정 | `flutter analyze` 문제 없음, `check_e2e_mocks` `ok` |
| `mock_server_flutter`(dio, flutter_test를 import)를 웹으로 컴파일 | 됨. debug(DDC)와 profile(dart2js) 모두 |
| `flutter test`로 웹 기기에서 실행(`-d chrome`, `--platform chrome`) | 안 됨. `Web devices are not supported for integration tests yet.`, 종료 코드 1 |
| `flutter drive -d web-server`로 하위 폴더의 테스트 파일을 **debug**로 바로 실행 | 컴파일 실패. `../support/app.dart`를 찾지 못함 |
| 웹에서 Dio 응답 헤더 읽기(임시 테스트) | 어댑터는 `BrowserHttpClientAdapter`. `x-mock-file`, `_mock.headers`에 쓴 `x-foo` 모두 읽힘 |
| 목 없는 요청(`GET /notices`)을 보내는 `e2eTest` | 실패. `목 파일 없이 200 {} 를 받은 요청 1건` 메시지가 나옴. 서버 로그 검사도 같은 요청을 잡음 |
| 서버 로그의 티켓 | 앱 요청이 모두 `ticket=ATT-104`로 찍힘. `X-Jira-Ticket` 헤더가 preflight를 지나 서버에 닿음 |
| `MOCK_BASE_URL`을 닫힌 포트로 | 실패. `목 서버에 닿지 않음` |
| `flutter drive -d chrome` (debug, profile) | `Waiting for connection from debug service on Chrome...`에서 멈춤. 5분 뒤 끊음 |
| `flutter run -d web-server`로 앱을 띄우고 headless Chrome으로 엶 | 앱의 `GET /attendance/today`가 `ticket=ATT-104`로 서버에 닿음 |
| `https://example.com` 페이지에서 목 서버로 `fetch` | `127.0.0.1`, `localhost`, LAN IP 모두 막힘 |
| `flutter build web --release`와 `--profile`에 `MOCK_BASE_URL`을 넘기고 `main.dart.js` 검사 | release에는 목 주소 문자열이 없음, profile에는 있음 |

**쿠키를 싣는 요청.** `v0.1.0` 서버에서는 `credentials: 'include'` 요청이 CORS 오류로 막혔습니다. 지금 서버는 `Origin`을 돌려주고 `Access-Control-Allow-Credentials: true`를 달아서, Chrome 157 headless에서 다른 포트의 페이지가 보낸 `fetch`(`credentials: 'include'`)와 XHR(`withCredentials`)이 200이었습니다. Flutter 앱(Dio의 `withCredentials`)으로는 **확인하지 않음**입니다. 동작과 대가는 [저장소 README의 확인용 절](../../README.md#확인용)과 [DESIGN §9](../DESIGN.md#9-보안-모델)에 있습니다.

**확인하지 않음**: GitHub Actions에서 CI 잡 실행, Firefox·Safari·Edge, 스크립트의 `DEVICE=chrome`, Linux에서 Chrome 찾기.

## 2. 준비물

| 도구 | 필요한 버전 | 확인 명령 | 이 Mac에서 본 값 |
|---|---|---|---|
| Flutter | 3.22 이상(Dart 3.4 이상) | `flutter --version` | `Flutter 3.47.9 • channel stable` |
| Google Chrome | 아무 버전 | `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --version` | `Google Chrome 157.0.8103.81` |
| chromedriver | Chrome과 주 버전이 같은 것 | `<chromedriver 경로> --version` | `ChromeDriver 157.0.8103.81` |
| Python | 3.8 이상 | `python3 --version` | `Python 3.15.2` |
| curl | 아무 버전 | `curl --version` | `curl 8.7.1` |
| Node.js(`npx`) | chromedriver를 받을 때만 | `node --version`, `npx --version` | `v22.23.4`, `10.9.9` |

- `flutter devices`에 Chrome이 나와야 합니다.

  ```
  Chrome (web)                • chrome        • web-javascript • Google Chrome 157.0.8103.81
  ```

- `adb`, Xcode는 필요 없습니다.
- `curl`은 스크립트가 서버와 chromedriver가 떴는지 볼 때 씁니다.
- 스크립트는 Chrome을 `CHROME_EXECUTABLE`, macOS의 기본 위치(`/Applications/Google Chrome.app/…`), PATH의 `google-chrome`·`google-chrome-stable`·`chromium`·`chromium-browser` 순서로 찾아 chromedriver와 주 버전을 맞춰 봅니다. 이 Mac에서는 기본 위치에서 찾았습니다. 다른 위치는 **확인하지 않음**입니다.

### chromedriver 받기

Chrome 버전을 확인하고 **같은 버전**의 chromedriver를 받습니다. 앱 저장소 밖의 폴더에서 돌립니다. 지금 폴더 아래에 받습니다.

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --version
# Google Chrome 157.0.8103.81
npx -y @puppeteer/browsers install chromedriver@157.0.8103.81
# chromedriver@157.0.8103.81 <지금 폴더>/chromedriver/mac_arm-157.0.8103.81/chromedriver-mac-arm64/chromedriver
```

- 마지막 줄의 경로가 chromedriver 실행 파일입니다. 스크립트에 `CHROMEDRIVER=<그 경로>`로 줍니다. PATH에 `chromedriver`가 있으면 `CHROMEDRIVER`를 빼도 됩니다.
- chromedriver를 찾지 못하면 스크립트가 지금 Chrome 버전을 넣은 이 `npx` 명령을 찍고 종료 코드 2로 멈춥니다([6. 문제 해결](#6-문제-해결)).
- Chrome이 자동 업데이트되면 chromedriver도 다시 받습니다. 주 버전이 다르면 스크립트가 빌드 전에 멈춥니다.
- Homebrew 같은 다른 설치 방법은 **확인하지 않음**입니다.

## 3. 앱에 한 번 하는 설정

### 3-1. 공통 단계 (공통 문서 그대로)

아래는 모든 플랫폼이 같습니다. 공통 문서를 따릅니다.

1. [서브모듈을 태그로 고정](README.md#처음-한-번-이-저장소-넣기)
2. [`pubspec.yaml`에 `dio`, `integration_test`, `mock_server_flutter` 넣기](README.md#처음-한-번-이-저장소-넣기)
3. [`analysis_options.yaml`에 `tool/mock-server/**` 빼기](README.md#처음-한-번-이-저장소-넣기)
4. [목 폴더 `e2e/mocks/` 만들기](README.md#처음-한-번-이-저장소-넣기)
5. [Dio를 밖에서 넣을 수 있게 하기](README.md#앱-쪽에-한-번-해-두는-것)
6. [`integration_test/support/app.dart`의 `pumpApp`과 테스트 파일](README.md#테스트-쓰기)

웹에서 다른 점:

- `flutter create --platforms web` 템플릿의 `analysis_options.yaml`에는 `analyzer:` → `exclude:` 아래 `build/**`, `web/**`가 이미 있습니다. 그 목록에 `- tool/mock-server/**` 한 줄만 더합니다.
- `pubspec.yaml`에 `flutter_driver`를 따로 넣지 않아도 됩니다. `v0.1.0` 확인 때 넣지 않은 상태로 `flutter analyze`와 `flutter drive`가 모두 됐습니다.
- Android·iOS·macOS 문서의 설정(평문 HTTP, entitlement, ATS)은 웹에 해당하지 않습니다.

### 3-2. 스크립트가 만드는 파일

앱 저장소에 만들 파일은 없습니다. 스크립트가 실행할 때마다 아래 두 파일을 만들고 끝나면(Ctrl-C 포함) 지웁니다. `<pid>`는 스크립트의 프로세스 번호입니다.

| 파일 | 하는 일 |
|---|---|
| `integration_test/.flutter_e2e_web_<pid>.dart` | 진입 파일. 대상의 `*_test.dart`를 모두 import 해서 한 번에 부른다. 파일 하나를 줘도 만든다 |
| `build/flutter_e2e/driver_<pid>.dart` | `flutter drive`가 요구하는 호스트 쪽 드라이버. 브라우저 안의 테스트 결과를 받아 종료 코드로 바꾼다 |

`integration_test/att_104/second_test.dart` 하나를 대상으로 줬을 때 만든 두 파일입니다(가짜 flutter가 받은 그대로 옮김).

```dart
// integration_test/.flutter_e2e_web_47971.dart
// flutter-e2e.sh 가 만든 파일. 실행이 끝나면 지운다. 남아 있으면 지워도 된다. 커밋하지 않는다.
// 파일마다 main() 을 group 안에서 불러 setUp·tearDown 이 다른 파일로 새지 않게 한다.
// 바인딩은 group 밖에서 먼저 만든다. 바인딩이 만들어질 때 거는 tearDownAll(결과 보고)이 첫 group 에 붙으면
// flutter drive(웹)는 첫 파일이 끝나자마자 결과를 받고 끝난다. 뒤 파일은 돌지 않거나 실패해도 통과로 보고된다.
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';

import 'att_104/second_test.dart' as t1;

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();
  group('att_104/second_test.dart', () {
    t1.main();
  });
}
```

```dart
// build/flutter_e2e/driver_47971.dart
// flutter-e2e.sh 가 만든 flutter drive 드라이버. 실행이 끝나면 지운다.
import 'package:integration_test/integration_test_driver.dart';

Future<void> main() => integrationDriver();
```

왜 스크립트가 만드는가:

- **`flutter drive`는 대상 파일을 하나만 받습니다.** 폴더를 줄 수 없어서 진입 파일 하나로 전체를 돌립니다.
- **웹 debug 빌드는 대상 파일의 폴더를 앱의 뿌리로 봅니다.** `integration_test/att_104/clock_out_test.dart`를 그대로 대상으로 주면 그 안의 `import '../support/app.dart'`를 찾지 못하고 컴파일이 실패합니다(오류는 [6. 문제 해결](#6-문제-해결)). 진입 파일을 `integration_test/` 바로 아래에 두면 `support/`가 뿌리 안에 들어와서 됩니다.
- **바인딩은 `main()` 첫 줄에서 만듭니다.** 드라이버(`integrationDriver`)는 바인딩의 결과(`allTestsPassed`)를 한 번 받고 끝납니다. 그 결과는 바인딩이 만들어질 때 그때의 `group`에 거는 `tearDownAll`이 정합니다. 첫 파일의 `main()`이 `group` 안에서 바인딩을 만들면 첫 파일이 끝날 때 결과가 정해져서, v0.2.x에서는 둘째 파일부터 돌지 않거나 실패해도 `All tests passed.`였습니다([공통 문서의 v0.2.x에서 올릴 때](README.md#v02x에서-올릴-때)).
- **`flutter drive`는 `--driver` 파일을 요구합니다.** 없으면 `Test file not found: test_driver/integration_test.dart`로 멈춥니다(`v0.1.0` 때 봄). 스크립트가 `build/` 아래에 만들어 넘기므로 앱 저장소에 `test_driver/`를 두지 않습니다.

묶는 방식에서 나오는 주의점(테스트 파일들이 앱 하나를 같이 씀, `main()`은 `void main()`으로)과 강제 종료로 남은 파일 처리는 [공통 문서의 테스트 파일을 묶어 돌릴 때](README.md#테스트-파일을-묶어-돌릴-때-macos-웹)에 있습니다.

### 3-3. (선택) 손으로 띄울 때 `lib/main.dart`

E2E만 쓰면 필요 없습니다. `flutter run`으로 웹 앱을 띄워 목 서버를 보게 하려면 앱이 `--dart-define`을 읽게 합니다.
저장소 README의 [앱에서 직접 붙이기](../../README.md#앱에서-직접-붙이기-손으로-실행할-때)와 같은 방식이고, release에서는 무시하도록 `kReleaseMode`로 막습니다.

```dart
// lib/main.dart (앞부분. App(dio:) 는 공통 문서의 꼴)
import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

// 손으로 확인할 때만 쓴다: --dart-define=MOCK_BASE_URL=... --dart-define=JIRA_TICKET=...
const _mockBaseUrl = String.fromEnvironment('MOCK_BASE_URL');
const _jiraTicket = String.fromEnvironment('JIRA_TICKET');

Dio buildDio() {
  final useMock = !kReleaseMode && _mockBaseUrl.isNotEmpty;
  final dio = Dio(BaseOptions(
    baseUrl: useMock ? _mockBaseUrl : 'https://api.example.com',
  ));
  if (useMock && _jiraTicket.isNotEmpty) {
    dio.interceptors.add(InterceptorsWrapper(onRequest: (o, h) {
      o.headers['X-Jira-Ticket'] = _jiraTicket;
      h.next(o);
    }));
  }
  return dio;
}

void main() {
  runApp(App(dio: buildDio()));
}
```

적용됐는지 확인합니다. release 빌드에는 목 주소가 남지 않고, profile 빌드에는 남습니다(`v0.1.0` 때 확인).

```bash
flutter build web --release --dart-define=MOCK_BASE_URL=http://127.0.0.1:55633 --dart-define=JIRA_TICKET=ATT-104
grep -c '127.0.0.1:55633' build/web/main.dart.js     # 0
flutter build web --profile --dart-define=MOCK_BASE_URL=http://127.0.0.1:55633
grep -c '127.0.0.1:55633' build/web/main.dart.js     # 1
```

### 설정을 마쳤는지 기기 없이 확인

```bash
flutter analyze                                   # No issues found!
dart run mock_server_client:check_e2e_mocks       # 마지막 줄 ok
```

## 4. 실행

앱 루트(`pubspec.yaml`이 있는 곳)에서 돌립니다. 인용한 출력에서 앱 경로는 `<앱>`으로 줄였습니다.

### 기기 확인

```bash
flutter devices
# Chrome (web)                • chrome        • web-javascript • Google Chrome 157.0.8103.81
```

`web-server`는 `flutter devices` 목록에 나오지 않지만 `-d web-server`로 씁니다. 스크립트는 `DEVICE`를 빼면 `web-server`를 씁니다. `web-server`, `chrome`이 아닌 값이면 빌드 전에 종료 코드 2로 멈춥니다.
chromedriver는 스크립트가 빈 포트(3000번이 아닌)로 띄우고 끝나면 끕니다. 미리 띄워 둘 필요가 없습니다.

### 스크립트로 전체 실행

```bash
PLATFORM=web CHROMEDRIVER=<chromedriver 경로> tool/mock-server/scripts/flutter-e2e.sh
```

통과하면 이렇게 끝납니다(v0.3.0 스크립트로 테스트 파일 셋을 돌린 실제 출력. `flutter drive`가 먼저 하는 의존성 받기 줄과 debug 서비스 주소 줄은 줄였습니다. `E2E_LOG_OUT`을 주지 않으면 마지막 줄은 `<앱>/build/mock-server.log`입니다).

```
flutter-e2e: 테스트 파일 3개를 integration_test/.flutter_e2e_web_44567.dart 로 묶어 돌림
flutter-e2e: 목 서버 http://127.0.0.1:61564 (mocks: <앱>/e2e/mocks)
flutter-e2e: chromedriver 157.0.8103.81 포트 61566
…
Launching integration_test/.flutter_e2e_web_44567.dart on Web Server in debug mode...
Waiting for connection from debug service on Web Server...         15.1s
integration_test/.flutter_e2e_web_44567.dart is being served at http://localhost:61570
The web-server device requires the Dart Debug Chrome extension for debugging. Consider using the Chrome or Edge devices for an improved development workflow.
…
All tests passed.
Application finished.
flutter-e2e: 서버 로그 <앱>/build/mock-server.log
```

- 종료 코드는 0이었습니다. 첫 줄의 진입 파일은 실행이 끝나면 지워집니다.
- **`All tests passed.`만 믿지 말고 서버 로그에 파일마다의 요청 줄이 있는지 봅니다.** v0.2.x 스크립트는 첫 파일만 돌고도 이 줄을 찍었습니다([공통 문서의 v0.2.x에서 올릴 때](README.md#v02x에서-올릴-때)). 위 실행의 로그는 아래 [서버 로그](#서버-로그)에 있습니다.
- `The web-server device requires the Dart Debug Chrome extension …`는 flutter 도구의 안내이고 결과와 관계없습니다.
- 통과해도 테스트 이름별 줄은 나오지 않습니다. 실패하면 `Failure in method: <테스트 이름>`과 예외 내용이 나오고 종료 코드는 1입니다.
- 스크립트가 넘기는 `flutter drive` 인자 전체와 환경 변수는 [공통 문서의 실행](README.md#실행)에 있습니다.

### 한 파일만

경로를 주면 그 폴더나 파일만 돌립니다. 하위 폴더의 파일 하나를 줘도 스크립트가 진입 파일로 감싸므로 debug로 됩니다.

```bash
PLATFORM=web CHROMEDRIVER=<chromedriver 경로> tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104/clock_out_test.dart
```

```
flutter-e2e: 테스트 파일 1개를 integration_test/.flutter_e2e_web_47510.dart 로 묶어 돌림
flutter-e2e: 목 서버 http://127.0.0.1:62709 (mocks: <앱>/e2e/mocks)
flutter-e2e: chromedriver 157.0.8103.81 포트 62711
…
All tests passed.
Application finished.
flutter-e2e: 서버 로그 <앱>/build/mock-server.log
```

위는 v0.3.0 스크립트로 `integration_test/att_103/gamma_test.dart`를 준 실제 출력입니다(`flutter drive` 줄은 줄임).

- `flutter drive`에는 테스트 이름으로 고르는 옵션(`--plain-name` 등)이 없습니다(`flutter drive --help`에 없음). 파일이나 폴더 단위로 고르거나 `e2eTest`의 `skip:`을 씁니다.
- 경로 뒤의 인자는 `flutter drive`로 넘어갑니다. `--profile`도 넘길 수 있지만 profile에서는 실패 메시지에 예외 내용이 빠집니다([6. 문제 해결](#6-문제-해결)).

### 창을 띄워 보기

```bash
PLATFORM=web WEB_HEADLESS=0 CHROMEDRIVER=<chromedriver 경로> tool/mock-server/scripts/flutter-e2e.sh
```

`--headless` 대신 `--no-headless`를 넘깁니다. v0.2.x 스크립트로 이 Mac에서 돌렸을 때 Chrome이 `--headless` 없이 떴고 `All tests passed.`였습니다. 그때 스크립트에는 E17이 있어서 첫 파일만 돈 것일 수 있습니다. v0.3.0 스크립트로는 **확인하지 않음**입니다.

### 서버 로그

`build/mock-server.log`에 남습니다. 앱 요청마다 티켓이 찍혀야 하고, 폴더째 돌렸으면 파일마다의 요청 줄이 있어야 합니다. 아래는 [4. 실행](#스크립트로-전체-실행)의 실행(테스트 파일 셋)에서 기동 줄을 뺀 로그 전체입니다. `/mark/…` 줄은 각 파일의 `setUp`·`tearDown`이 부른 것입니다.

```
200 GET /mark/f1-setup ticket=- -> common/mark/f1-setup.GET.json
reset: ATT-101 (_sequence 카운터, 시나리오)
200 GET /alpha ticket=ATT-101 -> ATT-101/alpha.GET.json
200 GET /mark/f1-teardown ticket=- -> common/mark/f1-teardown.GET.json
200 GET /mark/f1-setup ticket=- -> common/mark/f1-setup.GET.json
reset: ATT-101 (_sequence 카운터, 시나리오)
200 GET /alpha2 ticket=ATT-101 -> ATT-101/alpha2.GET.json
200 GET /mark/f1-teardown ticket=- -> common/mark/f1-teardown.GET.json
200 GET /mark/f2-setup ticket=- -> common/mark/f2-setup.GET.json
reset: ATT-102 (_sequence 카운터, 시나리오)
scenario: ATT-102 -> later
200 GET /beta ticket=ATT-102 scenario=later -> ATT-102/_scenarios/later/beta.GET.json
200 GET /mark/f2-teardown ticket=- -> common/mark/f2-teardown.GET.json
200 GET /mark/f2-setup ticket=- -> common/mark/f2-setup.GET.json
reset: ATT-102 (_sequence 카운터, 시나리오)
200 GET /beta ticket=ATT-102 -> ATT-102/beta.GET.json
200 GET /mark/f2-teardown ticket=- -> common/mark/f2-teardown.GET.json
200 GET /mark/f3-setup ticket=- -> common/mark/f3-setup.GET.json
reset: ATT-103 (_sequence 카운터, 시나리오)
200 GET /gamma ticket=ATT-103 -> ATT-103/gamma.GET.json
200 GET /mark/f3-teardown ticket=- -> common/mark/f3-teardown.GET.json
```

v0.2.x 스크립트로 같은 폴더를 돌린 로그는 `scenario: ATT-102 -> later`에서 끝났습니다(둘째 파일의 첫 테스트가 요청하기 전). 아래는 `v0.1.0` 때 앱의 로그입니다.

```
reset: ATT-104 (_sequence 카운터, 시나리오)
200 GET /attendance/today ticket=ATT-104 -> ATT-104/attendance/today.GET.json
200 POST /attendance/clock-out ticket=ATT-104 -> ATT-104/attendance/clock-out.POST.json
scenario: ATT-104 -> clocked-out (ATT-104/attendance/clock-out.POST.json)
200 GET /attendance/today ticket=ATT-104 scenario=clocked-out -> ATT-104/_scenarios/clocked-out/attendance/today.GET.json
```

- `ticket=`이 빠져 있으면 `X-Jira-Ticket`이 서버에 닿지 않은 것입니다.
- 브라우저의 preflight(OPTIONS)는 로그에 찍히지 않습니다.

### 스크립트 없이

권하지 않습니다. 서버, chromedriver, `flutter drive`를 각각 띄워야 하고, [3-2](#3-2-스크립트가-만드는-파일)의 진입 파일과 드라이버 파일을 앱 저장소에 직접 만들어야 합니다.
아래는 `v0.1.0` 때 앱 저장소에 두 파일(`test_driver/integration_test.dart`, `integration_test/all_tests.dart`)을 손으로 두고 돌려 `All tests passed.`, 종료 코드 0이었던 순서입니다.

```bash
# 터미널 1: 목 서버. 첫 줄의 포트를 본다
PORT=0 MOCKS_DIR=e2e/mocks python3 tool/mock-server/server.py
# mock-server: http://localhost:55633

# 터미널 2
<chromedriver 경로> --port=4444

# 터미널 3: 배너의 포트를 127.0.0.1 로 넘긴다
flutter drive --driver=<드라이버 파일> --target=<integration_test 바로 아래의 진입 파일> \
  -d web-server --dart-define=MOCK_BASE_URL=http://127.0.0.1:55633
```

- 진입 파일을 손으로 둔다면 [3-2](#3-2-스크립트가-만드는-파일)처럼 `main()` 첫 줄(`group` 밖)에서 `IntegrationTestWidgetsFlutterBinding.ensureInitialized()`를 부릅니다. 첫 파일의 `group` 안에서 처음 만들어지면 둘째 파일부터 결과에 들어가지 않습니다. `v0.1.0` 때의 `all_tests.dart`가 어떻게 생겼는지는 남아 있지 않아 확인하지 않았습니다.
- `flutter drive`는 `--driver-port`를 주지 않으면 4444번의 chromedriver를 봅니다.
- `MOCK_BASE_URL`을 빼면 `mockBaseUrl`은 웹에서 `http://127.0.0.1:3000`을 봅니다(`mock_server_flutter.dart`의 `mockBaseUrl`). 3000번에 서버를 띄웠을 때만 뺍니다.
- 서버를 백그라운드로 띄워 출력을 파일로 받을 때는 `PYTHONUNBUFFERED=1`을 줍니다. 없으면 배너가 파일에 늦게 써집니다(`scripts/flutter-e2e.sh`의 주석과 같은 이유).

### 손으로 앱 띄우기

[3-3](#3-3-선택-손으로-띄울-때-libmaindart)을 한 앱에서 씁니다(`v0.1.0` 때 확인).

```bash
PORT=0 MOCKS_DIR=e2e/mocks python3 tool/mock-server/server.py          # 다른 터미널. 배너의 포트를 본다
flutter run -d web-server --web-port=8123 --web-hostname=127.0.0.1 \
  --dart-define=MOCK_BASE_URL=http://127.0.0.1:55633 --dart-define=JIRA_TICKET=ATT-104
# lib/main.dart is being served at http://127.0.0.1:8123
```

- Chrome에서 `http://127.0.0.1:8123`을 엽니다. 서버 콘솔에 `200 GET /attendance/today ticket=ATT-104 -> ATT-104/attendance/today.GET.json`이 찍히면 붙은 것입니다.
- 개발자 도구의 Network 탭에서 응답 헤더 `x-mock-file`을 봅니다.
- `flutter run -d chrome`으로 띄우는 것은 **확인하지 않음**입니다.

## 5. CI

**아래는 실행해 보지 않은 예시입니다(확인하지 않음).** 액션 버전과 러너에 깔린 도구는 각 문서와 맞춰 보고 씁니다.

- 러너는 `ubuntu-latest`입니다. 웹은 에뮬레이터나 시뮬레이터가 없어서 macOS 러너가 필요 없습니다.
- "기기"는 chromedriver가 띄우는 headless Chrome입니다. 따로 켜는 단계가 없습니다.
- 러너에 Chrome이 깔려 있다고 보고, 그 버전에 맞는 chromedriver를 `@puppeteer/browsers`로 받습니다. `google-chrome --version`의 출력 꼴과 설치 경로는 **확인하지 않음**입니다.
- 스크립트는 Linux에서 PATH의 `google-chrome` 등으로 Chrome 버전을 읽습니다. 찾지 못하면 경고만 하고 계속합니다(스크립트 코드 기준). 다른 위치의 Chrome이면 `CHROME_EXECUTABLE`로 줍니다.

```yaml
# .github/workflows/e2e.yml (앱 저장소)
name: e2e
on: [pull_request]
jobs:
  web:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          submodules: true              # 서브모듈 저장소가 비공개면 읽을 수 있는 token 이 필요하다
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
      - run: flutter pub get
      - run: dart run mock_server_client:check_e2e_mocks   # 실패하면 브라우저를 띄우지 않는다
      - name: chromedriver 받기
        run: |
          CHROME_VERSION=$(google-chrome --version | awk '{print $3}')
          npx -y @puppeteer/browsers install "chromedriver@$CHROME_VERSION" --path "$RUNNER_TEMP/cd"
          echo "CHROMEDRIVER=$(find "$RUNNER_TEMP/cd" -type f -name chromedriver | head -1)" >> "$GITHUB_ENV"
      - run: PLATFORM=web E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh
      - if: always()
        uses: actions/upload-artifact@v4
        with:
          name: mock-server-log-web
          path: build/mock-server.log
```

- `@puppeteer/browsers install`의 `--path`는 이 Mac에서 확인했습니다. 그 폴더 아래 `chromedriver/<플랫폼>-<버전>/…/chromedriver`에 받습니다. 러너에서는 **확인하지 않음**입니다.
- 스크립트 줄은 이 Mac에서 같은 모양(`PLATFORM=web E2E_STRICT_LOG=1`, 경로 없음)으로 v0.3.0 스크립트를 돌려 종료 코드 0이었고, 서버 로그에 테스트 파일 셋의 요청 줄이 모두 있었습니다([1. 한눈에](#이-mac에서-확인한-것)의 2026-12-03 표). v0.2.x 스크립트로 이 잡이 통과했다면 첫 파일만 돈 것일 수 있습니다.
- 잡마다 서버가 따로 뜨므로 다른 플랫폼 잡과 병렬로 돌려도 상태가 섞이지 않습니다.

## 6. 문제 해결

### 일부러 재현한 것: 하위 폴더의 테스트 파일을 debug로 바로 실행

스크립트 없이 `flutter drive`를 부를 때 가장 먼저 부딪히는 실패입니다. `v0.1.0` 때 저장소 README의 폴더 구조(`integration_test/att_104/…`와 `integration_test/support/app.dart`)를 그대로 쓰고, 테스트 파일을 `flutter drive`의 대상으로 바로 줬습니다.

```
Launching integration_test/att_104/clock_out_test.dart on Web Server in debug mode...
Waiting for connection from debug service on Web Server...
org-dartlang-app:///clock_out_test.dart:6:8: Error: Error when reading 'org-dartlang-app:///support/app.dart': File not found
import '../support/app.dart';
       ^
org-dartlang-app:///clock_out_test.dart:16:11: Error: Method not found: 'pumpApp'.
    await pumpApp(tester);
          ^^^^^^^
…
Failed to compile application.
Application exited before the test started. Check web driver logs for possible application-side errors.
```

`org-dartlang-app:///clock_out_test.dart`처럼 대상 파일의 폴더가 뿌리가 되어, 그 위의 `support/`를 읽지 못합니다.
스크립트는 대상을 `integration_test/` 바로 아래의 진입 파일로 감싸므로 이 실패가 없습니다. 지금 스크립트로 같은 파일을 줬을 때 통과했습니다([4. 실행](#한-파일만)).

### 일부러 재현한 것: 목 파일 없는 요청

`x-mock-file` 헤더를 브라우저에서 못 읽으면 빠진 목을 못 잡고 조용히 통과합니다. 웹에서도 잡히는지 확인하려고 `v0.1.0` 때 목이 없는 `GET /notices`를 보내는 `e2eTest`를 돌렸습니다.

```
Failure in method: ATT-104 목 없는 요청은 실패해야 한다
══╡ EXCEPTION CAUGHT BY FLUTTER TEST FRAMEWORK ╞═════════════════
The following MockServerException was thrown running a test:
목 파일 없이 200 {} 를 받은 요청 1건:
  GET /notices (ticket=ATT-104, scenario=기본)
mocks/ATT-104/ 나 mocks/common/ 에 <endpoint>.<METHOD>.json 을 추가하거나
allow 에 넣는다
…
200 GET /notices ticket=ATT-104 -> (없음, {})
```

마지막 줄은 서버 로그 검사가 찍은 것입니다. 지금 스크립트는 이 줄 뒤에 `flutter-e2e: 경고: 목 파일이 없는 요청이 있음 (위 줄. 서버는 200 {} 를, STRICT=1 이면 404 오류를 준다)`을 찍고, `E2E_STRICT_LOG=1`이면 종료 코드 3으로 끝납니다(공통 문서의 실행).

위 출력은 `v0.1.0` 때 것입니다. 지금 패키지(`v0.3.0`)의 메시지는 셋째 줄부터 다릅니다. 이 패키지는 서버의 목 폴더 경로를 모르므로 `mocks/ATT-104/`라고 짐작하지 않고, 넣을 곳은 `e2eTest`의 매개변수 이름(`allowMissing`)으로 말합니다. 아래는 v0.3.0 스크립트와 패키지로 웹 빌드에서 받은 실제 출력입니다(티켓 `ATT-150`의 확인용 테스트. 메시지는 flutter가 줄을 접어 찍었습니다).

```
Failure in method: ATT-150 응답 파일이 정한 500 과 목 없는 요청
══╡ EXCEPTION CAUGHT BY FLUTTER TEST FRAMEWORK ╞═════════════════
The following MockServerException was thrown running a test:
목 파일 없이 200 {} 를 받은 요청 1건:
  GET /notices (ticket=ATT-150, scenario=기본)
목 폴더(서버의 MOCKS_DIR)의 ATT-150/ 나 common/ 에
<endpoint>.<METHOD>.json 을 추가하거나 e2eTest 의
allowMissing(verifyNoMissingMocks 는 allow)에 넣는다
…
Application finished.
flutter-e2e: 테스트가 실패함. 서버 로그의 오류 응답 1줄 (전체: <앱>/build/mock-server.log):
  404 POST /_mock/scenario/clocked_out ticket=ATT-150: 시나리오 폴더가 없음: ATT-150/_scenarios/clocked_out
200 GET /notices ticket=ATT-150 -> (없음, {})
flutter-e2e: 경고: 목 파일이 없는 요청이 있음 (위 줄. 서버는 200 {} 를, STRICT=1 이면 404 오류를 준다)
```

- 같은 파일의 다른 테스트가 시나리오 이름을 틀리게 썼습니다(`scenario: 'clocked_out'`, 폴더는 `clocked-out`). 그 테스트는 `시나리오 폴더가 없음: ATT-150/_scenarios/clocked_out (있는 것: clocked-out)`으로 실패했고, 서버의 404 줄이 실패 요약에 나왔습니다.
- 첫 테스트는 응답 파일이 `_mock.status: 500`으로 정한 `GET /boom`도 불렀습니다. 서버 로그의 그 줄(`500 GET /boom ticket=ATT-150 -> ATT-150/boom.GET.json`)은 요약에 넣지 않습니다.
- 200 `{}`를 받은 목 없는 요청 줄은 서버가 만든 오류가 아니라서 실패 요약이 아니라 그 뒤의 경고에 찍힙니다. 서버를 `STRICT=1`로 띄웠다면 그 줄은 실패 요약에 나오고 경고에서 다시 찍지 않습니다. 같은 파일을 `STRICT=1`로 돌린 실제 출력의 끝입니다.

  ```
  flutter-e2e: 테스트가 실패함. 서버 로그의 오류 응답 2줄 (전체: <앱>/build/mock-server.log):
    404 GET /notices ticket=ATT-150 -> (없음, 404 STRICT)
    404 POST /_mock/scenario/clocked_out ticket=ATT-150: 시나리오 폴더가 없음: ATT-150/_scenarios/clocked_out
  flutter-e2e: 경고: 목 파일이 없는 요청이 있음 (위 줄. 서버는 200 {} 를, STRICT=1 이면 404 오류를 준다)
  ```

서버를 `STRICT=1`로 띄웠으면 첫 줄이 `목 파일이 없어 404 오류를 받은 요청 1건 (서버가 STRICT=1):`이고, 200과 404가 섞이면 `목 파일이 없는 요청 2건 (200 {} 또는 STRICT=1 의 404 오류):`에 줄마다 상태 코드가 붙습니다(`GET /notices (ticket=ATT-104, scenario=기본, 404)`). 서버 로그 줄은 `404 GET /notices ticket=ATT-104 -> (없음, 404 STRICT)`입니다.

### 증상별 정리

`flutter-e2e:`로 시작하는 문구는 지금 스크립트로 이 Mac에서 재현했습니다(모두 빌드 전, 종료 코드 2). 나머지는 `v0.1.0` 때 본 것입니다. 확인하지 않은 부분은 그 칸에 **확인하지 않음**으로 적었습니다.

| 증상 | 원인 | 고치는 법 |
|---|---|---|
| `flutter-e2e: chromedriver 를 찾지 못함. Chrome 과 같은 버전을 받아 CHROMEDRIVER 로 준다:` 다음 줄 `npx -y @puppeteer/browsers install chromedriver@157.0.8103.81` | `CHROMEDRIVER`가 없고 PATH에도 `chromedriver`가 없음 | 찍힌 `npx` 명령으로 받고 마지막 줄의 경로를 `CHROMEDRIVER`로 준다([2. 준비물](#chromedriver-받기)) |
| `flutter-e2e: chromedriver 150.0.7000.1 가 Chrome 157.0.8103.81 과 주 버전이 다름. 같은 버전을 받아 CHROMEDRIVER 로 준다:` | Chrome이 업데이트되어 chromedriver와 주 버전이 달라짐(버전 150을 찍는 가짜 chromedriver로 재현) | 같은 줄에 찍힌 `npx` 명령으로 다시 받는다 |
| `flutter-e2e: CHROMEDRIVER 가 실행 파일이 아님: /nonexistent` | `CHROMEDRIVER` 경로가 틀림 | `npx`가 마지막 줄에 찍은 경로를 그대로 준다 |
| `flutter-e2e: WEB_HEADLESS 는 0 또는 1 (지금: yes)` | `WEB_HEADLESS`에 다른 값 | `0`(창 띄움) 또는 `1`(기본) |
| `flutter-e2e: PLATFORM=web 의 DEVICE 는 web-server 또는 chrome 만 된다 (지금: edge)` | `DEVICE`에 다른 값 | `DEVICE`를 뺀다(`web-server`) |
| `flutter-e2e: 대상이 없음: integration_test/nope.dart` | 준 경로가 없음 | 경로를 고친다 |
| `flutter-e2e: 경고: Chrome 버전을 알 수 없어 chromedriver(…)와 맞춰 보지 못함 (CHROME_EXECUTABLE 로 줄 수 있다)` | Chrome을 찾지 못함. 경고만 하고 계속한다(스크립트 코드 기준, 확인하지 않음) | `CHROME_EXECUTABLE=<Chrome 실행 파일>` |
| `Web devices are not supported for integration tests yet.` (종료 코드 1) | `flutter test -d chrome`이나 `flutter test --platform chrome`으로 integration_test를 돌림 | `PLATFORM=web`으로 스크립트를 쓴다 |
| `Error when reading 'org-dartlang-app:///support/app.dart': File not found`, `Failed to compile application.` | 스크립트 없이 하위 폴더의 테스트 파일을 debug로 바로 대상으로 줌 | 스크립트를 쓴다 |
| `Unable to start a WebDriver session for web testing.`, `Make sure you have the correct WebDriver server (e.g. chromedriver) running at 4444.` | 스크립트 없이 돌리는데 chromedriver가 4444에 떠 있지 않음 | 스크립트를 쓴다. 스크립트가 chromedriver를 띄운다 |
| `The following assertion was thrown running a test (but after the test had completed):` … `inTest is not true` | 앱이 보낸 요청의 응답이 오기 전에 테스트 본문이 끝남. 응답이 테스트가 끝난 뒤 화면을 바꿈. `pumpApp`만 부르고 아무것도 기다리지 않는 테스트에서 봄 | 본문 끝에서 `waitFor`로 화면이 바뀌기를 기다린다 |
| `목 서버에 닿지 않음: http://127.0.0.1:59675 (ClientException: Failed to fetch, uri=http://127.0.0.1:59675/_mock/reset)` | `MOCK_BASE_URL`의 포트에 서버가 없음 | 스크립트를 쓰거나 서버 배너의 포트를 넘긴다. 웹에서는 CORS 거부도 같은 `Failed to fetch`로 보이므로 브라우저 콘솔도 본다. 이 오류에는 `힌트:` 줄이 붙지 않는다([공통 문서의 테스트 쓰기](README.md#테스트-쓰기)) |
| `목 파일 없이 200 {} 를 받은 요청 1건:` | 그 요청의 목 파일이 없음 | 목 파일을 더하거나 `allowMissing`에 넣는다 |
| `목 파일이 없어 404 오류를 받은 요청 1건 (서버가 STRICT=1):` (Dart VM에서 받은 문구. 웹 빌드로는 **확인하지 않음**) | 서버를 `STRICT=1`로 띄웠고 그 요청의 목 파일이 없음 | 위와 같다 |
| `flutter-e2e: 테스트가 실패함. 서버 로그의 오류 응답 1줄 (전체: <앱>/build/mock-server.log):` 다음 줄 `  404 POST /_mock/scenario/clocked_out ticket=ATT-150: 시나리오 폴더가 없음: ATT-150/_scenarios/clocked_out` (v0.3.0 스크립트와 웹 빌드로 받음) | 테스트가 실패했고 그동안 서버가 오류 응답을 만들었다(응답 파일 오류 500, `STRICT=1`의 404, 관리 endpoint 오류, 400·403·405·413 등). 응답 파일이 정한 상태(5xx 포함)는 넣지 않는다. 앱이 500을 화면 문구로 바꿔 삼켰어도 여기서 원인이 보인다 | 줄의 목 파일이나 요청, 시나리오 이름을 고친다 |
| `MockServerException: reset 실패: 403 {` 다음 줄 `"mockError": "관리 endpoint 는 Origin 이 없는 요청이나 이 컴퓨터(localhost, 127.0.0.1, [::1])의 페이지에서만 부를 수 있음: Origin \"http://192.168.0.10:8123\". 다른 페이지에서 부르려면 서버를 ADMIN_ORIGINS=<Origin> 으로 띄운다(쉼표로 여럿, * 는 모두…` (Dart VM의 `MockServer`에 `Origin` 헤더를 직접 달아 받은 출력. 브라우저로는 **확인하지 않음**) | 앱 페이지를 `localhost`·`127.0.0.1`이 아닌 주소(LAN IP 등)로 열었다. 서버는 다른 호스트의 페이지가 관리 endpoint(`reset`, `scenario`, `routes`)를 부르지 못하게 막는다 | 스크립트를 쓴다(`localhost` 페이지). 손으로 띄울 때는 `--web-hostname=127.0.0.1`로 열거나, 서버를 `ADMIN_ORIGINS=http://192.168.0.10:8123`으로 띄운다 |
| 서버 로그(`build/mock-server.log`)에 `500 GET /attendance/today ticket=ATT-104: ATT-104/attendance/today.GET.json: _mock·body 와 같은 객체에 둘 수 없는 키: "status". 응답 본문은 "body" 안에 넣는다` (OS와 상관없는 줄이라 서버에 직접 요청해 받음. 이 OS의 앱으로는 확인하지 않음) | 응답 파일을 잘못 씀. v0.3.0부터 500 오류다 | [공통 문서의 목 파일 오류](README.md#목-파일-오류)대로 고친다. `python3 tool/mock-server/server.py --check e2e/mocks`로 한 번에 찾는다 |
| `Waiting for connection from debug service on Chrome...`에서 멈춤 | `flutter drive -d chrome`. 이 Mac에서는 debug, profile 모두 5분 넘게 멈춤. 원인은 **확인하지 않음** | `DEVICE`를 빼서 `web-server`로 돌린다 |
| 실패했는데 `Failure in method: <이름>`과 `end of failure 1`만 나오고 예외 내용이 없음 | `--profile`로 돌림 | `--profile`을 빼고 debug로 다시 돌린다 |
| 브라우저 콘솔: `… The value of the 'Access-Control-Allow-Origin' header in the response must not be the wildcard '*' when the request's credentials mode is 'include'.` | `v0.1.0` 서버에 쿠키를 싣는 요청을 보냄. 그 서버는 `*`만 보냄 | 서브모듈을 지금 태그로 올린다. 지금 서버는 `Origin`을 돌려준다 |
| 브라우저 콘솔: ``… from origin 'https://example.com' has been blocked by CORS policy: Permission was denied for this request to access the `loopback` address space.`` | https로 배포된 페이지가 내 컴퓨터의 http 목 서버를 부름 | 앱을 내 컴퓨터에서 http로 띄운다([한계](#7-한계)) |
| `localhost`로 붙는데 연결이 안 됨 | 서버는 IPv4로만 열림. `::1`로 가는 클라이언트는 실패(`curl -6`으로 확인). Chrome 157에서는 `localhost`도 됐음 | `127.0.0.1`을 쓴다 |

모든 OS에 공통인 스크립트 오류(`PLATFORM` 없음, 목 폴더 없음 등)는 [공통 문서의 실행](README.md#실행)의 종료 코드 표에 있습니다.

## 7. 한계

- **`flutter test`는 웹을 다루지 않습니다.** 웹은 스크립트가 `flutter drive`와 chromedriver로 돌립니다. 그래서 대상의 테스트 파일을 늘 진입 파일 하나로 묶고, 묶인 파일들은 앱 하나를 같이 씁니다([공통 문서의 테스트 파일을 묶어 돌릴 때](README.md#테스트-파일을-묶어-돌릴-때-macos-웹)).
- **테스트 이름으로 고르지 못합니다.** `flutter drive`에 이름 필터가 없습니다. 파일이나 폴더 단위로 고르거나 `e2eTest`의 `skip:`을 씁니다.
- **실패 줄에 파일 경로가 붙지 않습니다.** macOS와 달리 `Failure in method: <이름>`에는 묶을 때의 파일 경로가 없습니다. 어느 파일인지는 테스트 이름으로 찾습니다.
- **https로 배포된 페이지(미리보기 배포 등)에서 내 컴퓨터의 목 서버로 가는 요청은 자동화(headless) Chrome에서 막혔습니다.** `v0.1.0` 때 `https://example.com`에서 확인한 결과입니다. 서버를 바꿔도 브라우저가 막는 것이라 그대로입니다.
  - `127.0.0.1`과 `localhost`: ``Permission was denied for this request to access the `loopback` address space.``
  - 같은 망의 LAN IP: `Mixed Content: The page at 'https://example.com/' was loaded over HTTPS, but requested an insecure resource …` 경고 뒤에 ``Permission was denied for this request to access the `local` address space.``
  - 창이 있는 Chrome은 권한을 묻는 창을 띄워 허용할 수 있을 수 있습니다. **확인하지 않음**입니다.
  - 대안: 앱을 `flutter run -d web-server`로 내 컴퓨터에서 http로 띄웁니다. http 페이지에서 http 목 서버로 가는 요청은 막히지 않았습니다.
- **쿠키를 싣는 요청은 되지만 응답 파일에서 `cookie`·`authorization` 요청 헤더를 쓰지 않습니다.** 같은 컴퓨터의 다른 앱이 `127.0.0.1`에 심은 쿠키도 실려 오고, 개발자가 연 아무 페이지나 그 응답을 읽을 수 있습니다([DESIGN §9](../DESIGN.md#9-보안-모델)).
- **다른 컴퓨터나 휴대폰 브라우저에서 내 컴퓨터의 목 서버를 쓰는 경우는 확인하지 않음**입니다. 서버는 기본으로 `0.0.0.0`으로 열리지만, 앱 주소와 Chrome의 로컬 네트워크 접근 규칙을 따로 맞춰야 할 수 있습니다. 그 페이지가 관리 endpoint를 부르려면 서버를 `ADMIN_ORIGINS=<그 페이지의 Origin>`으로 띄워야 합니다([DESIGN §9](../DESIGN.md#9-보안-모델)).
- **Chrome만 확인했습니다.** 스크립트는 `--browser-name=chrome`만 넘깁니다. `flutter drive --help`에는 `firefox`, `safari`(macOS만), `edge`(Windows만) 등이 있지만 **확인하지 않음**입니다.
- **인터셉터를 거치지 않는 요청은 테스트가 못 잡습니다.** `Image.network`, 다른 HTTP 클라이언트가 그렇습니다. 스크립트의 서버 로그 검사가 잡고, `E2E_STRICT_LOG=1`일 때만 실패로 칩니다. 이 검사는 `allowMissing`을 모릅니다. 웹에서 `Image.network`가 목 서버 이미지를 읽는지는 **확인하지 않음**입니다.
- **앱 쪽 상태는 앱이 초기화합니다.** 웹에서는 `localStorage`, IndexedDB, 쿠키가 여기에 들어갑니다. 서버는 티켓의 시나리오와 `_sequence`만 되돌립니다.
