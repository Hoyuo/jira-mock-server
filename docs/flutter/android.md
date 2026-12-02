# Flutter 앱: Android

> 이 문서는 **Flutter 앱**(Dart 코드, Dio, `integration_test`, `scripts/flutter-e2e.sh`)을 Android에서 돌리는 방법입니다. 네이티브 Android 앱(Kotlin/Java)은 연동 방법(Dart 패키지, 실행 스크립트)이 다르므로 [저장소 README의 앱 종류별 연동](../../README.md#앱-종류별-연동)을 봅니다. 이 문서에서는 평문 HTTP 설정(3장)만 같이 씁니다.

Flutter 앱의 integration_test를 Android 에뮬레이터나 USB 기기에서 이 목 서버에 붙여 돌리는 방법입니다.
이 문서 하나만 따라 하면 되도록 Android에 필요한 것을 모두 적었습니다. 모든 플랫폼에 같은 단계는 [Flutter 공통 문서](README.md)(아래에서 "공통 문서")로 링크만 겁니다.

인용한 출력에서 앱 경로는 `<앱>`으로 바꿔 적었습니다. 직접 돌려 보지 않은 것은 **확인하지 않음**으로 표시했습니다.
다른 OS 문서는 [공통 문서의 OS별 안내](README.md#os별-안내)에 있습니다.

## 1. 한눈에

| 항목 | 내용 |
|---|---|
| 되는 기기 | Android 에뮬레이터, USB로 연결한 실기기(확인하지 않음) |
| 안 되는 기기 | 클라우드 기기 팜(Firebase Test Lab 등). 아래 [한계](#7-한계) |
| 앱 주소 | `http://127.0.0.1:<포트>`. 포트는 실행마다 새로 정해진다 |
| 주소를 잇는 방법 | `adb reverse tcp:<포트> tcp:<포트>`. 스크립트가 걸고 끝나면 지운다 |
| 빌드 종류 | `flutter test`는 debug APK를 만들어 설치한다. 평문 HTTP 설정은 debug·profile에만 넣는다 |

**왜 `127.0.0.1`과 `adb reverse`인가.**

- `scripts/flutter-e2e.sh`는 서버를 빈 포트(`PORT=0`)로 띄웁니다. 그래서 손으로 띄운 3000번 서버와 부딪히지 않고, 여러 실행이 함께 돌아도 포트가 겹치지 않습니다.
- 그 포트로 `adb reverse`를 겁니다. 그러면 기기 안의 `127.0.0.1:<포트>`가 PC의 같은 포트로 이어집니다.
- `10.0.2.2`는 에뮬레이터 안에서만 PC를 가리키는 주소입니다. USB 실기기에는 없습니다. `adb reverse`는 에뮬레이터와 USB 실기기에서 같은 방법으로 쓸 수 있습니다.
- 그래서 Android, iOS 시뮬레이터, macOS가 모두 같은 주소 꼴(`http://127.0.0.1:<포트>`)을 씁니다. 앱은 이 주소를 `mockBaseUrl`로 받습니다(스크립트가 넘기는 `--dart-define=MOCK_BASE_URL`).
- `10.0.2.2:<포트>`도 에뮬레이터에서는 됩니다. 아래 [스크립트 없이 돌리기](#스크립트-없이-돌리기)에서 둘 다 돌려 봤습니다.

**이 Mac에서 확인한 것** (2026-12-02, 이 저장소 `v0.1.0`)

| 항목 | 버전 |
|---|---|
| PC | macOS 27.2.1, Apple Silicon(arm64) |
| Flutter | 3.47.9 (stable), Dart 3.13.7 |
| 에뮬레이터 | `emulator-5554`, Android 16(API 36), `arm64-v8a`, Emulator 37.3.7.0 |
| adb | 1.0.41 (platform-tools 37.0.2) |
| 빌드 도구 | Gradle 9.3.1, Android Gradle Plugin 9.1.0, JDK 21 (`flutter doctor -v`의 Java), build-tools 37.0.0 |
| Python | 3.15.2 |

- `flutter create --platforms=android`로 새 앱을 만들고, 이 저장소를 `tool/mock-server`에 넣고, 공통 문서와 이 문서대로 설정했습니다. 그 앱에서 아래를 직접 돌렸습니다.
- 테스트 파일은 공통 문서 예시의 테스트 2개에 확인용 테스트 1개(`모든 요청에 티켓 헤더가 붙는다`)를 더한 것입니다. 그래서 이 문서의 출력은 `+3`으로 끝납니다. 공통 문서 예시 그대로면 `+2`로 끝납니다.
- 스크립트로 전체 실행, 테스트 하나만 실행, 스크립트 없이 `adb reverse`로 실행, 스크립트 없이 `10.0.2.2`로 실행: 모두 통과.
- 일부러 틀리게 해서 오류 문구를 받아 본 것: `adb reverse` 없음, `adb reverse`만 있고 서버 없음, 틀린 `DEVICE`, 기기 둘에 `DEVICE` 없음, 평문 HTTP 설정 없음(WebView와 네이티브 HTTP), 매니페스트 병합 충돌, `adb` 없음.
- USB 실기기, CI, API 37 기기는 돌려 보지 않았습니다(확인하지 않음).

**지금 스크립트로 한 것** (2026-12-02)

환경: Flutter 3.47.9 (stable, Dart 3.13.7), `emulator-5554`(Android 16, API 36). `flutter create --platforms=android`로 새 앱을 만들고, 이 저장소의 작업 트리를 `tool/mock-server`에 복사해 `git init`과 커밋을 한 뒤 공통 문서와 이 문서의 3장대로 설정했습니다. `integration_test/att_104/`에는 공통 문서 예시의 `clock_out_test.dart`(테스트 2개)와 확인용 `second_test.dart`(테스트 1개)를 두었습니다. 앱 저장소에 실행 스크립트, 진입 파일, `test_driver` 파일은 두지 않았습니다.

| 한 일 | 결과 |
|---|---|
| `flutter analyze`, `dart run mock_server_client:check_e2e_mocks` | `No issues found!`, `ok`(종료 코드 0) |
| `PLATFORM=android DEVICE=emulator-5554 tool/mock-server/scripts/flutter-e2e.sh` | `+3: All tests passed!`, 종료 코드 0. 실행 중에는 이번 포트의 `adb reverse` 규칙이 있었고, 끝난 뒤에는 그 규칙만 지워졌음 |
| `integration_test/att_104/clock_out_test.dart --plain-name '퇴근'` | `+1: All tests passed!`, 종료 코드 0 |
| `DEVICE` 없이 실행 | `flutter-e2e: DEVICE 를 주지 않아 연결된 기기 하나를 씀: emulator-5554`가 찍히고 `+3: All tests passed!`, 종료 코드 0 |
| `DEVICE=emulator-9999` | 빌드 전에 종료 코드 2. 문구는 [6. 문제 해결](#6-문제-해결)의 표와 같음 |
| `PLATFORM` 없음 | 사용법 전체 뒤에 `flutter-e2e: PLATFORM=android\|ios\|macos\|web 가 필요함 (지금: '')…`, 종료 코드 2 |
| 실행 중 프로세스 그룹에 Ctrl-C(INT) | 스크립트가 건 `adb reverse` 규칙만 지워지고 서버가 꺼짐. 미리 있던 다른 규칙은 남음. 종료 코드는 **확인하지 않음** |
| 모든 실행이 끝난 뒤 | `tool/mock-server`의 파일 체크섬이 그대로이고 앱의 `git status --short`가 비어 있음. `build/mock-server.log`는 `.gitignore`의 `/build/`로 무시됨 |
| debug 빌드의 병합된 매니페스트 | `android:networkSecurityConfig="@xml/network_security_config"`가 들어 있음 |

- 기기를 고르지 못하는 경우(기기 0개, 기기 둘 이상, `unauthorized`)는 이 Mac에 기기가 `emulator-5554` 하나뿐이라 이번 확인에서 돌리지 않았습니다(**확인하지 않음**).
- 스크립트 없이 돌리는 [6. 문제 해결](#6-문제-해결)의 줄(`adb reverse` 없음, 서버 없음, WebView·`HttpURLConnection` 평문 HTTP, 매니페스트 병합)과 profile·release 매니페스트 확인은 이번에 다시 돌리지 않았습니다. 위의 `v0.1.0` 결과입니다.
- 아래 4장의 출력은 `v0.1.0` 스크립트로 받은 것입니다. 지금 스크립트로 폴더 전체를 돌리면 테스트 줄 앞에 파일의 절대 경로가 붙고, 파일마다 `Running Gradle task`가 한 번씩 찍힙니다.

## 2. 준비물

| 도구 | 확인한 버전 | 확인하는 명령 |
|---|---|---|
| Flutter | 3.47.9 (공통 문서 최소 3.22) | `flutter --version` |
| Android SDK, 에뮬레이터, JDK | 위 표 | `flutter doctor -v`의 `Android toolchain` 항목이 `[✓]` |
| adb (platform-tools) | 1.0.41 | `adb version`. 스크립트는 PATH의 `adb`를 부른다 |
| Python | 3.15.2 (공통 문서 최소 3.8) | `python3 --version` |
| curl | macOS 기본 | `curl --version` |
| 에뮬레이터 이미지 | API 36 `arm64-v8a` | `flutter emulators`, `adb devices -l` |

- `flutter doctor -v`에서 이렇게 나오면 됩니다(SDK 경로는 사람마다 다릅니다).

  ```
  [✓] Android toolchain - develop for Android devices (Android SDK version 37.0.0)
      • Emulator version 37.3.7.0 (build_id 16766954) (CL:N/A)
      • Platform android-37.0, build-tools 37.0.0
      • All Android licenses accepted.
  ```

- `adb`가 PATH에 없으면 스크립트가 바로 멈춥니다. Android SDK의 `platform-tools` 폴더를 PATH에 넣습니다. macOS에서 Android Studio가 깐 SDK는 보통 `~/Library/Android/sdk`입니다.
- `flutter`가 PATH에 없으면 스크립트가 `fvm flutter`를 씁니다. 둘 다 없으면 스크립트에 `FLUTTER=<flutter 경로>`를 줍니다. 이 문서의 실행 기록은 `FLUTTER=<flutter 경로>`로 돌렸습니다.
- `flutter create`가 만든 앱은 `minSdk = flutter.minSdkVersion`(24), `targetSdk = flutter.targetSdkVersion`(36)입니다. Flutter 3.47.9의 `FlutterExtension.kt`에서 확인했습니다.

## 3. 앱에 한 번 하는 설정

### 모든 플랫폼에 같은 단계 (공통 문서)

아래는 공통 문서를 그대로 따릅니다. Android라서 다른 점은 없습니다.

1. 서브모듈 넣기, `pubspec.yaml`, `analysis_options.yaml`, 목 폴더: [공통 문서의 처음 한 번](README.md#처음-한-번-이-저장소-넣기)
2. Dio를 밖에서 넣을 수 있게 하기: [공통 문서의 앱 쪽에 한 번 해 두는 것](README.md#앱-쪽에-한-번-해-두는-것) 첫 단락
3. `integration_test/support/app.dart`의 `pumpApp`과 테스트 파일: [공통 문서의 테스트 쓰기](README.md#테스트-쓰기)

Android에서 주의할 점:

- `pumpApp`에서 base URL은 꼭 `mockBaseUrl`로 줍니다. `10.0.2.2`나 `127.0.0.1:3000`을 코드에 적으면 스크립트가 고른 포트로 가지 않습니다.
- `mockBaseUrl`은 `MOCK_BASE_URL`이 없을 때 Android에서 `http://10.0.2.2:3000`을 씁니다(`mock_server_flutter.dart`의 `mockBaseUrl`). 이 값은 에뮬레이터에서 스크립트 없이 3000번 서버에 붙을 때만 맞습니다.

### Android 전용: 평문 HTTP 허용 (debug·profile만)

만들거나 고치는 파일은 네 개입니다. `src/main`은 건드리지 않습니다.

```
android/app/src/
├─ debug/
│   ├─ AndroidManifest.xml                  고침: <application> 한 줄 더함
│   └─ res/xml/network_security_config.xml  새로 만듦
└─ profile/
    ├─ AndroidManifest.xml                  고침: 같음
    └─ res/xml/network_security_config.xml  새로 만듦 (debug와 같은 내용)
```

**왜 필요한가.**

- Android 9(API 28) 이상을 대상으로 하는 앱은 OS가 평문 HTTP를 기본으로 막습니다. 목 서버는 HTTP만 씁니다.
- Dio 기본 어댑터 같은 `dart:io` 클라이언트는 이 정책을 따르지 않습니다. 그래서 설정이 없어도 Dio 테스트는 통과합니다. 이 Mac에서 설정을 빼고 돌려도 `att_104` 테스트 3개가 모두 통과했습니다.
- WebView와 네이티브 코드(`HttpURLConnection` 등)는 이 정책을 따릅니다. 설정을 빼면 API 36 에뮬레이터에서 `127.0.0.1`도 막혔습니다. WebView는 `net::ERR_CLEARTEXT_NOT_PERMITTED`, `HttpURLConnection`은 `java.io.IOException: Cleartext HTTP traffic to 127.0.0.1 not permitted`를 받았습니다. 설정을 넣으면 둘 다 200을 받았습니다.
- OkHttp를 쓰는 플러그인과 네이티브 SDK도 이 정책을 따른다고 알려져 있습니다(직접 돌려 보지 않음, 확인하지 않음).
- debug에 넣는 것은 `flutter test`가 debug APK를 만들기 때문입니다. profile에도 넣는 것은 `flutter run --profile`로 목 서버에 붙여 성능을 볼 때를 위해서입니다(profile 실행은 확인하지 않음. profile APK에 설정이 들어간 것만 확인).
- 앱이 지금 Dio만 쓰더라도 넣어 둡니다. 나중에 WebView나 네이티브 SDK가 들어오면 그 요청만 조용히 실패합니다.
- Android 17(API 37) 이상은 `localhost`·`127.0.0.1`을 설정 없이 허용한다고 [docs/DESIGN.md](../DESIGN.md)의 L9에 적혀 있습니다. 이 Mac에 API 37 이미지가 없어서 확인하지 않았습니다. 그 아래 버전과 `10.0.2.2`에는 여전히 필요하므로 넣어 둡니다.

**`android/app/src/debug/res/xml/network_security_config.xml`** (새 파일. `profile`에도 같은 파일)

```xml
<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
  <domain-config cleartextTrafficPermitted="true">
    <domain includeSubdomains="false">127.0.0.1</domain>
    <domain includeSubdomains="false">localhost</domain>
    <domain includeSubdomains="false">10.0.2.2</domain>
  </domain-config>
</network-security-config>
```

- `127.0.0.1`은 스크립트(`adb reverse`)가 쓰는 주소, `10.0.2.2`는 스크립트 없이 에뮬레이터에서 쓰는 주소입니다.
- 목록에 없는 주소는 평소 정책 그대로입니다.

**`android/app/src/debug/AndroidManifest.xml`** (고침. `profile`도 같게)

`flutter create`가 만든 이 파일에는 `INTERNET` 권한만 있습니다. `<application>` 줄을 더합니다.

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.INTERNET"/>
    <application android:networkSecurityConfig="@xml/network_security_config" />
</manifest>
```

- 빌드할 때 이 파일이 `src/main/AndroidManifest.xml`과 합쳐집니다. debug·profile 빌드에만 들어가고 release 빌드는 그대로입니다.
- `INTERNET` 권한은 `src/main`의 템플릿에는 없고 debug·profile 파일에만 있습니다. 앱이 원래 네트워크를 쓰면 `src/main`에 이미 있을 것입니다.

**앱의 `src/main`에 이미 `networkSecurityConfig`가 있을 때.** 인증서 고정 등으로 앱이 이미 설정 파일을 쓰면, 위 debug 매니페스트로는 빌드가 이렇게 실패합니다(아래 [문제 해결](#6-문제-해결)에 전체 문구).

```
Manifest merger failed : Attribute application@networkSecurityConfig value=(@xml/network_security_config) ...
	is also present at AndroidManifest.xml:6:9-64 value=(@xml/app_network_config).
```

이때는 debug·profile 매니페스트에 `tools:replace`를 붙입니다. debug·profile에서는 main의 설정 대신 위 파일을 씁니다. main 설정에 있던 내용(인증서 고정 등)이 debug에서도 필요하면 위 xml 파일에 함께 옮겨 적습니다.

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:tools="http://schemas.android.com/tools">
    <uses-permission android:name="android.permission.INTERNET"/>
    <application
        android:networkSecurityConfig="@xml/network_security_config"
        tools:replace="android:networkSecurityConfig" />
</manifest>
```

이 Mac에서 main에 다른 설정 파일을 둔 앱과 둘 다 없는 앱 모두 이 파일로 debug 빌드가 됐고, release 빌드는 main의 설정을 그대로 썼습니다.

**적용됐는지 확인하기.** 빌드한 뒤 합쳐진 매니페스트를 봅니다. 경로는 Android Gradle Plugin 9.1.0 기준입니다.

```bash
flutter build apk --debug      # 또는 스크립트를 한 번 돌린 뒤
grep -n networkSecurityConfig build/app/intermediates/merged_manifests/debug/processDebugManifest/AndroidManifest.xml
#   40:        android:networkSecurityConfig="@xml/network_security_config" >

flutter build apk --profile
grep -n networkSecurityConfig build/app/intermediates/merged_manifests/profile/processProfileManifest/AndroidManifest.xml
#   40:        android:networkSecurityConfig="@xml/network_security_config" >

flutter build apk --release
grep -n networkSecurityConfig build/app/intermediates/merged_manifests/release/processReleaseManifest/AndroidManifest.xml
#   (아무것도 나오지 않아야 한다)
```

APK에서 바로 보려면 build-tools의 `aapt`를 씁니다. debug APK에는 `networkSecurityConfig` 줄이 있고, 이 Mac의 release APK에는 없었습니다.

```bash
<Android SDK>/build-tools/37.0.0/aapt dump xmltree build/app/outputs/flutter-apk/app-debug.apk AndroidManifest.xml | grep -i network
#       A: android:networkSecurityConfig(0x01010527)=@0x7f0e0000
```

### 설정을 마쳤는지 기기 없이 확인

앱 루트에서 돌립니다.

```bash
flutter pub get
dart run mock_server_client:check_e2e_mocks     # 마지막 줄 ok
flutter analyze                                 # No issues found!
```

이 Mac에서 나온 출력:

```
ok
No issues found! (ran in 2.6s)
```

## 4. 실행

모든 명령은 앱 루트(`pubspec.yaml`이 있는 곳)에서 돌립니다.

### 기기 찾기와 켜기

```bash
flutter emulators                  # 만들어 둔 에뮬레이터 목록
flutter emulators --launch <id>    # 켜기 (확인하지 않음: 이 Mac에서는 이미 켜져 있었다)
adb devices                        # 켜진 기기와 serial
adb -s emulator-5554 wait-for-device
adb -s emulator-5554 shell getprop sys.boot_completed   # 1 이 나오면 부팅 끝
```

이 Mac의 출력:

```
2 available emulators:

Id                  • Name             • Manufacturer • Platform

apple_ios_simulator • iOS Simulator    • Apple        • ios
Galaxy_S25_Ultra    • Galaxy S25 Ultra • User         • android
```

```
List of devices attached
emulator-5554	device
```

`adb devices`의 첫 칸이 `DEVICE`에 넣을 값입니다. 에뮬레이터는 `emulator-5554`처럼, USB 기기는 기기 serial입니다.

- 스크립트는 빌드 전에 `DEVICE`가 `adb devices`에 `device` 상태로 있는지 봅니다. 없거나 `offline`·`unauthorized`면 지금 목록을 찍고 종료 코드 2로 멈춥니다.
- `DEVICE`를 빼면 `device` 상태인 기기가 하나일 때 그 기기를 쓰고 `flutter-e2e: DEVICE 를 주지 않아 연결된 기기 하나를 씀: emulator-5554`를 찍습니다(가짜 flutter로 확인). 없거나 둘 이상이면 종료 코드 2입니다.

**USB 실기기** (확인하지 않음: 이 Mac에 USB 기기가 없었다)

1. 기기의 개발자 옵션에서 USB 디버깅을 켜고 USB로 연결합니다.
2. 기기에 뜨는 디버깅 허용 창에서 허용합니다.
3. `adb devices`에 그 serial이 `device` 상태로 나오는지 봅니다.
4. 아래 명령의 `DEVICE`에 그 serial을 넣습니다. 스크립트는 에뮬레이터와 똑같이 `adb reverse`를 겁니다. 다른 설정은 필요 없습니다.

### 스크립트로 전체 실행

```bash
PLATFORM=android DEVICE=emulator-5554 tool/mock-server/scripts/flutter-e2e.sh
```

경로를 빼면 `integration_test` 전체를 돌립니다. Android는 테스트 파일을 묶지 않고 폴더를 그대로 `flutter test`에 넘깁니다. 통과하면 이렇게 나옵니다(`v0.1.0` 스크립트로 받은 이 Mac의 출력). v0.3.0 스크립트로 테스트 파일 셋을 폴더째 돌린 실행(2026-12-03)도 종료 코드 0이었습니다. 그때는 테스트 줄 앞에 파일의 절대 경로가 붙고(`00:00 +0: <앱>/integration_test/att_104/second_test.dart: ATT-104 …`), 파일마다 `Running Gradle task 'assembleDebug'`가 한 번씩 찍혔습니다.

```
flutter-e2e: 목 서버 http://127.0.0.1:55803 (mocks: <앱>/e2e/mocks)
00:00 +0: loading <앱>/integration_test/att_104/clock_out_test.dart
Running Gradle task 'assembleDebug'...                             27.6s
✓ Built build/app/outputs/flutter-apk/app-debug.apk
Installing build/app/outputs/flutter-apk/app-debug.apk...          296ms
00:00 +0: ATT-104 근무 중에 퇴근을 누르면 퇴근함으로 바뀐다
00:03 +1: ATT-104 [server-error] 오늘 근무 조회가 500 이면 오류 문구
00:04 +2: ATT-104 모든 요청에 티켓 헤더가 붙는다
00:05 +3: (tearDownAll)
00:05 +3: All tests passed!
flutter-e2e: 서버 로그 <앱>/build/mock-server.log
```

- 종료 코드는 0입니다. 포트(`55803`)는 실행마다 다릅니다.
- 서버 로그 `build/mock-server.log`에는 앱 요청이 어느 파일로 답했는지 남습니다.

  ```
  reset: ATT-104 (_sequence 카운터, 시나리오)
  200 GET /attendance/today ticket=ATT-104 -> ATT-104/attendance/today.GET.json
  200 POST /attendance/clock-out ticket=ATT-104 -> ATT-104/attendance/clock-out.POST.json
  scenario: ATT-104 -> clocked-out (ATT-104/attendance/clock-out.POST.json)
  200 GET /attendance/today ticket=ATT-104 scenario=clocked-out -> ATT-104/_scenarios/clocked-out/attendance/today.GET.json
  ```

- 실행하는 동안 `adb reverse --list`를 보면 이번 포트의 규칙이 하나 더 있습니다. 끝나면 그 규칙만 지워집니다. 실행 전에 따로 걸어 둔 규칙(아래 `tcp:39123`)은 그대로 남았습니다.

  ```
  host-16 tcp:39123 tcp:39123
  host-16 tcp:56635 tcp:56635
  ```

- 목 없이 `{}`를 받은 요청이 있으면 실패로 치려면 `E2E_STRICT_LOG=1`을 더합니다. CI에서는 이것을 켭니다.
- `DEVICE`를 빼도 됩니다. 스크립트가 `adb devices`에서 기기를 하나 골라 `-d`로 넘기므로, `flutter devices`에 iOS 시뮬레이터나 macOS가 함께 나와도 Android 기기로 돕니다. 기기가 여럿일 수 있는 곳(CI 등)에서는 `DEVICE`를 줍니다.

### 테스트 하나만 실행

경로 뒤의 인자는 `flutter test`로 그대로 넘어갑니다.

```bash
PLATFORM=android DEVICE=emulator-5554 tool/mock-server/scripts/flutter-e2e.sh \
  integration_test/att_104/clock_out_test.dart --plain-name '퇴근'
```

```
00:00 +0: ATT-104 근무 중에 퇴근을 누르면 퇴근함으로 바뀐다
00:04 +1: (tearDownAll)
00:05 +1: All tests passed!
```

### 스크립트 없이 돌리기

스크립트가 하는 일을 손으로 합니다. 서버를 3000이 아닌 포트(아래는 38123)로 띄우면 스크립트와 같은 꼴이 됩니다.

```bash
# 터미널 1: 서버
PORT=38123 MOCKS_DIR=e2e/mocks python3 tool/mock-server/server.py
#   mock-server: http://localhost:38123

# 터미널 2: adb reverse 를 걸고 테스트
adb -s emulator-5554 reverse tcp:38123 tcp:38123
flutter test integration_test/att_104 -d emulator-5554 --dart-define=MOCK_BASE_URL=http://127.0.0.1:38123
adb -s emulator-5554 reverse --remove tcp:38123     # 끝나면 이 규칙만 지운다
```

에뮬레이터에서는 `adb reverse` 없이 `10.0.2.2`로도 됩니다. USB 실기기에서는 안 됩니다.

```bash
flutter test integration_test/att_104 -d emulator-5554 --dart-define=MOCK_BASE_URL=http://10.0.2.2:38123
```

두 방법 모두 이 Mac에서 테스트 3개가 통과했습니다(`+3: All tests passed!`).

- `--dart-define=MOCK_BASE_URL`을 빼면 `mockBaseUrl`이 `http://10.0.2.2:3000`을 봅니다. 서버를 3000번으로 띄웠을 때 맞는 값입니다. 이 Mac에서는 3000번을 다른 서버가 쓰고 있어서 이 조합은 돌리지 않았습니다(확인하지 않음).
- `adb reverse --remove-all`은 쓰지 않습니다. 다른 사람이나 다른 도구가 걸어 둔 규칙까지 지웁니다.

### 빌드 시간

이 Mac에서 잰 Gradle `assembleDebug` 시간입니다. Gradle 배포판과 의존성은 이미 받아 둔 상태였습니다.

| 상황 | `assembleDebug` |
|---|---|
| 새 앱의 첫 빌드 | 27.6s (스크립트 전체 41.9s) |
| `flutter clean` 뒤 | 11.1s |
| 바꾼 것 없이 다시 실행 | 7.9s ~ 11.1s |
| 플러그인(`webview_flutter`)을 더한 뒤 | 20.1s |

- Gradle 캐시가 빈 PC나 CI의 첫 빌드는 Gradle 배포판(`gradle-9.3.1-all.zip`)과 의존성을 내려받으므로 더 걸립니다. 얼마나 걸리는지는 확인하지 않았습니다.
- 스크립트를 실행할 때마다 `flutter test`가 APK를 다시 빌드하고 설치합니다. 테스트 파일이 여러 개면 파일마다 빌드와 설치를 합니다(`integration_test` 전체를 돌릴 때 파일마다 `Running Gradle task 'assembleDebug'...` 줄이 나왔습니다).

### 기기가 여러 대일 때

- `adb devices`에 `device` 상태인 기기가 둘 이상이면 `DEVICE`가 꼭 있어야 합니다. 없으면 스크립트가 빌드 전에 목록을 찍고 종료 코드 2로 멈춥니다(아래 문제 해결).
- 기기마다 따로 실행하면 실행마다 서버와 포트가 따로 뜨고 `adb reverse`도 그 기기에만 겁니다. 두 기기에서 동시에 돌리는 것은 이 Mac에서 확인하지 않았습니다.
- 스크립트는 실행마다 서버를 새로 띄우므로, 같은 티켓으로 두 기기에서 따로 실행해도 시나리오가 섞이지 않을 것입니다(스크립트 코드 기준, 확인하지 않음). 서버 하나를 같이 쓰면 섞입니다([docs/DESIGN.md](../DESIGN.md)의 L6).
- 같은 기기에서 두 실행을 동시에 돌리지 않습니다. 앱 설치와 실행이 부딪힐 수 있습니다(공통 문서의 한계. 확인하지 않음).

## 5. CI

**이 절의 워크플로는 실행해 보지 않았습니다(확인하지 않음).** 액션의 입력 이름과 동작은 각 액션의 저장소에서 확인했습니다.

- 러너는 `ubuntu-latest`를 씁니다. `reactivecircus/android-emulator-runner`의 README가 Ubuntu 러너를 권하고, 에뮬레이터 가속에 KVM을 씁니다. KVM 권한은 아래 `KVM 켜기` 단계로 켭니다(그 README의 단계와 같음).
- Ubuntu 러너는 x86_64이므로 `arch: x86_64` 이미지를 씁니다. 이 문서의 로컬 확인은 arm64 에뮬레이터였습니다.
- 이 액션은 `script`의 줄마다 `sh -c`를 따로 부릅니다(액션 소스 `parseScript`, `main.ts`). 줄 사이에 `cd`나 변수가 이어지지 않으므로 한 줄로 씁니다.
- 이 액션은 `script`에 `ANDROID_SERIAL=emulator-<포트>`를 넣어 줍니다(기본 포트 5554). 그래서 `DEVICE="$ANDROID_SERIAL"`로 넘깁니다.
- 로컬에서 Gradle은 JDK 21로 돌았습니다(`flutter doctor -v`의 Java). CI에도 `actions/setup-java`로 같은 JDK 21을 넣습니다. 러너에 원래 깔린 JDK로 되는지는 확인하지 않았습니다.

```yaml
# .github/workflows/e2e-android.yml (앱 저장소)
name: e2e-android
on: [pull_request]
jobs:
  android:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          submodules: true              # 서브모듈 저장소가 비공개면 읽을 수 있는 token 이 필요하다
      - uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: '21'            # 로컬에서 Gradle 을 돌린 JDK
      - uses: subosito/flutter-action@v2
        with:
          channel: stable
          flutter-version: 3.47.9       # 로컬에서 확인한 버전으로 고정
      - run: flutter pub get
      - run: dart run mock_server_client:check_e2e_mocks   # 실패하면 에뮬레이터를 띄우지 않는다
      - name: KVM 켜기
        run: |
          echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm4all.rules
          sudo udevadm control --reload-rules
          sudo udevadm trigger --name-match=kvm
      - uses: reactivecircus/android-emulator-runner@v2
        with:
          api-level: 34
          arch: x86_64
          script: PLATFORM=android DEVICE="$ANDROID_SERIAL" E2E_STRICT_LOG=1 tool/mock-server/scripts/flutter-e2e.sh
      - if: always()
        uses: actions/upload-artifact@v4
        with:
          name: mock-server-log-android
          path: build/mock-server.log
```

- 에뮬레이터는 `reactivecircus/android-emulator-runner`가 AVD를 만들고 켜고, `script`가 끝나면 끕니다. 기본 `emulator-options`는 `-no-window -gpu swiftshader_indirect -no-snapshot -noaudio -no-boot-anim`이고 `disable-animations` 기본값은 `true`입니다.
- `api-level: 34`, 기본 `target`(`default`) 이미지가 이 조합에서 받아지는지는 확인하지 않았습니다.
- 액션 버전은 다른 OS 문서의 CI 예시와 같게 두었습니다. 2026-12-02에 GitHub API로 본 최신 태그는 `actions/checkout` v7.0.1, `actions/setup-java` v6.3.0, `actions/upload-artifact` v7.0.2, `subosito/flutter-action` v2.23.0, `reactivecircus/android-emulator-runner` v2.38.0입니다. 올릴 때는 각 README의 입력을 다시 봅니다.
- 잡마다 서버가 따로 뜨므로 iOS 잡과 함께 돌려도 상태가 섞이지 않습니다.

## 6. 문제 해결

아래 문구는 모두 이 Mac에서 일부러 틀리게 해서 받은 것입니다. 포트 숫자는 실행마다 다릅니다. `flutter-e2e: DEVICE …`, `flutter-e2e: adb 에 …` 줄은 지금 스크립트로, 나머지는 `v0.1.0` 때 받았습니다.

`목 서버에 닿지 않음` 오류에는 지금 클라이언트가 둘째 줄 `힌트: …`를 붙입니다. 아래 두 줄은 힌트가 생기기 전에 받은 것이라 첫 줄만 있습니다. 힌트의 내용은 [공통 문서의 테스트 쓰기](README.md#테스트-쓰기)에 있습니다.

| 증상 (실제 문구) | 원인 | 고치는 법 |
|---|---|---|
| 테스트가 시작하자마자 실패: `목 서버에 닿지 않음: http://127.0.0.1:38123 (ClientException with SocketException: Connection refused (OS Error: Connection refused, errno = 111), address = 127.0.0.1, port = 49406, uri=http://127.0.0.1:38123/_mock/reset)` | 스크립트 없이 `127.0.0.1`로 돌리면서 `adb reverse`를 걸지 않았다. 기기의 `127.0.0.1`은 기기 자신이다 | 스크립트로 돌린다. 손으로 돌리면 `adb -s <기기> reverse tcp:<포트> tcp:<포트>`를 먼저 건다 |
| 테스트가 시작하자마자 실패: `목 서버에 닿지 않음: http://127.0.0.1:38124 (ClientException: Connection closed before full header was received, uri=http://127.0.0.1:38124/_mock/reset)` | `adb reverse`는 걸었는데 PC의 그 포트에 서버가 없다(서버를 안 띄웠거나 포트가 다르다) | 서버를 그 포트로 띄운다. 서버 첫 줄 `mock-server: http://localhost:<포트>`의 포트와 `adb reverse`, `MOCK_BASE_URL`의 포트를 맞춘다 |
| `flutter-e2e: DEVICE=emulator-9999 가 adb devices 에 쓸 수 있는 상태(device)로 없음. 지금 목록:` 다음 `emulator-5554 (device)`, 종료 코드 2 | `DEVICE`가 `adb devices`에 없거나 `device` 상태가 아니다(`unauthorized` serial을 줘도 같은 문구) | 목록에서 `(device)`인 값을 그대로 넣는다. `unauthorized`면 기기에서 디버깅을 허용한다 |
| `flutter-e2e: adb 에 기기가 2개라 고르지 못함. DEVICE=<serial> 로 준다. 지금 목록:` 다음 `emulator-5554 (device)`, `R58M123 (unauthorized)`, `emulator-5556 (device)`, 종료 코드 2 | `device` 상태인 기기가 둘 이상인데 `DEVICE`가 없다 | `DEVICE=<serial>`을 준다 |
| `flutter-e2e: adb 에 쓸 수 있는 기기가 없음. 에뮬레이터를 켜거나 기기를 연결한다. 지금 목록:` 다음 `  (없음)`, 종료 코드 2 | 켜진 에뮬레이터나 연결된 기기가 없다 | 에뮬레이터를 켜고([4. 실행](#기기-찾기와-켜기)) 부팅이 끝난 뒤 다시 돌린다 |
| 스크립트 없이 `flutter test`만 돌렸을 때: `More than one device connected; please specify a device with the '-d <deviceId>' flag, or use '-d all' to act on all devices.` | 기기가 둘 이상인데 `-d`가 없다 | `-d <serial>`을 준다 |
| Dio 테스트는 통과하는데 WebView가 `net::ERR_CLEARTEXT_NOT_PERMITTED`로 실패 | debug 매니페스트에 `networkSecurityConfig`가 없다 | [평문 HTTP 허용](#android-전용-평문-http-허용-debugprofile만)의 파일을 넣는다 |
| 네이티브 코드의 요청이 `java.io.IOException: Cleartext HTTP traffic to 127.0.0.1 not permitted`로 실패 | 위와 같다. `HttpURLConnection`은 평문 HTTP 정책을 따른다 | 위와 같다 |
| 빌드 실패: `Manifest merger failed : Attribute application@networkSecurityConfig value=(@xml/network_security_config) from AndroidManifest.xml:3:18-78 is also present at AndroidManifest.xml:6:9-64 value=(@xml/app_network_config). Suggestion: add 'tools:replace="android:networkSecurityConfig"' to <application> element at AndroidManifest.xml:3:5-81 to override.` | `src/main` 매니페스트에 이미 다른 `networkSecurityConfig`가 있다 | debug·profile 매니페스트에 `tools:replace="android:networkSecurityConfig"`를 붙인다([위 예시](#android-전용-평문-http-허용-debugprofile만)) |
| `flutter-e2e: adb 가 없음 (Android SDK platform-tools 를 PATH 에)`, 종료 코드 2 | PATH에 `adb`가 없다 | Android SDK의 `platform-tools`를 PATH에 넣는다 |
| `flutter-e2e: PLATFORM=android\|ios\|macos\|web 가 필요함 (지금: '')`, 종료 코드 2 | `PLATFORM`을 빼먹었다 | `PLATFORM=android`를 준다 |
| 테스트는 통과했는데 끝에 `200 GET /favicon.ico ticket=- -> (없음, {})`와 `flutter-e2e: 경고: 목 파일이 없는 요청이 있음 (위 줄. 서버는 200 {} 를, STRICT=1 이면 404 오류를 준다)` | WebView나 네이티브 코드의 요청은 Dio 인터셉터를 거치지 않는다. 그래서 티켓 헤더도 없고(`ticket=-`) `e2eTest`가 잡지 못한다. 스크립트의 서버 로그 검사만 잡는다 | 그 요청의 목 파일을 `common`에 두거나, 앱이 그 요청에도 티켓 헤더를 붙이게 한다. `E2E_STRICT_LOG=1`이면 이 경우 종료 코드 3이다(스크립트 코드 기준) |
| 서버 로그(`build/mock-server.log`)에 `500 GET /attendance/today ticket=ATT-104: ATT-104/attendance/today.GET.json: _mock·body 와 같은 객체에 둘 수 없는 키: "status". 응답 본문은 "body" 안에 넣는다` (OS와 상관없는 줄이라 서버에 직접 요청해 받음. 이 OS의 앱으로는 확인하지 않음) | 응답 파일을 잘못 씀. v0.3.0부터 500 오류다 | [공통 문서의 목 파일 오류](README.md#목-파일-오류)대로 고친다. `python3 tool/mock-server/server.py --check e2e/mocks`로 한 번에 찾는다 |

이렇게 재현했습니다.

- `adb reverse` 없음: 서버를 38123으로 띄우고 `adb reverse` 없이 `--dart-define=MOCK_BASE_URL=http://127.0.0.1:38123`으로 `flutter test`를 돌렸습니다.
- 서버 없음: `adb reverse tcp:38124 tcp:38124`만 걸고 서버는 띄우지 않은 채 `--dart-define=MOCK_BASE_URL=http://127.0.0.1:38124`로 돌렸습니다.
- 틀린 `DEVICE`: 실제 `adb`에 `DEVICE=emulator-9999`를 줬습니다.
- 기기 0개, 기기 둘: `adb devices`에 정해 둔 목록을 찍는 가짜 `adb`를 PATH 앞에 두고 돌렸습니다. 두 경우 모두 서버를 띄우기 전에 멈춥니다.
- 평문 HTTP: debug 매니페스트에서 `<application>` 줄을 지우고, WebView(`webview_flutter`)와 `MainActivity`의 `HttpURLConnection`으로 `http://127.0.0.1:<포트>/_mock/routes`를 불렀습니다. 같은 실행에서 Dio 테스트 3개는 통과했습니다.
- 매니페스트 충돌: `src/main` 매니페스트에 `android:networkSecurityConfig="@xml/app_network_config"`를 넣고 `flutter build apk --debug`를 돌렸습니다.

## 7. 한계

- **클라우드 기기 팜(Firebase Test Lab 등)은 다루지 않습니다.** 기기가 내 PC에 adb로 붙어 있지 않아서 `adb reverse`를 걸 수 없습니다. 기기가 닿는 곳에 서버를 따로 띄우고 `--dart-define=MOCK_BASE_URL`로 그 주소를 넘기는 방법이 있지만 이 저장소의 스크립트는 그렇게 하지 않습니다(확인하지 않음).
- **USB 실기기와 Wi-Fi(무선 디버깅) 연결은 이 Mac에서 돌려 보지 않았습니다.** 스크립트는 `adb reverse`만 쓰므로 `adb devices`에 `device`로 나오는 기기면 같은 명령으로 돌 것으로 봅니다(확인하지 않음).
- **API 37 이상의 동작은 확인하지 않았습니다.** 평문 HTTP 설정은 그대로 넣어 둡니다.
- **release 빌드에서는 돌리지 않습니다.** 평문 HTTP 설정이 debug·profile에만 있고, `flutter test`는 debug APK를 만듭니다.
- **인터셉터를 거치지 않는 요청은 `e2eTest`가 못 잡습니다.** WebView, 네이티브 SDK, `Image.network`가 그렇습니다. 스크립트의 서버 로그 검사가 잡고, `E2E_STRICT_LOG=1`일 때만 실패로 칩니다. 이 검사는 `allowMissing`을 모릅니다.
- **앱 쪽 상태는 앱이 초기화합니다.** 서버는 티켓의 시나리오와 `_sequence`만 되돌립니다. 같은 기기에 앱이 그대로 남으므로 토큰, 로컬 DB, SharedPreferences는 `pumpApp`이나 테스트에서 직접 비웁니다.
- 그 밖의 공통 한계는 [공통 문서의 한계](README.md#한계)에 있습니다.
