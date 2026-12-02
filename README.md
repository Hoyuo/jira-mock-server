# jira-mock-server

Android·iOS·웹 앱의 E2E 테스트가 같이 쓰는 목 서버입니다.
앱은 base URL만 이 서버로 바꾸고(`{baseUrl}/{endpoint}`), 모든 요청에 작업 티켓 번호를 `X-Jira-Ticket` 헤더로 붙입니다.
서버는 그 티켓 폴더의 JSON으로 응답하므로, 여러 작업이 같은 서버를 동시에 쓰면서 한 작업의 응답을 바꿔도 다른 작업의 응답은 그대로입니다.

Python 3.8 이상만 있으면 되고(macOS 기본 `/usr/bin/python3`로 동작) 설치할 패키지는 없습니다.

```bash
python3 server.py              # http://localhost:3000 (0.0.0.0 으로 열려서 같은 망의 실기기도 접속 가능)
PORT=8080 MOCKS_DIR=../my-mocks TICKET_HEADER=x-ticket python3 server.py
PORT=0 python3 server.py       # 빈 포트. 첫 줄 "mock-server: http://localhost:<포트>" 에 실제 포트가 나온다
python3 -m unittest -v         # 서버 자체 테스트
```

**Flutter 앱의 E2E 테스트에 붙이려면 [Flutter 앱에서 쓰기 (E2E)](#flutter-앱에서-쓰기-e2e)를 봅니다.**
이 저장소를 서브모듈로 넣고, 이 저장소의 파일은 하나도 복사하거나 고치지 않습니다.
OS마다 따로 하는 설정과 실행 방법은 [OS별 안내](#os별-안내)의 문서 하나만 따라 하면 됩니다(Android, iOS 시뮬레이터, macOS, 웹).

동작 원리와 설계 결정은 [docs/DESIGN.md](docs/DESIGN.md)에, 알려진 결함과 고칠 순서는 [docs/KNOWN-ISSUES.md](docs/KNOWN-ISSUES.md)에 정리되어 있습니다.

## 폴더 = 티켓, 파일 = endpoint

```
mocks/
  common/                              # 공통 응답. 티켓 폴더에 없는 endpoint는 여기서 찾는다
    _envelope.json                     # 공통 응답 껍데기
    auth/login.POST.json               # POST /auth/login
    attendance/clock-out.POST.json     # POST /attendance/clock-out
    users/{id}.GET.json                # GET /users/42  ({id}는 아무 값과 맞음)
  ATT-101/                             # 티켓 폴더. 이 티켓에서 새로 생기거나 달라지는 endpoint만 둔다
    attendance/clock-out.POST.json     # common의 같은 파일보다 먼저 쓰인다
```

- **파일 이름은 `<endpoint>.<METHOD>.json`** 입니다. endpoint의 `/`는 폴더가 되고 마지막 부분이 파일 이름이 됩니다.
  `POST {baseUrl}/attendance/clock-out` → `attendance/clock-out.POST.json`
- 메서드는 `GET`, `POST`, `PUT`, `PATCH`, `DELETE`이고, 같은 endpoint라도 메서드마다 파일을 따로 둡니다(`users.GET.json`, `users.POST.json`).
  파일 이름의 메서드는 대소문자를 가리지 않습니다(`login.post.json`도 됩니다).
- **endpoint 추가·수정·삭제 = 파일 추가·수정·삭제**입니다. 요청마다 파일을 다시 읽으니 재시작할 필요가 없습니다.
- **찾는 순서**: `mocks/{티켓}/…` → `mocks/common/…` → 둘 다 없으면 **200 + 빈 JSON `{}`** (껍데기 없음).
  이때 응답 헤더 `x-mock-file: none`과 서버 콘솔 `-> (없음, {})`로 알 수 있습니다.
- 공통 응답을 한 티켓에서만 바꾸려면 같은 이름의 파일을 그 티켓 폴더에 둡니다. 티켓 폴더가 항상 먼저입니다.
  공통에 있는 endpoint를 한 티켓에서 없애려면 그 티켓 폴더에 404 응답 파일을 둡니다(`{ "_mock": { "status": 404 } }`).
- 한 티켓 안에서도 상황에 따라 응답을 바꾸려면 아래 **시나리오**를 씁니다.
- `{id}`는 그 자리의 아무 값과 맞고 폴더 이름에도 쓸 수 있습니다(`users/{id}/posts.GET.json`).
  정확한 이름이 먼저 매칭됩니다(`users/me.GET.json`이 `users/{id}.GET.json`보다 우선).
- 티켓 헤더는 `ABC-123` 형식이어야 하고 대소문자는 가리지 않습니다. 형식이 아니면 400, 헤더가 없으면 `common`만 봅니다.

## 응답 파일 내용

본문만 쓰면 200으로 응답합니다.

```json
{ "clockedOutAt": "2026-12-01T18:00:00+09:00" }
```

상태 코드, 헤더, 지연을 바꾸려면 `_mock`과 `body`로 나눕니다.

```json
{
  "_mock": { "status": 409, "delayMs": 1000, "headers": { "x-foo": "bar" }, "envelope": false },
  "body": { "code": "ALREADY_CLOCKED_OUT", "message": "이미 퇴근 처리되었습니다." }
}
```

| `_mock` 키 | 기본값 | 뜻 |
|---|---|---|
| `status` | 200 | HTTP 상태 코드 |
| `delayMs` | 0 | 응답 지연 (로딩 화면 확인용) |
| `headers` | 없음 | 추가 응답 헤더 |
| `envelope` | status < 400 이면 true | 공통 껍데기를 씌울지 |
| `file` | 없음 | JSON 대신 이 파일을 그대로 보냄 (PDF, 이미지 등). JSON 파일 기준 상대 경로, mocks 폴더 밖은 안 됨. 껍데기 없음 |
| `scenario` | 없음 | 그 티켓의 시나리오를 이 이름으로 바꿈. 다음 요청부터 적용. `null`이면 기본으로 (아래 **시나리오**의 자동 전환) |

값 치환: `"{{params.id}}"`, `"{{query.page}}"`, `"{{headers.x-user}}"`, `"{{body.user.name}}"`(요청 본문, 점 경로).
문자열 전체가 플레이스홀더면 값 그대로, 일부면 문자열 안에 끼워 넣습니다.

### 같은 endpoint, 요청에 따라 다른 응답: `_cases`

위에서부터 `when`이 맞는 첫 항목으로 응답합니다. `when`이 없는 항목은 기본값입니다.
맞는 항목이 없으면 `common`의 같은 endpoint로, 거기도 없으면 `{}`로 넘어갑니다.

```json
{
  "_cases": [
    { "when": { "body": { "email": "locked@x.com" } }, "_mock": { "status": 423 }, "body": { "code": "LOCKED" } },
    { "when": { "query": { "status": "done" } }, "body": [] },
    { "when": { "headers": { "Accept-Language": "en" } }, "body": { "lang": "en" } },
    { "body": { "token": "ok" } }
  ]
}
```

| `when` 키 | 비교 방식 |
|---|---|
| `query` | 쿼리 파라미터 일부 일치 |
| `body` | 요청 본문(JSON 또는 form) 일부 일치. 키에 점 경로 가능: `{ "variables.id": 7 }` |
| `headers` | 요청 헤더 일부 일치 (대소문자 무시) |
| `contains` | 요청 본문 원문에 이 문자열이 들어 있는지 (배열이면 모두) |

GraphQL은 모든 요청이 `POST /graphql` 하나라서 `_cases`로 나눕니다.
이름 있는 쿼리는 `{ "body": { "operationName": "Me" } }`, 이름 없는 쿼리는 `{ "contains": "createExpense" }`로 고릅니다.

### 호출할 때마다 다른 응답: `_sequence`

첫 호출은 첫 항목, 두 번째 호출은 두 번째 항목으로 응답하고, 마지막 항목은 계속 반복합니다.
토큰 만료(401) 다음에 재발급하고 다시 성공하는 흐름에 씁니다.
카운터는 티켓별로 따로 세고, `POST /_mock/reset`으로 처음부터 다시 셉니다(티켓 헤더를 붙이면 그 티켓만).

```json
{
  "_sequence": [
    { "_mock": { "status": 401 }, "body": { "code": "TOKEN_EXPIRED" } },
    { "body": { "name": "홍길동" } }
  ]
}
```

`_cases` 항목 안에 `_sequence`를 넣거나 그 반대도 됩니다.
`_mock`, `_cases`, `_sequence`는 예약 키라서 실제 응답의 최상위 필드 이름으로 쓰면 안 됩니다.

## 시나리오: 같은 endpoint의 응답을 1번에서 2번으로

한 티켓 안에서 같은 endpoint의 응답을 상황에 따라 바꾸려면 시나리오를 씁니다.
티켓 폴더 안의 `_scenarios/<시나리오 이름>/` 아래에 바뀌는 응답 파일만 같은 경로로 둡니다.

```
mocks/ATT-104/
  attendance/today.GET.json              # 기본: 근무 중
  attendance/clock-out.POST.json         # 기본: 퇴근 200. 보낸 뒤 clocked-out 으로 바꾼다
  _scenarios/
    clocked-out/
      attendance/today.GET.json          # clocked-out: 퇴근함
      attendance/clock-out.POST.json     # clocked-out: 409 이미 퇴근
    server-error/
      attendance/today.GET.json          # server-error: 500
```

- 시나리오를 고르면 `_scenarios/<이름>/` → 티켓 폴더 → `common` 순서로 찾습니다. 시나리오 폴더에 없는 endpoint는 원래 응답 그대로입니다.
- 시나리오는 티켓마다 따로 고릅니다. 한 티켓의 시나리오를 바꿔도 다른 티켓의 응답은 그대로입니다.
- 이름은 영문·숫자·`-`·`_`로 짓고 첫 글자는 영문·숫자입니다. `2`도 됩니다.

시나리오를 바꾸는 방법은 두 가지입니다.

**직접 고르기.** 테스트 코드나 Bruno에서 부릅니다. 티켓 헤더가 있어야 합니다.

```bash
curl -X POST   -H 'X-Jira-Ticket: ATT-104' localhost:3000/_mock/scenario/server-error   # 고르기. 폴더가 없으면 404와 이름 목록
curl           -H 'X-Jira-Ticket: ATT-104' localhost:3000/_mock/scenario                # 지금 시나리오와 이름 목록
curl -X DELETE -H 'X-Jira-Ticket: ATT-104' localhost:3000/_mock/scenario                # 기본으로
```

**자동 전환.** 응답 파일의 `_mock.scenario`에 이름을 적으면 그 응답을 보낸 뒤 그 티켓의 시나리오가 바뀝니다. `null`이면 기본으로 돌아갑니다.
앱이 퇴근 요청을 보내고 곧바로 오늘 근무를 다시 읽는 흐름처럼 테스트가 중간에 끼어들 수 없을 때 씁니다.

```json
{ "_mock": { "scenario": "clocked-out" }, "body": { "clockedOutAt": "2026-12-01T18:00:00+09:00" } }
```

- 응답 헤더 `x-mock-scenario`에 그 요청을 처리할 때의 시나리오가 나옵니다.
- 테스트를 시작할 때 티켓 헤더를 붙여 `POST /_mock/reset`을 부르면 그 티켓의 시나리오와 `_sequence` 카운터가 처음으로 돌아갑니다.
- 같은 티켓으로 여러 기기가 동시에 테스트하면 시나리오도 같이 바뀝니다. 기기마다 다른 티켓을 쓰면 섞이지 않습니다.
- `_sequence`는 한 endpoint를 몇 번째 불렀는지로 응답을 고르고, 시나리오는 지금 상태로 여러 endpoint의 응답을 한꺼번에 바꿉니다.

## 공통 응답 껍데기

`common/_envelope.json`의 `"{{body}}"` 자리에 각 응답 본문이 들어갑니다.

```json
{ "code": "OK", "message": "success", "data": "{{body}}" }
```

티켓 폴더에 `_envelope.json`을 두면 그 티켓에서만, 시나리오 폴더에 두면 그 시나리오에서만 껍데기를 바꿉니다.
껍데기가 필요 없으면 파일을 지우면 됩니다. 4xx·5xx 응답은 기본적으로 껍데기를 씌우지 않습니다.
안에서 `"{{status.code}}"`로 상태 코드를 쓸 수 있습니다.

## 확인용

- `GET /_mock/routes` : 티켓별 endpoint 목록 (`?ticket=ATT-101`로 좁히기). 시나리오 폴더는 `ATT-104/_scenarios/clocked-out`처럼 따로 나옵니다
- 응답 헤더 `x-mock-file`, `x-mock-scope` : 어떤 파일이 응답했는지. `x-mock-scenario` : 그 티켓이 고른 시나리오
- 서버 콘솔: `409 POST /attendance/clock-out ticket=ATT-101 -> ATT-101/attendance/clock-out.POST.json`
- `POST /_mock/reset` : `_sequence` 카운터와 시나리오 초기화. 티켓 헤더를 붙이면 그 티켓만, 없으면 모든 티켓
- `GET /_mock/scenario`, `POST /_mock/scenario/<이름>`, `DELETE /_mock/scenario` : 시나리오 보기, 고르기, 해제(위 **시나리오**)
- 관리 요청에 본문이 붙어 있어도 됩니다. 서버가 본문을 먼저 읽고 버리므로 같은 keep-alive 연결의 다음 요청이 깨지지 않습니다.

웹 앱(브라우저)에서도 바로 붙습니다.

- 요청에 `Origin`이 있고 `http(s)://호스트[:포트]` 꼴이면 `Access-Control-Allow-Origin`에 그 값을 그대로 돌려주고 `Access-Control-Allow-Credentials: true`를 더합니다. `Origin`이 없거나 그 꼴이 아니면(`null`, `file://`, 경로가 붙은 값) `*`이고 `Allow-Credentials`는 없습니다. 모든 응답에 `Vary: Origin`이 붙습니다. `_mock.headers`에 직접 쓴 값이 이깁니다.
- preflight(OPTIONS)는 204로 답하고, 요청의 `Access-Control-Request-Headers`에 적힌 헤더 이름을 소문자로 `Access-Control-Allow-Headers`에 돌려줍니다. 그래서 `Authorization`, `X-Jira-Ticket`도 보낼 수 있습니다. 적힌 이름이 없으면 `*`입니다.
- `Access-Control-Expose-Headers`에는 `x-mock-file`, `x-mock-scope`, `x-mock-scenario`와 `_mock.headers`에 쓴 헤더 이름(소문자)이 들어가서 브라우저 JS가 읽을 수 있습니다. `_mock.headers`에 `access-control-expose-headers`를 직접 쓰면 그 값이 이깁니다.
- 쿠키를 싣는 요청(`fetch`의 `credentials: 'include'`, XHR의 `withCredentials`)도 됩니다. Chrome 157 headless에서 다른 포트의 페이지로 확인했고, 다른 브라우저는 확인하지 않았습니다([DESIGN §7.3](docs/DESIGN.md#73-응답-쓰기-_send)). `v0.1.0` 서버는 `*`만 보내서 브라우저가 이 요청을 막았습니다.
- **응답 파일에서 `cookie`·`authorization` 요청 헤더를 쓰지 않습니다.** `"{{headers.cookie}}"`처럼 응답에 옮기지 말고, `_cases`의 `when.headers`로 응답을 고르는 데도 쓰지 않습니다. 브라우저는 쿠키를 포트가 아니라 호스트로 고르므로, 같은 컴퓨터의 다른 앱이 `127.0.0.1`·`localhost`에 심은 쿠키도 목 서버로 가는 쿠키 요청에 실립니다. 그리고 개발자가 연 아무 페이지나 그 응답을 읽을 수 있습니다([DESIGN §9](docs/DESIGN.md#9-보안-모델)).
- https로 배포된 페이지에서 내 컴퓨터의 http 목 서버로 가는 요청은 자동화(headless) Chrome 157이 막았습니다(`127.0.0.1`, `localhost`, LAN IP 모두). 앱도 내 컴퓨터에서 http로 띄웁니다. 확인한 문구와 범위는 [웹 문서의 한계](docs/platforms/web.md#7-한계)에 있습니다.

요청 본문:

- `Content-Length` 본문과 chunked 본문(chunk 확장, trailer 포함)을 모두 받습니다.
- 본문 길이를 알 수 없는 요청은 400 `{"mockError": "<이유>"}`와 `connection: close`로 답하고 연결을 닫습니다. 숫자가 아니거나 음수인 `Content-Length`, 서로 다른 `Content-Length` 두 개, 마지막이 chunked가 아닌 `Transfer-Encoding`, 16진수가 아닌 chunk 크기, 선언보다 긴 chunk, 본문 도중에 끊긴 연결이 그렇습니다.

서버를 띄우는 스크립트를 직접 짤 때:

- 표준 출력 첫 줄은 항상 `mock-server: http://localhost:<포트>`입니다. 이 줄만 읽고 파이프를 닫거나 처음부터 표준 출력을 닫고 띄워도 서버는 계속 응답합니다. 쓰지 못한 로그 줄은 버립니다.
- 표준 오류는 다릅니다. 클라이언트가 끊은 연결의 traceback이 표준 오류로 나갑니다([KNOWN-ISSUES](docs/KNOWN-ISSUES.md) A6). 아무도 읽지 않는 파이프로 두지 말고 파일이나 `/dev/null`로 보내거나 터미널에 그대로 둡니다.

## Bruno로 보내 보기

`bruno/` 폴더는 [Bruno](https://www.usebruno.com/) 컬렉션(YAML 형식)입니다. 요청 20개와 각 요청의 기대 결과(테스트 35개)가 들어 있습니다.
4번 폴더 "시나리오로 응답 바꾸기"는 순서가 있는 흐름이라 위에서부터 차례로 보내거나 폴더째 Run 합니다.

1. `python3 server.py`로 서버를 띄웁니다.
2. Bruno에서 Open Collection으로 `bruno/` 폴더를 엽니다. 스크립트 실행 모드를 물으면 Safe Mode로 충분합니다.
3. 요청을 하나씩 보내며 응답 헤더 `x-mock-file`을 보거나, 컬렉션을 Run 해서 한 번에 확인합니다.

터미널에서는 `cd bruno && npx -p @usebruno/cli bru run -r`로 같은 테스트를 돌립니다.

## 못 하는 것

- **상태가 남는 흐름**: POST로 만든 항목이 다음 GET 목록에 나오는 식. 요청 값으로 데이터를 만들지는 못합니다.
  "요청 뒤의 상태"를 시나리오 파일로 미리 만들어 두거나(`_mock.scenario`), `_cases`/`_sequence`로 흉내 내거나, 앱 테스트의 in-process Fake를 씁니다.
- **WebSocket, SSE, gRPC**: HTTP 요청·응답만 다룹니다.
- **파일 이름에 못 쓰는 경로 문자**: `/v1/items:batchGet`의 `:`는 macOS·Linux에선 되지만 Windows에선 그런 이름의 파일을 못 만듭니다.
- **루트 경로**: `GET {baseUrl}/`에는 파일 이름이 될 endpoint가 없어서 응답 파일을 둘 수 없습니다(항상 `{}`).
- **대소문자**: 파일·폴더 이름은 실제 API 경로와 대소문자까지 똑같이 씁니다(`/users`와 `/Users`는 다른 endpoint).
  티켓 폴더 이름은 대문자로 만듭니다(`ATT-101`). 헤더 값을 대문자로 바꿔서 찾으므로 Linux에서는 소문자 폴더를 찾지 못합니다.

## 앱에서 직접 붙이기 (손으로 실행할 때)

`flutter run`이나 다른 플랫폼 앱에서 손으로 확인할 때의 방법입니다. Flutter E2E 테스트는 아래 [Flutter 앱에서 쓰기 (E2E)](#flutter-앱에서-쓰기-e2e)를 따릅니다.

dev 빌드에서 base URL을 목 서버로 돌리고, 모든 요청에 그 작업의 티켓 번호를 헤더로 붙입니다.
Android 에뮬레이터에서 호스트는 `10.0.2.2`, iOS 시뮬레이터는 `127.0.0.1`입니다. 서버가 IPv4(`0.0.0.0`)로만 열리므로 `localhost` 대신 `127.0.0.1`을 씁니다.

```dart
// Flutter (Dio)
final dio = Dio(BaseOptions(baseUrl: 'http://10.0.2.2:3000'))
  ..interceptors.add(InterceptorsWrapper(onRequest: (o, h) {
    o.headers['X-Jira-Ticket'] = const String.fromEnvironment('JIRA_TICKET');
    h.next(o);
  }));
// flutter run --dart-define=JIRA_TICKET=ATT-101
```

```bash
curl -X POST -H 'X-Jira-Ticket: ATT-101' localhost:3000/attendance/clock-out
```

티켓 헤더가 비어 있으면 공통 응답만 씁니다.
평문 HTTP를 막는 플랫폼 설정(Android 네트워크 보안 설정, macOS entitlement, iOS ATS)은 E2E와 같습니다. 아래 [OS별 안내](#os별-안내)의 각 문서에 있습니다.

## Flutter 앱에서 쓰기 (E2E)

Flutter 앱 저장소가 이 저장소를 **고치지 않고** 그대로 씁니다. 앱 저장소에는 자기 테스트와 자기 목 파일만 둡니다.

```
앱 저장소
├─ pubspec.yaml                  dev_dependencies 에 mock_server_flutter (path)
├─ analysis_options.yaml         analyzer.exclude 에 tool/mock-server/**
├─ e2e/mocks/                    이 앱의 목 파일 (서버의 MOCKS_DIR)
│   ├─ common/
│   └─ ATT-104/ …
├─ integration_test/
│   ├─ support/app.dart          앱을 띄우는 pumpApp (앱마다 다른 유일한 코드)
│   └─ att_104/clock_out_test.dart
└─ tool/mock-server/             이 저장소 (git submodule, 태그로 고정). 고치지 않는다
    ├─ server.py
    ├─ packages/mock_server_client/    관리 API 클라이언트 + 목 폴더 검사기 (순수 Dart)
    ├─ packages/mock_server_flutter/   Dio 인터셉터, e2eTest, waitFor
    └─ scripts/flutter-e2e.sh          서버를 띄우고 flutter test(웹은 flutter drive)를 돌리는 스크립트
```

앱 저장소에 두는 것은 위가 전부입니다. 진입 파일, 웹 드라이버 파일, 실행 스크립트는 두지 않습니다. 필요하면 `scripts/flutter-e2e.sh`가 실행하는 동안 만들고 지웁니다([테스트 파일을 묶어 돌릴 때](#테스트-파일을-묶어-돌릴-때-macos-웹)).

필요한 것: Flutter 3.22 이상(Dart 3.4 이상), Python 3.8 이상, `curl`. Android는 `adb`, iOS·macOS는 Xcode, 웹은 Chrome과 같은 주 버전의 chromedriver. 확인한 버전은 각 OS 문서의 준비물에 있습니다.

### OS별 안내

이 README에는 모든 OS가 같이 쓰는 단계만 둡니다. OS마다 다른 설정, 기기 준비, 실행 명령, CI 잡, 오류 문구는 아래 문서에 있습니다.
앱 팀은 README의 공통 단계를 한 번 하고, 자기 OS 문서 하나를 처음부터 끝까지 따라 합니다.

| OS | 문서 | 기기 | 앱 주소 | 이 머신에서 실행 확인 |
|---|---|---|---|---|
| Android | [docs/platforms/android.md](docs/platforms/android.md) | 에뮬레이터, USB 실기기 | `http://127.0.0.1:<포트>` (스크립트가 `adb reverse`를 건다) | 지금 스크립트로 API 36 에뮬레이터에서 통과(테스트 파일 둘을 폴더째 돌린 것, `DEVICE` 없이 자동으로 고른 것 포함). USB 실기기, API 37, CI는 확인하지 않음 |
| iOS | [docs/platforms/ios.md](docs/platforms/ios.md) | 시뮬레이터만 | `http://127.0.0.1:<포트>` | 지금 스크립트로 iOS 27.2 시뮬레이터에서 통과(테스트 파일 둘을 폴더째 돌린 것 포함). 실기기, CI는 확인하지 않음 |
| macOS | [docs/platforms/macos.md](docs/platforms/macos.md) | 테스트를 돌리는 Mac 자신(`-d macos`) | `http://127.0.0.1:<포트>` | 지금 스크립트로 macOS 27.2.1에서 통과(테스트 파일 둘을 폴더째 돌린 것 포함). CI는 확인하지 않음 |
| 웹 | [docs/platforms/web.md](docs/platforms/web.md) | Chrome. 스크립트가 chromedriver를 띄우고 `flutter drive -d web-server`를 돌린다 | `http://127.0.0.1:<포트>` | 지금 스크립트로 Chrome 157에서 통과. 다른 브라우저, CI는 확인하지 않음 |

- 네 OS 모두 이 저장소의 `scripts/flutter-e2e.sh`로 돌립니다. `PLATFORM`만 다릅니다.
- **Windows·Linux 데스크톱은 스크립트가 다루지 않습니다.** `PLATFORM`은 `android`, `ios`, `macos`, `web`만 받습니다. 서버를 직접 띄워 `flutter test -d windows`로 돌리는 방법은 확인하지 않았습니다([macOS 문서의 한계](docs/platforms/macos.md#7-한계)).

### 처음 한 번: 이 저장소 넣기

**1. 서브모듈을 태그로 고정합니다.** 태그는 이 저장소의 릴리스 태그 중 하나입니다(아래는 `v0.2.0` 예). 이 README가 설명하는 스크립트(웹, macOS 여러 파일, 기기 확인)는 `v0.2.0`부터 있습니다.

```bash
git submodule add https://github.com/Hoyuo/jira-mock-server tool/mock-server
git -C tool/mock-server checkout v0.2.0
git add .gitmodules tool/mock-server
```

- 다른 사람과 CI는 클론한 뒤 `git submodule update --init`을 한 번 부릅니다.
- 올릴 때는 `git -C tool/mock-server fetch --tags && git -C tool/mock-server checkout <새 태그>` 뒤에 `git add tool/mock-server`로 커밋합니다.
- 서브모듈 안에서 `pub get`이나 다른 명령을 돌릴 일은 없습니다. 앱 루트의 `flutter pub get`은 서브모듈에 파일을 만들지 않습니다.

**2. `pubspec.yaml`에 넣습니다.**

```yaml
dependencies:
  dio: ^5.4.0                      # 앱이 쓰는 HTTP 클라이언트. 인터셉터를 끼우려면 Dio 5.4 이상
dev_dependencies:
  integration_test:
    sdk: flutter
  mock_server_flutter:
    path: tool/mock-server/packages/mock_server_flutter
```

- `mock_server_client`는 `mock_server_flutter`를 따라 들어오고, `package:mock_server_flutter/mock_server_flutter.dart`가 그 API를 다시 내보냅니다.
- 테스트 코드에서 `package:mock_server_client/...`를 직접 import 하면 그것도 넣습니다(`depend_on_referenced_packages` 린트).

  ```yaml
    mock_server_client:
      path: tool/mock-server/packages/mock_server_client
  ```

- 목 관련 코드는 `dev_dependencies`와 `integration_test/`에만 들어가므로 release 빌드에는 들어가지 않습니다.

**3. `analysis_options.yaml`에 넣습니다.** 앱 루트에서 `flutter analyze`를 돌리면 서브모듈 안의 패키지 테스트까지 분석해서, 앱이 받지 않는 `package:test` 때문에 오류가 수백 개 납니다.
`analyzer:` → `exclude:` 목록이 이미 있으면(최근 `flutter create` 템플릿) 그 목록에 한 줄만 더합니다. `analyzer:` 키를 하나 더 만들면 YAML 키가 겹칩니다.

```yaml
analyzer:
  exclude:
    # (이미 있던 항목들)
    - tool/mock-server/**
```

`flutter create`가 만든 `test/widget_test.dart`는 템플릿의 `MyApp`을 씁니다. 앱이 `App(dio:)`처럼 바뀌면 이 파일 때문에 `flutter analyze`가 실패하니 고치거나 지웁니다.

`dart format`도 `.` 대신 `dart format lib test integration_test`처럼 앱 폴더만 줍니다. `.`을 주면 서브모듈 파일까지 고칩니다.

**4. 목 폴더를 만듭니다.** 기본 위치는 앱 루트의 `e2e/mocks/`이고(`MOCKS_DIR`로 바꿈), 쓰는 법은 위의 [폴더 = 티켓, 파일 = endpoint](#폴더--티켓-파일--endpoint)와 [시나리오](#시나리오-같은-endpoint의-응답을-1번에서-2번으로)와 같습니다.

```
e2e/mocks/
  common/
    _envelope.json
  ATT-104/                               # 티켓 폴더는 대문자
    attendance/today.GET.json            # 기본: 근무 중
    attendance/clock-out.POST.json       # 보낸 뒤 _mock.scenario 로 clocked-out 으로 바꾼다
    _scenarios/
      clocked-out/attendance/today.GET.json
      server-error/attendance/today.GET.json
```

### 앱 쪽에 한 번 해 두는 것

이 저장소를 고치는 것이 아니라, 앱이 목 서버에 붙기 위해 앱 저장소에 한 번 해 두는 설정입니다.

**Dio를 밖에서 넣을 수 있게 합니다.** 테스트가 base URL과 `mockInterceptor()`를 넣은 Dio로 앱을 띄울 수 있어야 합니다.
`App(dio: ...)`처럼 생성자로 받거나, `buildApiClient(baseUrl:, interceptors:)` 같은 함수로 Dio를 만들게 하거나, DI 컨테이너에서 바꿔 끼웁니다.
앱이 전역 Dio를 직접 만들면 테스트가 끼어들 곳이 없습니다.

**OS마다 하는 설정.** 어느 것도 release 빌드에는 들어가지 않습니다. 파일 내용, 이유, 적용됐는지 확인하는 명령은 각 문서에 있습니다.

| OS | 앱 저장소에 하는 설정 | 문서 |
|---|---|---|
| Android | `android/app/src/debug`와 `src/profile`에 `res/xml/network_security_config.xml`을 두고 그 소스셋의 `AndroidManifest.xml`에 `<application android:networkSecurityConfig=…>`를 더한다. Dio 테스트는 없어도 통과하지만 WebView와 네이티브 HTTP 요청은 막힌다 | [Android 3장](docs/platforms/android.md#android-전용-평문-http-허용-debugprofile만) |
| iOS 시뮬레이터 | 보통 없음. Dio(dart:io)는 ATS를 따르지 않고, `127.0.0.1`은 URLSession 계열(`cupertino_http`)도 iOS 27.2 시뮬레이터에서 설정 없이 됐다. 루프백이 아닌 평문 HTTP 주소로 URLSession 요청을 보낼 때만 Debug 구성에 ATS 예외를 넣는다 | [iOS 3-3](docs/platforms/ios.md#3-3-선택-urlsession-계열-클라이언트-ats-예외-debug만) |
| macOS | `macos/Runner/DebugProfile.entitlements`에 `com.apple.security.network.client`를 넣는다. 없으면 샌드박스가 연결을 막는다(`errno = 1`). `Release.entitlements`는 그대로 둔다 | [macOS 3-2](docs/platforms/macos.md#3-2-macos-debugprofileentitlements에-네트워크-클라이언트-권한) |
| 웹 | 없음. 앱 저장소에 둘 파일도 없다. 실행하는 컴퓨터에 Chrome과 같은 주 버전의 chromedriver만 받아 둔다 | [웹 2장](docs/platforms/web.md#chromedriver-받기), [웹 3장](docs/platforms/web.md#3-앱에-한-번-하는-설정) |

### 테스트 쓰기

**앱을 띄우는 함수 `pumpApp`을 앱 저장소에 둡니다.** 앱마다 다른 코드는 이것 하나입니다.

```dart
// integration_test/support/app.dart
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mock_server_flutter/mock_server_flutter.dart';
import 'package:my_app/main.dart'; // 앱의 패키지 이름으로

Future<void> pumpApp(WidgetTester tester) async {
  final dio = Dio(BaseOptions(baseUrl: mockBaseUrl.toString()))
    ..interceptors.add(mockInterceptor());
  await tester.pumpWidget(App(dio: dio));
}
```

**테스트 파일.** 폴더 이름은 티켓을 소문자와 `_`로 쓴 것(`ATT-104` → `att_104`)이고, 파일 맨 위에 `const ticket = 'ATT-104';`를 둡니다. 검사기가 이 둘로 목 폴더와 맞춰 봅니다.

```dart
// integration_test/att_104/clock_out_test.dart
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:mock_server_flutter/mock_server_flutter.dart';

import '../support/app.dart';

const ticket = 'ATT-104';

void main() {
  // 꼭 부른다. 일반 flutter test 바인딩은 실제 HTTP 를 막아서 관리 호출이 실패한다.
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  e2eTest('근무 중에 퇴근을 누르면 퇴근함으로 바뀐다', ticket: ticket,
      routes: ['GET /attendance/today', 'POST /attendance/clock-out'],
      (tester) async {
    await pumpApp(tester);
    await waitFor(tester, find.text('근무 중'));
    await tester.tap(find.byKey(const Key('clock-out')));
    await waitFor(tester, find.text('퇴근함'));

    // 앱이 보낸 요청
    final sent = mockRequests.singleWhere((r) => r.path == '/attendance/clock-out');
    expect(sent.method, 'POST');
    // 응답 파일의 _mock.scenario 가 시나리오를 바꿨는지
    expect(await mock.currentScenario(), 'clocked-out');
  });

  // allowMissing: 앱이 부르지만 이 테스트에서는 목을 두지 않은 요청. 없으면 이 요청의 200 {} 가 실패로 잡힌다
  e2eTest('오늘 근무 조회가 500 이면 오류 문구', ticket: ticket, scenario: 'server-error',
      allowMissing: ['GET /notices'], (tester) async {
    await pumpApp(tester);
    await waitFor(tester, find.text('잠시 후 다시 시도해 주세요.'));
  });
}
```

`e2eTest(설명, 본문, ticket:, scenario:, routes:, allowMissing:, skip:, timeout:)`가 테스트마다 하는 일:

1. 테스트 이름을 `<TICKET>[ [scenario]] 설명`으로 짓습니다(`ATT-104 [server-error] 오늘 근무 …`).
2. 그 티켓만 `reset` 합니다(시나리오와 `_sequence` 카운터). 다른 티켓은 그대로입니다.
3. `scenario`가 있으면 고릅니다. 폴더가 없으면 있는 이름 목록과 함께 실패합니다.
4. `routes`(`'METHOD /path'`, 경로는 `/_mock/routes`와 같은 꼴: `'GET /users/{id}'`)의 목 파일이 시나리오 → 티켓 → common 어딘가에 있는지 확인합니다. `routes`가 비어도 티켓 폴더가 있는지는 확인합니다.
5. 본문을 돌립니다.
6. 앱 요청 중 목 파일 없이 `200 {}`를 받은 것(`x-mock-file: none`)이 있으면 실패합니다. 일부러 비워 둔 요청은 `allowMissing`에 실제 경로로 넣습니다(`'GET /users/42'`).

함께 쓰는 것:

| 이름 | 하는 일 |
|---|---|
| `mockBaseUrl` | 서버 주소. 스크립트가 넘기는 `--dart-define=MOCK_BASE_URL`. 없으면 Android `http://10.0.2.2:3000`, 나머지 `http://127.0.0.1:3000` |
| `mockInterceptor()` | 앱 Dio에 끼우는 인터셉터. 티켓 헤더를 붙이고, 요청을 `mockRequests`에 남기고, 빠진 목을 기록한다(4xx·5xx 응답 포함) |
| `mockRequests` | 인터셉터를 거친 요청(`RequestOptions`) 목록. 테스트마다 비운다. 서버에는 요청 기록 API가 없어서 앱이 보낸 값은 여기서 본다 |
| `waitFor(tester, finder, timeout:)` | 위젯이 나타날 때까지 펌프한다(기본 10초). 네트워크 응답은 프레임이 아니라서 `pumpAndSettle`이 응답보다 먼저 끝날 수 있다 |
| `mock` | 관리 API 클라이언트(`MockServer`). `mock.currentScenario()`, `mock.scenario('이름')`, `mock.clearScenario()`, `mock.routes()` |

- 테스트 하나는 티켓 하나와 시나리오 하나만 씁니다. 흐름 중간에 바뀌는 시나리오는 응답 파일의 `_mock.scenario`에 맡기고, 테스트에서는 `mock.currentScenario()`로 확인합니다.
- 서버를 `TICKET_HEADER`로 띄우면 앱에도 같은 이름이 필요합니다. 스크립트에 `TICKET_HEADER`를 주면 `--dart-define=MOCK_TICKET_HEADER`로 함께 넘깁니다(기본 `X-Jira-Ticket`).
- Dio 대신 `package:http`를 쓰는 앱은 `http.BaseClient`로 감싸서 요청마다 `mock.headers`를 붙이고 응답마다 `mock.recordResponse(...)`를 부릅니다. 예시는 `packages/mock_server_flutter/lib/mock_server_flutter.dart` 맨 위 주석에 있습니다.
- 테스트 파일의 `main()`은 `void main()`으로 두고 테스트를 바로 선언합니다. macOS와 웹에서는 스크립트가 테스트 파일들을 묶어 돌리는데, `async`인 `main()`은 첫 `await` 앞에서 선언한 테스트만 등록됩니다([테스트 파일을 묶어 돌릴 때](#테스트-파일을-묶어-돌릴-때-macos-웹)).

**서버에 닿지 않을 때의 메시지.** 관리 호출(`reset`, `scenario` 등)이 서버에 닿지 않으면 `MockServerException`의 첫 줄은 `목 서버에 닿지 않음: <주소> (<오류>)`입니다. 오류 문자열로 원인을 짐작할 수 있으면 둘째 줄에 `힌트: …`가 붙습니다.

| 오류 | 둘째 줄 힌트 |
|---|---|
| `Operation not permitted`, `errno = 1` | macOS 앱 샌드박스가 막은 것. `macos/Runner/DebugProfile.entitlements`에 `com.apple.security.network.client`를 넣는다(Release만으로는 안 된다) |
| 주소의 호스트가 `10.0.2.2` | Android 에뮬레이터 안에서만 PC를 가리키는 주소다. 실기기는 `adb reverse`와 `127.0.0.1`을 쓰거나 스크립트로 돌린다. 연결 거부 같은 오류면 그 포트에 서버가 없다는 말도 붙는다 |
| 호스트가 `127.0.0.1`·`localhost`·`::1`이고 `Connection refused`, `Connection closed before full header`, `Connection reset by peer` | 그 포트에 서버가 없거나 `MOCK_BASE_URL`의 포트가 다르다. Android면 `adb reverse`가 없어도 이렇다. 스크립트로 돌린다 |
| 그 밖(웹의 `Failed to fetch` 등) | 힌트 없음 |

- 힌트는 `mock_server_client`의 테스트에서 실제 소켓(연결 거부, 헤더 전에 닫힌 연결)과 가짜 오류 문자열로 확인했습니다. 실제 기기와 앱에서 본 것은 아닙니다(확인하지 않음).
- OS 문서의 문제 해결에 옮긴 오류는 힌트 줄이 생기기 전에 받은 것이라 첫 줄만 있습니다. 첫 줄은 그때와 같습니다.

### 테스트 파일을 묶어 돌릴 때 (macOS, 웹)

스크립트는 아래 경우에 테스트 파일을 모두 import 하는 진입 파일을 만들어 그 파일을 돌립니다. 앱 팀이 만들거나 고칠 파일은 없습니다.

| OS | 묶는 때 | 이유 |
|---|---|---|
| macOS | 대상 폴더(경로를 빼면 `integration_test`)에 `*_test.dart`가 둘 이상일 때. 파일 하나를 주거나 폴더에 파일이 하나면 묶지 않고 그대로 넘긴다 | 폴더를 그대로 주면 첫 파일은 통과하고 두 번째 파일에서 앱을 띄우지 못해 실패한다([macOS 3-3](docs/platforms/macos.md#3-3-테스트-파일이-여럿일-때-할-일-없음)) |
| 웹 | 늘. 파일 하나를 줘도 묶는다 | `flutter drive`는 대상 파일을 하나만 받는다. 웹 debug 빌드는 하위 폴더의 파일을 대상으로 주면 `../support/app.dart`를 찾지 못한다([웹 3-2](docs/platforms/web.md#3-2-스크립트가-만드는-파일)) |
| Android, iOS | 묶지 않는다 | 폴더를 그대로 돌린다 |

- **만드는 파일**: `integration_test/.flutter_e2e_<macos|web>_<pid>.dart`. 웹은 드라이버 파일 `build/flutter_e2e/driver_<pid>.dart`도 만듭니다.
  - 실행이 끝나면(Ctrl-C, TERM 포함) 지웁니다. macOS와 웹에서 Ctrl-C로 멈췄을 때 지워진 것을 확인했습니다. TERM은 스크립트 코드 기준입니다(확인하지 않음).
  - 스크립트를 `kill -9`로 끊으면 정리가 돌지 않습니다. 진입 파일이 `integration_test/`에 남고, 목 서버 프로세스도 남았습니다(가짜 flutter로 재현). chromedriver와 이번에 건 `adb reverse` 규칙도 남습니다(스크립트 코드 기준, 확인하지 않음).
  - 남은 진입 파일은 다음에 묶는 실행(macOS에서 파일이 둘 이상이거나 웹)이 지웁니다. 이름의 pid가 살아 있지 않은 것만 지웁니다. 가짜 flutter로 확인했습니다. Android·iOS 실행은 지우지 않습니다. 남은 드라이버 파일(`build/flutter_e2e/driver_<pid>.dart`)은 다음 실행도 지우지 않습니다(스크립트 코드 기준). 남은 파일은 손으로 지워도 되고, 커밋하지 않습니다.
  - 그래서 커밋에 섞이지 않게 앱의 `.gitignore`에 아래 줄을 더해 두어도 됩니다(선택). 드라이버 파일은 `flutter create` 템플릿의 `.gitignore`에 있는 `/build/`가 이미 뺍니다. 둘 다 `git check-ignore -v`로 확인했습니다.

    ```
    /integration_test/.flutter_e2e_*.dart
    ```
  - `integration_test/` 바로 아래에 둡니다. `flutter test`는 `integration_test/` 안의 파일만 기기에서 돌리고, 웹 debug 빌드는 대상 파일의 폴더 밖을 읽지 못하기 때문입니다.
  - 이름이 `_test.dart`로 끝나지 않아서 경로 없는 `flutter test`에 잡히지 않고, `check_e2e_mocks`는 `integration_test/` 바로 아래 파일을 보지 않습니다.
- **묶는 방식**: 테스트 파일을 경로 순서로 import 하고, 파일마다 `main()`을 `group('<integration_test 아래 경로>', …)` 안에서 부릅니다. 한 파일의 `setUp`·`tearDown`이 다른 파일의 테스트에 걸리지 않게 하려는 것입니다.
  - 그래서 macOS에서 묶어 돌리면 테스트 이름 앞에 파일 경로가 붙습니다(`att_104/clock_out_test.dart ATT-104 근무 중에 …`). `--plain-name '퇴근'`은 그대로 맞았습니다. 이름 전체를 `^ATT-104`처럼 앞에서부터 맞추는 `--name` 정규식은 맞지 않게 됩니다(확인하지 않음).
  - 웹의 실패 줄 `Failure in method: <이름>`에는 경로가 붙지 않습니다.
  - 실행하면 표준 오류에 `flutter-e2e: 테스트 파일 2개를 integration_test/.flutter_e2e_macos_45455.dart 로 묶어 돌림`처럼 찍힙니다.
- **묶인 파일들은 앱 프로세스 하나를 같이 씁니다.** 파일마다 앱을 새로 띄우지 않습니다.
  - `pumpApp`에서 만든 DI 컨테이너 같은 전역 싱글턴은 다음 파일로 이어집니다. 테스트마다 `pumpApp`이나 `setUp`에서 비웁니다([한계](#한계)의 앱 쪽 상태).
  - `main()`이 `async`인 파일은 첫 `await` 앞에서 선언한 테스트만 등록됩니다. 그래서 [테스트 쓰기](#테스트-쓰기)에서 `void main()`으로 두라고 합니다.
  - 이 두 가지는 묶는 방식에서 나오는 것이고 직접 재현하지는 않았습니다(확인하지 않음).

**`v0.1.0` 문서대로 설정한 앱.** 그때 문서는 macOS·웹에 `integration_test/all_tests.dart`, 웹에 `test_driver/integration_test.dart`와 `tool/web-e2e.sh`를 두라고 했습니다. 지금 스크립트에서는 셋 다 필요 없으므로 지웁니다.

- 지우기 전에도 macOS는 돕니다. `all_tests.dart`는 이름이 `_test.dart`로 끝나지 않아 묶음에 들어가지 않습니다. 그 파일을 대상으로 주면 파일 하나라서 그대로 넘어갑니다. 파일 하나를 그대로 넘기는 것은 다른 테스트 파일로 확인했고, `all_tests.dart`로는 확인하지 않았습니다.
- 웹에서 `all_tests.dart`를 대상으로 주면 그 파일을 다시 묶은 진입 파일로 돕니다. 확인하지 않음.
- CI에서 `tool/web-e2e.sh`나 `all_tests.dart`를 부르던 줄은 각 OS 문서의 CI 잡처럼 경로 없이 스크립트를 부르게 바꿉니다.

### 기기 없이 검사

앱 루트에서 돌립니다. 기기가 필요 없고 금방 끝나므로 기기를 띄우기 전에 돌립니다.

```bash
dart run mock_server_client:check_e2e_mocks                       # 기본: --tests integration_test --mocks e2e/mocks
dart run mock_server_client:check_e2e_mocks --tests integration_test --mocks e2e/mocks
dart run mock_server_client:check_e2e_mocks --help
```

| 검사 | 틀리면 |
|---|---|
| `integration_test/att_104/` 마다 `e2e/mocks/ATT-104/`가 있다(대소문자까지). `support/`처럼 티켓 꼴이 아닌 폴더와 `integration_test/` 바로 아래 파일은 보지 않는다 | 오류 |
| 그 안의 `*_test.dart` 마다 줄 맨 앞에 `const ticket = 'ATT-104'`가 있다(주석 처리한 줄은 세지 않는다) | 오류 |
| `scenario: '이름'`, `.scenario('이름')` 마다 `ATT-104/_scenarios/이름/`이 있다 | 오류 |
| 모든 `*.json`이 BOM 없는 UTF-8 JSON이다 | 오류 |
| 목 폴더 바로 아래 폴더는 `common`이나 대문자 티켓(`ATT-104`)이다 | 오류 |
| 파일 이름이 `<endpoint>.<METHOD>.json`이나 `_envelope.json`이다(`_mock.file`로 보내는 파일일 수 있다) | 경고 |
| 서버가 읽지 않는 자리에 파일이 없다: `ATT-104/_scenarios/` 바로 아래 파일, `common/_scenarios/` 아래 파일 | 경고 |

종료 코드는 0(문제 없음, 경고는 표준 출력, 마지막 줄 `ok`), 1(오류. 표준 오류에 `오류: <경로>: …`와 `오류 N건`), 64(잘못된 인자)입니다.

### 실행

앱 루트(`pubspec.yaml`이 있는 곳)에서 스크립트를 서브모듈 경로 그대로 부릅니다. 경로를 빼면 `integration_test` 전체를 돌립니다.
경로 뒤의 인자는 `flutter test`(웹은 `flutter drive`)로 그대로 넘어갑니다. macOS와 웹은 테스트 파일이 여럿이어도 경로를 빼거나 폴더를 그대로 줍니다([테스트 파일을 묶어 돌릴 때](#테스트-파일을-묶어-돌릴-때-macos-웹)).

**flutter 인자를 넘길 때는 경로를 먼저 줍니다.** 스크립트는 첫 인자를 늘 경로로 읽습니다. 전체에 인자를 주려면 경로 자리에 `integration_test`를 씁니다.
`PLATFORM=macos tool/mock-server/scripts/flutter-e2e.sh --plain-name x`는 `--plain-name`을 경로로 보고 `flutter test --plain-name --dart-define=MOCK_BASE_URL=… -d macos x`를 불렀습니다(가짜 flutter로 확인). 묶지도 않고 종료 코드 2로 막지도 않습니다.

```bash
PLATFORM=<android|ios|macos|web> [DEVICE=<기기>] tool/mock-server/scripts/flutter-e2e.sh [integration_test 경로] [flutter 인자...]

# 예: macOS 에서 한 테스트만
PLATFORM=macos tool/mock-server/scripts/flutter-e2e.sh integration_test/att_104 --plain-name '퇴근'

# 예: 웹 전체. chromedriver 받는 법은 웹 문서의 준비물
PLATFORM=web CHROMEDRIVER=<chromedriver 경로> tool/mock-server/scripts/flutter-e2e.sh
```

`--help`를 주면 환경 변수와 만드는 파일까지 쓰는 법 전체를 찍습니다.

| `PLATFORM` | `DEVICE`에 넣는 값 | `DEVICE`를 빼면 | 기기 준비와 실행 예 |
|---|---|---|---|
| `android` | `adb devices`에서 상태가 `device`인 serial(`emulator-5554`, USB 기기의 serial) | 그런 기기가 하나면 그것을 쓴다. 없거나 둘 이상이면 종료 코드 2 | [Android 4장](docs/platforms/android.md#4-실행) |
| `ios` | 켜진(Booted) 시뮬레이터의 UDID(대소문자 무관)나 이름 그대로. 스크립트가 UDID로 바꿔 넘긴다 | 켜진 시뮬레이터가 하나면 그것을 쓴다. 없거나 둘 이상이면 종료 코드 2 | [iOS 4장](docs/platforms/ios.md#4-실행) |
| `macos` | `macos`만 | `macos` | [macOS 4장](docs/platforms/macos.md#4-실행) |
| `web` | `web-server` 또는 `chrome`(`chrome`은 확인하지 않음) | `web-server` | [웹 4장](docs/platforms/web.md#4-실행) |

- 스크립트는 서버를 띄우고 빌드하기 전에 기기를 확인합니다. 쓸 수 없는 기기면 종료 코드 2로 멈추고 지금 있는 기기 목록이나 켜는 명령을 찍습니다. 문구는 각 OS 문서의 문제 해결에 있습니다.
- CI처럼 어느 기기를 쓸지 정해 두는 곳에서는 `DEVICE`를 줍니다.

스크립트가 하는 일:

1. `PLATFORM`, `pubspec.yaml`, 목 폴더, flutter·python·curl을 확인하고, 위 표대로 기기를 확인합니다. 웹은 chromedriver를 찾아 Chrome과 주 버전이 같은지 봅니다.
2. 대상(경로를 빼면 `integration_test`)의 `*_test.dart`를 셉니다. 폴더에 하나도 없으면 종료 코드 2입니다. macOS에서 둘 이상이거나 웹이면 진입 파일을 만들고, 웹은 드라이버 파일도 만듭니다([테스트 파일을 묶어 돌릴 때](#테스트-파일을-묶어-돌릴-때-macos-웹)).
3. 빈 포트(`PORT=0`)로 `server.py`를 띄우고 첫 줄에서 포트를 읽습니다. 3000번은 쓰지 않으므로 손으로 띄워 둔 서버와 부딪히지 않습니다.
4. `/_mock/routes`의 `Server: jira-mock-server` 헤더로 다른 프로세스가 아닌지 확인합니다. 이 요청은 `http_proxy` 같은 프록시 설정과 `~/.curlrc`를 무시하고 루프백으로 바로 갑니다.
5. Android면 `adb reverse tcp:<포트> tcp:<포트>`를 겁니다. 그래서 Android, iOS 시뮬레이터, macOS, 같은 컴퓨터의 Chrome 모두 앱 주소가 `http://127.0.0.1:<포트>`입니다.
6. 웹이면 chromedriver를 빈 포트(3000번이 아닌)로 띄우고 `/status`가 준비됐다고 할 때까지 기다립니다.
7. 테스트를 돌립니다. `-d <기기>`는 늘 넘깁니다.
   - Android, iOS, macOS: `flutter test <대상> --dart-define=MOCK_BASE_URL=http://127.0.0.1:<포트> -d <기기> [인자...]`
   - 웹: `flutter drive --driver=<드라이버 파일> --target=<진입 파일> --driver-port=<chromedriver 포트> --browser-name=chrome --headless --dart-define=MOCK_BASE_URL=http://127.0.0.1:<포트> -d web-server [인자...]` (`WEB_HEADLESS=0`이면 `--no-headless`)
8. 서버 로그에서 목 없이 `{}`를 받은 줄(`-> (없음, {})`)을 찾아 경고합니다. 인터셉터를 거치지 않은 요청까지 잡는 두 번째 그물입니다.
9. 끝나면(Ctrl-C 포함) 서버와 chromedriver를 끄고, 이번에 건 `adb reverse` 규칙만 지우고, 만든 진입·드라이버 파일을 지우고, 서버 로그를 `E2E_LOG_OUT`에 남깁니다.

| 환경 변수 | 기본값 | 뜻 |
|---|---|---|
| `PLATFORM` | 없음(필수) | `android`, `ios`, `macos`, `web`. `ios`는 시뮬레이터만 |
| `DEVICE` | 위 표 | `flutter -d`로 넘긴다. Android면 `adb -s`에도 쓴다 |
| `MOCKS_DIR` | `<앱>/e2e/mocks` | 목 폴더. 없으면 실패한다 |
| `FLUTTER` | PATH의 `flutter`, 없으면 `fvm flutter` | flutter를 부르는 명령. 공백으로 나눈다(`FLUTTER="fvm flutter"`). 경로에 공백이 있으면 안 된다 |
| `PYTHON` | `python3` | 서버를 띄울 파이썬 |
| `TICKET_HEADER` | 없음(서버 기본 `X-Jira-Ticket`) | 서버 티켓 헤더 이름. 앱에도 `--dart-define=MOCK_TICKET_HEADER`로 넘긴다 |
| `E2E_STRICT_LOG` | `0` | `1`이면 테스트가 통과해도 서버 로그에 목 없는 요청이 있을 때 종료 코드 3 |
| `E2E_LOG_OUT` | `<앱>/build/mock-server.log` | 서버 로그를 남길 곳 |
| `CHROMEDRIVER` | PATH의 `chromedriver` | (웹) chromedriver 실행 파일. 스크립트가 빈 포트로 띄우고 끝나면 끈다 |
| `WEB_HEADLESS` | `1` | (웹) `0`이면 브라우저 창을 띄운다(`--no-headless`) |
| `CHROME_EXECUTABLE` | macOS의 Chrome 기본 위치, 그다음 PATH의 `google-chrome`, `google-chrome-stable`, `chromium`, `chromium-browser` | (웹) chromedriver와 주 버전을 맞춰 볼 Chrome. 찾지 못하면 경고만 하고 계속한다. macOS 기본 위치만 확인했다 |

| 종료 코드 | 뜻 |
|---|---|
| `flutter test`(웹은 `flutter drive`)의 코드 | 테스트 결과(0 통과) |
| 2 | 설정 오류: `PLATFORM`이 없거나 틀림, `pubspec.yaml`·목 폴더·flutter·python·curl·adb·xcrun이 없음, 쓸 수 있는 기기가 없거나 하나로 고르지 못함, `DEVICE`가 그 `PLATFORM`에 맞지 않음, 대상 폴더에 `*_test.dart`가 없음, 웹 대상 파일이 없음, chromedriver를 찾지 못하거나 Chrome과 주 버전이 다름, `WEB_HEADLESS`가 `0`·`1`이 아님, 스크립트 옆에서 `server.py`를 찾지 못함, 서버가 10초 안에 뜨지 않음, 띄운 포트가 `jira-mock-server`로 답하지 않음, chromedriver가 10초 안에 준비되지 않음, `adb reverse` 실패 |
| 3 | `E2E_STRICT_LOG=1`이고 서버 로그에 목 없는 요청이 있음 |
| 130, 143 | Ctrl-C(INT), TERM으로 멈춤 |

스크립트 없이 돌릴 때는 서버를 3000이 아닌 포트로 띄우고 그 주소를 `--dart-define=MOCK_BASE_URL`로 넘깁니다. Android는 그 전에 `adb reverse tcp:<포트> tcp:<포트>`도 겁니다.

```bash
PORT=<포트> MOCKS_DIR=e2e/mocks python3 tool/mock-server/server.py      # 다른 터미널. 첫 줄 mock-server: http://localhost:<포트>
flutter test integration_test/att_104 -d <기기> --dart-define=MOCK_BASE_URL=http://127.0.0.1:<포트>
```

- 각 OS에서 돌려 본 명령은 문서마다 있습니다: [Android](docs/platforms/android.md#스크립트-없이-돌리기), [iOS](docs/platforms/ios.md#4-4-스크립트-없이), [macOS](docs/platforms/macos.md#스크립트-없이), [웹](docs/platforms/web.md#스크립트-없이).
- 스크립트 없이는 테스트 파일을 묶어 주지 않습니다. macOS에서 테스트 파일이 둘 이상인 폴더를 이렇게 돌리면 두 번째 파일에서 실패하고, 웹은 드라이버 파일과 진입 파일을 앱 저장소에 직접 만들어야 합니다. 그래서 macOS와 웹은 스크립트로 돌립니다.
- `MOCK_BASE_URL`을 빼면 `mockBaseUrl`이 Android에서 `http://10.0.2.2:3000`, 나머지에서 `http://127.0.0.1:3000`을 봅니다. `10.0.2.2`는 에뮬레이터에만 있는 주소라서 USB 실기기에서는 닿지 않습니다. 또 3000번에 다른 목 서버가 떠 있으면 그 서버의 목 폴더로 돌게 됩니다.

### CI (GitHub Actions)

**GitHub Actions에서는 실행해 보지 않았습니다(확인하지 않음).** 잡 전체는 OS 문서마다 있습니다. 한 워크플로 파일에 필요한 OS의 잡을 골라 넣습니다.

| OS | 러너 | 기기 준비 | 잡 예시 |
|---|---|---|---|
| Android | `ubuntu-latest` | `reactivecircus/android-emulator-runner`가 에뮬레이터를 켠다. KVM 켜기와 JDK 단계가 있다 | [Android 5장](docs/platforms/android.md#5-ci) |
| iOS | `macos-latest` | `xcrun simctl bootstatus "$UDID" -b`로 켜고 기다린다 | [iOS 5장](docs/platforms/ios.md#5-ci) |
| macOS | `macos-latest` | 없음. 러너 자신이 기기 | [macOS 5장](docs/platforms/macos.md#5-ci) |
| 웹 | `ubuntu-latest` | Chrome 버전에 맞는 chromedriver를 받아 `CHROMEDRIVER`로 넘긴다 | [웹 5장](docs/platforms/web.md#5-ci) |

모든 잡이 같이 하는 것:

- `actions/checkout`에 `submodules: true`를 줍니다. 서브모듈 저장소가 비공개면 읽을 수 있는 token이 필요합니다.
- `flutter pub get` 다음에 `dart run mock_server_client:check_e2e_mocks`를 기기보다 먼저 돌립니다. 실패하면 기기를 켜지 않고 끝납니다.
- 스크립트에 `E2E_STRICT_LOG=1`을 줘서 목 없는 요청을 실패로 칩니다.
- 스크립트에 경로를 주지 않습니다. `integration_test` 전체를 돌리고, macOS와 웹은 스크립트가 테스트 파일을 묶습니다.
- `if: always()`로 `build/mock-server.log`를 artifact로 올립니다.

잡마다 서버가 따로 뜨므로 잡을 늘려 병렬로 돌려도 상태가 섞이지 않습니다.

### 한계

- **iOS 실기기와 클라우드 기기 팜(Firebase Test Lab 등)은 다루지 않습니다.** 기기의 `127.0.0.1`이 서버가 도는 PC가 아니고, `adb reverse` 같은 방법이 없습니다. 자세한 이유와 대안은 [iOS 문서의 한계](docs/platforms/ios.md#7-한계)와 [Android 문서의 한계](docs/platforms/android.md#7-한계)에 있습니다.
- **Windows·Linux 데스크톱은 스크립트가 다루지 않습니다.** `PLATFORM`은 `android`, `ios`, `macos`, `web`만 받습니다.
- **macOS와 웹은 테스트 파일을 묶어 한 앱 프로세스에서 돌립니다.** 파일 사이에 전역 상태가 이어집니다([테스트 파일을 묶어 돌릴 때](#테스트-파일을-묶어-돌릴-때-macos-웹)).
- **인터셉터를 거치지 않는 요청은 테스트가 못 잡습니다.** `Image.network`, 다른 HTTP 클라이언트, 네이티브 SDK의 요청이 그렇습니다. 스크립트의 서버 로그 검사가 잡고, `E2E_STRICT_LOG=1`일 때만 실패로 칩니다. 이 검사는 `allowMissing`을 모릅니다.
- **앱 쪽 상태는 앱이 초기화합니다.** 서버는 티켓의 시나리오와 `_sequence`만 되돌립니다. 토큰, 로컬 DB, secure storage, 전역 싱글턴은 `pumpApp`이나 테스트에서 직접 비웁니다.
- **동시에 돌릴 때는 기기를 나눕니다.** 실행마다 서버와 포트가 따로 뜨고 `adb reverse`도 그 포트만 쓰므로, 기기가 다르면 Android와 iOS를 함께 돌려도 됩니다. 같은 기기에서 두 실행을 함께 돌리지는 마세요. 앱 설치와 실행이 부딪힐 수 있습니다. 동시 실행은 어느 쪽도 돌려 보지 않았습니다(확인하지 않음).

### 이 저장소를 고칠 때

서버나 패키지를 고친 PR은 아래를 모두 통과해야 합니다. 앱 저장소가 쓰는 계약(관리 API, 기동 출력 첫 줄, 로그 줄, 파일 이름 규칙)이 여기에 걸려 있습니다. 자세한 것은 [docs/DESIGN.md](docs/DESIGN.md)의 테스트와 고칠 때 손댈 곳 절에 있습니다.

```bash
python3 -m unittest
(cd bruno && npx -p @usebruno/cli bru run -r)                                 # python3 server.py 를 띄운 상태에서
(cd packages/mock_server_client && dart pub get && dart analyze && dart test)
(cd packages/mock_server_flutter && flutter pub get && flutter analyze && flutter test)
```
