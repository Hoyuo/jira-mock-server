# jira-mock-server

Android·iOS·웹 앱의 E2E 테스트가 같이 쓰는 목 서버입니다.
앱은 base URL만 이 서버로 바꾸고(`{baseUrl}/{endpoint}`), 모든 요청에 작업 티켓 번호를 `X-Jira-Ticket` 헤더로 붙입니다.
서버는 그 티켓 폴더의 JSON으로 응답하므로, 여러 작업이 같은 서버를 동시에 쓰면서 한 작업의 응답을 바꿔도 다른 작업의 응답은 그대로입니다.

Python 3.8 이상만 있으면 되고(macOS 기본 `/usr/bin/python3`로 동작) 설치할 패키지는 없습니다.

```bash
python3 server.py              # http://localhost:3000 (0.0.0.0 으로 열려서 같은 망의 실기기도 접속 가능)
PORT=8080 MOCKS_DIR=../my-mocks TICKET_HEADER=x-ticket python3 server.py
python3 -m unittest -v         # 서버 자체 테스트
```

동작 원리와 설계 결정, 알려진 결함은 [docs/DESIGN.md](docs/DESIGN.md)에 정리되어 있습니다.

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
- 이름은 영문·숫자·`-`·`_`로 짓습니다. `2`도 됩니다.

시나리오를 바꾸는 방법은 두 가지입니다.

**직접 고르기.** 테스트 코드나 Bruno에서 부릅니다. 티켓 헤더가 있어야 합니다.

```bash
curl -X POST   -H 'X-Jira-Ticket: ATT-104' localhost:3000/_mock/scenario/server-error   # 고르기. 폴더가 없으면 404와 이름 목록
curl           -H 'X-Jira-Ticket: ATT-104' localhost:3000/_mock/scenario                # 지금 시나리오와 이름 목록
curl -X DELETE -H 'X-Jira-Ticket: ATT-104' localhost:3000/_mock/scenario                # 기본으로
```

**응답이 바꾸기.** 응답 파일의 `_mock.scenario`에 이름을 적으면 그 응답을 보낸 뒤 그 티켓의 시나리오가 바뀝니다. `null`이면 기본으로 돌아갑니다.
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
- CORS를 모두 허용하므로 웹 앱에서도 바로 붙습니다.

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

## 앱에서 붙이기

E2E(또는 dev) 빌드에서 base URL을 목 서버로 돌리고, 모든 요청에 그 작업의 티켓 번호를 헤더로 붙입니다.
Android 에뮬레이터에서 호스트는 `10.0.2.2`, iOS 시뮬레이터는 `localhost`입니다.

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
