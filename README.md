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

**앱에 붙이는 방법은 앱 종류마다 다릅니다.** [앱 종류별 연동](#앱-종류별-연동)에서 자기 앱을 찾습니다.

- **Flutter 앱의 E2E**: [docs/flutter/README.md](docs/flutter/README.md)에서 시작합니다. 이 저장소를 서브모듈로 넣고, 이 저장소의 파일은 하나도 복사하거나 고치지 않습니다. 공통 단계를 한 번 하고 OS 문서 하나(Android, iOS 시뮬레이터, macOS, 웹)를 끝까지 따라 합니다.
- **네이티브 Android·iOS 앱, Flutter가 아닌 웹 앱**: [앱에서 직접 붙이기](#앱에서-직접-붙이기-손으로-실행할-때)를 봅니다. 전용 문서와 헬퍼는 아직 없습니다.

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
- https로 배포된 페이지에서 내 컴퓨터의 http 목 서버로 가는 요청은 자동화(headless) Chrome 157이 막았습니다(`127.0.0.1`, `localhost`, LAN IP 모두). 앱도 내 컴퓨터에서 http로 띄웁니다. 확인한 문구와 범위는 [Flutter 웹 문서의 한계](docs/flutter/web.md#7-한계)에 있습니다.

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

터미널에서는 `cd bruno && npx -p @usebruno/cli bru run -r`로 같은 테스트를 돌립니다. 서버를 따로 띄우지 않고 빈 포트의 서버로 돌리는 것은 [`scripts/check.sh`](#이-저장소를-고칠-때)의 Bruno 단계입니다.

## 못 하는 것

- **상태가 남는 흐름**: POST로 만든 항목이 다음 GET 목록에 나오는 식. 요청 값으로 데이터를 만들지는 못합니다.
  "요청 뒤의 상태"를 시나리오 파일로 미리 만들어 두거나(`_mock.scenario`), `_cases`/`_sequence`로 흉내 내거나, 앱 테스트의 in-process Fake를 씁니다.
- **WebSocket, SSE, gRPC**: HTTP 요청·응답만 다룹니다.
- **파일 이름에 못 쓰는 경로 문자**: `/v1/items:batchGet`의 `:`는 macOS·Linux에선 되지만 Windows에선 그런 이름의 파일을 못 만듭니다.
- **루트 경로**: `GET {baseUrl}/`에는 파일 이름이 될 endpoint가 없어서 응답 파일을 둘 수 없습니다(항상 `{}`).
- **대소문자**: 파일·폴더 이름은 실제 API 경로와 대소문자까지 똑같이 씁니다(`/users`와 `/Users`는 다른 endpoint).
  티켓 폴더 이름은 대문자로 만듭니다(`ATT-101`). 헤더 값을 대문자로 바꿔서 찾으므로 Linux에서는 소문자 폴더를 찾지 못합니다.

## 앱 종류별 연동

서버는 앱 종류를 가리지 않습니다. 앱이 할 일은 base URL을 목 서버로 바꾸고 모든 요청에 티켓 헤더를 붙이는 것뿐입니다.
그 일을 하는 방법과 플랫폼 설정은 앱 종류마다 다릅니다. 같은 Android라도 Flutter 앱과 네이티브 앱은 따로 봅니다.

| 앱 | 볼 문서 | 이 저장소가 주는 것 | 이 저장소에서 확인한 것 |
|---|---|---|---|
| Flutter (Android, iOS 시뮬레이터, macOS, 웹) | [docs/flutter/README.md](docs/flutter/README.md)에서 공통 단계를 하고 OS 문서 하나: [Android](docs/flutter/android.md), [iOS](docs/flutter/ios.md), [macOS](docs/flutter/macos.md), [웹](docs/flutter/web.md) | 서버, Dart 패키지(`mock_server_flutter`, `mock_server_client`), 실행 스크립트 `scripts/flutter-e2e.sh` | OS 문서마다 실제로 돌린 결과가 있다 |
| 네이티브 Android (Kotlin/Java) | [앱에서 직접 붙이기](#앱에서-직접-붙이기-손으로-실행할-때) | 서버만 | 네이티브 앱 프로젝트로는 확인하지 않음 |
| 네이티브 iOS (Swift) | [앱에서 직접 붙이기](#앱에서-직접-붙이기-손으로-실행할-때) | 서버만 | 네이티브 앱 프로젝트로는 확인하지 않음 |
| 웹 (React 등 Flutter가 아닌 웹) | [앱에서 직접 붙이기](#앱에서-직접-붙이기-손으로-실행할-때)와 [확인용](#확인용)의 CORS 설명 | 서버만 | 서버의 CORS 동작은 Chrome 157 headless에서 다른 포트의 페이지로 확인했다. 앱 연동은 확인하지 않음 |

- 네이티브 앱(Kotlin/Java, Swift)과 Flutter가 아닌 웹 앱을 위한 전용 문서, 헬퍼, 실행 스크립트는 아직 없습니다. 헤더 붙이기, 테스트 전 초기화(`POST /_mock/reset`), 시나리오 고르기는 앱 팀이 직접 합니다. 관리 API는 [확인용](#확인용)에 있습니다.
- `scripts/flutter-e2e.sh`와 Dart 패키지는 Flutter 앱 전용입니다. 네이티브 앱에서는 쓰지 않습니다.

## 앱에서 직접 붙이기 (손으로 실행할 때)

앱 종류와 관계없이 쓰는 방법입니다. 손으로 앱을 띄워 확인할 때와 네이티브 Android·iOS 앱, Flutter가 아닌 웹 앱에서 씁니다. Flutter E2E 테스트는 [docs/flutter/README.md](docs/flutter/README.md)를 따릅니다.

dev 빌드에서 base URL을 목 서버로 돌리고, 모든 요청에 그 작업의 티켓 번호를 헤더로 붙입니다.
Android 에뮬레이터에서 호스트는 `10.0.2.2`, iOS 시뮬레이터는 `127.0.0.1`입니다. 서버가 IPv4(`0.0.0.0`)로만 열리므로 `localhost` 대신 `127.0.0.1`을 씁니다.

아래는 Flutter(Dio) 예입니다. 다른 앱도 HTTP 클라이언트에서 같은 일(모든 요청에 `X-Jira-Ticket` 헤더 붙이기)을 합니다.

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

**평문 HTTP 설정.** 목 서버는 HTTP만 씁니다. 플랫폼이 평문 HTTP를 막으면 dev 빌드에 예외를 넣습니다. 자세한 설정 내용과 확인한 결과는 Flutter 문서에 있습니다. 네이티브 앱 프로젝트로는 확인하지 않았습니다.

- **네이티브 Android(Kotlin/Java)**: Android 9(API 28) 이상을 대상으로 하는 앱은 OS가 평문 HTTP를 기본으로 막고, 네이티브 HTTP 요청(`HttpURLConnection` 등)과 WebView는 이 정책을 따릅니다. debug 빌드에 네트워크 보안 설정(`network_security_config.xml`)을 넣습니다. 파일 내용과 API 36 에뮬레이터에서 본 결과는 [Flutter Android 문서의 평문 HTTP 허용](docs/flutter/android.md#android-전용-평문-http-허용-debugprofile만)에 있습니다(경로는 Flutter 앱의 `android/` 아래 기준).
- **네이티브 iOS(Swift)**: URLSession(WebView, 네이티브 SDK 포함)은 ATS를 따릅니다. iOS 27.2 시뮬레이터에서 URLSession을 쓰는 `cupertino_http`로 본 결과와 Debug 구성에만 ATS 예외를 넣는 방법은 [Flutter iOS 문서 3-3](docs/flutter/ios.md#3-3-선택-urlsession-계열-클라이언트-ats-예외-debug만)에 있습니다.
- **macOS 앱**: 샌드박스를 켠 앱은 `com.apple.security.network.client` entitlement가 없으면 연결이 막힙니다(`errno = 1`). [Flutter macOS 문서 3-2](docs/flutter/macos.md#3-2-macos-debugprofileentitlements에-네트워크-클라이언트-권한)에 있습니다. Flutter 앱으로만 확인했습니다.
- **웹**: 앱에 넣을 설정은 없습니다. 브라우저가 보내는 CORS 요청은 서버가 허용합니다. https로 배포된 페이지에서 보낸 요청은 headless Chrome 157이 막았습니다. 둘 다 [확인용](#확인용)에 있습니다.
- 평문 HTTP에 관한 한계와 플랫폼별 요약은 [DESIGN의 범위와 한계](docs/DESIGN.md#13-범위와-한계) L9에 있습니다.

## 이 저장소를 고칠 때

CI는 없습니다. 태그를 달기 전에 `scripts/check.sh`를 돌려 모두 통과하는지 봅니다. 앱 저장소가 쓰는 계약(관리 API, 기동 출력 첫 줄, 로그 줄, 파일 이름 규칙)이 여기에 걸려 있습니다. 자세한 것은 [docs/DESIGN.md](docs/DESIGN.md)의 테스트와 고칠 때 손댈 곳 절에 있습니다.

```bash
scripts/check.sh            # 전부. 어느 폴더에서 불러도 된다
scripts/check.sh --quick    # Flutter 패키지와 Bruno를 뺀 빠른 확인
```

차례로 돌리는 것:

| 단계 | 하는 일 |
|---|---|
| 서버 테스트 | `python3 -B -m unittest` |
| mock_server_client | `dart pub get`, `dart analyze --fatal-infos`, `dart format` 검사, `dart test` |
| mock_server_flutter | `flutter pub get`, `flutter analyze --fatal-infos`, `dart format` 검사, `flutter test` |
| Bruno 계약 | 빈 포트로 `server.py`를 띄우고 `bruno/` 컬렉션을 같은 서버에 두 번 돌린다. 3000번 포트는 쓰지 않는다 |
| 문서 링크 | README와 `docs/` 아래 문서의 상대 링크와 앵커(`scripts/check_links.py`) |
| 셸 문법 | `scripts/*.sh`에 `bash -n` |
| shellcheck | `scripts/*.sh`에 `shellcheck -S warning` |

하나가 실패해도 나머지를 돌리고 끝에 통과·실패·건너뜀과 걸린 시간을 표로 보여 줍니다. 실패가 없으면 종료 코드 0입니다.

미리 설치할 것:

- Python 3.8 이상. 다른 실행 파일은 `PYTHON=<경로>`로 줍니다.
- Dart·Flutter SDK. PATH에 없으면 `fvm dart`·`fvm flutter`를 씁니다. `DART`, `FLUTTER`로 직접 줄 수도 있습니다.
- Bruno CLI: `npm i -g @usebruno/cli`. 설치하지 않고 `CHECK_BRU_NPX=1`로 npx에서 받아 써도 됩니다. 다른 위치의 bru는 `BRU=<경로>`로 줍니다.
- shellcheck(선택): `brew install shellcheck`.

도구가 없는 단계는 실패가 아니라 건너뜀으로 끝납니다. 표에서 건너뜀이 없는지도 봅니다. `CHECK_STRICT=1 scripts/check.sh`면 건너뛴 단계도 실패로 칩니다. 이때는 shellcheck도 깔려 있어야 합니다. 옵션과 환경 변수는 `scripts/check.sh --help`에 있습니다.

`test_server.py`의 `FlutterE2EScriptTest`는 `PLATFORM=macos`로 스크립트를 부르므로 macOS에서만 통과합니다. 다른 OS에서는 건너뛰지 않고 실패합니다.
