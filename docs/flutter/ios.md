# Flutter 앱: iOS 시뮬레이터

> 이 문서는 **Flutter 앱**(Dart 코드, Dio, `integration_test`, `scripts/flutter-e2e.sh`)을 iOS 시뮬레이터에서 돌리는 방법입니다. 네이티브 iOS 앱(Swift)은 연동 방법(Dart 패키지, 실행 스크립트)이 다르므로 [저장소 README의 앱 종류별 연동](../../README.md#앱-종류별-연동)을 봅니다. 이 문서에서는 ATS 설정(3-3)만 같이 씁니다.

Flutter 앱의 E2E 테스트를 iOS 시뮬레이터로 돌릴 때 따라 하는 문서입니다.
여러 플랫폼이 같이 쓰는 단계는 [Flutter 공통 문서](README.md)(아래에서 "공통 문서")로 링크하고, 여기에는 iOS에서 다른 점만 자세히 씁니다.
다른 OS 문서는 [공통 문서의 OS별 안내](README.md#os별-안내)에 있습니다.

## 1. 한눈에

- **대상**: iOS 시뮬레이터만 다룹니다. iOS 실기기는 다루지 않습니다([7. 한계](#7-한계)).
- **앱 주소**: `http://127.0.0.1:<포트>`입니다.
  - 시뮬레이터 앱은 Mac의 네트워크를 그대로 씁니다. 그래서 시뮬레이터 안의 `127.0.0.1`이 곧 서버가 도는 Mac입니다.
  - Android처럼 `adb reverse`를 걸 일이 없습니다. 스크립트(`scripts/flutter-e2e.sh`)도 iOS에서는 걸지 않습니다.
  - 스크립트가 빈 포트로 서버를 띄우고 `--dart-define=MOCK_BASE_URL=http://127.0.0.1:<포트>`로 넘깁니다.
- **`localhost` 대신 `127.0.0.1`을 씁니다.** 서버는 IPv4로만 열립니다(`MOCK_HOST` 기본값 `0.0.0.0`, 스크립트도 `0.0.0.0`으로 띄운다).
  `localhost`는 먼저 IPv6 `::1`로 가서 거절당하고 `127.0.0.1`로 넘어갑니다([4-5. localhost 로 붙여 본 결과](#4-5-localhost-로-붙여-본-결과)).
  이 Mac에서는 Dio와 `cupertino_http` 모두 `localhost`로도 통과했습니다. 그래도 첫 연결이 한 번 거절되는 구조이고 클라이언트마다 다를 수 있으니 `127.0.0.1`을 씁니다.
- **iOS에서 하는 설정은 보통 없습니다.**
  - Dio 기본 어댑터(dart:io)는 ATS를 따르지 않습니다. 설정 없이 통과했습니다.
  - URLSession 계열인 `cupertino_http`도 iOS 27.2 시뮬레이터에서 `127.0.0.1`·`localhost`는 설정 없이 통과했습니다.
  - 루프백이 아닌 평문 HTTP 주소는 ATS가 막습니다(`code=-1022`). 그때만 Debug 구성에 ATS 예외를 넣습니다([3-3](#3-3-선택-urlsession-계열-클라이언트-ats-예외-debug만)).
  - WebView와 네이티브 SDK는 **확인하지 않음**입니다.
- **release 빌드는 건드리지 않습니다.** ATS 예외를 넣어도 Debug 구성의 Info.plist에만 넣습니다.

### 이 Mac에서 확인한 것

환경: macOS 27.2.1 (arm64), Xcode 27.2, iOS 27.2 시뮬레이터 런타임(iPhone 17, iPhone 18 Pro Max), Flutter 3.47.9 (Dart 3.13.7), Python 3.15.2, 이 저장소 `v0.1.0`.

| 한 일 | 결과 |
|---|---|
| `flutter create --platforms=ios`로 새 앱을 만들고 공통 문서와 이 문서대로 설정. 앱 화면(`lib/main.dart`), 테스트, 목 JSON은 공통 문서의 ATT-104 예시에 맞춘 것을 씀. 테스트 파일에는 공통 문서 예시의 2개에 확인용 테스트 1개(`모든 요청에 티켓 헤더가 붙는다`)를 더해서 이 문서의 출력은 `+3`으로 끝남. 공통 문서 예시 그대로면 `+2` | `flutter analyze` 문제 없음, `check_e2e_mocks` `ok` |
| 시뮬레이터를 켜지 않고 스크립트로 실행 | 실패. 오류는 [6. 문제 해결](#6-문제-해결)에 그대로 옮김 |
| iOS 설정 없이(Info.plist 그대로) 스크립트로 `integration_test/att_104` 실행 | 3개 모두 통과, 종료 코드 0 |
| `--plain-name '500'`으로 한 테스트만 실행 | 1개 통과 |
| `DEVICE`에 UDID 대신 이름(`iPhone 17`)을 줌 | 통과 |
| 스크립트 없이 서버를 직접 띄우고 `flutter test` 실행 | 3개 모두 통과 |
| `MOCK_BASE_URL=http://localhost:<포트>`로 실행 | 3개 모두 통과 |
| 따로 만든 앱에서 `cupertino_http`로 `127.0.0.1`, `localhost`, `http://example.com/` 요청 (ATS 설정 없음 / `NSAllowsLocalNetworking` / `NSAllowsArbitraryLoads`) | [3-3](#3-3-선택-urlsession-계열-클라이언트-ats-예외-debug만)의 표 |
| 같은 앱에서 dart:io `HttpClient`로 `http://example.com/` 요청 | 200. dart:io는 ATS를 따르지 않음 |
| Debug 구성만 `Info-Debug.plist`를 쓰게 하고 빌드 설정과 결과 앱 확인 | Debug만 `Info-Debug.plist`. release 빌드 앱에는 ATS 키가 없음 |
| 같은 설정을 `ios/Flutter/Debug.xcconfig`에 넣어 봄 | 효과 없음. 타깃 설정이 이김 |
| CI 잡의 시뮬레이터 켜기 단계와 엄격 모드 전체 실행을 이 Mac에서 실행 | 통과, 종료 코드 0 |
| GitHub Actions에서 CI 잡 실행 | **확인하지 않음** |
| iOS 실기기 | **확인하지 않음** |

위 표는 `v0.1.0` 스크립트로 한 것입니다. **지금 스크립트로 한 것** (2026-12-02):

환경: Flutter 3.47.9 (stable, Dart 3.13.7), iOS 27.2 시뮬레이터 `iPhone 17e`(`57ABB9F8-53C9-468D-826B-28AD1900B811`). `flutter create --platforms=ios --org com.example my_app`으로 새 앱을 만들고, 이 저장소의 작업 트리를 `tool/mock-server`에 복사해 `git init`과 커밋을 한 뒤 공통 문서대로 설정했습니다. iOS 설정은 하지 않았습니다. `integration_test/att_104/`에는 공통 문서 예시의 `clock_out_test.dart`(테스트 2개)와 확인용 `second_test.dart`(테스트 1개)를 두었습니다.

| 한 일 | 결과 |
|---|---|
| `flutter analyze`, `dart run mock_server_client:check_e2e_mocks` | `No issues found!`, `ok`(종료 코드 0) |
| 켜진 시뮬레이터가 없을 때 `DEVICE` 없이, 꺼진 시뮬레이터의 UDID, `DEVICE=nope`, `PLATFORM` 없음 | 모두 빌드 전에 종료 코드 2. 문구는 [6. 문제 해결](#6-문제-해결)과 같음 |
| `xcrun simctl bootstatus <UDID> -b` | 45초 걸려 켜짐 |
| `PLATFORM=ios DEVICE=<UDID> tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104` | `+3: All tests passed!`, 종료 코드 0. 첫 Xcode 빌드는 59.9초. 파일마다 따로 빌드하고, 테스트 줄 앞에 파일의 절대 경로가 붙음 |
| CI와 같은 꼴: `PLATFORM=ios E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh`(경로, `DEVICE` 없음) | `DEVICE 를 주지 않아 켜진 시뮬레이터 하나를 씀: 57ABB9F8-…`가 찍히고 `+3: All tests passed!`, 종료 코드 0 |
| `integration_test/att_104/clock_out_test.dart --plain-name '500'` | `+1: All tests passed!`, 종료 코드 0 |
| `DEVICE="iPhone 17e"`(이름)로 `second_test.dart` | `+1`, 종료 코드 0 |
| 가짜 flutter(`FLUTTER=echo`)로 소문자 UDID | 대문자 `-d 57ABB9F8-…`로 넘김 |
| 시뮬레이터를 켠 채 `DEVICE=nope` | 켜진 시뮬레이터 목록을 찍고 종료 코드 2 |
| 스크립트 없이 서버를 직접 띄우고 `flutter test`(4-4) | `+3: All tests passed!`, 종료 코드 0 |
| 스크립트 없이 `MOCK_BASE_URL`을 서버 없는 포트로 | `목 서버에 닿지 않음: …`과 `힌트: …` 줄, 종료 코드 1 |
| 모든 실행이 끝난 뒤 | `tool/mock-server`의 파일 체크섬이 그대로. `integration_test/.flutter_e2e_*` 파일이 남지 않음 |

- 켜진 시뮬레이터가 둘일 때와 `MOCK_BASE_URL=http://localhost:<포트>`는 이번에 돌리지 않았습니다(**확인하지 않음**).
- 아래 4장의 출력은 `v0.1.0` 스크립트로 받은 것입니다.

## 2. 준비물

| 도구 | 필요한 버전 | 확인 명령 | 이 Mac에서 본 값 |
|---|---|---|---|
| Xcode | iOS 빌드가 되는 버전 | `xcodebuild -version` | `Xcode 27.2` |
| iOS 시뮬레이터 런타임 | 아무 버전 하나 이상 | `xcrun simctl list runtimes` | `iOS 27.2 (27.2 - 24B8117) - com.apple.CoreSimulator.SimRuntime.iOS-27-2` |
| Flutter | 3.22 이상(Dart 3.4 이상) | `flutter --version` | `Flutter 3.47.9 • channel stable` |
| Python | 3.8 이상 | `python3 --version` | `Python 3.15.2` |
| curl | 아무 버전 | `curl --version` | `curl 8.7.1` |

- `flutter doctor`에 `[✓] Xcode - develop for iOS and macOS (Xcode 27.2)`가 나와야 합니다.
- 시뮬레이터가 켜져 있으면 `flutter devices`에 `(simulator)`로 끝나는 줄이 나옵니다([4-2](#4-2-시뮬레이터-찾고-켜기)).
- `adb`와 Android SDK는 필요 없습니다.
- 서명 인증서와 Apple 개발자 계정은 필요 없었습니다. 시뮬레이터 빌드는 서명 팀 없이 돌았습니다.
- CocoaPods는 필요 없었습니다. 빌드 뒤에도 `ios/Podfile`이 생기지 않았습니다. `cupertino_http` 플러그인을 더한 앱도 같았습니다. 앱이 이미 CocoaPods를 쓰면 그대로 둡니다(**확인하지 않음**).
- `flutter`가 PATH에 없으면 스크립트가 `fvm flutter`를 씁니다. 둘 다 없으면 `FLUTTER=<flutter 경로>`로 줍니다.

## 3. 앱에 한 번 하는 설정

### 3-1. 공통 단계 (공통 문서 그대로)

아래는 모든 플랫폼이 같습니다. 공통 문서를 따릅니다.

1. [서브모듈을 태그로 고정](README.md#처음-한-번-이-저장소-넣기)
2. [`pubspec.yaml`에 `dio`, `integration_test`, `mock_server_flutter` 넣기](README.md#처음-한-번-이-저장소-넣기)
3. [`analysis_options.yaml`에 `tool/mock-server/**` 빼기](README.md#처음-한-번-이-저장소-넣기)
4. [목 폴더 `e2e/mocks/` 만들기](README.md#처음-한-번-이-저장소-넣기)
5. [Dio를 밖에서 넣을 수 있게 하기](README.md#앱-쪽에-한-번-해-두는-것)
6. [`integration_test/support/app.dart`의 `pumpApp`과 테스트 파일](README.md#테스트-쓰기)

iOS에서 다르거나 덧붙일 점:

- **`analysis_options.yaml`**: `flutter create --platforms=ios` 템플릿에는 `exclude:` 목록이 이미 있습니다. 그 목록에 한 줄만 더합니다.

  ```yaml
  analyzer:
    exclude:
      - build/**
      - ios/**
      - tool/mock-server/**
  ```

- **`test/widget_test.dart`**: 템플릿의 `MyApp`을 씁니다. 앱을 `App(dio:)`로 바꿨다면 지우거나 고칩니다. 이 문서의 확인에서는 지웠습니다.
- **`ios/` 폴더가 없는 앱**: `flutter create --platforms=ios .`로 더할 수 있습니다. 이 문서의 확인은 새 앱(`flutter create --platforms=ios --org com.example my_app`)으로 했고, 있던 앱에 더하는 것은 **확인하지 않음**입니다.
- **서브모듈**: 이 문서의 확인에서는 GitHub 대신 이 저장소의 로컬 경로로 `git submodule add`를 하고 `git -C tool/mock-server checkout v0.1.0`을 했습니다. GitHub 주소로 넣는 것은 **확인하지 않음**입니다.
- 서브모듈 안에서는 아무것도 하지 않습니다. 모든 단계와 실행을 마친 뒤 `git -C tool/mock-server status --short`는 비어 있었습니다.

### 3-2. Dio(dart:io)만 쓰는 앱: iOS 설정 없음

`ios/Runner/Info.plist`, Xcode 프로젝트, entitlements 모두 그대로 둡니다.

- 이유: Dio 기본 어댑터는 dart:io 소켓을 씁니다. ATS는 URLSession 같은 Apple 네트워크 API에 걸리는 정책이라 이 경로에는 걸리지 않습니다.
  이 Mac에서 dart:io `HttpClient`로 `http://example.com/`에 보낸 요청은 200이었습니다. 같은 앱 설정에서 `cupertino_http`의 같은 요청은 ATS에 막혔습니다(`code=-1022`).
- 확인: `flutter create`가 만든 Info.plist(`NSAppTransportSecurity` 없음) 그대로 [4-3](#4-3-스크립트로-실행)의 실행이 통과했습니다.

Android의 `network_security_config.xml`, macOS의 `DebugProfile.entitlements`는 iOS에 필요 없습니다.

### 3-3. (선택) URLSession 계열 클라이언트: ATS 예외 (Debug만)

`cupertino_http`, 네이티브 SDK, WebView처럼 URLSession을 쓰는 요청은 ATS를 따릅니다.

**언제 필요한가.** 이 Mac(iOS 27.2 시뮬레이터)에서 `cupertino_http`로 확인한 결과입니다. 서버는 `PORT=3123`으로 띄웠습니다.

| Debug Info.plist의 ATS 설정 | `http://127.0.0.1:3123` | `http://localhost:3123` | `http://example.com/` (루프백 아님) |
|---|---|---|---|
| 없음 | 200 | 200 | 실패 `code=-1022` |
| `NSAllowsLocalNetworking = YES` | 200 | 200 | 실패 `code=-1022` |
| `NSAllowsArbitraryLoads = YES` | 200 | 200 | 200 |

- 스크립트가 넘기는 주소(`127.0.0.1`)는 ATS 설정 없이 됩니다. 그래서 이 단계는 보통 필요 없습니다.
- 앱이 루프백이 아닌 평문 HTTP 주소(다른 호스트, Mac의 LAN IP 등)로 URLSession 요청을 보낼 때 필요합니다. 증상은 [6. 문제 해결](#6-문제-해결)의 `-1022` 오류입니다.
- `NSAllowsLocalNetworking`이 LAN IP(`192.168.x.x`)까지 열어 주는지는 **확인하지 않음**입니다. 이 Mac은 방화벽 때문에 LAN IP로 서버에 닿지 않았습니다(Mac 자신의 `curl`도 시간 초과).
- 다른 iOS 런타임에서 루프백도 막히는지는 **확인하지 않음**입니다. 막히면 아래 방법으로 `NSAllowsLocalNetworking`부터 넣어 봅니다.

**Debug 구성에만 넣는 방법.** Debug 구성이 다른 Info.plist 파일을 보게 합니다. Profile·Release는 원래 `Info.plist`를 그대로 씁니다.

1. 앱 루트에서 Info.plist를 복사하고 ATS 키를 더합니다.

   ```bash
   cp ios/Runner/Info.plist ios/Runner/Info-Debug.plist
   plutil -insert NSAppTransportSecurity -dictionary ios/Runner/Info-Debug.plist
   plutil -insert NSAppTransportSecurity.NSAllowsLocalNetworking -bool YES ios/Runner/Info-Debug.plist
   plutil -lint ios/Runner/Info-Debug.plist        # ios/Runner/Info-Debug.plist: OK
   ```

   두 파일의 차이는 이것뿐입니다(`diff ios/Runner/Info.plist ios/Runner/Info-Debug.plist`).

   ```xml
   <key>NSAppTransportSecurity</key>
   <dict>
       <key>NSAllowsLocalNetworking</key>
       <true/>
   </dict>
   ```

   `NSAllowsLocalNetworking`으로 안 되는 주소면 같은 자리에 `NSAllowsArbitraryLoads`를 넣습니다(`plutil -insert NSAppTransportSecurity.NSAllowsArbitraryLoads -bool YES ios/Runner/Info-Debug.plist`). 모든 평문 HTTP를 여는 키라서 Debug 파일에만 둡니다.

2. Runner 타깃의 Debug 구성만 `INFOPLIST_FILE`을 바꿉니다.
   - Xcode에서 `ios/Runner.xcworkspace`를 열고 Runner 타깃 → Build Settings에서 `INFOPLIST_FILE`을 찾아 Debug 줄만 `Runner/Info-Debug.plist`로 바꿉니다. Xcode 화면에서 고치는 것은 **확인하지 않음**이고, 이 문서의 확인은 아래 결과와 같게 `project.pbxproj`를 고쳐서 했습니다.
   - 결과로 `ios/Runner.xcodeproj/project.pbxproj`에서 Runner 타깃의 Debug 블록(`baseConfigurationReference`가 `Debug.xcconfig`인 블록)의 한 줄만 바뀝니다. Release·Profile 블록과 RunnerTests 타깃은 그대로입니다.

     ```
     INFOPLIST_FILE = "Runner/Info-Debug.plist";
     ```

   - `Info-Debug.plist`를 Copy Bundle Resources나 타깃 멤버십에 넣지 않습니다. 빌드 설정만으로 쓰입니다.
   - `ios/Flutter/Debug.xcconfig`에 `INFOPLIST_FILE = Runner/Info-Debug.plist`를 넣는 방법은 쓰지 않습니다. 타깃의 `INFOPLIST_FILE = Runner/Info.plist`가 xcconfig 값보다 먼저라서 효과가 없습니다. 이 Mac에서 넣어 봤을 때 Debug의 `-showBuildSettings`는 그대로 `Runner/Info.plist`였습니다.

3. 적용됐는지 확인합니다.

   ```bash
   # 구성별 빌드 설정
   for c in Debug Profile Release; do printf "%s: " $c; xcodebuild -project ios/Runner.xcodeproj -target Runner -configuration $c -showBuildSettings 2>/dev/null | grep -E "^\s*INFOPLIST_FILE ="; done
   ```

   ```
   Debug:     INFOPLIST_FILE = Runner/Info-Debug.plist
   Profile:     INFOPLIST_FILE = Runner/Info.plist
   Release:     INFOPLIST_FILE = Runner/Info.plist
   ```

   ```bash
   # flutter test 로 시뮬레이터에 올린 앱 (테스트를 한 번 돌린 뒤)
   plutil -p build/ios/iphonesimulator/Runner.app/Info.plist | grep -A3 NSAppTransport
   #   "NSAppTransportSecurity" => {
   #     "NSAllowsLocalNetworking" => true
   #   }

   # release 빌드에는 없다
   flutter build ios --release --no-codesign
   plutil -p build/ios/iphoneos/Runner.app/Info.plist | grep -c -E "NSAppTransportSecurity|NSAllowsLocalNetworking"
   # 0
   ```

**왜 Debug만인가.**

- `flutter test`로 시뮬레이터에서 돌리는 E2E는 Debug 구성으로 빌드됩니다. `flutter test --release`, `flutter test --profile`은 `Could not find an option named "--release".`(`--profile`도 같은 꼴)로 거절됩니다.
- 시뮬레이터는 profile 모드를 받지 않습니다. `flutter build ios --simulator --profile`은 `Profile mode is not supported for simulators.`로 끝났습니다. 그래서 Profile 구성에는 넣을 이유가 없습니다.
- Flutter 템플릿에서 Profile 구성은 `Release.xcconfig`를 씁니다. Profile도 release 쪽으로 보고 그대로 둡니다.

**주의.**

- Info.plist를 고칠 때는 `Info-Debug.plist`도 같이 고칩니다. 둘이 어긋나면 Debug에서만 다른 앱이 됩니다.
- `Debug-dev`처럼 flavor별 Debug 구성이 있으면 그 구성마다 같은 줄을 바꿉니다(**확인하지 않음**).

## 4. 실행

모든 명령은 앱 루트(`pubspec.yaml`이 있는 곳)에서 돌립니다.

### 4-1. 기기 없이 먼저 검사

```bash
dart run mock_server_client:check_e2e_mocks
# ok
```

목 폴더와 테스트가 맞지 않으면 여기서 멈춥니다. 시뮬레이터를 켜기 전에 돌립니다. 검사 항목은 [공통 문서의 기기 없이 검사](README.md#기기-없이-검사)에 있습니다.

### 4-2. 시뮬레이터 찾고 켜기

스크립트의 `DEVICE`에는 켜진(Booted) 시뮬레이터의 UDID를 줍니다.

- 스크립트는 빌드 전에 `xcrun simctl list devices`의 iOS 시뮬레이터 중 켜진 것만 봅니다. 꺼져 있으면 켜는 명령을 찍고 종료 코드 2로 멈춥니다.
- UDID는 대소문자를 가리지 않고, 시뮬레이터 이름을 그대로 줘도 됩니다. 스크립트가 UDID로 바꿔 `-d`로 넘깁니다.
- `DEVICE`를 빼면 켜진 iOS 시뮬레이터가 하나일 때 그것을 쓰고 `flutter-e2e: DEVICE 를 주지 않아 켜진 시뮬레이터 하나를 씀: <UDID>`를 찍습니다. 없거나 둘 이상이면 종료 코드 2입니다.
- 위 세 가지는 가짜 flutter로 확인했습니다([1. 한눈에](#이-mac에서-확인한-것)).

```bash
xcrun simctl list devices available       # 켤 수 있는 시뮬레이터와 UDID
#     iPhone 17 (ADC1138F-9DC8-4244-8208-FFA4015FCD11) (Shutdown)

xcrun simctl bootstatus <UDID> -b         # 켜고, 다 켜질 때까지 기다린다
#   ... Elapsed=00:06.
#   	Finished

xcrun simctl list devices booted          # 켜진 것만
#     iPhone 17 (ADC1138F-9DC8-4244-8208-FFA4015FCD11) (Booted)

flutter devices
#   iPhone 17 (mobile)          • ADC1138F-9DC8-4244-8208-FFA4015FCD11 • ios            • com.apple.CoreSimulator.SimRuntime.iOS-27-2 (simulator)
```

- UDID는 Mac마다 다릅니다. 출력의 값은 이 Mac의 것이고, 명령의 `<UDID>`에는 자기 Mac의 값을 넣습니다.
- `bootstatus -b`는 꺼져 있으면 켜고, 부팅이 끝날 때까지 기다립니다(`xcrun simctl help bootstatus`). 이미 켜져 있으면 `Device already booted, nothing to do.`를 찍고 종료 코드 0으로 끝납니다. `xcrun simctl boot`는 기다리지 않으므로 이 문서는 `bootstatus -b`를 씁니다.
- Simulator 앱 창을 열지 않아도 테스트가 돌았습니다.
- `DEVICE`에 이름(`DEVICE="iPhone 17"`)을 줘도 통과했습니다(`v0.1.0`). 같은 이름의 켜진 시뮬레이터가 둘 이상이면 지금 스크립트는 UDID로 달라며 멈춥니다(스크립트 코드 기준, 확인하지 않음). 그래서 UDID를 씁니다.
- 켜진 시뮬레이터 목록을 JSON으로 볼 수도 있습니다.

  ```bash
  xcrun simctl list devices booted -j | python3 -c 'import json,sys; [print(d["name"], d["udid"]) for r in json.load(sys.stdin)["devices"].values() for d in r]'
  # iPhone 17 ADC1138F-9DC8-4244-8208-FFA4015FCD11
  ```

### 4-3. 스크립트로 실행

```bash
PLATFORM=ios DEVICE=<UDID> tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104
```

성공하면 이렇게 나옵니다(`v0.1.0` 스크립트로 받은 출력. 경로는 `<앱>`으로 줄임). 처음 빌드는 이 Mac에서 25초쯤 걸렸습니다. v0.3.0 스크립트로 테스트 파일 셋을 폴더째 돌린 실행(2026-12-03, iPhone 17, iOS 27.2)도 종료 코드 0이었습니다. 그때는 테스트 줄 앞에 파일의 절대 경로가 붙고, 파일마다 `Xcode build done.`이 한 번씩 찍혔습니다.

```
flutter-e2e: 목 서버 http://127.0.0.1:55705 (mocks: <앱>/e2e/mocks)
00:00 +0: loading <앱>/integration_test/att_104/clock_out_test.dart
Running Xcode build...
Xcode build done.                                           24.9s
00:00 +0: ATT-104 근무 중에 퇴근을 누르면 퇴근함으로 바뀐다
00:00 +1: ATT-104 [server-error] 오늘 근무 조회가 500 이면 오류 문구
00:01 +2: ATT-104 모든 요청에 티켓 헤더가 붙는다
00:01 +3: (tearDownAll)
00:02 +3: All tests passed!
flutter-e2e: 서버 로그 <앱>/build/mock-server.log
```

- 포트는 실행마다 바뀝니다. 3000번은 쓰지 않습니다.
- 경로를 빼면 `integration_test` 전체를 돌립니다. iOS는 테스트 파일을 묶지 않고 폴더를 그대로 `flutter test`에 넘깁니다.
- 서버 로그 `build/mock-server.log`에서 앱 요청이 어느 파일로 응답됐는지 봅니다.

  ```
  200 GET /attendance/today ticket=ATT-104 -> ATT-104/attendance/today.GET.json
  200 POST /attendance/clock-out ticket=ATT-104 -> ATT-104/attendance/clock-out.POST.json
  scenario: ATT-104 -> clocked-out (ATT-104/attendance/clock-out.POST.json)
  200 GET /attendance/today ticket=ATT-104 scenario=clocked-out -> ATT-104/_scenarios/clocked-out/attendance/today.GET.json
  ```

**한 테스트만.** 경로 뒤의 인자는 `flutter test`로 그대로 갑니다.

```bash
PLATFORM=ios DEVICE=<UDID> tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104/clock_out_test.dart --plain-name '500'
```

```
00:00 +0: ATT-104 [server-error] 오늘 근무 조회가 500 이면 오류 문구
00:00 +1: (tearDownAll)
00:01 +1: All tests passed!
```

**전체를 엄격하게 (CI와 같은 명령).** 서버 로그에 목 없이 `{}`를 받은 요청이 있으면 종료 코드 3입니다.

```bash
PLATFORM=ios DEVICE=<UDID> E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh
# 00:01 +3: All tests passed!   (종료 코드 0)
```

### 4-4. 스크립트 없이

서버를 직접 띄우고 `flutter test`에 같은 포트를 넘깁니다. 이 Mac은 3000번을 다른 용도로 쓰고 있어서 3123번으로 확인했습니다.

```bash
PORT=3123 MOCKS_DIR=e2e/mocks python3 tool/mock-server/server.py      # 다른 터미널. 첫 줄 mock-server: http://localhost:3123
flutter test integration_test/att_104 -d <UDID> --dart-define=MOCK_BASE_URL=http://127.0.0.1:3123
# 00:01 +3: All tests passed!
```

서버를 기본 포트 3000번으로 띄우면 `--dart-define`을 빼도 됩니다. `mockBaseUrl`이 `MOCK_BASE_URL`이 없을 때 iOS에서 `http://127.0.0.1:3000`을 보기 때문입니다(`mock_server_flutter.dart`의 `mockBaseUrl`). 3000번으로 돌린 것은 **확인하지 않음**입니다.

### 4-5. localhost 로 붙여 본 결과

서버가 IPv4로만 열린 것과 `localhost`가 어떻게 붙는지 이 Mac에서 본 것입니다.

```bash
lsof -nP -iTCP:3123 -sTCP:LISTEN
# Python  70135 ...  IPv4 ...  TCP *:3123 (LISTEN)

curl -q --noproxy '*' -sS -v -o /dev/null http://localhost:3123/_mock/routes
# *   Trying [::1]:3123...
# * connect to ::1 port 3123 from ::1 port 57046 failed: Connection refused
# *   Trying 127.0.0.1:3123...
# * Connected to localhost (127.0.0.1) port 3123
```

`flutter test ... --dart-define=MOCK_BASE_URL=http://localhost:3123`도 3개 모두 통과했습니다. 그래도 스크립트와 이 문서는 `127.0.0.1`을 씁니다.

### 4-6. 끝나고

직접 켠 시뮬레이터는 끕니다.

```bash
xcrun simctl shutdown <UDID>
```

## 5. CI

**아래 잡은 GitHub Actions에서 실행해 보지 않았습니다(확인하지 않음).**
"시뮬레이터 켜기" 단계의 명령은 `GITHUB_ENV`를 임시 파일로 두고 이 Mac에서 그대로 돌렸습니다. 이 Mac에서는 첫 iPhone으로 `iPhone 18 Pro Max`를 골라 27초 만에 켰고, 이어서 `check_e2e_mocks`(`ok`)와 엄격 모드 전체 실행(3개 통과, 종료 코드 0)이 통과했습니다.

```yaml
# .github/workflows/e2e.yml (앱 저장소)
name: e2e
on: [pull_request]
jobs:
  ios:
    runs-on: macos-latest               # 확인하지 않음: 러너 이미지의 Xcode·시뮬레이터 런타임
    steps:
      - uses: actions/checkout@v4
        with:
          submodules: true              # 서브모듈 저장소가 비공개면 읽을 수 있는 token 이 필요하다
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
      - run: flutter pub get
      - run: dart run mock_server_client:check_e2e_mocks   # 실패하면 시뮬레이터를 켜지 않는다
      - name: 시뮬레이터 켜기
        run: |
          UDID=$(xcrun simctl list devices available -j | python3 -c 'import json,sys; print(next(d["udid"] for r in json.load(sys.stdin)["devices"].values() for d in r if d["name"].startswith("iPhone")))')
          xcrun simctl bootstatus "$UDID" -b
          echo "SIM_UDID=$UDID" >> "$GITHUB_ENV"
      - run: PLATFORM=ios DEVICE="$SIM_UDID" E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh
      - if: always()
        uses: actions/upload-artifact@v4
        with:
          name: mock-server-log-ios
          path: build/mock-server.log
```

- **러너**: iOS 시뮬레이터는 macOS 러너에서만 돕니다. 러너 이미지마다 Xcode와 시뮬레이터 런타임이 다릅니다(**확인하지 않음**).
- **시뮬레이터 고르기**: 위 한 줄은 `available` 목록에서 이름이 `iPhone`으로 시작하는 첫 기기를 고릅니다. 런타임이 여럿이면 어느 것이 먼저 나올지 정해져 있지 않습니다. 특정 기기를 쓰려면 `d["name"] == "<기기 이름>"`으로 바꿉니다(러너에 있는 이름은 **확인하지 않음**).
- **`bootstatus -b`를 씁니다.** 부팅이 끝날 때까지 기다리고 나서 다음 단계로 갑니다. `xcrun simctl boot`만 쓸 때 부팅이 덜 끝난 채로 테스트가 시작되는지는 **확인하지 않음**입니다.
- **`DEVICE`를 줍니다.** 이 잡은 시뮬레이터 하나만 켜므로 `DEVICE`를 빼도 스크립트가 그것을 고르겠지만, 러너 이미지에 이미 켜진 시뮬레이터가 있으면 둘 이상이 되어 종료 코드 2로 멈춥니다(스크립트 코드 기준, 확인하지 않음).
- **서명**: 시뮬레이터 빌드라서 인증서를 넣는 단계를 두지 않았습니다. 이 Mac에서는 서명 설정 없이 빌드됐습니다. CI에서도 그런지는 **확인하지 않음**입니다.
- **확인하지 않음**: 액션 버전과 입력, 러너에서 걸리는 빌드 시간, 잡 시간 제한.
- 잡마다 서버가 따로 뜨므로 Android 잡과 함께 돌려도 상태가 섞이지 않습니다.

## 6. 문제 해결

### 일부러 재현한 것: 시뮬레이터를 켜지 않고 실행

iOS에서 가장 흔한 실수입니다. UDID는 맞지만 시뮬레이터가 꺼져 있는 상태로 스크립트를 돌렸습니다.

```bash
PLATFORM=ios DEVICE=ADC1138F-9DC8-4244-8208-FFA4015FCD11 tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104
```

```
flutter-e2e: DEVICE=ADC1138F-9DC8-4244-8208-FFA4015FCD11 시뮬레이터가 켜져 있지 않음: ADC1138F-9DC8-4244-8208-FFA4015FCD11 (Shutdown). 켜고 기다린다: xcrun simctl bootstatus ADC1138F-9DC8-4244-8208-FFA4015FCD11 -b
```

- 종료 코드는 2입니다. 서버를 띄우거나 빌드하기 전에 멈춥니다.
- 고치기: 찍힌 `xcrun simctl bootstatus <UDID> -b`로 켜고 다시 돌립니다.
- `v0.1.0` 스크립트는 기기를 미리 보지 않아서, 같은 실수가 빌드 단계의 `No supported devices found with name or id matching '<UDID>'.`(종료 코드 1)로 나왔습니다.

### 증상별 정리

모두 이 Mac에서 실제로 본 출력입니다. `flutter-e2e: DEVICE …`, `flutter-e2e: 켜진 …` 줄은 지금 스크립트로 받았고(종료 코드 2), 나머지는 `v0.1.0` 때 받았습니다. 표시한 한 줄은 스크립트 코드에서 옮겼습니다.

`목 서버에 닿지 않음` 오류에는 지금 클라이언트가 둘째 줄 `힌트: …`를 붙입니다. 아래 인용은 힌트가 생기기 전에 받은 것이라 첫 줄만 있습니다. 힌트의 내용은 [공통 문서의 테스트 쓰기](README.md#테스트-쓰기)에 있습니다.

| 증상 | 원인 | 고치기 |
|---|---|---|
| `flutter-e2e: DEVICE=<UDID 또는 이름> 시뮬레이터가 켜져 있지 않음: <UDID> (Shutdown). 켜고 기다린다: xcrun simctl bootstatus <UDID> -b` | 시뮬레이터가 꺼져 있음. 이름으로 줘도 같은 문구 | 찍힌 `bootstatus` 명령으로 켠다 |
| `flutter-e2e: DEVICE=nope 는 iOS 시뮬레이터에 없음(실기기는 안 된다). 켜진 시뮬레이터:` 다음 켜진 시뮬레이터 목록(없으면 `  (없음)`) | UDID나 이름이 틀렸거나 실기기의 ID를 줌 | `xcrun simctl list devices`로 UDID를 다시 확인한다. 실기기는 다루지 않는다([7. 한계](#7-한계)) |
| `flutter-e2e: 켜진 iOS 시뮬레이터가 없음. xcrun simctl list devices available 에서 고르고 xcrun simctl bootstatus <UDID> -b 로 켠다` | `DEVICE` 없이 돌렸는데 켜진 시뮬레이터가 없음 | [4-2](#4-2-시뮬레이터-찾고-켜기)대로 하나 켠다 |
| `flutter-e2e: 켜진 iOS 시뮬레이터가 <N>개라 고르지 못함. DEVICE=<UDID> 로 준다:` 다음 이름과 UDID 목록 (스크립트 코드에서 옮김, 확인하지 않음) | `DEVICE` 없이 돌렸는데 켜진 시뮬레이터가 둘 이상 | `DEVICE=<UDID>`를 준다 |
| `More than one device connected; please specify a device with the '-d <deviceId>' flag, or use '-d all' to act on all devices.` 종료 코드 1 | 스크립트 없이 `flutter test`를 `-d` 없이 돌렸는데 쓸 수 있는 기기가 여럿(시뮬레이터 두 대가 켜져 있을 때 봄) | `-d <UDID>`를 준다 |
| `flutter-e2e: PLATFORM=android\|ios\|macos\|web 가 필요함 (지금: ''). Android 만 주소가 달라서 꼭 정한다` 종료 코드 2 | `PLATFORM`이 없음 | `PLATFORM=ios` |
| `MockServerException`: `목 서버에 닿지 않음: http://127.0.0.1:3124 (ClientException with SocketException: Connection refused (OS Error: Connection refused, errno = 61), ...` | 스크립트 없이 돌렸는데 그 포트에 서버가 없음. `MOCK_BASE_URL`과 서버 `PORT`가 다를 때도 같음 | 서버를 같은 포트로 띄우거나 스크립트를 씁니다 |
| `NSErrorClientException: The resource could not be loaded because the App Transport Security policy requires the use of a secure connection. [domain=NSURLErrorDomain, code=-1022]` | URLSession 계열 클라이언트가 루프백이 아닌 평문 HTTP 주소로 요청함(`http://example.com/`으로 재현). `NSAllowsLocalNetworking`만으로는 그대로였음 | 주소를 `127.0.0.1`로 바꿉니다. 꼭 그 주소여야 하면 [3-3](#3-3-선택-urlsession-계열-클라이언트-ats-예외-debug만)대로 Debug에만 `NSAllowsArbitraryLoads` |
| `NSErrorClientException: The request timed out. [domain=NSURLErrorDomain, code=-1001]` (Mac의 LAN IP로 요청) | 이 Mac에서는 Mac 자신의 `curl`도 LAN IP로 시간 초과였고 macOS 방화벽이 켜져 있었음. 정확한 원인은 **확인하지 않음** | 시뮬레이터에서는 `127.0.0.1`을 씁니다 |
| `Profile mode is not supported for simulators.` | 시뮬레이터로 profile 빌드를 함 | 시뮬레이터 E2E는 Debug로 돕니다. 따로 할 일 없음 |
| 서버 로그(`build/mock-server.log`)에 `500 GET /attendance/today ticket=ATT-104: ATT-104/attendance/today.GET.json: _mock·body 와 같은 객체에 둘 수 없는 키: "status". 응답 본문은 "body" 안에 넣는다` (OS와 상관없는 줄이라 서버에 직접 요청해 받음. 이 OS의 앱으로는 확인하지 않음) | 응답 파일을 잘못 씀. v0.3.0부터 500 오류다 | [공통 문서의 목 파일 오류](README.md#목-파일-오류)대로 고친다. `python3 tool/mock-server/server.py --check e2e/mocks`로 한 번에 찾는다 |

스크립트 자체의 설정 오류(종료 코드 2)와 모든 플랫폼에 공통인 실수는 [공통 문서의 실행](README.md#실행) 절에 있습니다.

## 7. 한계

- **iOS 실기기는 다루지 않습니다.** 아래는 이 Mac에서 실행하지 않은 이유 정리이고 모두 **확인하지 않음**입니다.
  - 기기의 `127.0.0.1`은 기기 자신입니다. 스크립트는 `127.0.0.1`만 넘기므로 실기기에서는 서버에 닿지 않습니다.
  - Android의 `adb reverse`처럼 기기에서 Mac으로 포트를 돌려주는 기본 도구가 없습니다.
  - Mac의 LAN IP로 붙이려면 여러 가지가 겹칩니다. 기기와 Mac이 같은 망에 있어야 하고, Mac 방화벽이 Python으로 들어오는 연결을 허용해야 합니다(이 Mac에서는 LAN IP가 시간 초과였습니다). URLSession 계열은 LAN IP에 대한 ATS 예외가 필요하고, 앱이 로컬 네트워크에 접근할 때 iOS가 권한을 묻습니다. 테스트가 이 권한 창을 누를 수 없습니다.
  - `flutter test -d <실기기>`는 코드 서명이 필요합니다.
  - 대안: E2E는 시뮬레이터로 돌립니다. 실기기에서만 확인할 것은 앱 테스트 안의 in-process Fake로 응답을 주는 방법이 있습니다([저장소 README의 못 하는 것](../../README.md#못-하는-것)).
- **클라우드 기기 팜(Firebase Test Lab 등)도 다루지 않습니다.** 실기기와 같은 이유입니다([공통 문서의 한계](README.md#한계)).
- **확인한 런타임은 iOS 27.2 하나입니다.** 다른 런타임에서 ATS가 루프백을 막는지는 **확인하지 않음**입니다. 막히면 [3-3](#3-3-선택-urlsession-계열-클라이언트-ats-예외-debug만)의 방법을 씁니다.
- **인터셉터를 거치지 않는 요청은 테스트가 못 잡습니다.** `Image.network`, WebView, 네이티브 SDK의 요청이 그렇습니다. 스크립트의 서버 로그 검사가 잡고, `E2E_STRICT_LOG=1`일 때만 실패로 칩니다.
- **같은 시뮬레이터에서 두 실행을 동시에 돌리지 않습니다.** 앱 설치와 실행이 부딪힐 수 있습니다(공통 문서의 한계). 병렬로 돌리려면 시뮬레이터를 나누거나 CI 잡을 나눕니다. 이 Mac에서 동시 실행은 **확인하지 않음**입니다.
