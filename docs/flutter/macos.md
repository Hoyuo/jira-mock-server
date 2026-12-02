# Flutter 앱: macOS 데스크톱

> 이 문서는 **Flutter 앱**(Dart 코드, Dio, `integration_test`, `scripts/flutter-e2e.sh`)을 macOS 데스크톱 앱으로 돌리는 방법입니다. Flutter가 아닌 macOS 앱은 이 문서의 대상이 아닙니다. [저장소 README의 앱 종류별 연동](../../README.md#앱-종류별-연동)을 봅니다.

Flutter 앱의 E2E 테스트를 macOS 데스크톱 앱(`-d macos`)으로 돌릴 때 따라 하는 문서입니다.
여러 플랫폼이 같이 쓰는 단계는 [Flutter 공통 문서](README.md)(아래에서 "공통 문서")로 링크하고, 여기에는 macOS에서 다른 점만 자세히 씁니다.
다른 OS 문서는 [공통 문서의 OS별 안내](README.md#os별-안내)에 있습니다.

## 1. 한눈에

- **대상**: macOS 데스크톱 앱입니다. 기기는 테스트를 돌리는 Mac 자신이고, 켤 에뮬레이터나 시뮬레이터가 없습니다.
- **앱 주소**: `http://127.0.0.1:<포트>`입니다. 앱과 서버가 같은 Mac에서 돌기 때문입니다.
  - 스크립트(`scripts/flutter-e2e.sh`)가 빈 포트로 서버를 띄우고 `--dart-define=MOCK_BASE_URL=http://127.0.0.1:<포트>`로 넘깁니다.
  - `localhost` 대신 `127.0.0.1`을 씁니다. 서버가 IPv4(`0.0.0.0`)로만 열리기 때문입니다.
  - Android처럼 `adb reverse`를 걸 일이 없습니다. 스크립트도 macOS에서는 걸지 않습니다.
- **macOS에서만 하는 설정은 하나입니다**: `macos/Runner/DebugProfile.entitlements`에 `com.apple.security.network.client`를 넣습니다. 없으면 앱 샌드박스가 목 서버 연결을 막습니다.
- **release 빌드는 건드리지 않습니다**: `Release.entitlements`는 그대로 둡니다.
- **테스트 파일이 여럿이어도 그대로 돌립니다**: macOS에서는 테스트 파일이 둘 이상인 폴더를 `flutter test`에 그대로 주면 두 번째 파일에서 실패합니다. 스크립트가 이때 테스트 파일을 묶는 진입 파일을 만들어 돌리고 끝나면 지웁니다. 앱 저장소에 둘 파일은 없습니다([3-3](#3-3-테스트-파일이-여럿일-때-할-일-없음)).

### 이 Mac에서 확인한 것

환경: macOS 27.2.1 (arm64), Xcode 27.2, Flutter 3.47.9 (Dart 3.13.7), Python 3.15.2.

**`v0.1.0` 스크립트로 한 것.** 이 저장소 `v0.1.0`을 서브모듈로 넣은 새 앱에서 돌렸습니다.

| 한 일 | 결과 |
|---|---|
| `flutter create --platforms=macos`로 새 앱을 만들고 공통 문서와 이 문서대로 설정. 테스트 파일은 공통 문서 예시 그대로, `pumpApp`은 공통 문서의 `App(dio:)` 꼴, 앱 화면(`lib/main.dart`)과 목 JSON은 공통 문서의 ATT-104 예시에 맞춰 만든 것을 씀 | `flutter analyze` 문제 없음, `check_e2e_mocks` `ok` |
| `network.client`를 `Release.entitlements`에만 넣고 실행 | 실패. 같은 `errno = 1` 오류 |
| entitlement를 넣기 **전에** 스크립트로 실행 | 2개 모두 실패. 오류는 [6. 문제 해결](#6-문제-해결)에 그대로 옮김 |
| entitlement를 넣은 뒤 스크립트로 `integration_test/att_104` 실행 | 2개 모두 통과, 종료 코드 0 |
| `--plain-name '퇴근'`으로 한 테스트만 실행 | 1개 통과 |
| 스크립트 없이 서버를 직접 띄우고 `flutter test` 실행 | 2개 모두 통과 |
| 테스트 파일이 하나일 때 `E2E_STRICT_LOG=1`로 경로 없이 전체 실행 | 2개 모두 통과, 종료 코드 0 |
| `att_104/`에 테스트 파일을 하나 더 두고(`clock_out_test.dart`를 복사한 `second_test.dart`) 경로 없이 실행 | 첫 파일은 2개 통과. 두 번째 파일은 `Unable to start the app on the device`로 실패, 종료 코드 1. 앱 복사본 셋에서 네 번 돌려 모두 같음 |
| Debug·Profile·Release 빌드의 서명된 entitlement 확인(`codesign`) | Debug·Profile에만 `network.client`가 있음 |

**지금 스크립트로 한 것.** 2026-12-02에 Flutter 3.47.9 (stable, Dart 3.13.7)로 `flutter create --platforms=macos my_app`을 해서 새 앱을 만들었습니다. 이 저장소의 작업 트리를 `tool/mock-server`에 복사해 `git init`과 커밋을 한 뒤 공통 문서와 이 문서의 3-2대로 설정했습니다. flutter가 PATH에 없어서 `FLUTTER=<flutter 경로>`로 돌렸습니다([2. 준비물](#2-준비물)).
`integration_test/att_104/`에는 공통 문서 예시의 `clock_out_test.dart`(테스트 2개)와 확인용 `second_test.dart`(테스트 1개)를 두었습니다. 앱 저장소에 진입 파일은 두지 않았습니다.

| 한 일 | 결과 |
|---|---|
| `flutter analyze`, `dart run mock_server_client:check_e2e_mocks` | 문제 없음, `ok`(종료 코드 0) |
| `PLATFORM=macos E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh`(경로 없음) | `테스트 파일 2개를 integration_test/.flutter_e2e_macos_<pid>.dart 로 묶어 돌림`이 찍히고 `+3: All tests passed!`, 종료 코드 0. 테스트 이름 앞에 `att_104/clock_out_test.dart`, `att_104/second_test.dart`가 붙음. 마지막에 다시 돌려도 같음 |
| 파일 하나(`integration_test/att_104/clock_out_test.dart`) | 묶는 줄 없이 2개 통과, 종료 코드 0 |
| `integration_test/att_104 --plain-name '퇴근'` | 묶어서 1개 통과, 종료 코드 0 |
| `DebugProfile.entitlements`에서 `network.client`를 지우고 실행 | 3개 모두 `목 서버에 닿지 않음: … Operation not permitted, errno = 1`과 `힌트: macOS 라면 앱 샌드박스가 연결을 막은 것이다. …`, 종료 코드 1 |
| entitlement를 다시 넣은 Debug 앱을 `codesign -d --entitlements -`로 봄 | `network.client`가 true. `Release.entitlements`는 바뀌지 않음 |
| 실행 중 프로세스 그룹에 Ctrl-C(INT) | 종료 코드 130. 만든 진입 파일이 지워지고 서버가 남지 않음 |
| `DEVICE=mac`, 테스트 파일이 없는 폴더, `PLATFORM` 없음 | 모두 빌드 전에 종료 코드 2. 문구는 [6. 문제 해결](#6-문제-해결). `PLATFORM` 없음은 사용법 전체 뒤에 문구가 나옴 |
| 모든 실행이 끝난 뒤 | `tool/mock-server`의 파일 체크섬이 그대로. `integration_test/`에 `.flutter_e2e_*` 파일이 남지 않음 |

- 2026-12-03에 v0.3.0 스크립트(진입 파일의 `main()` 첫 줄에서 바인딩을 만들게 고친 것)로 [웹 문서 1장](web.md#이-mac에서-확인한-것)의 앱(`--platforms=web,macos`)에서 테스트 파일 넷을 `PLATFORM=macos`로 폴더째 돌렸습니다. 일부러 실패하는 파일이 있으면 `Some tests failed.`와 종료 코드 1, 빼면 `+5: All tests passed!`와 0이었고, 서버 로그에 파일마다의 요청 줄이 순서대로 있었습니다. 고치기 전 스크립트로도 실패 파일이 있으면 종료 코드 1이었습니다. `flutter test`는 flutter 도구가 결과를 모으므로(`flutter_tools`의 `commands/test.dart`) 웹의 E17과 관계없습니다.
- 바꾸기 전 스크립트로 같은 폴더를 돌리면 두 번째 파일에서 실패하는 것(위 `v0.1.0` 표)은 이번에 다시 돌리지 않았습니다(**확인하지 않음**).
- 가짜 flutter로 본 것: 진입 파일 내용과 `flutter test` 인자는 [공통 문서의 테스트 파일을 묶어 돌릴 때](README.md#테스트-파일을-묶어-돌릴-때-macos-웹)의 설명대로이고, 죽은 pid 이름으로 남은 진입 파일은 다음 실행이 지웠습니다. `kill -9` 뒤에 남은 진입 파일을 다음 실행이 지우는지와 TERM으로 멈췄을 때의 정리는 실제 빌드로는 **확인하지 않음**입니다.
- Profile·Release 빌드의 `codesign` 확인은 위 `v0.1.0` 결과입니다.
- PATH의 `fvm flutter`로 넘어가는 경로와 GitHub Actions에서 CI 잡 실행은 **확인하지 않음**입니다.

## 2. 준비물

| 도구 | 필요한 버전 | 확인 명령 | 이 Mac에서 본 값 |
|---|---|---|---|
| Xcode | macOS 빌드가 되는 버전 | `xcodebuild -version` | `Xcode 27.2` |
| Flutter | 3.22 이상(Dart 3.4 이상) | `flutter --version` | `Flutter 3.47.9 • channel stable` |
| Python | 3.8 이상 | `python3 --version` | `Python 3.15.2` |
| curl | 아무 버전 | `curl --version` | `curl 8.7.1` |

- `flutter doctor`에 `[✓] Xcode - develop for iOS and macOS (Xcode 27.2)`가 나와야 합니다.
- `flutter devices`에 `macOS (desktop) • macos`가 나와야 합니다([4. 실행](#4-실행)).
  이 Mac에서는 `flutter config --list`의 `enable-macos-desktop`이 `(Not set)`인데도 macOS가 나왔습니다. 따로 켤 필요가 없었습니다.
- `adb`와 Android SDK는 필요 없습니다.
- CocoaPods는 필요 없었습니다. 빌드 뒤에도 `macos/Podfile`이 생기지 않았고, `integration_test`는 macOS 네이티브 플러그인이 없습니다(`.flutter-plugins-dependencies`의 `macos` 목록이 비어 있음).
  앱이 macOS 네이티브 플러그인을 쓰면 그 플러그인이 요구하는 도구가 더 필요할 수 있습니다. 이 경우는 **확인하지 않음**입니다.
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

macOS에서 다르거나 덧붙일 점:

- **앱에 `macos/` 폴더가 없으면** 앱 루트에서 `flutter create --platforms=macos .`로 더합니다.
  Android만 있던 새 앱에 돌려 봤을 때 `macos/`가 생기고 기존 `lib/main.dart`는 바뀌지 않았습니다.
- **`analysis_options.yaml`**: `flutter create --platforms=macos` 템플릿에는 `exclude:` 목록이 이미 있습니다. 그 목록에 한 줄만 더합니다.

  ```yaml
  analyzer:
    exclude:
      - build/**
      - macos/**
      - tool/mock-server/**
  ```

- **`test/widget_test.dart`**: 템플릿의 `MyApp`을 씁니다. 앱을 `App(dio:)`로 바꿨다면 지우거나 고칩니다. 이 문서의 확인에서는 지웠습니다.
- **서브모듈**: `v0.1.0` 확인에서는 GitHub 대신 이 저장소의 로컬 경로로 `git submodule add`를 하고 `git -C tool/mock-server checkout v0.1.0`을 했습니다. GitHub 주소로 넣는 것은 이 Mac에서 **확인하지 않음**입니다.
- 서브모듈 안에서는 아무것도 하지 않습니다. `v0.1.0` 확인에서 모든 단계를 마친 뒤 `git -C tool/mock-server status --short`는 비어 있었습니다.

Android의 `network_security_config.xml`, iOS의 `Info.plist` ATS 설정은 macOS 데스크톱에는 필요 없습니다.

### 3-2. macOS: `DebugProfile.entitlements`에 네트워크 클라이언트 권한

**왜 필요한가.**
Flutter macOS 앱은 App Sandbox(`com.apple.security.app-sandbox`)를 켠 채로 빌드됩니다.
샌드박스 앱이 밖으로 연결하려면 `com.apple.security.network.client`가 있어야 합니다. 같은 Mac의 `127.0.0.1`도 예외가 아닙니다.
이 키가 없으면 테스트의 첫 관리 호출(`MockServer.reset`)부터 `Operation not permitted`로 실패합니다([6. 문제 해결](#6-문제-해결)).

템플릿에 이미 있는 `com.apple.security.network.server`는 들어오는 연결용입니다. 이것만으로는 안 됩니다. 실패를 재현한 상태가 바로 이 템플릿 그대로였습니다.

**어느 빌드에 들어가나.**
`macos/Runner.xcodeproj/project.pbxproj`의 `CODE_SIGN_ENTITLEMENTS`가 빌드 구성마다 파일을 고릅니다.

| 빌드 구성 | entitlement 파일 |
|---|---|
| Debug | `Runner/DebugProfile.entitlements` |
| Profile | `Runner/DebugProfile.entitlements` |
| Release | `Runner/Release.entitlements` |

`flutter test`는 항상 Debug로 빌드합니다(`build/macos/Build/Products/Debug/<앱>.app`). `flutter test --help`에 `--release`, `--profile`이 없습니다.
그래서 `DebugProfile.entitlements` 하나만 고치면 E2E에 충분하고, release 빌드는 그대로입니다.

**`macos/Runner/DebugProfile.entitlements` (고친 뒤 전체)**

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>com.apple.security.app-sandbox</key>
	<true/>
	<key>com.apple.security.cs.allow-jit</key>
	<true/>
	<key>com.apple.security.network.client</key>
	<true/>
	<key>com.apple.security.network.server</key>
	<true/>
</dict>
</plist>
```

손으로 두 줄을 넣어도 되고, 앱 루트에서 아래 명령으로 넣어도 됩니다. 이 명령의 결과가 위 내용입니다.

```bash
/usr/libexec/PlistBuddy -c "Add :com.apple.security.network.client bool true" macos/Runner/DebugProfile.entitlements
plutil -lint macos/Runner/DebugProfile.entitlements     # macos/Runner/DebugProfile.entitlements: OK
```

- 이미 `com.apple.security.network.client`가 있으면 할 일이 없습니다. 이때 위 명령은 `Add: ":com.apple.security.network.client" Entry Already Exists`를 찍고 종료 코드 1로 끝나며 파일은 그대로입니다.
- **`macos/Runner/Release.entitlements`는 고치지 않습니다.** 템플릿의 `<dict>` 부분은 아래와 같습니다.

  ```xml
  <dict>
  	<key>com.apple.security.app-sandbox</key>
  	<true/>
  </dict>
  ```

  앱이 실제 API를 부르려고 Release에 이미 `network.client`를 넣어 두었다면 그대로 둡니다. 목 서버 때문에 Release에 넣거나 빼지 않습니다.

**적용됐는지 확인.**
테스트를 한 번 돌린 뒤 빌드된 앱의 서명에서 봅니다. `my_app`은 앱 이름으로 바꿉니다.

```bash
codesign -d --entitlements - build/macos/Build/Products/Debug/my_app.app
```

이 Mac에서 본 결과입니다. 넣기 전에는 `network.client` 줄이 없었습니다.

```
	[Key] com.apple.security.network.client
	[Value]
		[Bool] true
```

`flutter build macos --release`와 `--profile`로 만든 앱의 키 목록입니다.

```
# build/macos/Build/Products/Release/my_app.app
	[Key] com.apple.security.app-sandbox
	[Key] com.apple.security.get-task-allow
# build/macos/Build/Products/Profile/my_app.app
	[Key] com.apple.security.app-sandbox
	[Key] com.apple.security.cs.allow-jit
	[Key] com.apple.security.get-task-allow
	[Key] com.apple.security.network.client
	[Key] com.apple.security.network.server
```

`git diff --exit-code macos/Runner/Release.entitlements`도 변경 없음으로 끝났습니다.

### 3-3. 테스트 파일이 여럿일 때: 할 일 없음

앱 저장소에 진입 파일을 두지 않습니다. 테스트 파일이 둘 이상인 폴더를 주거나 경로를 빼면 스크립트가 묶어 돌립니다.
묶는 방식, 만드는 파일, 주의점(테스트 이름 앞의 파일 경로, 파일들이 앱 프로세스 하나를 같이 씀)은 [공통 문서의 테스트 파일을 묶어 돌릴 때](README.md#테스트-파일을-묶어-돌릴-때-macos-웹)에 있습니다.

**왜 묶는가.**
macOS에서 테스트 파일이 둘 이상인 폴더를 `flutter test`에 그대로 주면, 첫 파일은 통과하고 두 번째 파일에서 앱을 띄우지 못해 실패합니다.
아래는 `v0.1.0` 스크립트로 `att_104/`에 `clock_out_test.dart`와 그 복사본 `second_test.dart`를 두고 경로 없이 돌린 출력입니다. 종료 코드는 1입니다.

```bash
PLATFORM=macos DEVICE=macos tool/mock-server/scripts/flutter-e2e.sh
```

```
00:00 +0: loading <앱>/integration_test/att_104/second_test.dart
…
00:00 +2: loading <앱>/integration_test/att_104/clock_out_test.dart
Building macOS application...
✓ Built build/macos/Build/Products/Debug/my_app.app
Error waiting for a debug connection: The log reader stopped unexpectedly, or never started.
00:16 +2 -1: loading <앱>/integration_test/att_104/clock_out_test.dart [E]
  Failed to load "<앱>/integration_test/att_104/clock_out_test.dart": Unable to start the app on the device.
00:16 +2 -1: Some tests failed.
```

- 묶으면 앱을 한 번만 띄우므로 이 문제가 없습니다. 지금 스크립트로 두 파일을 경로 없이 돌렸을 때 3개 모두 통과했습니다([4. 실행](#스크립트로-전체-실행-ci와-같은-명령)).
- `v0.1.0` 스크립트로 같은 두 파일을 iOS 시뮬레이터에서 경로 없이 돌린 실행은 6개 모두 통과했습니다. Android 에뮬레이터에서도 `integration_test` 아래 테스트 파일 두 개를 경로 없이 돌린 실행이 통과했습니다. 지금까지 본 것은 macOS에서만 생깁니다. 그래서 스크립트는 macOS만 묶습니다.
- 원인은 확인하지 않았습니다. flutter 도구가 두 번째 파일을 위해 앱을 다시 띄우는 단계에서 실패합니다.
- 스크립트 없이 `flutter test`를 부르면 묶어 주지 않으므로 이 실패가 그대로 납니다. 파일마다 `flutter test`를 따로 부르는 방법은 **확인하지 않음**입니다.
- 스크립트를 `kill -9`로 끊으면 진입 파일이 `integration_test/`에 남습니다. 지우는 때와 `.gitignore`에 넣는 줄은 공통 문서의 같은 절에 있습니다.

## 4. 실행

모든 명령은 앱 루트(`pubspec.yaml`이 있는 곳)에서 돌립니다. 인용한 출력에서 앱 경로는 `<앱>`으로 줄였습니다.

### 기기 확인

켤 기기가 없습니다. `flutter devices`에 아래 줄이 있으면 됩니다. 기기 ID는 `macos`입니다.

```
  macOS (desktop)             • macos         • darwin-arm64   • macOS 27.2.1 26B131 darwin-arm64
```

- 스크립트는 `DEVICE`를 빼면 `macos`를 쓰고 `-d macos`로 넘깁니다. `macos`가 아닌 값을 주면 빌드 전에 종료 코드 2로 멈춥니다.
- 스크립트 없이 `flutter test`를 부를 때는 `-d macos`를 줍니다. 이 Mac에는 Android 에뮬레이터와 Chrome도 함께 잡혀 있었고, `-d` 없이 어느 기기를 고르는지는 **확인하지 않음**입니다.

### 기기 없이 먼저 검사

```bash
dart run mock_server_client:check_e2e_mocks
```

문제가 없으면 마지막 줄이 `ok`입니다. 자세한 검사 항목은 [공통 문서](README.md#기기-없이-검사)에 있습니다.

### 스크립트로 전체 실행 (CI와 같은 명령)

경로를 빼면 `integration_test` 전체를 돌립니다. `E2E_STRICT_LOG=1`이면 서버 로그에 목 없는 요청이 있을 때 종료 코드 3으로 끝납니다.

```bash
PLATFORM=macos E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh
```

지금 스크립트로 돌린 실제 출력입니다. `att_104/`에 테스트 파일이 둘(`clock_out_test.dart` 테스트 2개, `second_test.dart` 테스트 1개) 있었습니다.

```
flutter-e2e: 테스트 파일 2개를 integration_test/.flutter_e2e_macos_45455.dart 로 묶어 돌림
flutter-e2e: 목 서버 http://127.0.0.1:58929 (mocks: <앱>/e2e/mocks)
00:00 +0: loading <앱>/integration_test/.flutter_e2e_macos_45455.dart
Building macOS application...
✓ Built build/macos/Build/Products/Debug/my_app.app
Failed to foreground app; open returned 1
00:00 +0: att_104/clock_out_test.dart ATT-104 근무 중에 퇴근을 누르면 퇴근함으로 바뀐다
00:00 +1: att_104/clock_out_test.dart ATT-104 [server-error] 오늘 근무 조회가 500 이면 오류 문구
00:00 +2: att_104/second_test.dart ATT-104 [server-error] 두 번째 파일: 오늘 근무 조회가 500 이면 오류 문구
00:01 +3: (tearDownAll)
00:01 +3: All tests passed!
flutter-e2e: 서버 로그 <앱>/build/mock-server.log
```

- 종료 코드는 0이었습니다. 첫 줄의 진입 파일은 실행이 끝나면 지워집니다.
- 테스트 이름 앞의 `att_104/clock_out_test.dart`는 묶을 때 붙는 파일 경로입니다. 테스트 파일이 하나뿐이면 묶지 않으므로 붙지 않습니다.
- 첫 줄의 포트는 실행마다 다릅니다. 3000번은 쓰지 않습니다.
- 새 앱의 첫 빌드에서는 위 출력 사이에 `warning: Run script build phase 'Run Script' will be run during every build because it does not specify any outputs. …` 경고가 한 줄 더 나옵니다. 실패가 아닙니다.
- `v0.1.0` 확인에서 새 앱을 처음 빌드한 실행은 빌드를 포함해 약 24초 걸렸습니다.
- 테스트하는 동안 앱 창이 뜹니다.
- **`Failed to foreground app; open returned 1`은 무시합니다.** 통과한 실행마다 찍혔습니다.
  flutter 도구가 앱에 붙은 뒤 창을 앞으로 가져오려고 `open <앱 번들>`을 부르고, 그것이 0이 아니면 이 줄을 찍습니다(`flutter_tools`의 `macos_device.dart`, `onAttached`). 테스트 결과와 관계없습니다. `open`이 왜 1을 돌려주는지는 확인하지 않았습니다.
- 스크립트의 환경 변수와 종료 코드는 [공통 문서의 실행](README.md#실행)에 있습니다.

### 한 폴더나 한 테스트만

경로 뒤의 인자는 `flutter test`로 그대로 넘어갑니다.

```bash
PLATFORM=macos tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104 --plain-name '퇴근'
```

```
flutter-e2e: 테스트 파일 2개를 integration_test/.flutter_e2e_macos_45757.dart 로 묶어 돌림
…
00:00 +0: att_104/clock_out_test.dart ATT-104 근무 중에 퇴근을 누르면 퇴근함으로 바뀐다
00:00 +1: (tearDownAll)
00:00 +1: All tests passed!
```

- 파일 경로가 붙은 이름에도 `--plain-name`이 그대로 맞았습니다.
- 파일 하나를 대상으로 주면 묶지 않습니다. `integration_test/att_104/second_test.dart`를 줬을 때 첫 줄 없이 바꾸기 전과 같은 꼴로 1개 통과했습니다.

### 서버 로그

스크립트가 끝나면 `build/mock-server.log`에 서버 로그가 남습니다. 아래는 `v0.1.0` 스크립트로 `integration_test/att_104`(테스트 파일 하나)를 돌린 실행의 로그입니다. 요청 줄의 꼴은 서버가 정하므로 지금 스크립트에서도 같습니다. 기동 줄은 지금 서버에서 `ticket header:` 다음에 `listen: 0.0.0.0:<포트>` 줄이 하나 더 있습니다.

```
mock-server: http://localhost:55596
  mocks: <앱>/e2e/mocks
  ticket header: x-jira-ticket
  routes: http://localhost:55596/_mock/routes
reset: ATT-104 (_sequence 카운터, 시나리오)
200 GET /attendance/today ticket=ATT-104 -> ATT-104/attendance/today.GET.json
200 POST /attendance/clock-out ticket=ATT-104 -> ATT-104/attendance/clock-out.POST.json
scenario: ATT-104 -> clocked-out (ATT-104/attendance/clock-out.POST.json)
200 GET /attendance/today ticket=ATT-104 scenario=clocked-out -> ATT-104/_scenarios/clocked-out/attendance/today.GET.json
reset: ATT-104 (_sequence 카운터, 시나리오)
scenario: ATT-104 -> server-error
500 GET /attendance/today ticket=ATT-104 scenario=server-error -> ATT-104/_scenarios/server-error/attendance/today.GET.json
```

`flutter create` 템플릿의 `.gitignore`에 `/build/`가 있어서 이 파일은 커밋되지 않습니다(`git check-ignore -v build/mock-server.log`로 확인).

### 스크립트 없이

서버를 다른 터미널에서 띄우고 `flutter test`를 직접 부릅니다. `v0.1.0` 확인 때 이 Mac에서는 3000번을 다른 프로그램이 쓰고 있어서 3901번으로 띄우고 주소를 넘겼습니다.

```bash
PORT=3901 MOCKS_DIR=e2e/mocks python3 tool/mock-server/server.py      # 다른 터미널. 첫 줄: mock-server: http://localhost:3901
flutter test integration_test/att_104 -d macos --dart-define=MOCK_BASE_URL=http://127.0.0.1:3901
```

```
✓ Built build/macos/Build/Products/Debug/my_app.app
Failed to foreground app; open returned 1
00:00 +0: ATT-104 근무 중에 퇴근을 누르면 퇴근함으로 바뀐다
00:00 +1: ATT-104 [server-error] 오늘 근무 조회가 500 이면 오류 문구
00:00 +2: (tearDownAll)
00:00 +2: All tests passed!
```

- 이때 `integration_test/att_104`에는 테스트 파일이 하나였습니다. 테스트 파일이 둘 이상인 폴더를 이렇게 돌리면 두 번째 파일에서 실패합니다([3-3](#3-3-테스트-파일이-여럿일-때-할-일-없음)). 그때는 스크립트를 씁니다.
- 서버를 기본 포트 3000번으로 띄우면 `--dart-define`을 빼도 됩니다. `mockBaseUrl`이 `MOCK_BASE_URL`이 없을 때 macOS에서 `http://127.0.0.1:3000`을 보기 때문입니다(`mock_server_flutter.dart` 기준). 이 형태는 **확인하지 않음**입니다.
  이때 3000번에 다른 목 서버가 떠 있으면 테스트가 그 서버의 목 폴더로 돕니다. 스크립트를 쓰면 빈 포트를 쓰므로 이 일이 없습니다.

## 5. CI

macOS 잡은 GitHub의 macOS 러너에서 돌립니다. 러너 자체가 테스트 기기라서 기기를 켜는 단계가 없습니다.
아래는 macOS 잡 하나만 든 워크플로 파일입니다. 다른 OS의 잡도 돌리면 같은 파일의 `jobs:` 아래에 잡을 더합니다. 모든 잡이 같이 하는 것은 [공통 문서의 CI](README.md#ci-github-actions)에 있습니다.

**아래 잡은 GitHub Actions에서 실행해 보지 않았습니다(확인하지 않음).** `run:`의 `flutter pub get`과 `check_e2e_mocks`는 `v0.1.0` 확인 때, 스크립트 줄은 지금 스크립트로 이 Mac에서 같은 모양으로 돌려 통과했습니다([4](#스크립트로-전체-실행-ci와-같은-명령)).

```yaml
# .github/workflows/e2e.yml (앱 저장소)
name: e2e
on: [pull_request]
jobs:
  macos:
    runs-on: macos-latest               # 확인하지 않음: 러너 이미지의 Xcode 버전
    steps:
      - uses: actions/checkout@v4
        with:
          submodules: true              # 서브모듈 저장소가 비공개면 읽을 수 있는 token 이 필요하다
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
      - run: flutter pub get
      - run: dart run mock_server_client:check_e2e_mocks   # 실패하면 빌드하지 않는다
      - run: PLATFORM=macos E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh
      - if: always()
        uses: actions/upload-artifact@v4
        with:
          name: mock-server-log-macos
          path: build/mock-server.log
```

- **러너**: `macos-latest`처럼 macOS 러너를 씁니다. flutter 도구는 호스트가 macOS일 때만 macOS 기기를 다룹니다(`flutter_tools`의 `macos_workflow.dart`, `MacOSWorkflow.appliesToHostPlatform`이 `_platform.isMacOS && _featureFlags.isMacOSEnabled`). 스크립트도 macOS가 아닌 호스트에서 `PLATFORM=macos`를 주면 종료 코드 2로 멈춥니다(스크립트 코드 기준). Linux 러너에서 돌려 보지는 않았습니다.
- **기기 준비**: 없습니다. `DEVICE`를 빼면 스크립트가 `macos`를 씁니다.
- **경로**: 주지 않습니다. 테스트 파일이 늘어도 스크립트가 묶으므로 이 줄을 고칠 일이 없습니다.
- **서명**: Debug 구성은 `CODE_SIGN_IDENTITY = "-"`(ad-hoc)입니다. 이 Mac에서 빌드한 앱도 `codesign -dv`가 `Signature=adhoc`, `TeamIdentifier=not set`이었습니다. 그래서 인증서를 넣는 단계를 두지 않았습니다. CI에서 그대로 되는지는 **확인하지 않음**입니다.
- **entitlement**: `macos/Runner/DebugProfile.entitlements`가 커밋되어 있으면 CI에서 따로 할 일이 없습니다.
- **확인하지 않음**: 액션 버전과 입력, 러너에서 앱 창을 띄울 수 있는지, 러너에서 `enable-macos-desktop`을 켜야 하는지, CI에서도 `Failed to foreground app` 줄이 찍히는지.
- 잡마다 서버가 따로 뜨므로 Android·iOS 잡과 함께 병렬로 돌려도 상태가 섞이지 않습니다.

## 6. 문제 해결

**먼저 오류의 errno를 봅니다.** 두 실패 모두 `목 서버에 닿지 않음`으로 시작하지만 원인이 다릅니다.

- `Operation not permitted, errno = 1`: 샌드박스가 막았습니다. `network.client`가 없습니다.
- `Connection refused, errno = 61`: 그 포트에 서버가 없습니다.

지금 클라이언트는 이 메시지의 둘째 줄에 원인과 고칠 곳을 `힌트: …`로 붙입니다(`errno = 1`이면 entitlement, 루프백의 연결 거부면 서버나 포트). 아래 인용은 힌트 줄이 생기기 전에 받은 것이라 첫 줄만 있습니다. 힌트의 내용과 확인 범위는 [공통 문서의 테스트 쓰기](README.md#테스트-쓰기)에 있습니다.

### 일부러 재현한 것: entitlement 없이 실행

`v0.1.0` 확인 때 `flutter create --platforms=macos` 템플릿 그대로(`network.server`만 있고 `network.client`는 없음) 스크립트를 돌렸습니다.

```bash
PLATFORM=macos DEVICE=macos tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104
```

빌드는 되고, 테스트마다 아래 오류로 실패했습니다. 종료 코드는 1입니다.

```
Failed to foreground app; open returned 1
00:00 +0: ATT-104 근무 중에 퇴근을 누르면 퇴근함으로 바뀐다
══╡ EXCEPTION CAUGHT BY FLUTTER TEST FRAMEWORK ╞════════════════════════════════════════════════════
The following MockServerException was thrown running a test:
목 서버에 닿지 않음: http://127.0.0.1:55290 (ClientException with SocketException: Connection failed (OS
Error: Operation not permitted, errno = 1), address = 127.0.0.1, port = 55290,
uri=http://127.0.0.1:55290/_mock/reset)

When the exception was thrown, this was the stack:
#0      MockServer._send (package:mock_server_client/mock_server_client.dart:113:7)
<asynchronous suspension>
#1      MockServer.reset (package:mock_server_client/mock_server_client.dart:139:15)
<asynchronous suspension>
#2      e2eTest.<anonymous closure> (package:mock_server_flutter/mock_server_flutter.dart:173:5)
...
00:00 +0 -2: Some tests failed.
```

이때 `build/mock-server.log`에는 기동 줄(`mock-server: …`, `mocks:`, `ticket header:`, `routes:`. 지금 서버는 `listen:` 줄이 더 있다)만 있고 요청 줄이 하나도 없습니다. 요청이 서버까지 오지 못했다는 뜻입니다.
[3-2](#3-2-macos-debugprofileentitlements에-네트워크-클라이언트-권한)대로 `network.client`를 넣고 같은 명령을 다시 돌리자 2개 모두 통과했습니다.

### 증상별 정리

| 증상 (실제 문구) | 원인 | 고치는 법 |
|---|---|---|
| 첫 빌드에 `warning: Run script build phase 'Run Script' will be run during every build because it does not specify any outputs. …` | Flutter 템플릿 Xcode 프로젝트의 빌드 경고. 새 앱의 첫 빌드에서만 보였음 | 할 일 없음. 다음 실행들은 이 줄 없이 통과 |
| `목 서버에 닿지 않음: http://127.0.0.1:<포트> (… Connection failed (OS Error: Operation not permitted, errno = 1) …)` | `DebugProfile.entitlements`에 `com.apple.security.network.client`가 없음. `Release.entitlements`에만 넣어도 같은 오류(테스트는 Debug 빌드라서) | [3-2](#3-2-macos-debugprofileentitlements에-네트워크-클라이언트-권한)대로 넣고 다시 실행. `codesign -d --entitlements -`로 확인 |
| `목 서버에 닿지 않음: http://127.0.0.1:3902 (… Connection refused (OS Error: Connection refused, errno = 61) …)` | 그 포트에 서버가 없음. 스크립트 없이 돌리며 서버를 안 띄웠거나 `MOCK_BASE_URL` 포트가 틀림 | 서버를 띄우고 첫 줄 `mock-server: http://localhost:<포트>`의 포트를 넘김. 스크립트를 쓰면 자동 |
| `Failed to foreground app; open returned 1` | flutter 도구가 창을 앞으로 가져오지 못했다는 메시지 | 할 일 없음. 통과한 실행에도 찍힘 |
| 첫 파일은 통과하고 다음 파일에서 `Error waiting for a debug connection: The log reader stopped unexpectedly, or never started.`, `Failed to load "<앱>/integration_test/…_test.dart": Unable to start the app on the device.` (종료 코드 1) | 테스트 파일이 둘 이상인 폴더를 묶지 않고 돌림. 스크립트 없이 `flutter test`를 부르거나 `v0.1.0` 스크립트를 쓸 때 생김. 원인은 확인하지 않음 | 지금 스크립트로 돌린다. 스크립트가 묶는다([3-3](#3-3-테스트-파일이-여럿일-때-할-일-없음)) |
| `flutter-e2e: PLATFORM=android\|ios\|macos\|web 가 필요함 (지금: ''). Android 만 주소가 달라서 꼭 정한다` (종료 코드 2) | `PLATFORM`을 안 줌 | `PLATFORM=macos`를 앞에 붙임 |
| `flutter-e2e: PLATFORM=macos 의 DEVICE 는 macos 만 된다 (지금: mac)` (종료 코드 2) | `DEVICE`에 `macos`가 아닌 값을 줌 | `DEVICE`를 빼거나 `DEVICE=macos` |
| `flutter-e2e: 테스트 파일(*_test.dart)이 없음: integration_test/empty_dir` (종료 코드 2) | 준 폴더에 `*_test.dart`가 없음 | 경로를 고치거나 빼고 전체를 돌림 |
| `flutter-e2e: flutter 를 찾지 못함. PATH 에 넣거나 FLUTTER=<flutter 경로> 로 준다` (종료 코드 2) | PATH에 `flutter`도 `fvm`도 없음 | PATH에 넣거나 `FLUTTER=<flutter 경로>` |
| `flutter-e2e: pubspec.yaml 이 없음: <폴더> (앱 루트에서 실행한다)` (종료 코드 2) | 앱 루트가 아닌 곳(예: `tool/`)에서 실행 | 앱 루트에서 `tool/mock-server/scripts/flutter-e2e.sh`로 부름 |
| `flutter-e2e: 목 폴더가 없음: e2e/nope (MOCKS_DIR 로 바꿀 수 있다)` (종료 코드 2) | `MOCKS_DIR`이 틀렸거나 `e2e/mocks/`가 없음 | 목 폴더를 만들거나 `MOCKS_DIR`을 고침 |
| 서버 로그(`build/mock-server.log`)에 `500 GET /attendance/today ticket=ATT-104: ATT-104/attendance/today.GET.json: _mock·body 와 같은 객체에 둘 수 없는 키: "status". 응답 본문은 "body" 안에 넣는다` (OS와 상관없는 줄이라 서버에 직접 요청해 받음. 이 OS의 앱으로는 확인하지 않음) | 응답 파일을 잘못 씀. v0.3.0부터 500 오류다 | [공통 문서의 목 파일 오류](README.md#목-파일-오류)대로 고친다. `python3 tool/mock-server/server.py --check e2e/mocks`로 한 번에 찾는다 |

표의 문구는 모두 이 Mac에서 직접 재현해서 옮겼습니다. `PLATFORM`, `DEVICE`, 빈 폴더 줄은 지금 스크립트로, 나머지는 `v0.1.0` 확인 때 받았습니다. `flutter`, `pubspec.yaml`, 목 폴더 문구는 스크립트에서 바뀌지 않았습니다.
`IntegrationTestWidgetsFlutterBinding.ensureInitialized()`를 빠뜨린 경우, 빠진 목(`x-mock-file: none`)으로 실패하는 경우처럼 플랫폼과 관계없는 문제는 [공통 문서의 테스트 쓰기](README.md#테스트-쓰기)를 봅니다.

## 7. 한계

- **테스트 파일을 묶어 돌리면 앱 프로세스 하나를 같이 씁니다.** 파일마다 앱을 새로 띄우지 않으므로 전역 상태가 다음 파일로 이어집니다([공통 문서의 테스트 파일을 묶어 돌릴 때](README.md#테스트-파일을-묶어-돌릴-때-macos-웹)).
- **E2E는 Debug 빌드로만 돕니다.** `flutter test`에 `--release`, `--profile`이 없습니다. release 빌드의 네트워크 동작은 이 방법으로 확인하지 않습니다.
- **Windows·Linux 데스크톱은 스크립트가 다루지 않습니다.** `PLATFORM`은 `android`, `ios`, `macos`, `web`만 받습니다.
  서버를 직접 띄우고 `flutter test -d windows --dart-define=MOCK_BASE_URL=http://127.0.0.1:<포트>`처럼 돌리는 방법이 있지만 **확인하지 않음**입니다.
  Windows는 `:`가 들어간 목 파일 이름을 만들지 못합니다([저장소 README의 못 하는 것](../../README.md#못-하는-것)).
- **같은 Mac에서 두 실행을 동시에 돌리지 않습니다.** 둘 다 같은 기기(`macos`)에서 같은 앱을 빌드하고 띄웁니다. 서버, 포트, 진입 파일 이름은 실행마다 따로지만 앱 빌드와 실행이 부딪힐 수 있습니다(macOS에서 직접 확인하지 않음). 병렬로 돌리려면 CI 잡을 나눕니다.
- **앱 데이터는 Mac에 남습니다.** 샌드박스 앱의 데이터는 `~/Library/Containers/<번들 ID>` 아래에 있습니다(예시 앱은 `~/Library/Containers/com.example.myApp`). 토큰, 로컬 DB 같은 앱 상태는 `pumpApp`이나 테스트에서 직접 비웁니다.
- **인터셉터를 거치지 않는 요청**(`Image.network`, 네이티브 코드의 요청)은 테스트가 못 잡습니다. 스크립트의 서버 로그 검사와 `E2E_STRICT_LOG=1`로 잡습니다([공통 문서의 한계](README.md#한계)).
- **웹(Chrome)은 [웹 문서](web.md)에 있습니다.** 같은 스크립트를 `PLATFORM=web`으로 부르고, 스크립트가 `flutter test` 대신 `flutter drive`를 돌립니다.
