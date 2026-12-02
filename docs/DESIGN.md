# jira-mock-server 설계

이 문서는 `server.py`가 무엇을 하고, 어떻게 동작하며, 왜 그렇게 만들었는지 적는다. 응답 파일을 쓰는 법과 앱 연결, Bruno 사용법은 [README](../README.md)에, Flutter 앱 E2E는 [docs/flutter/README.md](flutter/README.md)에 있고, 지금 구현이 이 설계와 어긋나는 곳(결함)과 고칠 순서는 [KNOWN-ISSUES](KNOWN-ISSUES.md)에 있다. 이 문서에서 A·B·C로 시작하는 ID는 KNOWN-ISSUES의 결함이고, L은 §1.3의 한계, D는 §10의 설계 결정이다.

## 1. 목적과 범위

### 1.1 풀려는 문제

Android, iOS, 웹 앱의 E2E 테스트에는 정해진 응답을 주는 서버가 필요하다. 앱은 base URL만 이 서버로 바꾸고 평소처럼 `<baseUrl>/<endpoint>`로 요청한다.

여러 작업이 같은 서버를 동시에 쓰고, 작업마다 필요한 응답이 다르다. endpoint를 새로 만드는 작업, 기존 응답을 바꾸는 작업, endpoint를 없애는 작업이 함께 돈다. 응답 세트가 하나뿐이면 한 작업의 변경이 다른 작업의 테스트를 깨뜨리므로 작업끼리는 서로 독립이어야 한다.

- **티켓이 작업의 경계다.** 앱은 모든 요청에 티켓 번호 헤더를 붙이고, 서버는 그 티켓 폴더에서 응답을 찾는다.
- **endpoint 하나가 응답 파일 하나다.** endpoint가 생기고 바뀌고 없어지는 일이 파일 하나를 만들고 고치고 지우는 일이 된다. 한 endpoint에 메서드가 여럿일 수 있어서 파일 이름은 `<endpoint>.<METHOD>.json`이다.
- **모든 작업이 같이 쓰는 응답은 `common`에 둔다.** 티켓 폴더를 먼저 보고 거기 없을 때만 `common`을 보므로, 티켓 폴더에는 그 작업에서 새로 생기거나 달라지는 endpoint만 두면 된다.
- **시나리오.** 한 작업 안에서도 같은 endpoint의 응답이 상황에 따라 달라야 할 때가 있다. 퇴근 전에는 퇴근 요청이 200이고 퇴근한 뒤에는 409인 식이다. 이런 상황별 응답 묶음을 시나리오라 부르고 티켓 폴더 안에 둔다. 티켓마다 시나리오를 하나 고를 수 있고, 고르면 그 묶음을 티켓 폴더보다 먼저 본다. 시나리오는 테스트가 관리 endpoint로 직접 고르거나(직접 고르기), 응답 파일에 적어 두어 그 응답을 보낼 때 바뀌게 한다(자동 전환). 찾는 순서와 폴더, 이름 규칙은 §5.1, 상태는 §3.4, 자동 전환은 §6.4, 직접 고르기는 §8.1에 있다.

저장소의 샘플 `mocks/`가 그 예다. `ATT-101`은 퇴근 처리가 409로 거절되는 작업, `ATT-102`는 퇴근 처리 응답이 3초 걸리고 로그인이 401로 실패하는 작업, `ATT-103`은 응답 껍데기가 다른 작업, `ATT-104`는 퇴근하면 오늘 근무 상태와 다음 퇴근 응답이 바뀌는 작업(시나리오 `clocked-out`, `server-error`)이다.

### 1.2 목표

| | 목표 | 구현 수단 |
|---|---|---|
| G1 | 작업끼리 독립 | 티켓 헤더가 응답 폴더를 고른다. 독립의 범위는 §3.4 |
| G2 | endpoint 하나가 파일 하나 | `<endpoint>.<METHOD>.json` (§5.2) |
| G3 | 공통 응답 위에 티켓, 티켓 위에 시나리오를 겹친다 | 스코프 순서(§5.1). 시나리오는 직접 고르기(§8.1)와 자동 전환(§6.4)으로 바꾼다 |
| G4 | 플랫폼과 무관(Android, iOS, 웹) | HTTP와 헤더 하나, CORS 전체 허용(쿠키를 싣는 요청 포함, §7.3), `0.0.0.0` 바인딩 |
| G5 | 설치 없이 실행 | Python 3.8 이상 표준 라이브러리만 쓰는 파일 하나 |
| G6 | 고치면 바로 반영 | 요청마다 파일을 다시 읽는다(캐시 없음) |
| G7 | 어떤 파일이 응답했는지 추적 | 진단 헤더, 한 줄 로그, `/_mock/routes` (§8) |
| G8 | 응답 파일이 잘못돼도 죽지 않음 | 예외를 500 `{"mockError": <메시지>}`로 바꾼다 (§8.3) |

### 1.3 범위와 한계

다루지 않는 것:

- **상태가 남는 흐름.** POST로 만든 항목이 다음 GET에 나오는 식의 동작. `_cases`, `_sequence`, 시나리오로 흉내만 낸다. 시나리오는 미리 만들어 둔 상태 사이를 옮겨 다닐 뿐이고 요청 값으로 데이터를 만들지 않는다.
- **WebSocket, SSE, gRPC.** HTTP 요청과 응답만 다룬다.
- **공개망과 운영 환경.** 인증, TLS, 요청 제한이 없다. 개발자 PC와 사내망에서만 쓴다는 전제다(§9).
- **성능.** 요청마다 디렉터리를 훑고 JSON을 파싱한다(D3).
- **Jira 연동.** 이름과 달리 Jira API를 호출하지도 흉내 내지도 않는다. 티켓 번호는 폴더 이름으로만 쓴다.

설계상 한계는 다음과 같다. 결함이 아니라 지금 설계가 정한 범위이고, 바꾸려면 §10의 결정을 다시 봐야 한다.

- **L1. 없는 endpoint가 성공으로 보인다(D6).** 경로 오타나 빠뜨린 응답 파일은 진단 헤더와 콘솔을 봐야 알 수 있다. `{}`에는 껍데기도 없어서 앱이 엉뚱한 곳에서 실패한다. 404를 주는 엄격 모드가 없다.
- **L2. 티켓은 헤더로만 고른다(D4).** 서버를 띄울 때 기본 티켓을 정하는 방법이 없다.
- **L3. 치환에 기본값과 형 변환이 없다.** 못 찾은 플레이스홀더는 원문 문자열로 나가고 경로 파라미터는 항상 문자열이라, 숫자 필드를 기대하는 앱 모델에서 파싱이 실패할 수 있다.
- **L4. 응답 헤더와 `_mock.file`은 치환하지 않는다.** `Location: /users/{{params.id}}` 같은 헤더를 만들 수 없다.
- **L5. 껍데기는 하나다(D10).** 오류용 껍데기를 따로 둘 수 없다. 4xx에 `envelope: true`를 주면 성공용 껍데기가 씌워진다.
- **L6. `_sequence`와 시나리오는 티켓 단위다(D11, D15).** 같은 티켓으로 여러 기기나 테스트가 동시에 붙으면 `_sequence` 순서가 섞이고, 한쪽이 바꾼 시나리오를 다른 쪽도 받는다. Android와 iOS의 E2E가 같은 티켓으로 함께 돌 때가 그렇다. 기기마다 다른 티켓을 쓰면 섞이지 않는다.
- **L7. 본문 비교의 범위.** multipart는 필드 단위로 비교할 수 없고 배열은 일부만 맞출 수 없다.
- **L8. `_mock.file`은 Range를 지원하지 않는다.** 구간 요청이 필요한 동영상 재생에는 쓸 수 없다.
- **L9. HTTP만 지원한다.** Android 9 이상은 평문 HTTP를 기본으로 막으므로 앱에 예외 설정(네트워크 보안 설정의 `domain-config`)이 필요하다. Android 17(API 37) 이상은 `localhost`·`127.0.0.1`만 따로 설정 없이 허용하고, 에뮬레이터의 `10.0.2.2`는 여전히 설정이 필요하다. iOS의 ATS는 URLSession 계열 클라이언트(`cupertino_http` 등)에만 걸리고 Dio 기본 어댑터(dart:io)에는 걸리지 않는다. iOS 27.2 시뮬레이터에서 `cupertino_http`는 ATS 설정 없이 `127.0.0.1`과 `localhost`에 붙었고, 루프백이 아닌 평문 HTTP 주소는 `code=-1022`로 막혔으며 `NSAllowsLocalNetworking`을 넣어도 그대로였다. 다른 iOS 런타임은 확인하지 않음이다. 앱 쪽 설정과 각 OS에서 실제로 확인한 동작은 Flutter OS별 문서([Android](flutter/android.md#android-전용-평문-http-허용-debugprofile만), [iOS](flutter/ios.md#3-3-선택-urlsession-계열-클라이언트-ats-예외-debug만), [macOS](flutter/macos.md#3-2-macos-debugprofileentitlements에-네트워크-클라이언트-권한))에 있다. 목록은 [Flutter 공통 문서의 OS별 안내](flutter/README.md#os별-안내)에, 네이티브 앱에 대한 안내는 [README의 앱에서 직접 붙이기](../README.md#앱에서-직접-붙이기-손으로-실행할-때)에 있다.
- **L10. 루트 경로에는 응답을 둘 수 없다(D2).** `<endpoint>.<METHOD>.json`에서 endpoint가 비면 파일 이름이 없다. `GET /`는 항상 "없음"(200 `{}`)이다.

## 2. 용어

이 표가 두 문서(DESIGN, KNOWN-ISSUES)의 용어 기준이다.

| 용어 | 뜻 |
|---|---|
| 티켓 | 티켓 헤더(기본 `X-Jira-Ticket`)의 값. 작업 하나를 가리킨다. 대문자로 바꿔 폴더 이름으로 쓴다 |
| endpoint | base URL 뒤의 경로. `<baseUrl>/attendance/clock-out`의 `attendance/clock-out` |
| 스코프 | 응답 파일을 찾는 폴더. 고른 시나리오 폴더, 티켓 폴더, `common` (§5.1) |
| 시나리오 | 한 티켓 안의 상황별 응답 묶음. `<티켓>/_scenarios/<시나리오>/` |
| 시나리오 해제 | 그 티켓이 시나리오를 고르지 않은 상태로 돌리는 것. 고르지 않은 상태를 기본 상태라 한다 |
| 직접 고르기 | 관리 endpoint `/_mock/scenario`로 시나리오를 고르거나 해제하는 것 (§8.1) |
| 자동 전환 | 응답 파일의 `_mock.scenario`로, 그 응답을 보낼 때 시나리오를 바꾸는 것 (§6.4) |
| 응답 파일 | `<스코프>/<endpoint>.<METHOD>.json`. endpoint의 `/`는 폴더가 된다 |
| 응답 정의 | 응답 파일의 JSON 내용. 본문 그대로이거나 `_mock`, `_cases`, `_sequence`로 감싼 형태 (§5.4) |
| 메타 | 응답 정의의 `_mock` 객체. 키 목록은 [README의 `_mock` 표](../README.md#응답-파일-내용) |
| 껍데기 | 성공 응답을 감싸는 공통 구조. 파일은 `_envelope.json` (§6.2) |
| 플레이스홀더 | `{{params.id}}`처럼 요청 값으로 바뀌는 자리 (§6.1) |
| 요청 컨텍스트 | 치환과 조건 비교에 쓰는 요청 정보. `params`, `query`, `headers`, `body`, `raw_body` |
| 관리 endpoint | 서버 자체를 다루는 `/_mock/routes`, `/_mock/reset`, `/_mock/scenario` (§8.1) |
| 초기화 | `/_mock/reset`. `_sequence` 카운터와 고른 시나리오를 지운다 (§3.4) |
| 오류 | 서버가 원인을 알려 주는 응답. 본문은 `{"mockError": <메시지>}` (§8.3) |
| 층 | `server.py` 코드의 계층(§3.2). 이 뜻으로만 쓴다 |

표기: `<티켓>`, `<시나리오>`, `<endpoint>`처럼 `<…>`는 값이 들어갈 자리다. `{id}`처럼 중괄호는 파일 이름에 실제로 쓰는 글자다.

## 3. 구조

### 3.1 파일

| 파일 | 역할 |
|---|---|
| `server.py` | 서버 전체. 외부 의존성 없음 |
| `test_server.py` | 실제 소켓으로 요청을 보내는 통합 테스트와 실행 스크립트 테스트 (§11) |
| `mocks/` | 응답 파일. 저장소에 든 것은 샘플이다 |
| `bruno/` | 샘플 `mocks/`에 요청을 보내 보는 Bruno 컬렉션. 쓰는 법은 [README의 Bruno 절](../README.md#bruno로-보내-보기) |
| `docs/` | 이 문서와 KNOWN-ISSUES. `docs/flutter/`는 Flutter 앱 E2E 안내: [공통 단계](flutter/README.md)와 OS별 문서([Android](flutter/android.md), [iOS](flutter/ios.md), [macOS](flutter/macos.md), [웹](flutter/web.md)) |
| `packages/mock_server_client/` | 순수 Dart 관리 API 클라이언트(`MockServer`)와 목 폴더 검사기(`check_e2e_mocks`). 검사기는 서버 규칙(`METHODS`, `TICKET_RE`, `SCENARIO_RE`, `ROUTE_FILE_RE`)을 복사해 쓴다 |
| `packages/mock_server_flutter/` | Flutter integration_test 접착 코드(`mockInterceptor`, `e2eTest`, `waitFor`). 쓰는 법은 [Flutter 공통 문서](flutter/README.md) |
| `scripts/flutter-e2e.sh` | 앱 루트에서 그대로 부르는 실행 스크립트. 빌드 전에 기기를 확인하고, 빈 포트로 서버를 띄우고 `flutter test`를 돌린다. 웹은 chromedriver를 띄우고 `flutter drive`를 돌린다. macOS에서 테스트 파일이 둘 이상인 폴더와 모든 웹 실행은 테스트 파일을 묶는 진입 파일(웹은 드라이버 파일도)을 만들어 돌리고 끝나면 지운다. 쓰는 법은 [Flutter 공통 문서의 실행](flutter/README.md#실행) |
| `scripts/check.sh` | 태그를 달기 전에 손으로 돌리는 검사 모음(CI 대신). 서버 테스트, 두 패키지의 analyze·format·test, Bruno 계약, 문서 링크, 셸 검사를 돌리고 표로 모은다(§11) |
| `scripts/check_links.py` | README와 `docs/` 아래 문서의 상대 링크와 앵커를 본다. `check.sh`가 부른다 |

### 3.2 `server.py`의 층

```
main · create_server · load_config · say                 기동과 설정, 콘솔 출력
make_handler → Handler (_handle · _scenario · _read_body · _send) · header_names
                                                         HTTP: 요청 읽기, 응답 쓰기, CORS, 관리 endpoint, 처리 순서 조립
segments_of · parse_body                                 요청 정규화
match_route · route_of · list_routes · scopes_of · list_scenarios · find_envelope · read_json
                                                         파일 찾기
pick_response · when_matches                             응답 고르기
render · wrap · partial_match · get_path · js_str        값 다루기
```

- HTTP 층이 아래 네 층을 부르고, 기동 층은 HTTP 층을 만든다(`make_handler`). 아래 네 층은 소켓을 모른다.
- 아래 네 층끼리는 호출 계층이 아니다. `_handle`이 요청 정규화, 파일 찾기, 응답 고르기, 값 다루기(`render`, `wrap`)를 차례로 부르고, 응답 고르기는 값 다루기(`partial_match`, `js_str`, `get_path`)를 쓴다.
- 어떤 응답을 줄지 정하는 일 가운데 스코프 순회, 메타 적용, 자동 전환은 지금 `_handle` 안에 있다(§12).

### 3.3 실행 모델과 설정

- `ThreadingHTTPServer`를 쓴다. 연결마다 스레드가 하나 생기고, `daemon_threads = True`라서 종료할 때 진행 중인 요청을 기다리지 않는다.
- `protocol_version = "HTTP/1.1"`이라 연결을 재사용한다(keep-alive). 그래서 모든 응답에 `content-length`를 단다.
- 소켓 타임아웃, 동시 연결 상한, 요청 본문 크기 상한은 없다(A5).

설정은 `load_config`가 정하고 `create_server`가 받는다.

| 항목 | 정하는 순서 | 기본값 | 비고 |
|---|---|---|---|
| 포트 | 인자 → `PORT` | 3000 | `int()`로 바꾼다 |
| mocks 폴더 | 인자 → `MOCKS_DIR` → `server.py` 옆의 `mocks/` | | `realpath`로 심볼릭 링크를 풀어 둔다. `_mock.file` 검사의 기준이다 |
| 티켓 헤더 이름 | 인자 → `TICKET_HEADER` | `x-jira-ticket` | 소문자로 저장한다 |
| `quiet` | 인자만 | 꺼짐 | 로그를 끈다. 테스트에서 쓴다 |
| `host` | `create_server`의 인자만 | `0.0.0.0` | `main()`이 넘기지 않으므로 실행하면 항상 `0.0.0.0`이다 |

### 3.4 공유 상태

요청 사이에 남는 상태는 `_sequence` 카운터(`counters`)와 티켓마다 고른 시나리오(`scenarios`) 둘뿐이다. 나머지는 요청마다 파일에서 다시 만든다. 둘 다 프로세스 메모리에 있어서 서버를 다시 시작하면 사라진다.

- `make_handler(config)`가 `counters`, `scenarios`, 락, 설정을 클로저로 잡은 `Handler` 클래스를 만든다. 서버 인스턴스마다 상태가 따로라서 테스트가 임시 폴더로 서버를 따로 띄울 수 있다.
- 쓰기는 모두 같은 락 안에서 한다. `scenarios` 읽기(`_handle`이 스코프를 정할 때, `GET /_mock/scenario`)는 락 없이 dict 조회 한 번이다.

**`_sequence` 카운터.**

- 키는 `<티켓 또는 ->|<응답 파일의 절대 경로>`이고, 중첩된 항목으로 내려갈 때마다 뒤에 붙는다. `_cases`의 항목은 번호를 붙여 `#case<i>`, `_sequence`의 항목은 번호 없이 `#seq`다.
- 그래서 바깥 `_sequence`의 서로 다른 항목에 든 안쪽 `_sequence`는 카운터 하나를 같이 쓴다. `[{"_sequence": ["a1","a2","a3"]}, {"_sequence": ["b1","b2","b3"]}]`는 a1, b2, b3, b3 순으로 나간다(B8).
- 응답을 고를 때마다 1씩 올리고 `min(n, 길이 - 1)`번째 항목을 쓴다. 오르는 시점은 §4에 있다(A9).
- 키에 티켓이 들어가므로 티켓끼리 섞이지 않는다. 시나리오 폴더의 응답 파일은 경로가 달라서 카운터도 따로다. 시나리오를 바꿨다가 돌아오면 기본 상태의 파일 카운터는 멈췄던 곳에서 이어진다.

**고른 시나리오.**

- `scenarios`는 티켓 → 시나리오 이름이다. 기본 상태인 티켓은 키가 없다.
- 직접 고르기(§8.1)는 폴더가 있는 이름만 넣고, 자동 전환(§6.4)은 이름 형식만 보고 넣는다. 그래서 폴더가 없는 이름이 들어 있을 수 있다.

**초기화(`/_mock/reset`).**

- 티켓 헤더가 있으면 키가 `<티켓>|`로 시작하는 카운터와 그 티켓의 시나리오를 지운다. 다른 티켓은 그대로다. 구분자 `|`까지 보므로 키 앞부분이 겹치는 `ATT-31`과 `ATT-310`도 섞이지 않는다.
- 티켓 헤더가 없으면 모든 티켓의 카운터와 시나리오를 지운다.
- 응답은 200 `{"reset": true, "ticket": <티켓 또는 null>}`이다. OPTIONS를 뺀 모든 메서드에 응답한다(C4).

**작업끼리의 독립(G1)이 지켜지는 범위.**

- 지켜지는 것: 응답 파일과 껍데기는 자기 티켓 폴더(와 그 안의 시나리오 폴더)와 `common`에서만 찾는다(§5.1). 카운터와 시나리오는 티켓마다 따로다.
- 공유되는 것: `common`의 파일을 고치면 그 endpoint를 자기 폴더에 두지 않은 모든 티켓의 응답이 바뀐다. 공통 응답이라는 뜻 그대로다.
- 새는 곳: 티켓 헤더 없는 초기화(위)와 같은 티켓을 여러 기기가 쓰는 경우(L6).

## 4. 요청 처리 흐름

`Handler._handle` 하나가 모든 메서드를 처리한다. 단계마다 실패하면 어떤 응답이 나가는지는 §8.3에 있다.

```mermaid
flowchart TD
    REQ["요청 수신"] --> RBODY{"본문 읽기<br/>(§7.1)"}
    RBODY -->|"길이를 알 수 없음"| R400C["400 오류<br/>연결을 닫는다"]
    RBODY -->|"읽음"| OPT{"OPTIONS 인가"}
    OPT -->|"예"| R204["204 + CORS<br/>(preflight, §7.3)"]
    OPT -->|"아니오"| TKT{"티켓 헤더 검사"}
    TKT -->|"형식 오류"| R400A["400 오류"]
    TKT -->|"없음 또는 정상"| ADM{"관리 endpoint 인가"}
    ADM -->|"예"| RADM["관리 응답 (§8.1)"]
    ADM -->|"아니오"| SEG{"경로 세그먼트 검사"}
    SEG -->|"위반"| R400B["400 오류"]
    SEG -->|"통과"| BODY["요청 컨텍스트 구성"]
    BODY --> SCOPE["다음 스코프<br/>(§5.1 순서)"]
    SCOPE --> MATCH{"match_route<br/>응답 파일이 있는가"}
    MATCH -->|"있음"| PICK{"pick_response<br/>조건이 맞는가"}
    MATCH -->|"없음"| NEXT{"남은 스코프"}
    PICK -->|"안 맞음"| NEXT
    NEXT -->|"있음"| SCOPE
    NEXT -->|"없음"| R200E["200 + 빈 객체<br/>x-mock-file: none"]
    PICK -->|"맞음"| CHK["_mock.scenario 이름 검사"]
    CHK --> FILE{"_mock.file 인가"}
    FILE -->|"예"| BYTES["파일 바이트 그대로"]
    FILE -->|"아니오"| REND["치환 후 껍데기"]
    BYTES --> DELAY["delayMs 대기"]
    REND --> DELAY
    DELAY --> SWITCH["자동 전환<br/>(티켓이 있을 때)"]
    SWITCH --> SEND["헤더 병합 후 전송"]
    BODY -.->|"이후 단계의 예외"| R500["500 오류"]
```

순서에서 알아 둘 점은 다음과 같다.

- 본문은 맨 먼저 한 번 읽는다. OPTIONS, 티켓 검사, 관리 endpoint, 경로 검사처럼 본문을 쓰지 않는 분기도 본문을 다 읽은 뒤에 응답하므로, keep-alive 연결의 다음 요청이 남은 본문과 섞이지 않는다.
- 본문이 어디서 끝나는지 알 수 없으면(§7.1) 다른 검사보다 먼저 400을 주고 연결을 닫는다. 연결을 계속 쓰면 남은 바이트가 다음 요청이 되기 때문이다.
- 티켓 검사가 관리 endpoint보다 먼저라서, 티켓 헤더 형식이 틀리면 관리 endpoint도 400이다.
- 본문을 읽은 OPTIONS는 티켓과 경로에 상관없이 204다. 응답 파일로 OPTIONS 응답을 정의할 수 없다.
- 상태는 응답을 보내기 전에 바뀐다. `_sequence` 카운터는 응답을 고를 때, 시나리오는 대기 뒤 전송 직전에 바뀐다. 전송이 실패해도 상태는 넘어간다(A9).
- 대기(`delayMs`)는 찾은 응답에만 적용된다. 못 찾아서 나가는 `{}`와 대기 전에 나는 오류(응답 파일 JSON, `status`, `_mock.scenario` 이름, `_mock.file`)는 기다리지 않는다. 대기 뒤에 나는 오류(`_mock.headers`가 객체가 아님 등)는 기다린 다음 500이 된다.

## 5. 응답 찾기

### 5.1 티켓과 스코프 순서

- 티켓은 헤더 값의 앞뒤 공백을 떼고 대문자로 바꾼 값이다. `^[A-Za-z][A-Za-z0-9]*-[0-9]+$`에 맞아야 하고, 그 대문자 값이 곧 폴더 이름이다. 비어 있으면 "티켓 없음"이다.
- 숫자 부분이 필수라서 `common`은 티켓이 될 수 없고 `..` 같은 값도 통과하지 못한다.
- 스코프 순서(`scopes_of`)는 이 규칙 하나다.

  | 상황 | 순서 |
  |---|---|
  | 시나리오를 고른 티켓 | `<티켓>/_scenarios/<시나리오>` → `<티켓>` → `common` |
  | 기본 상태인 티켓 | `<티켓>` → `common` |
  | 티켓 없음 | `common` |

- 각 스코프에서 응답 파일을 찾고(§5.2) 그 응답 정의가 요청과 맞으면(§5.4) 거기서 멈춘다. 파일이 없거나 조건이 맞지 않으면 다음 스코프로 넘어간다(D5). 끝까지 없으면 "없음"이고, 그 응답은 §8.3에 있다(D6).
- 스코프 폴더가 없는 것은 오류가 아니다. 그 스코프를 건너뛴다. 고른 시나리오의 폴더가 나중에 지워졌거나 처음부터 없던 이름이어도 마찬가지다.
- 스코프가 먼저고, 이름이 정확한지는 한 스코프 안에서만 따진다(§5.2). 티켓 폴더의 `users/{id}.GET.json`이 `common`의 `users/me.GET.json`보다 먼저 응답한다.
- 껍데기(`_envelope.json`)도 같은 순서로 찾는다. 응답 파일이 `common`에서 나왔더라도 요청의 티켓과 고른 시나리오를 기준으로 한다(§6.2).
- 티켓 폴더 이름은 OS가 비교한다. 대소문자를 구분하지 않는 파일 시스템(macOS 기본)에서는 소문자 폴더도 맞고, 구분하는 파일 시스템(Linux)에서는 맞지 않는다. 그 아래 경로는 서버가 직접 비교하므로 어디서나 대소문자를 가린다(C2).

**시나리오 스코프.** 사용법과 샘플 폴더 그림은 [README의 시나리오 절](../README.md#시나리오-같은-endpoint의-응답을-1번에서-2번으로)에 있다.

- `<티켓>/_scenarios/<시나리오>/` 아래에 티켓 폴더와 같은 모양으로 응답 파일을 둔다. 그 시나리오에서 달라지는 endpoint만 두면 된다. `_envelope.json`도 둘 수 있다. `common`에는 시나리오가 없다.
- 이름은 `^[A-Za-z0-9][A-Za-z0-9_-]*$`를 전체 일치로 검사한다. 첫 글자는 영문이나 숫자이고 그 뒤는 영문, 숫자, `-`, `_`다. 끝에 줄바꿈이 붙은 이름도 통과하지 못한다.
- ASCII로 제한한 것은 이름이 응답 헤더(`x-mock-scope`, `x-mock-scenario`, `x-mock-file`)에 들어가기 때문이다(A2).
- `list_scenarios`는 `_scenarios/` 아래에서 이름 규칙에 맞는 폴더만 시나리오로 센다. 직접 고르기의 확인, `GET /_mock/scenario`의 목록, `/_mock/routes`가 이 함수를 쓴다.

### 5.2 응답 파일 찾기 (`route_of`, `match_route`)

`route_of`가 파일 이름을 `(이름, METHOD)`로 나눈다. `.json` 바로 앞의 점 구간이 메서드이고 그 앞 전부가 이름이다. 이 꼴이 아니거나 메서드 자리의 값이 `METHODS`(GET, POST, PUT, PATCH, DELETE, HEAD)에 없으면 응답 파일이 아니다(`_envelope.json`, `report.pdf`). 찾기(`match_route`)와 목록(`list_routes`)이 이 함수를 같이 쓴다.

`match_route`는 경로 세그먼트를 스코프 폴더부터 한 단계씩 맞춰 내려간다. 단계마다 그 폴더에 있는 이름을 읽어(`os.listdir`) 세그먼트와 문자열로 비교한다. 세그먼트를 경로에 이어 붙이지 않는다.

1. 마지막 세그먼트가 아니면 폴더를 찾는다. 세그먼트와 이름이 같은 폴더로 먼저 내려간다.
2. 마지막 세그먼트면 요청 메서드의 응답 파일 가운데 이름이 세그먼트와 같은 것을 찾는다. 있으면 성공이다.
3. 1, 2에서 실패하면 이름이 `{<파라미터>}` 꼴인 폴더나 파일을 이름순으로 시도한다. 그때 세그먼트 값이 `params.<파라미터>`가 된다. 파라미터 이름은 영문, 숫자, `_`만 된다(`PARAM_RE`).

여기서 나오는 성질은 다음과 같다. README에 있는 사용 규칙(메서드마다 파일 따로, `{id}`, 정확한 이름 우선)은 되풀이하지 않는다.

- 요청 메서드의 파일이 없으면 "없음"이다. 405를 주지 않는다.
- 정확한 이름이 끝까지 못 가면 `{…}`로 되돌아온다. `users/me.DELETE.json`이 없으면 `DELETE /users/me`는 `users/{id}.DELETE.json`이 `id=me`로 응답한다. 정확한 이름의 폴더가 막다른 길일 때도 같다.
- 파일 이름의 메서드와 `.json`은 대소문자를 가리지 않는다. 그 앞의 이름과 폴더 이름은 서버가 직접 비교하므로 macOS와 Linux에서 결과가 같다. `/ME`는 `me.GET.json`에 맞지 않는다.
- HEAD는 `<endpoint>.GET.json`을 찾는다(B11, B13).
- 빈 세그먼트를 버리므로 `/users//42/`와 `/users/42`는 같다.
- endpoint 이름에 점이 있어도 된다. `GET /v1/items.json`의 응답 파일은 `v1/items.json.GET.json`이다.
- 폴더와 파일은 이름이 겹쳐도 된다. `users.GET.json`(`GET /users`)과 `users/` 폴더(`/users/…`)가 같이 있을 수 있다.
- 루트 경로는 L10.

### 5.3 경계 동작

README에 없고 평소에는 만나지 않는 동작이다.

- 폴더 안에 `GET.json`처럼 메서드만 적은 파일은 응답 파일이 아니다. 읽지 않고 `/_mock/routes`에도 나오지 않는다.
- `{user-id}`처럼 파라미터 이름에 허용하지 않는 글자가 있으면 파라미터가 아니라 글자 그대로의 이름이다. 요청 세그먼트가 정확히 `{user-id}`일 때만 맞는데, `/_mock/routes`에는 `GET /{user-id}`처럼 나와서 맞는 것처럼 보인다.
- 같은 `{…}` 이름이 경로에 두 번 나오면 뒤쪽 값이 남는다. `o/{id}/i/{id}.GET.json`에 `/o/1/i/2`를 보내면 `params.id`는 `"2"`다.
- 메서드의 대소문자만 다른 파일(`x.GET.json`과 `x.get.json`)이 한 폴더에 같이 있으면(대소문자를 구분하는 파일 시스템에서만 생긴다) 이름순으로 앞선 `x.GET.json`이 응답하고 `/_mock/routes`에는 같은 줄이 두 번 나온다.
- 스코프 바로 아래의 `_scenarios`라는 이름 그대로의 폴더는 endpoint 경로로 보지 않고, 그 아래 파일은 그 스코프의 `/_mock/routes` 목록에 섞이지 않는다. 그래서 `GET /_scenarios/x/secret`은 시나리오 폴더에 닿지 않는다. 더 깊은 곳(`users/_scenarios/`)의 같은 이름 폴더는 보통 폴더라서 요청에도 응답하고 목록에도 나온다. 다만 스코프 바로 아래의 `{…}` 폴더는 첫 세그먼트 `_scenarios`와도 맞는다.
- 이름은 유니코드 정규화 없이 비교한다. NFD로 저장된 한글 파일 이름은 NFC로 온 요청과 맞지 않는다. 맞는 경우에도 한글 이름은 `x-mock-file` 헤더 때문에 응답이 깨진다(A2).

### 5.4 응답 정의 해석 (`pick_response`)

응답 정의를 `(메타, 본문)`으로 푼다. 맞는 것이 없으면 "불일치"를 돌려주고, 그러면 다음 스코프로 넘어간다. 문법과 예는 [README의 응답 파일 내용](../README.md#응답-파일-내용)에 있다.

| 응답 정의의 모양 | 결과 |
|---|---|
| 객체가 아님(배열, 문자열, 숫자, null) | 그 값이 본문 |
| `_cases`가 배열인 객체 | `when`이 맞는 첫 항목. 하나도 없으면 불일치 |
| `_sequence`가 비어 있지 않은 배열인 객체 | 카운터 n번째 항목(§3.4). 마지막 항목은 반복 |
| `_mock`이 있는 객체 | 메타 + `body` 키의 값. `body`가 없으면 본문 없는 응답 |
| 그 밖의 객체 | 객체 전체가 본문 |

- 위에서부터 먼저 맞는 규칙을 쓴다. `_cases`가 있으면 같은 객체 안의 `_mock`, `body`는 보지 않는다.
- `_cases`, `_sequence`의 항목은 같은 규칙으로 다시 해석하므로 서로 중첩할 수 있다. 항목에서는 `_mock` 없이 `{"body": …}`만 써도 본문으로 본다.
- 파일 최상위에서는 `_mock`이 있을 때만 `body`를 본문 키로 본다(D9).
- 형식이 틀린 예약 키나 섞인 키는 검사하지 않는다(B2~B4).

### 5.5 조건 비교 (`when_matches`, `partial_match`)

`when`의 키와 뜻은 [README의 `_cases` 절](../README.md#같은-endpoint-요청에-따라-다른-응답-_cases)에 있다. 여기서는 비교 방법만 적는다.

- `when`은 객체이고 키끼리는 AND다. `when`이 없거나 비어 있으면 항상 일치한다. 모르는 키는 무시한다(B1).
- `query`는 쿼리 파라미터와 비교한다. 같은 키가 반복되면 마지막 값만 남는다(B9).
- `headers`는 `when`의 헤더 이름을 소문자로 바꿔 요청 헤더에서 찾고, 헤더마다 부분 일치로 비교한다.
- `contains`는 요청 본문 원문에 그 문자열이 들어 있는지 본다. 배열이면 전부 들어 있어야 한다.

부분 일치(`query`, `body`, `headers`)는 다음 순서로 판정한다.

1. 기대값이 객체면 키마다 다시 비교한다. 키는 점 경로다(`variables.id`, 배열은 `items.0`).
2. 실제 값이 없거나 null이면 기대값이 null일 때만 일치한다. 그래서 `{"authorization": null}`은 "헤더가 없을 때"라는 뜻이 된다.
3. 실제 값이 객체나 배열이면 기대값과 완전히 같아야 한다.
4. 그 밖에는 양쪽을 `js_str`로 문자열로 바꿔 비교한다. `7`, `"7"`, `7.0`이 같고 `true`와 `"true"`가 같다(D7).

`js_str`는 JavaScript의 `String(v)`처럼 바꾼다. `true`, `false`, `null`은 그 글자 그대로, 정수인 실수는 정수 표기로, 객체와 배열은 공백 없는 JSON으로 바꾼다.

## 6. 응답 만들기

### 6.1 값 치환 (`render`)

쓰는 법은 [README의 응답 파일 내용](../README.md#응답-파일-내용)과 [공통 응답 껍데기](../README.md#공통-응답-껍데기)에 있다.

- 플레이스홀더의 뿌리는 요청 컨텍스트의 `params`, `query`, `headers`, `body`다. `status`는 껍데기를 치환할 때만 뿌리가 된다. 경로는 `get_path`가 점으로 나눠 키와 배열 인덱스로 찾는다.
- 문자열 전체가 플레이스홀더 하나면 값을 타입 그대로 넣는다(숫자는 숫자, 객체는 객체). 문자열의 일부면 `js_str`(§5.5)로 바꿔 끼워 넣는다.
- 값을 못 찾으면 플레이스홀더 원문이 그대로 남는다(L3).
- `params`, `query`, `headers`의 값은 원래 문자열이라 통째로 치환해도 문자열이다. `"id": "{{params.id}}"`는 `"42"`다.
- 요청 헤더 이름은 소문자로 저장하므로 `headers`의 경로도 소문자로 써야 한다(B10).
- 치환 대상은 응답 본문과 껍데기의 문자열 값이다. 객체의 키, `_mock.headers`, `_mock.file`, `status`는 치환하지 않는다(L4).
- 치환은 한 번만 한다. 요청에서 온 값 안에 `{{…}}`가 있어도 다시 해석하지 않는다. 예외 하나는 B5에 있다.

### 6.2 껍데기 (`find_envelope`, `wrap`)

- 스코프 순서(§5.1)대로 각 스코프의 `_envelope.json`을 보고 처음 있는 것을 쓴다.
- `_mock.envelope` 값이 있으면 그 값을, 없으면 `status < 400`을 적용 여부로 삼는다(D10). 본문이 있을 때만 씌운다.
- `_mock.file` 응답, 본문 없는 응답, 못 찾아서 나가는 `{}`, 오류에는 씌우지 않는다.
- 응답 본문을 먼저 치환하고, 껍데기를 치환한 다음, 값이 정확히 `"{{body}}"`인 자리를 응답 본문으로 바꾼다. 자리는 여러 곳이어도 되고 깊이도 상관없다(B5).
- 껍데기 안에서 `{{body}}`는 응답 본문이고 `{{body.name}}`은 요청 본문의 필드다. 같은 이름이 두 가지를 가리킨다.
- 껍데기 전체가 `"{{body}}"` 하나면 응답 본문이 그대로 나간다. 껍데기가 없는 것과 같다.

### 6.3 파일 응답 (`_mock.file`)

- 경로는 응답 파일이 있는 폴더 기준이다. `realpath`로 푼 결과가 mocks 폴더 안의 파일이어야 하고, 아니면 오류(§8.3)다. 왜 막는지는 §9.
- 파일 전체를 읽어 그대로 보낸다. Content-Type은 내장 표(`MIME`), `mimetypes`, `application/octet-stream` 순으로 정한다.
- 치환과 껍데기는 적용하지 않는다. `status`, `delayMs`, `headers`는 적용한다.
- Range 요청은 무시하고 전체를 보낸다(L8).

### 6.4 자동 전환 (`_mock.scenario`)

찾은 응답의 메타에 `scenario`가 있으면 요청한 티켓의 시나리오를 바꾼다. 바꾸는 시점은 §4에 있다(A9). 쓰는 법은 [README의 시나리오 절](../README.md#시나리오-같은-endpoint의-응답을-1번에서-2번으로)에 있고, 왜 필요한지는 D16에 있다.

- 이름이면 그 시나리오를 고르고, `null`이면 해제한다. `_cases`, `_sequence` 항목의 `_mock`에도 쓸 수 있다.
- 이름 형식(§5.1)은 응답을 찾은 직후에 검사한다. 티켓이 있든 없든 검사하므로, 티켓 없는 요청이라도 이름이 틀리면 500이고 시나리오는 그대로다.
- 티켓 없는 요청에서는 시나리오를 바꾸지 않는다.
- 폴더가 있는지는 보지 않는다(D16). 그 티켓에 폴더가 없는 이름이면 다음과 같다.
  - 콘솔에 경고가 남는다.
  - 이름은 상태에 그대로 기록된다. 그 뒤로 `x-mock-scenario`, 로그의 `scenario=`, `GET /_mock/scenario`의 `scenario`에 그 이름이 나오지만 같은 응답의 `scenarios` 목록에는 없다.
  - 대소문자를 구분하는 파일 시스템에서는 그 스코프를 건너뛰므로 응답은 기본 상태와 같다. 구분하지 않는 파일 시스템에서 폴더와 대소문자만 다른 이름이면 경고와 달리 그 폴더의 응답이 나간다(C5).
- HEAD 요청도 GET 응답 파일의 `scenario`로 시나리오를 바꾼다(B13).
- 이 응답의 `x-mock-scenario`는 바꾸기 전 값이다. 바뀐 시나리오는 다음 요청부터 보인다.

### 6.5 상태 코드, 대기, 헤더

- 상태 코드는 `int(_mock.status)`이고 기본 200이다. 범위는 검사하지 않는다(B6).
- `delayMs`가 있으면 그만큼 기다린다. `_mock.file` 응답에도 적용된다.
- 응답 헤더는 CORS 헤더(§7.3) → 진단 헤더(§8.2) → `_mock.headers` 순으로 합친다. 같은 이름을 소문자로 쓰면 뒤의 것이 이긴다(A3).
- `_mock.headers`를 합치기 직전에 `access-control-expose-headers`에 `_mock.headers`의 이름을 더한다(§7.3). `_mock.headers`에 이 헤더를 직접 쓰면 그 값이 이긴다.
- 상태 코드가 204면 본문을 지운다. 다른 상태 코드는 본문을 그대로 둔다(A4).

## 7. HTTP 계층

### 7.1 본문 읽기 (`_read_body`)

`_handle`이 맨 처음에 한 번 부른다(§4). 본문을 끝까지 읽어서 같은 연결의 다음 요청과 섞이지 않게 하는 것이 목적이다.

- `Transfer-Encoding`이 있으면 마지막 코딩이 `chunked`여야 한다. chunk를 이어 붙이고, chunk 확장(`;` 뒤)은 버리고, 크기 0인 chunk 뒤의 트레일러는 빈 줄까지 읽고 버린다.
- `Transfer-Encoding`이 없으면 `Content-Length`만큼 읽는다. 없으면 본문 없음이다.
- UTF-8로 풀고 깨진 바이트는 대체 문자로 바꾼다.

본문이 어디서 끝나는지 알 수 없으면 400 오류를 주고 연결을 닫는다(`connection: close`). 콘솔에 한 줄 남긴다(§8.2).

| 경우 | 예 |
|---|---|
| `Content-Length`가 0 이상의 정수가 아님 | `abc`, `-5` |
| `Content-Length`가 여러 개이고 값이 다름 | `3`과 `5` |
| `Content-Length`가 18자리를 넘음 | |
| `Transfer-Encoding`의 마지막 코딩이 `chunked`가 아님 | `gzip`, `chunked, gzip` |
| chunk 크기가 16진수가 아님 | `zz`, `-1`, `0x10` |
| chunk 데이터 뒤가 줄바꿈이 아님 | 선언한 크기보다 데이터가 김 |
| 본문이나 줄이 끝나기 전에 연결이 닫힘 | |

크기와 시간 제한은 없다. 선언한 길이보다 짧은 본문은 클라이언트가 연결을 닫을 때까지 기다린다(A5).

### 7.2 본문 해석 (`parse_body`)

1. 비어 있으면 "본문 없음"이다.
2. 앞의 공백을 빼고 `{`나 `[`로 시작하면 Content-Type과 상관없이 JSON으로 먼저 읽어 본다(D8).
3. Content-Type이 `application/x-www-form-urlencoded`면 키와 값의 dict로 만든다.
4. 그 밖에는 JSON으로 읽어 보고, 안 되면 원문 문자열로 둔다.

multipart는 해석하지 않는다. 원문 문자열로 남으므로 `contains`로만 구분할 수 있다(L7).

### 7.3 응답 쓰기 (`_send`)

| 본문 | 전송 | 기본 Content-Type |
|---|---|---|
| bytes | 그대로 | `_mock.file` 처리에서 정한다 |
| 없음 | 0바이트 | 없음 |
| 문자열 | UTF-8 | `text/plain; charset=utf-8` |
| 그 밖(객체, 배열, 숫자, null) | 2칸 들여쓴 JSON | `application/json; charset=utf-8` |

- 항상 `content-length`를 단다. HEAD에는 헤더만 보낸다.
- 서버가 만드는 모든 응답에 CORS 헤더(`access-control-allow-origin: *`, `-allow-methods: GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS`, `-allow-headers: *`, `-expose-headers: x-mock-file, x-mock-scope, x-mock-scenario`, `vary: Origin`)를 붙인다. 응답마다 `Handler._cors`(`cors_headers`)가 요청의 `Origin`을 보고 만든다. 세 경우에는 값이 달라진다.
  - 요청에 `Origin`이 있고 `http(s)://호스트[:포트]` 모양(`ORIGIN_RE`, 호스트는 이름·IPv4·`[IPv6]`)이면 `allow-origin`에 그 값을 그대로 쓰고 `access-control-allow-credentials: true`를 더한다. 브라우저는 쿠키나 `withCredentials`를 실은 요청에 `allow-origin: *`를 받아 주지 않기 때문이다. preflight도, 본문 오류 400도 같다. `Origin`이 없거나 이 모양이 아니면(`null`, `file://`, 경로가 붙은 값, 줄바꿈이 든 값) 예전처럼 `*`이고 `allow-credentials`는 없다.
  - `vary: Origin`은 `Origin`이 없는 응답에도 단다. 같은 URL의 응답이 `Origin`에 따라 달라지므로, 캐시가 `*` 응답을 쿠키 요청에 내주지 않게 하려는 것이다. `_mock.headers`에 `vary`를 쓰면 그 값이 이긴다.
  - 쿠키를 실은 요청에서 브라우저는 `allow-headers`, `expose-headers`, `allow-methods`의 `*`를 와일드카드가 아니라 글자 그대로 읽는다(Fetch 표준). 그래서 메서드와 노출 헤더는 이름을 나열하고, preflight는 요청한 헤더 이름을 돌려준다(아래). `*`로 줄이면 쿠키 요청이 깨진다. preflight의 `allow-headers`만 `*`로 바꾼 서버로 Chrome 157에서 돌려 보니, `X-Jira-Ticket`을 붙인 쿠키 요청은 `Failed to fetch`였고 헤더를 붙이지 않은(preflight 없는) 쿠키 요청은 200이었다. `allow-methods`와 `expose-headers`의 `*`는 확인하지 않음이다.
  - Chrome 157 headless에서 다른 포트의 페이지가 `fetch(…, {credentials: 'include'})`(티켓 헤더를 붙여 preflight가 나가는 것과 안 나가는 것)와 `XMLHttpRequest.withCredentials = true`로 부르는 것을 돌렸다. 바꾸기 전 서버(`v0.1.0`)는 셋 다 실패(`fetch`는 `TypeError: Failed to fetch`, XHR은 `error` 이벤트)했고 쿠키 없는 `fetch`만 200이었다. 바꾼 뒤에는 넷 다 200이었다. 다른 브라우저는 확인하지 않음이다.
  - preflight(OPTIONS) 응답의 `allow-headers`는 요청의 `Access-Control-Request-Headers`에 든 이름을 소문자로 바꿔 그대로 돌려준다. `*`는 Fetch 표준상 `Authorization`을 포함하지 않기 때문이다. 헤더 이름 모양(RFC 9110 token)이 아닌 값은 버리고(`header_names`), 남는 이름이 없으면 `*`다.
  - 응답 파일을 찾은 응답의 `expose-headers`는 진단 헤더 셋 뒤에 `_mock.headers`의 이름(소문자, 중복 없이)을 더한다. 그래서 `_mock.headers`로 준 헤더도 브라우저 JS에서 읽힌다.
- 값이 여러 개인 헤더는 쓸 수 없다(A7).
- 헤더 값은 latin-1로만 쓸 수 있다. 쓸 수 없는 값이면 응답이 깨진다(A2).
- `http.server`가 스스로 내는 응답(깨진 요청줄, 지원하지 않는 메서드)은 `_send`를 거치지 않는다(§8.3).

## 8. 관리 endpoint, 진단, 오류

### 8.1 관리 endpoint

| 요청 | 동작 |
|---|---|
| `/_mock/routes` (OPTIONS 외 모든 메서드) | 스코프별 `"<METHOD> /<endpoint>"` 목록 |
| `/_mock/reset` | 초기화 (§3.4) |
| `GET /_mock/scenario` | 그 티켓의 상태. `{"ticket", "scenario", "scenarios"}` |
| `POST /_mock/scenario/<시나리오>` | 직접 고르기. 200 `{"ticket", "scenario"}` |
| `DELETE /_mock/scenario` | 시나리오 해제. 200 `{"ticket", "scenario": null}` |

`/_mock/routes`:

- mocks 폴더 바로 아래의 모든 폴더를 스코프로 나열하고, 티켓마다 시나리오 폴더를 `<티켓>/_scenarios/<시나리오>` 키로 따로 나열한다.
- `route_of`가 나눌 수 있는 이름(§5.2)만 센다.
- `?ticket=<티켓>`을 주면 `common`과 그 티켓(과 그 시나리오들)만 나온다.
- 스코프 안의 폴더 심볼릭 링크는 따라가지 않는다. 링크된 폴더 안의 응답 파일은 요청에는 응답하지만 목록에는 나오지 않는다. 스코프 폴더 자체(mocks 바로 아래의 티켓 폴더)가 링크이면 그 안은 목록에 나온다.

`/_mock/scenario`:

- 티켓마다 따로 동작하므로 티켓 헤더가 있어야 한다.
- `GET`의 `scenario`는 고른 이름이거나 null이다. 자동 전환으로 들어간 이름이면 `scenarios` 목록에 없는 이름일 수 있다(§6.4).
- `POST`는 폴더가 있는 이름만 받는다. 이름 오타를 그 자리에서 알리려는 것이다. 자동 전환이 폴더를 보지 않는 것(D16)과 다르다.
- 그 밖의 메서드와 경로 조합은 오류(§8.3)다.

경로 일치:

- `/_mock/routes`와 `/_mock/reset`은 경로가 정확히 같을 때만 관리 endpoint다.
- `/_mock/scenario`와 `/_mock/scenario/…`는 `_scenario`가 받는다. 뒤의 나머지에서 앞뒤 `/`를 떼고 URL 디코딩한 값이 이름이다.
- 그 밖의 `/_mock/…` 경로는 끝 슬래시(`/_mock/routes/`)나 오타(`/_mock/scenarios`)까지 모두 일반 endpoint로 처리된다. 응답 파일이 없으면 "없음"(§8.3)이다.

### 8.2 진단

응답 헤더로 클라이언트에서 확인할 수 있다. CORS의 `expose-headers`에 들어 있어 브라우저 JS에서도 읽힌다.

| 헤더 | 값 |
|---|---|
| `x-mock-file` | 응답한 파일의 mocks 기준 상대 경로. 못 찾았으면 `none` |
| `x-mock-scope` | 응답한 스코프(`<티켓>/_scenarios/<시나리오>`, `<티켓>`, `common`). 못 찾았으면 `none` |
| `x-mock-scenario` | 이 응답을 고를 때 그 티켓이 고른 시나리오. 기본 상태면 헤더가 없다 |

- 응답 파일을 찾은 뒤 예외가 나서 가는 500에는 이 헤더가 하나도 없다. 어느 파일이 문제인지는 콘솔 로그를 봐야 한다(B6).
- 대소문자를 구분하지 않는 파일 시스템에서는 실제 폴더 이름이 아니라 요청한 이름이 나온다(C2, C5).

콘솔 로그(`make_handler` 안의 `log()`, `quiet`면 끈다)는 사건마다 한 줄을 표준 출력에 쓴다.

- 쓰기는 `say`가 한다. 기동 출력(`main`)도 같은 함수를 쓴다. 기동 출력의 첫 줄은 `mock-server: http://localhost:<포트>`이고, `PORT=0`으로 띄운 쪽은 이 줄에서 실제 포트를 읽는다.
- 표준 출력에 쓰지 못해도(읽는 쪽이 먼저 끝난 파이프, 닫힌 파일) 그 줄만 버리고 요청은 그대로 처리한다. 첫 줄만 읽고 파이프를 닫아도, 처음부터 닫힌 파이프로 띄워도 서버는 돈다.
- 끊긴 파이프를 만나면 그 뒤의 표준 출력은 `/dev/null`로 보낸다. 버퍼에 남은 줄 때문에 종료할 때 오류가 나거나 종료 코드가 바뀌지 않는다.
- 표준 오류는 다루지 않는다. 끊긴 연결의 traceback(A6)이 표준 오류로 가므로, 띄우는 쪽은 표준 오류를 읽지 않는 파이프로 두지 말고 파일이나 `/dev/null`로 보내거나 물려준다.

응답 파일을 찾은 요청은 이렇게 남는다.

```
409 POST /attendance/clock-out ticket=ATT-101 -> ATT-101/attendance/clock-out.POST.json
```

시나리오를 고른 티켓은 `ticket=ATT-104 scenario=clocked-out`처럼 시나리오가 같이 찍힌다. 그 밖의 줄은 다음 꼴이다.

| 사건 | 줄 |
|---|---|
| 못 찾음 | `200 <METHOD> <경로> ticket=<티켓> -> (없음, {})` |
| 본문의 끝을 알 수 없음 | `400 <METHOD> <경로>: <메시지>` |
| 티켓 형식 오류 | `400 <METHOD> <경로> ticket=<헤더 원문> (형식 오류)` |
| 500 | `500 <METHOD> <경로>: <메시지>` |
| 직접 고르기, 해제 | `scenario: <티켓> -> <시나리오>` 또는 `-> (기본)` |
| 자동 전환 | `scenario: <티켓> -> <시나리오> (<응답 파일>)`. 해제면 `(기본)`. 폴더가 없으면 끝에 경고(아래) |
| 초기화 | `reset: <티켓> (_sequence 카운터, 시나리오)`. 티켓 헤더가 없으면 `모든 티켓` |

- 자동 전환 줄의 괄호 안 응답 파일이 시나리오를 바꾼 파일이다. 시나리오가 뜻밖에 바뀌었으면 이 줄을 찾는다. 이 줄은 그 응답의 요청 줄 바로 뒤에 남는다.
- 폴더가 없을 때 붙는 경고는 `경고: <티켓>/_scenarios/<시나리오> 폴더가 없어 응답은 그대로`다(§6.4).
- 남지 않는 것: OPTIONS, `/_mock/routes`, `GET /_mock/scenario`, 관리 endpoint의 400·404·405, 경로 검사 400, `http.server`가 스스로 낸 오류(A6). `http.server`의 기본 접근 로그(`log_message`)는 꺼 두었다(D14).

### 8.3 오류

원칙은 "죽지 않고 원인을 응답으로 알린다"다(D12). 오류 본문은 `{"mockError": <메시지>}`이고, 응답 파일의 오류는 그 endpoint를 부를 때 드러난다. 서버를 띄울 때는 검사하지 않는다(C1).

| 상황 | 응답 | 콘솔 |
|---|---|---|
| 본문이 어디서 끝나는지 알 수 없음(§7.1) | 400. 연결을 닫는다 | 한 줄 |
| 티켓 헤더 형식 오류 | 400 | 한 줄 (`(형식 오류)`) |
| 허용하지 않는 경로 세그먼트(§9) | 400 | 없음 |
| `/_mock/scenario`에 티켓 헤더가 없음 | 400 | 없음 |
| 없는 시나리오를 `POST`로 고름 | 404. 본문에 `scenarios` 목록 | 없음 |
| `/_mock/scenario`의 메서드와 경로 조합이 틀림 | 405 | 없음 |
| 어느 스코프에도 없거나 조건이 맞지 않음 | 200 `{}`, `x-mock-file: none` | 한 줄 (`-> (없음, {})`) |
| 응답 파일의 JSON이 깨짐 | 500 | 한 줄 |
| `_mock.scenario` 이름 형식 오류 | 500 | 한 줄 |
| `_mock.file`이 없거나 mocks 폴더 밖 | 500 | 한 줄 |
| `_mock` 값의 타입 오류, 그 밖의 예외 | 500 | 한 줄 |
| 깨진 요청줄, 지원하지 않는 메서드 | `http.server` 기본 HTML(400, 501). CORS 헤더 없음 | 없음 (A6) |

- 콘솔 칸의 줄 모양은 §8.2에 있다.
- 500 응답에는 진단 헤더가 없고(§8.2), 메시지에 절대 경로가 들어갈 수 있다(C3).

## 9. 보안 모델

- **신뢰하는 입력**은 mocks 폴더의 파일이다. **신뢰하지 않는 입력**은 요청이다.
- 요청이 파일 시스템에 닿는 길은 셋이고 각각 막아 두었다.
  - 티켓 헤더: 정규식(§5.1)을 통과한 값만 폴더 이름이 된다.
  - 경로: `segments_of`가 `.`이나 `..`인 세그먼트와 `/`, `\`, NUL이 든 세그먼트를 거부한다. URL 디코딩 뒤에 검사하므로 `%2e%2e`, `%2F`도 걸린다. 통과한 세그먼트도 경로에 이어 붙이지 않는다. `match_route`는 폴더에 실제로 있는 이름과 비교해서 같은 것만 연다.
  - `_mock.file`: 응답 파일 작성자가 쓰는 값이지만 `realpath` 결과가 mocks 폴더 밖이면 거부한다. 심볼릭 링크와 절대 경로도 걸린다.
- 요청 값은 응답 본문에 치환되어 들어가고 다시 해석되지 않는다(예외는 B5).
- 요청에서 비롯되어 응답 헤더로 가는 값은 검사를 통과한 티켓(`x-mock-scope`), 실제 폴더에 맞은 경로(`x-mock-file`), 시나리오 이름(`x-mock-scenario`), preflight의 `access-control-allow-headers`, `access-control-allow-origin`뿐이다. `allow-headers`는 요청의 `Access-Control-Request-Headers`에서 헤더 이름 모양인 것만 고른 값이고, `allow-origin`은 요청의 `Origin`이 `ORIGIN_RE`에 전체 일치할 때만 그 값이다(§7.3). 둘 다 줄바꿈이 들어갈 수 없다. `_mock.headers`와 `_mock.file`의 Content-Type은 신뢰하는 입력인 응답 파일에서 온다. 시나리오 이름은 실제 폴더 목록에 있는 이름(직접 고르기)이거나 응답 파일 작성자가 쓴 이름(자동 전환)이고, 둘 다 이름 규칙(§5.1)을 전체 일치로 통과한 값이다.
- 막지 않는 것: 바인딩, CORS, 관리 endpoint에 제한이 없어서 같은 망의 호스트와 개발자가 연 웹페이지가 응답을 읽고 상태를 바꿀 수 있다(C4). **mocks에 실제 개인정보나 실제 토큰을 넣지 않는다는 것이 전제다.**
- `Origin`을 되돌려 주고 `allow-credentials: true`를 다는 것(§7.3)은 이 범위를 넓힌다. 개발자가 연 아무 웹페이지나, 쿠키를 실은 요청을 보내고 그 응답까지 읽을 수 있다. 쿠키 없는 요청은 `*`일 때도 이미 그랬다.
  - 서버 스스로는 쿠키를 만들지도 보지도 않고 인증도 없다. 그래서 서버가 가진 비밀이 새지는 않는다.
  - 다만 브라우저는 쿠키를 포트가 아니라 호스트로 고른다. 같은 컴퓨터의 다른 앱이 `localhost`나 `127.0.0.1`에 심어 둔 쿠키가 목 서버로 가는 쿠키 요청에도 실린다.
  - 그 쿠키는 응답 파일이 `{{headers.cookie}}`처럼 요청 헤더를 본문이나 헤더에 옮길 때만 응답에 나오고, 그러면 그 페이지가 읽을 수 있다. `_cases`가 `when.headers`로 쿠키나 `Authorization`을 보고 응답을 고르면 값은 나오지 않아도 응답 차이로 짐작할 수 있다. **응답 파일에서 `cookie`·`authorization` 요청 헤더를 쓰지 않는다**는 것도 전제에 더한다.
  - Chrome 157 headless에서 확인한 것: `http://127.0.0.1:<포트 A>` 페이지가 `document.cookie`로 심은 쿠키가 `http://127.0.0.1:<포트 B>`의 목 서버로 가는 `credentials: 'include'` 요청에 실렸다. 본문이 `{"c": "{{headers.cookie}}"}`인 응답 파일을 두자, 바꾼 서버에서는 페이지가 그 쿠키 값을 읽었고 `v0.1.0`에서는 요청 자체가 `Failed to fetch`였다. `credentials`를 주지 않은 `fetch`에는 쿠키가 실리지 않았다. 다른 브라우저, `localhost`와 `127.0.0.1` 사이는 확인하지 않음이다.
- 로그와 오류 메시지로 새는 것은 C3에 있다. 자원 고갈은 A5에 있다.

## 10. 설계 결정

| | 결정 | 근거 | 대가 |
|---|---|---|---|
| D1 | 표준 라이브러리만 쓰는 파일 하나 | 설치할 패키지가 없어야 하고 macOS 기본 `python3`로 돌아야 한다 | `http.server`가 해 주지 않는 것을 직접 챙겨야 한다 |
| D2 | endpoint 하나가 파일 하나. 이름은 `<endpoint>.<METHOD>.json` | endpoint를 만들고 고치고 없애는 일이 파일 하나로 끝난다. 메서드가 여럿일 수 있어서 이름에 메서드를 넣는다 | 파일 이름에 못 쓰는 문자를 그대로 물려받는다. L10 |
| D3 | 요청마다 파일을 다시 읽는다 | 재시작 없이 고칠 수 있다 | 요청마다 디렉터리 탐색과 JSON 파싱을 한다 |
| D4 | 티켓은 요청 헤더로 받는다 | 여러 작업이 같은 서버를 동시에 쓰므로 요청마다 어느 작업인지 알아야 한다. URL은 `<baseUrl>/<endpoint>` 그대로 둔다 | 헤더를 못 붙이는 요청(이미지 태그, 웹뷰, 외부 SDK)은 티켓 응답을 못 받는다. 티켓을 바꾸려면 앱 쪽 값을 바꿔야 한다. L2 |
| D7 | 값은 문자열로 바꿔 비교한다 | JavaScript `String()`과 같은 결과를 내도록 | 타입을 구분하는 분기를 쓸 수 없다 |
| D8 | 본문은 Content-Type보다 모양을 먼저 본다 | Content-Type을 틀리게 보내는 클라이언트(`curl -d`)가 있다 | form 타입이어도 `{`로 시작하면 JSON으로 읽는다 |
| D9 | 최상위에서는 `_mock`이 있을 때만 `body`를 본문 키로 본다 | 실제 응답에 `body` 필드가 있을 수 있다 | 항목에는 이 보호가 없다(B2) |
| D11 | `_sequence` 카운터는 메모리에 두고 키에 티켓을 넣는다 | 티켓끼리 섞이지 않게 | L6. 재시작하면 사라진다 |
| D12 | 예외는 500 오류로 바꾸고 계속 돈다 | 죽지 않고 원인을 응답으로 알린다 | 예외 메시지를 그대로 내보낸다(B6, C3) |
| D13 | `0.0.0.0` 바인딩과 CORS 전체 허용. `Origin`이 있으면 그 값과 `allow-credentials: true`로 허용 | 같은 망의 실기기와 웹 앱이 바로 붙는다. 쿠키로 인증하는 웹 앱도 붙는다 | C4. 아무 웹페이지나 쿠키 요청의 응답을 읽을 수 있다(§9) |
| D15 | 시나리오는 티켓 폴더 안의 `_scenarios/<시나리오>/` 스코프이고, 고른 시나리오는 서버가 티켓마다 기억한다 | E2E 중인 앱은 요청 모양을 바꿀 수 없으므로 상태를 서버에 둔다 | L6. 재시작하면 사라진다. 여러 티켓이 시나리오 폴더를 같이 쓸 수 없다 |
| D16 | 응답 파일의 `_mock.scenario`로 시나리오를 바꾼다(자동 전환) | 테스트가 요청 사이에 끼어들 수 없는 흐름이 있다 | 상태가 요청 순서에 묶인다. 이름 오타는 경고 로그로만 드러난다 |

- D1: 직접 챙겨야 하는 것은 타임아웃, 오류 응답 형식, 헤더 인코딩이다(A2, A5, A6). TLS도 없다.
- D15: 티켓이 `common`을 덮어쓰는 모양에 스코프 하나를 더 얹은 것이다. 달라지는 endpoint만 파일로 두면 되고 D2가 그대로다.
- D15와 `_sequence`의 차이: `_sequence`는 응답 파일 하나를 몇 번째 불렀는지로 응답을 고르고, 시나리오는 티켓의 상태 하나로 여러 endpoint를 한꺼번에 바꾼다.
- D16: 앱이 퇴근 요청을 보낸 뒤 곧바로 오늘 근무를 다시 읽는 흐름에는 테스트가 끼어들 틈이 없다. 폴더 존재를 보지 않는 것은 `common`의 파일 하나가 여러 티켓의 상태를 넘길 수 있게 하려는 것이다(§6.4).

**열린 질문.** 아래 결정은 동작만 있고 이유가 기록되어 있지 않다. 유지할지, 설정으로 바꿀지를 정해야 한다.

- **D5** 조건이 맞지 않아도 다음 스코프로 넘어간다(대가: 응답이 어디서 나왔는지는 `x-mock-scope`를 봐야 안다). 티켓 파일의 `_cases`가 불일치일 때 `common`으로 넘길지, 그 티켓에서 "없음"으로 끝낼지.
- **D6** 어디에도 없으면 200 `{}`다(대가: L1). 기본을 200 `{}`로 둘지 404로 둘지, 엄격 모드를 설정으로 둘지.
- **D10** 껍데기는 `status < 400`일 때만 기본으로 씌운다(대가: L5). 오류용 껍데기를 따로 둘지.
- **D7** 비교의 기준인 JavaScript `String()` 동작(`js_str` 주석은 이 저장소에 없는 Node 구현을 기준으로 든다). 그 기준을 계속 따를지, 타입까지 비교하는 방식을 둘지.
- **D14** 기본 접근 로그를 끄고 한 줄 로그를 직접 쓴다(대가: `http.server`가 스스로 낸 오류가 남지 않는다, A6). 그 오류도 같은 한 줄 로그로 남길지.

## 11. 테스트

실행은 프로젝트 루트에서 한다.

```bash
python3 -m unittest -v                                          # 전부. 개수와 결과는 이 명령으로 확인한다
python3 -m unittest test_server.MockServerTest.<테스트 이름>     # 하나만
```

테스트 이름은 무엇을 확인하는지 적은 한글 메서드 이름이다(예: `test_시나리오는_티켓마다_따로`). 다루는 범위는 이름 목록이 곧 목록이다.

구조:

- 서버 테스트는 `MockServerTest` 한 클래스다. `scripts/flutter-e2e.sh`는 `FlutterE2EScriptTest`가 따로 본다(아래). `MockServerTest`의 `setUpClass`가 임시 mocks 폴더를 만들어 공통 파일(`common/_envelope.json` 등)을 쓰고, `create_server(port=0, mocks_dir=…, quiet=True, host="127.0.0.1")`로 서버 하나를 스레드에 띄운다.
- 거의 모든 테스트가 이 서버 하나와 mocks 폴더, 카운터, 시나리오 상태를 같이 쓴다. 그래서 테스트마다 다른 티켓(`ATT-1`, `ATT-26` …)을 쓴다. 테스트를 더할 때는 아직 쓰지 않은 티켓 번호를 고른다.
- 표준 출력이 닫혔을 때의 테스트만 서버를 따로 띄운다. 같은 mocks 폴더로 `server.py`를 별도 프로세스로 띄우거나(`spawn`), `quiet=False`인 서버를 하나 더 만든다.
- 필요한 응답 파일은 테스트 안에서 그때그때 쓴다. 요청마다 파일을 다시 읽는 성질(D3) 덕분이다.

헬퍼:

- `write(rel, value)`: 임시 mocks 폴더 기준 경로 `rel`에 파일을 쓴다. 폴더는 알아서 만든다. `value`가 문자열이면 그대로, bytes면 바이너리로, 그 밖의 값은 JSON으로 쓴다.
- `call(method, url, ticket=None, body=None, content_type="application/json", headers=None, port=None)`: 요청마다 새 연결로 요청을 보낸다. `ticket`은 `X-Jira-Ticket` 헤더가 되고, `body`가 문자열이 아니면 JSON으로 보낸다. `port`를 주면 그 포트의 서버로 보낸다. `(상태 코드, 헤더 dict(이름은 소문자), 파싱한 본문, 원문 bytes)`를 돌려준다. 본문이 JSON이 아니면 파싱한 본문 자리에 원문 bytes가, 비어 있으면 `None`이 들어간다.
- `raw_request(method, path, headers=None, body=b"", close=False)`(모듈 함수): 요청 하나를 바이트로 만든다. 헤더와 본문을 그대로 쓰므로 틀린 `Content-Length`나 chunked 본문도 만들 수 있다.
- `exchange(data, timeout=5)`: 바이트를 연결 하나로 그대로 보내고, 서버가 연결을 닫을 때까지 받은 응답을 `(상태 코드, 헤더 dict, 파싱한 본문)` 목록으로 돌려준다. 같은 연결에 요청을 이어 보내는 테스트에 쓴다. 마지막 요청은 `close=True`로 만든다. 서버가 닫지 않으면 `timeout` 뒤에 실패한다.
- `spawn(stdout, port)`, `stop(proc, err)`: `server.py`를 별도 프로세스로 띄우고, SIGINT로 끝내 `(종료 코드, 표준 오류 내용)`을 돌려준다.

지금 구조로 잡지 못하는 것:

- **연결 재사용.** `call()`은 요청마다 새 연결을 만든다. 연결 재사용은 `exchange`로 본문 읽기(§7.1)만 확인한다. A4 같은 다른 keep-alive 결함은 테스트가 없다.
- **순수 함수의 경계값.** `get_path`, `partial_match`, `render`, `js_str`를 직접 부르는 테스트가 없다.
- **README에 있는데 테스트가 없는 기능.** `delayMs`, `TICKET_HEADER`·`PORT`·`MOCKS_DIR`, `{{headers.*}}`, `{{status.code}}`, 배열 `contains`, `_cases`와 `_sequence`의 중첩, 4xx에 `envelope: true`.
- **README에도 없고 테스트도 없는 동작.** 204의 본문 제거.
- **잘못 쓴 응답 파일.** 깨진 JSON, `_mock.scenario` 이름 형식 오류, mocks 밖을 가리키는 `_mock.file`만 다룬다. `_mock` 값의 타입 오류, 형식이 틀린 예약 키, BOM은 다루지 않는다.
- **ASCII가 아닌 헤더 값과 경로.**

`bruno/` 컬렉션은 저장소의 샘플 mocks를 대상으로 한 확인이다. 실행 방법은 [README의 Bruno 절](../README.md#bruno로-보내-보기)에 있다. 시나리오 폴더(4번)는 맨 앞에서 `ATT-104`를 초기화하므로 여러 번 돌려도 결과가 같다.

README가 약속하는 최소 버전은 Python 3.8이다. 3.8로 돌려 보려면 `PYTHON=<3.8 실행 파일> scripts/check.sh`.

CI는 두지 않는다. 서버나 `packages/`, `scripts/`, 문서를 고쳤으면 태그를 달기 전에 `scripts/check.sh`(Flutter와 Bruno를 빼려면 `--quick`)를 돌려 실패가 없어야 한다. 앱 저장소가 기대는 계약이 여기에 걸려 있다(§12). 단계는 차례로 돌고, 하나가 실패해도 나머지를 돌린 뒤 통과·실패·건너뜀과 걸린 시간을 표로 보여 준다.

| 단계 | 명령 | 돌리는 곳 |
|---|---|---|
| 서버 테스트 | `python3 -B -m unittest` | 저장소 루트 |
| mock_server_client | `dart pub get`, `dart analyze --fatal-infos`, `dart format --output=none --set-exit-if-changed .`, `dart test` | `packages/mock_server_client` |
| mock_server_flutter | `flutter pub get`, `flutter analyze --fatal-infos`, `dart format …`(위와 같다), `flutter test` | `packages/mock_server_flutter` |
| Bruno 계약 | `PORT=0`, `MOCKS_DIR=<저장소>/mocks`로 `server.py`를 띄우고 첫 줄에서 포트를 읽은 뒤 `bru run -r --noproxy --env-var baseUrl=http://127.0.0.1:<포트>`를 같은 서버에 두 번 | `bruno/` |
| 문서 링크 | `python3 -B scripts/check_links.py` | 저장소 루트 |
| 셸 문법 | `scripts/*.sh`마다 `bash -n` | 저장소 루트 |
| shellcheck | `shellcheck -S warning scripts/*.sh` | 저장소 루트 |

- 명령 찾기: `dart`·`flutter`는 환경 변수 `DART`·`FLUTTER`, 없으면 PATH, 없으면 `fvm dart`·`fvm flutter`(`flutter-e2e.sh`의 `FLUTTER`와 같은 순서). `bru`는 `BRU`, 없으면 PATH, `CHECK_BRU_NPX=1`이면 `npx -y -p @usebruno/cli@<check.sh의 BRU_NPX_VERSION> bru`.
- 도구를 못 찾은 단계는 건너뜀이고 실패로 치지 않는다. `CHECK_STRICT=1`이면 실패로 친다(`--quick`으로 뺀 단계는 빼고). 환경 변수로 준 명령이 없으면 실패다.
- Bruno 단계는 서버 로그의 줄 수가 늘었는지도 본다. `--env-var`가 먹지 않아 요청이 컬렉션 기본값(`localhost:3000`)으로 가면 실패로 친다. 서버를 띄울 때 `TICKET_HEADER`는 비운다. 컬렉션은 기본 헤더 `X-Jira-Ticket`을 쓴다.
- 두 번 돌리는 것은 컬렉션이 되풀이해도 같은 결과인지 보려는 것이다(4번 폴더가 맨 앞에서 `ATT-104`를 초기화한다). bru 4.2.1과 4.4.0으로 돌려 봤다.
- 띄운 서버와 임시 폴더(`$TMPDIR/jira-mock-check.*`)는 끝날 때와 `INT`·`TERM`을 받았을 때 지운다.
- `FlutterE2EScriptTest`는 `PLATFORM=macos`로 스크립트를 부르고, 스크립트는 macOS가 아니면 종료 코드 2로 멈춘다. 그래서 서버 테스트 단계는 macOS에서만 통과한다(다른 OS에서는 건너뛰지 않고 실패한다).

- `mock_server_client`의 테스트는 `../../server.py`를 `PORT=0`과 임시 `MOCKS_DIR`로 띄운다(`python3`, 바꾸려면 `PYTHON`). `test/server_sync_test.dart`는 `server.py`의 `METHODS`, `TICKET_RE`, `SCENARIO_RE`, `ROUTE_FILE_RE`가 검사기의 복사본과 같은지 본다.
- `FlutterE2EScriptTest`(`test_server.py`)는 임시 폴더에 앱 모양(`pubspec.yaml`, `e2e/mocks/`, 저장소를 가리키는 심볼릭 링크 `tool/mock-server`)을 만들고, 받은 인자를 파일에 남기는 가짜 flutter(`FAKE_FLUTTER`)로 스크립트를 상대 경로로 부른다. `bash`와 `curl`이 필요하다.
  - `http_proxy`·`ALL_PROXY`, `~/.curlrc`(`CURL_HOME`)의 프록시와 `connect-to`, `CDPATH`가 있어도 종료 코드 0이고, `flutter test`에 넘긴 인자 순서와 끝난 뒤 서버가 내려갔는지 본다.
  - 가짜 flutter가 목 없는 경로를 요청하면 경고만 하고, `E2E_STRICT_LOG=1`이면 종료 코드 3인지 본다.
  - 둘 다 `PLATFORM=macos`이고 임시 앱에 `integration_test/` 폴더가 없다. 그래서 대상 경로를 그대로 넘기는 길만 지나고 테스트 파일을 묶지 않는다.
  - 기기 확인(`check_android_device`, `check_ios_device`)과 `DEVICE` 자동 고르기, 테스트 파일 묶기(진입 파일 만들기, 남은 파일 지우기), `PLATFORM=web`(chromedriver 찾기와 버전 비교, 드라이버 파일, `flutter drive` 인자), 실제 기기, `adb reverse`, Ctrl-C 정리는 다루지 않는다. 이쪽을 바꾸면 Flutter 앱 하나에서 직접 돌려 보고, 기기 확인처럼 빌드 전에 끝나는 것은 가짜 `adb`·flutter·chromedriver로 돌려 본다.

## 12. 고칠 때 손댈 곳

| 하려는 일 | 손댈 곳 |
|---|---|
| `_mock`에 키 추가 | `_handle`에서 응답을 찾은 뒤의 블록(`meta.get(…)`), README의 `_mock` 표 |
| `when`에 키 추가 | `when_matches`. 요청 컨텍스트에 `params`가 이미 들어 있다 |
| 플레이스홀더의 뿌리 추가 | `_handle`에서 `ctx`에 키를 더한다. 이름은 소문자 영문이어야 `PH`(`server.py`의 플레이스홀더 정규식)에 맞는다 |
| 관리 endpoint 추가 | `_handle`의 관리 endpoint 분기. 본문은 이미 읽혀 있다(`raw_body`). 본문을 읽는 코드를 분기 뒤로 옮기면 keep-alive 연결이 깨진다(§4) |
| 응답 파일 이름 규칙 변경 | `route_of`와 `ROUTE_FILE_RE`. 찾기와 목록이 같이 쓴다. 폴더 자리와 파일 자리를 맞추는 순서는 `match_route` |
| 시나리오 동작 변경 | `scopes_of`, `SCENARIO_RE`, `Handler._scenario`, `switch_to` 등 (아래) |
| 메서드 추가 | `METHODS`와 `do_GET = … = _handle` 대입 줄 |
| Content-Type 추가 | `MIME` 표 |
| 설정 추가 | `load_config`(인자와 환경 변수), `create_server`(인자), `main`(기동 출력), README의 실행 예, §3.3 표 |
| 로그 바꾸기 | `make_handler` 안의 `log()`와 각 호출부, `quiet` 설정, §8.2. 표준 출력에는 `print` 대신 `say`로 쓴다 |
| 테스트 추가 | `test_server.py`의 `MockServerTest`. 새 티켓 번호를 쓰고 `write`, `call`로 만든다(§11) |
| 동작 변경 전반 | 이 문서의 해당 절과 README. 결함을 고치면 KNOWN-ISSUES에서 그 항목을 지운다 |
| Dart 클라이언트, 검사기, Flutter 접착 코드 | `packages/` 아래 각 패키지와 그 테스트, Flutter 공통 문서(`docs/flutter/README.md`) |
| 실행 스크립트 | `scripts/flutter-e2e.sh`, `test_server.py`의 `FlutterE2EScriptTest`, Flutter 공통 문서(`docs/flutter/README.md`)의 실행 절(환경 변수, 종료 코드 표) |
| 태그 전 검사에 단계 추가 | `scripts/check.sh`의 `step_` 함수와 `STEP_FUNCS`·`STEP_NAMES` 목록, README의 "이 저장소를 고칠 때" 표, §11의 단계 표 |
| 문서 링크 규칙 | `scripts/check_links.py`(`slugify`, `heading_slugs`). 앵커는 GitHub이 제목에 붙이는 id와 맞춘다 |

시나리오 동작을 바꿀 때 손댈 곳:

- 찾는 순서: `scopes_of`
- 이름 규칙: `SCENARIO_RE`와 `list_scenarios`
- 직접 고르기: `Handler._scenario`
- 자동 전환: `_handle`의 자동 전환 블록(`switch_to`)
- 초기화: `_handle`의 `/_mock/reset` 분기

지켜야 할 것:

- 표준 라이브러리만 쓴다.
- Python 3.8에서 도는 문법만 쓴다.
- 응답을 정하는 로직은 소켓과 떼어 둔다. 지금은 스코프 순회, 메타 적용, 자동 전환이 `_handle` 안에 섞여 있다. 새 로직은 소켓을 모르는 함수로 만들어 `_handle`에서 부른다. 남은 로직을 떼어 내는 일은 [KNOWN-ISSUES의 개선 순서](KNOWN-ISSUES.md#개선-순서) 5번이다.

앱 저장소가 서브모듈로 기대는 것. 바꾸면 함께 고치고, 앱 저장소가 올릴 수 있게 새 태그로 낸다.

| 바꾸는 것 | 기대는 곳 |
|---|---|
| 기동 출력 첫 줄 `mock-server: http://localhost:<포트>` (`main`) | `scripts/flutter-e2e.sh`의 포트 읽기, `mock_server_client` 테스트 |
| 목이 없을 때의 로그 줄 `-> (없음, {})` (`_handle`) | `scripts/flutter-e2e.sh`의 빠진 목 검사(`E2E_STRICT_LOG`) |
| `Server: jira-mock-server` 헤더(`server_version`) | `scripts/flutter-e2e.sh`의 서버 확인 |
| `x-mock-file: none`, `x-mock-scenario` 헤더 | `MockServer.recordResponse`, `mockInterceptor` |
| 관리 endpoint의 경로와 응답 JSON | `MockServer`의 `reset`, `scenario`, `currentScenario`, `routes` |
| `MockServer` 연결 실패 메시지의 첫 줄 `목 서버에 닿지 않음: <baseUrl> (<오류>)` (`MockServer._send`) | `docs/flutter/`의 OS별 문서의 문제 해결 표가 그대로 인용한다. 원인 짐작은 둘째 줄 `힌트: …`에 붙인다(`MockServer._connectionHint`: errno 1이면 macOS entitlements, 호스트가 `10.0.2.2`면 에뮬레이터 전용 주소, 루프백에서 refused·헤더 전 닫힘·reset이면 서버 없음 또는 `adb reverse` 없음). 웹에서도 돌아야 해서 예외 타입이 아니라 오류 문자열로 고른다 |
| CORS의 `Origin` 되돌려 주기와 `allow-credentials` (`cors_headers`) | 쿠키나 `withCredentials`로 부르는 웹 앱 |
| `METHODS`, `TICKET_RE`, `SCENARIO_RE`, `ROUTE_FILE_RE` | 검사기의 복사본(`lib/src/check.dart`)과 `ticketPattern`. `server_sync_test`가 어긋남을 잡는다 |
| 환경 변수 `PORT`, `MOCKS_DIR`, `TICKET_HEADER` | `scripts/flutter-e2e.sh` |
