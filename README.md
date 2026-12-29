# jira-mock-server

Android·iOS·웹 앱의 E2E 테스트가 같이 쓰는 목 서버입니다.
앱은 base URL만 이 서버로 바꾸고(`{baseUrl}/{endpoint}`), 모든 요청에 작업 티켓 번호를 `X-Jira-Ticket` 헤더로 붙입니다.
서버는 그 티켓 폴더의 JSON으로 응답하므로, 여러 작업이 같은 서버를 동시에 쓰면서 한 작업의 응답을 바꿔도 다른 작업의 응답은 그대로입니다.

Python 3.8 이상만 있으면 되고(macOS 기본 `/usr/bin/python3`로 동작) 설치할 패키지는 없습니다.

```bash
python3 server.py              # http://localhost:3000 (0.0.0.0 으로 열려서 같은 망의 실기기도 접속 가능)
PORT=8080 MOCKS_DIR=../my-mocks TICKET_HEADER=x-ticket python3 server.py
PORT=0 python3 server.py       # 빈 포트. 첫 줄 "mock-server: http://localhost:<포트>" 에 실제 포트가 나온다
MOCK_HOST=127.0.0.1 python3 server.py  # 이 컴퓨터에서만 받는다(같은 망의 기기는 붙지 못함)
python3 server.py --check      # 서버를 띄우지 않고 mocks 의 응답 파일을 검사한다. 문제가 있으면 종료 코드 1
python3 -m unittest -v         # 서버 자체 테스트
```

설정은 환경 변수로 줍니다. 모두 빼도 되고, 빈 값은 기본값입니다.

| 환경 변수 | 기본값 | 뜻 |
|---|---|---|
| `PORT` | `3000` | 포트. `0`이면 빈 포트를 고르고 첫 줄에 찍는다 |
| `MOCK_HOST` | `0.0.0.0` | 받을 주소(IPv4). `127.0.0.1`(또는 `localhost`)이면 이 컴퓨터에서만 받는다. 셸의 `HOST`는 읽지 않는다 |
| `MOCKS_DIR` | `server.py` 옆의 `mocks/` | 목 폴더. 없으면 뜨지 않는다 |
| `TICKET_HEADER` | `x-jira-ticket` | 티켓을 받을 요청 헤더 이름 |
| `SOCKET_TIMEOUT` | `60` | 소켓이 이 초 동안 멈추면 연결을 닫는다(요청을 받을 때, 응답 64KiB 조각을 쓸 때). `delayMs` 대기와는 상관없다. `0`이면 없음 |
| `MAX_BODY_BYTES` | `33554432`(32MiB) | 요청 본문 상한. 넘으면 413 |
| `ADMIN_ORIGINS` | 없음 | 관리 endpoint(`/_mock/…`)를 부를 수 있게 더 허용할 웹 페이지의 Origin. 쉼표로 여럿, `*`는 모두. 여기 든 Origin의 호스트 이름은 관리 endpoint를 부르는 주소(`Host`)로도 받는다([확인용](#확인용)) |
| `STRICT` | `0` | `1`이면 응답 파일이 없는 요청(조건이 맞는 `_cases` 항목이 없는 요청 포함)에 200 `{}` 대신 404 오류를 준다. 헤더 `x-mock-file: none`은 그대로 |
| `DEFAULT_TICKET` | 없음 | 티켓 헤더가 없는 요청의 티켓(예: `ATT-104`). 헤더를 붙일 수 없는 요청(이미지, 웹뷰)이나 손으로 띄운 앱에 쓴다. 헤더 없는 `POST /_mock/reset`은 그래도 모든 티켓을 초기화한다. `scripts/flutter-e2e.sh`는 이 값을 비운다 |

값이 틀리거나 포트를 쓸 수 없으면 서버는 뜨지 않고 표준 오류에 한 줄을 남긴 뒤 종료 코드 2로 끝납니다.

```
server.py: PORT=abc: 0~65535 의 정수여야 함 (0 이면 빈 포트를 고른다)
server.py: MOCKS_DIR=/nope: 목 폴더가 없음 (/nope)
server.py: MOCK_HOST=my-mac.local: IPv4 주소여야 함 (예: 0.0.0.0, 127.0.0.1, localhost)
server.py: DEFAULT_TICKET=ATT104: 티켓 형식이 아님 (예: PROJ-123)
server.py: PORT=54883: 다른 프로세스가 127.0.0.1:54883 에서 이미 연결을 받고 있음 (localhost 요청이 그쪽으로 갈 수 있다). 그 프로세스를 끝내거나 다른 PORT 를 준다(PORT=0 이면 빈 포트)
```

- 마지막 줄은 macOS에서 다른 프로세스가 `127.0.0.1:<포트>`만 잡고 있을 때입니다. 예전에는 서버가 떠도 `localhost` 요청이 그 프로세스로 갔습니다.
- 바인딩 주소의 이름이 `HOST`가 아니라 `MOCK_HOST`인 것은 zsh·tcsh가 `HOST`에 컴퓨터 이름을 넣어 두고 Node 개발 도구가 `HOST=localhost`를 쓰기 때문입니다. 셸에 `HOST`가 있어도 서버는 보지 않습니다.

**앱에 붙이는 방법은 앱 종류마다 다릅니다.** [앱 종류별 연동](#앱-종류별-연동)에서 자기 앱을 찾습니다.

- **Flutter 앱의 E2E**: [docs/flutter/README.md](docs/flutter/README.md)에서 시작합니다. 이 저장소를 서브모듈로 넣고, 이 저장소의 파일은 하나도 복사하거나 고치지 않습니다. 공통 단계를 한 번 하고 OS 문서 하나(Android, iOS 시뮬레이터, macOS, 웹)를 끝까지 따라 합니다.
- **네이티브 Android·iOS 앱, Flutter가 아닌 웹 앱**: [앱에서 직접 붙이기](#앱에서-직접-붙이기-손으로-실행할-때)를 봅니다. 전용 문서와 헬퍼는 아직 없습니다.

동작 원리와 설계 결정은 [docs/DESIGN.md](docs/DESIGN.md)에, 남은 결함은 [docs/KNOWN-ISSUES.md](docs/KNOWN-ISSUES.md)에, 고친 결함의 기록은 [docs/CHANGELOG.md](docs/CHANGELOG.md)에 있습니다.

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
  `HEAD` 요청은 그 폴더에 `<endpoint>.HEAD.json`이 있으면 그것으로, 없으면 `<endpoint>.GET.json`으로 답하고 본문은 보내지 않습니다.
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

상태 코드, 헤더, 지연을 바꾸려면 `_mock`과 `body`로 나눕니다. **`_mock`을 쓰면 본문은 `body`에만 넣습니다.** 같은 객체에 다른 키를 두면 500 오류입니다. `body`가 없으면 본문 없는 응답입니다(`{ "_mock": { "status": 404 } }`).

```json
{
  "_mock": { "status": 409, "delayMs": 1000, "headers": { "x-foo": "bar" }, "envelope": false },
  "body": { "code": "ALREADY_CLOCKED_OUT", "message": "이미 퇴근 처리되었습니다." }
}
```

| `_mock` 키 | 값 | 기본값 | 뜻 |
|---|---|---|---|
| `status` | 200~599 정수 | 200 | HTTP 상태 코드. 204, 205, 304는 본문 없이 나감(205는 `content-length: 0`). 1xx는 클라이언트가 다음 응답을 기다리다 멈추므로 쓸 수 없다 |
| `delayMs` | 0 이상의 수 | 0 | 응답 지연(밀리초, 로딩 화면 확인용). 10¹⁰(약 115일)보다 길면 그만큼만 기다린다 |
| `headers` | 객체. 값은 문자열, 숫자, 또는 그 배열 | 없음 | 추가 응답 헤더. 이름은 대소문자를 가리지 않고, 같은 이름의 기본 헤더(`Content-Type` 등)를 덮어씀. 값이 배열이면 한 줄씩 나감(`"set-cookie": ["a=1", "b=2"]`). 값은 latin-1로 쓸 수 있어야 하고(한글 안 됨) 줄바꿈이 없어야 함. 값의 플레이스홀더도 치환함(`"Location": "/users/{{params.id}}"`). `content-length`는 서버가 정함 |
| `envelope` | `true`, `false` | status < 400 이면 `true` | 공통 껍데기를 씌울지 |
| `file` | 문자열 | 없음 | JSON 대신 이 파일을 그대로 보냄 (PDF, 이미지 등). JSON 파일 기준 상대 경로, mocks 폴더 밖은 안 됨. 껍데기 없음. `body`와 같이 쓰지 않음. 플레이스홀더도 치환함(`"files/doc-{{params.id}}.pdf"`). 끼워 넣는 값에 `/`, `\`가 있으면 500 오류 |
| `scenario` | 이름, `null` | 없음 | 그 티켓의 시나리오를 이 이름으로 바꿈. 응답을 보낸 뒤에 바뀌고 다음 요청부터 적용. `null`이면 기본으로 (아래 **시나리오**의 자동 전환) |

값이 이 표와 다르거나(`"status": "409"`, `"envelope": "false"`) 표에 없는 키(`"delay"`)를 쓰면 그 endpoint의 요청은 500 오류입니다. 오류 메시지는 파일 경로로 시작합니다. [응답 파일 검사](#응답-파일-검사---check)로 미리 찾습니다.

응답 파일은 UTF-8 JSON입니다. 앞에 BOM이 붙어 있어도 됩니다. 응답 파일과 폴더 이름은 영문으로 짓습니다. 이름이 응답 헤더 `x-mock-file`에 들어가는데 한글은 헤더에 쓸 수 없어서 500 오류가 됩니다.

값 치환: `"{{params.id}}"`, `"{{query.page}}"`, `"{{headers.X-User}}"`, `"{{body.user.name}}"`(요청 본문, 점 경로).
문자열 전체가 플레이스홀더면 값 그대로, 일부면 문자열 안에 끼워 넣습니다. 헤더 이름은 대소문자를 가리지 않습니다.
본문뿐 아니라 `_mock.headers`의 값과 `_mock.file`도 치환합니다. 값을 못 찾으면 플레이스홀더 글자가 그대로 나갑니다.

경로 파라미터와 쿼리 값은 늘 문자열입니다. 숫자나 불리언이 필요하면 `|` 뒤에 필터를 붙입니다. 왼쪽부터 차례로 적용합니다.

```json
{ "id": "{{params.id|int}}", "page": "{{query.page|default:1|int}}", "ratio": "{{query.r|number}}", "on": "{{query.on|bool}}" }
```

`GET /users/42?r=1.5&on=true`이면 `{"id": 42, "page": 1, "ratio": 1.5, "on": true}`입니다.

| 필터 | 결과 |
|---|---|
| `int` | 정수. `"42"`, `"-3"`은 되고 `"4.5"`, `" 4"`, `"abc"`는 500 오류 |
| `number` | 수. `"1.5"`, `"2"`, `"1e3"`. `"nan"`, `"1_000"`은 500 오류 |
| `bool` | `"true"`, `"1"`은 `true`, `"false"`, `"0"`은 `false`. 그 밖은 500 오류 |
| `string` | 문자열. 요청 본문의 숫자를 문자열로 낼 때(`"{{body.n\|string}}"`) |
| `default:<값>` | 값이 없거나 null이면 `<값>`(문자열). 숫자로 내려면 뒤에 `int`를 붙인다: `default:1\|int` |

- 형 변환에 실패하면 그 요청은 500 `{"mockError": "<파일>: 플레이스홀더 \"{{params.id|int}}\": 값 \"abc\" 를 int 로 바꿀 수 없음"}`입니다.
- 필터 이름이 틀리면(`{{params.id|integer}}`) 그 endpoint의 요청은 모두 500 오류이고 `--check`도 잡습니다.
- 문자열의 일부에 쓰면 결과를 글자로 끼워 넣습니다(`"id={{params.id|int}}"`는 `"id=42"`).
- 뿌리가 `params`, `query`, `headers`, `body`(껍데기는 `status`도)가 아닌 `{{user.name|upper}}`는 건드리지 않고 그대로 보냅니다.
- 같은 쿼리 키가 여러 번 오면(`tag=a&tag=b`) 치환은 마지막 값을 씁니다.

### 같은 endpoint, 요청에 따라 다른 응답: `_cases`

위에서부터 `when`이 맞는 첫 항목으로 응답합니다. `when`이 없는 항목은 기본값입니다.
맞는 항목이 없으면 `common`의 같은 endpoint로, 거기도 없으면 `{}`로 넘어갑니다.
항목의 본문은 `body`가 있으면 그 값이고, `_mock`도 `body`도 없으면 `when`을 뺀 나머지 전체입니다. `_mock`이나 `body`를 쓴 항목에 다른 키를 섞으면 500 오류입니다. 실제 응답에 `body` 필드가 있으면 `{ "body": { "title": "t", "body": "내용" } }`처럼 한 번 더 감쌉니다.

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
| `query` | 쿼리 파라미터 일부 일치. 같은 키가 여러 번 오면(`tag=a&tag=b`) 하나라도 같으면 일치, 배열로 쓰면 순서대로 모두 같아야 일치: `{ "tag": ["a", "b"] }` |
| `body` | 요청 본문(JSON 또는 form) 일부 일치. 키에 점 경로 가능: `{ "variables.id": 7 }`. 본문에 `"page.size"`처럼 점이 든 키가 있으면 그 키를 먼저 찾음 |
| `headers` | 요청 헤더 일부 일치 (대소문자 무시) |
| `params` | 경로 파라미터 일부 일치: `users/{id}.GET.json`에서 `{ "id": "1" }` |
| `contains` | 요청 본문 원문에 이 문자열이 들어 있는지 (배열이면 모두) |

`when`에 이 다섯 말고 다른 키(오타 `header` 등)를 쓰면 500 오류입니다. 예전에는 모르는 키를 무시해서 그 항목이 모든 요청에 맞았습니다.
값은 글자로 바꿔 비교하므로 `7`과 `"7"`이 같습니다. 배열은 길이가 같고 원소마다 같아야 합니다(`["1", "2"]`는 `[1, 2]`에 맞고 `[true]`는 `[1]`에 맞지 않음).
`when`이 맞은 항목 안에 `_cases`가 또 있고 그 안의 어느 항목도 맞지 않으면, 바깥의 다음 항목으로 넘어갑니다.

GraphQL은 모든 요청이 `POST /graphql` 하나라서 `_cases`로 나눕니다.
이름 있는 쿼리는 `{ "body": { "operationName": "Me" } }`, 이름 없는 쿼리는 `{ "contains": "createExpense" }`로 고릅니다.

### 호출할 때마다 다른 응답: `_sequence`

첫 호출은 첫 항목, 두 번째 호출은 두 번째 항목으로 응답하고, 마지막 항목은 계속 반복합니다.
토큰 만료(401) 다음에 재발급하고 다시 성공하는 흐름에 씁니다.
카운터는 티켓별로 따로 세고, `POST /_mock/reset`으로 처음부터 다시 셉니다(티켓 헤더를 붙이면 그 티켓만).
카운터는 응답을 보낸 뒤에 오릅니다. 응답을 받기 전에 연결을 닫은 요청(타임아웃 뒤 재시도)이나 500 오류로 끝난 요청, HEAD 요청은 세지 않으므로, 다시 보내면 같은 항목을 받습니다.
응답 파일을 고치면(저장해서 수정 시각이 바뀌면) 그 파일의 카운터는 처음부터 다시 셉니다.

```json
{
  "_sequence": [
    { "_mock": { "status": 401 }, "body": { "code": "TOKEN_EXPIRED" } },
    { "body": { "name": "홍길동" } }
  ]
}
```

`_cases` 항목 안에 `_sequence`를 넣거나 그 반대도 됩니다. 항목의 본문 규칙은 `_cases`와 같고, `when`은 `_cases` 항목에만 씁니다. 바깥 `_sequence`의 항목마다 안쪽 `_sequence`의 카운터가 따로입니다.
`_mock`, `_cases`, `_sequence`는 예약 키라서 실제 응답의 최상위 필드 이름으로 쓰면 안 됩니다.
`_cases`, `_sequence`는 항목이 하나 이상인 배열이어야 하고, 같은 객체에 다른 키를 둘 수 없습니다. 아니면 500 오류입니다.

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

**자동 전환.** 응답 파일의 `_mock.scenario`에 이름을 적으면 그 응답을 보낸 뒤 그 티켓의 시나리오가 바뀝니다. `null`이면 기본으로 돌아갑니다. 응답을 받기 전에 연결을 닫은 요청은 시나리오를 바꾸지 않습니다.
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

본문 자리는 문자열 전체가 `"{{body}}"`여야 합니다. 중괄호 안의 공백은 됩니다(`"{{ body }}"`). 자리가 없거나 `"data: {{body}}"`처럼 다른 글자와 섞이면 껍데기를 쓰는 응답이 500 오류가 됩니다.

티켓 폴더에 `_envelope.json`을 두면 그 티켓에서만, 시나리오 폴더에 두면 그 시나리오에서만 껍데기를 바꿉니다.
껍데기가 필요 없으면 파일을 지우면 됩니다. 4xx·5xx 응답은 기본적으로 껍데기를 씌우지 않습니다.
안에서 `"{{status.code}}"`로 상태 코드를 쓸 수 있습니다.

## 확인용

- `GET /_mock/routes` : 티켓별 endpoint 목록 (`?ticket=ATT-101`로 좁히기). 시나리오 폴더는 `ATT-104/_scenarios/clocked-out`처럼 따로 나옵니다
- 응답 헤더 `x-mock-file`, `x-mock-scope` : 어떤 파일이 응답했는지. `x-mock-scenario` : 그 티켓이 고른 시나리오
- 응답 헤더 `x-mock-warning` : 응답이 뜻과 다른 곳에서 나왔을 수 있을 때만 붙습니다. 티켓 폴더가 없음(`no ticket folder ATT-999; only common is used`), 티켓 폴더 이름의 대소문자가 다름, 고른 시나리오의 폴더가 없음. 서버 콘솔에도 그 요청 줄 끝에 `(경고: …)`가 붙습니다
- 서버 콘솔: `409 POST /attendance/clock-out ticket=ATT-101 -> ATT-101/attendance/clock-out.POST.json`. 응답 파일이 없으면 `200 GET /notices ticket=ATT-101 -> (없음, {})`. 서버를 `STRICT=1`로 띄우면 그 요청은 404 오류(`응답 파일이 없음: GET /notices (찾아본 곳: ATT-101 → common. …)`)이고 콘솔은 `-> (없음, 404 STRICT)`입니다
- `POST /_mock/reset` : `_sequence` 카운터와 시나리오 초기화. 티켓 헤더를 붙이면 그 티켓만, 없으면 모든 티켓
- `GET /_mock/scenario`, `POST /_mock/scenario/<이름>`, `DELETE /_mock/scenario` : 시나리오 보기, 고르기, 해제(위 **시나리오**)
- 관리 요청에 본문이 붙어 있어도 됩니다. 서버가 본문을 먼저 읽고 버리므로 같은 keep-alive 연결의 다음 요청이 깨지지 않습니다.
- 관리 endpoint(`/_mock/routes`, `/_mock/reset`, `/_mock/scenario`)는 `Origin` 헤더가 없는 요청(앱, curl, Bruno, 테스트 코드)과 이 컴퓨터의 웹 페이지(`http://localhost:<포트>`, `http://127.0.0.1:<포트>`, `http://[::1]:<포트>`)만 받습니다. 다른 사이트의 페이지가 부르면 403 `{"mockError": "관리 endpoint 는 … ADMIN_ORIGINS=<Origin> 으로 띄운다…"}`이고 아무것도 바꾸지 않습니다. LAN IP로 띄운 웹 앱에서 부르려면 서버를 `ADMIN_ORIGINS=http://192.168.0.10:8123`처럼 띄웁니다. 일반 endpoint는 어느 페이지에도 그대로 답합니다([DESIGN §9](docs/DESIGN.md#9-보안-모델)).
- 관리 endpoint는 부르는 주소(`Host` 헤더)가 IP 주소나 `localhost`여야 합니다. `http://127.0.0.1:3000`, `http://10.0.2.2:3000`(Android 에뮬레이터), `http://192.168.0.10:3000`(LAN IP), `http://localhost:3000`(Bruno 기본값)은 됩니다. `http://my-mac.local:3000` 같은 호스트 이름이면 403(`관리 endpoint 는 Host 가 IP 주소나 localhost 인 요청에서만 부를 수 있음: …`)이고, 서버를 `ADMIN_ORIGINS=http://my-mac.local:3000`으로 띄우면 됩니다. DNS rebinding으로 이름을 이 컴퓨터로 바꾼 페이지가 목록과 시나리오를 읽지 못하게 하려는 것입니다.

웹 앱(브라우저)에서도 바로 붙습니다.

- 요청에 `Origin`이 있고 `http(s)://호스트[:포트]` 꼴이면 `Access-Control-Allow-Origin`에 그 값을 그대로 돌려주고 `Access-Control-Allow-Credentials: true`를 더합니다. `Origin`이 없거나 그 꼴이 아니면(`null`, `file://`, 경로가 붙은 값) `*`이고 `Allow-Credentials`는 없습니다. 모든 응답에 `Vary: Origin`이 붙습니다. `_mock.headers`에 직접 쓴 값이 이깁니다.
- preflight(OPTIONS)는 204로 답하고, 요청의 `Access-Control-Request-Headers`에 적힌 헤더 이름을 소문자로 `Access-Control-Allow-Headers`에 돌려줍니다. 그래서 `Authorization`, `X-Jira-Ticket`도 보낼 수 있습니다. 적힌 이름이 없으면 `*`입니다.
- `Access-Control-Expose-Headers`에는 `x-mock-file`, `x-mock-scope`, `x-mock-scenario`, `x-mock-warning`과 `_mock.headers`에 쓴 헤더 이름(소문자)이 들어가서 브라우저 JS가 읽을 수 있습니다. `_mock.headers`에 `access-control-expose-headers`를 직접 쓰면 그 값이 이깁니다.
- 쿠키를 싣는 요청(`fetch`의 `credentials: 'include'`, XHR의 `withCredentials`)도 됩니다. Chrome 157 headless에서 다른 포트의 페이지로 확인했고, 다른 브라우저는 확인하지 않았습니다([DESIGN §7.3](docs/DESIGN.md#73-응답-쓰기-make_reply-build_headers)). `v0.1.0` 서버는 `*`만 보내서 브라우저가 이 요청을 막았습니다.
- **응답 파일에서 `cookie`·`authorization` 요청 헤더를 쓰지 않습니다.** `"{{headers.cookie}}"`처럼 응답에 옮기지 말고, `_cases`의 `when.headers`로 응답을 고르는 데도 쓰지 않습니다. 브라우저는 쿠키를 포트가 아니라 호스트로 고르므로, 같은 컴퓨터의 다른 앱이 `127.0.0.1`·`localhost`에 심은 쿠키도 목 서버로 가는 쿠키 요청에 실립니다. 그리고 개발자가 연 아무 페이지나 그 응답을 읽을 수 있습니다([DESIGN §9](docs/DESIGN.md#9-보안-모델)).
- https로 배포된 페이지에서 내 컴퓨터의 http 목 서버로 가는 요청은 자동화(headless) Chrome 157이 막았습니다(`127.0.0.1`, `localhost`, LAN IP 모두). 앱도 내 컴퓨터에서 http로 띄웁니다. 확인한 문구와 범위는 [Flutter 웹 문서의 한계](docs/flutter/web.md#7-한계)에 있습니다.

요청 본문:

- `Content-Length` 본문과 chunked 본문(chunk 확장, trailer 포함)을 모두 받습니다.
- 본문 길이를 알 수 없는 요청은 400 `{"mockError": "<이유>"}`와 `connection: close`로 답하고 연결을 닫습니다. 숫자가 아니거나 음수인 `Content-Length`, 서로 다른 `Content-Length` 두 개, 마지막이 chunked가 아닌 `Transfer-Encoding`, 16진수가 아닌 chunk 크기, 선언보다 긴 chunk, 합이 64KiB를 넘는 trailer, 본문 도중에 끊긴 연결, `SOCKET_TIMEOUT` 동안 본문이 더 오지 않는 연결이 그렇습니다.
- 본문이 `MAX_BODY_BYTES`(기본 32MiB)보다 크면 본문을 읽지 않고 413 `{"mockError": "본문이 너무 큼: …"}`과 `connection: close`로 답합니다. `Expect: 100-continue`로 묻는 클라이언트(curl 등)에는 `100 Continue` 대신 413을 바로 줍니다.
- 깨진 요청 줄, 지원하지 않는 메서드, 해석할 수 없는 요청 대상(`GET http://[ HTTP/1.1`)처럼 서버가 요청을 해석하지 못한 경우도 JSON 오류(`{"mockError": "Bad request syntax ('GARBAGE')"}` 등, `http.server`의 문구는 Python 버전마다 다름)와 CORS 헤더로 답하고 연결을 닫습니다.
- `Content-Length`와 `Transfer-Encoding`이 함께 온 요청은 chunked로 읽고, 응답에 `connection: close`를 달아 보낸 뒤 연결을 닫습니다.
- `NaN`, `Infinity`, `1e999`처럼 double 범위 밖의 실수가 든 JSON 본문은 JSON으로 보지 않고 원문 문자열로 둡니다(응답이 JSON이 아니게 되지 않도록). 배열과 객체가 200겹을 넘게 중첩된 본문도 그렇습니다. 짝이 없는 서로게이트(`"\ud800"`)는 대체 문자(U+FFFD)로 바꾸고 나머지는 JSON으로 읽습니다.

서버를 띄우는 스크립트를 직접 짤 때:

- 표준 출력 첫 줄은 항상 `mock-server: http://localhost:<포트>`입니다. 이 줄만 읽고 파이프를 닫거나 처음부터 표준 출력을 닫고 띄워도 서버는 계속 응답합니다. 쓰지 못한 로그 줄은 버립니다.
- 첫 줄 뒤에는 mocks 폴더, 티켓 헤더, `listen: <MOCK_HOST>:<포트>`, routes 주소가 오고, 그다음에 기동 경고(`  경고: 티켓 폴더 att-1 는 대문자가 아니라 쓰이지 않음 → ATT-1 로 바꾼다 …`)가 옵니다. 첫 줄의 모양은 바꾸지 않습니다.
- 뜨지 못하면 첫 줄 없이 표준 오류에 `server.py: …` 한 줄을 남기고 종료 코드 2로 끝납니다(맨 위 환경 변수 표 아래의 예). 첫 줄을 기다리는 스크립트는 프로세스가 끝났는지도 봅니다.
- 로그 줄은 줄마다 한 번에 쓰고 바로 flush합니다. 요청 줄은 응답을 보내기 전에 남으므로, 클라이언트가 응답을 받았으면 그 줄은 이미 파일에 있습니다. `SIGTERM`(`kill`)도 Ctrl-C처럼 받아 종료 코드 0으로 끝납니다. 아무도 읽지 않는 파이프에 로그가 막혀 있어도 끝납니다(막혀 있던 줄은 버립니다).
- 클라이언트가 끊은 연결은 traceback 없이 표준 출력에 `끊김: GET /big: 응답을 보내는 중 연결이 끊김 (ConnectionResetError)` 같은 한 줄로 남습니다. 표준 오류에는 기동 오류와 서버 자체의 결함(예상하지 못한 예외의 traceback)만 갑니다. 그래도 아무도 읽지 않는 파이프로 두지 말고 파일이나 `/dev/null`로 보내거나 터미널에 그대로 둡니다.

## 응답 파일 검사 (`--check`)

잘못 쓴 응답 파일은 그 endpoint를 부를 때 500 오류가 됩니다. 본문은 `{"mockError": "<mocks 기준 경로>: <파일 안의 자리>: <문제>"}`이고, 응답 헤더 `x-mock-file`, `x-mock-scope`에 그 파일이 나옵니다. 서버 콘솔에도 같은 줄이 남습니다.

```
500 GET /attendance/today ticket=ATT-104: ATT-104/attendance/today.GET.json: _cases[0].when: 모르는 키 "header" (쓸 수 있는 키: query, body, headers, params, contains)
```

요청을 보내기 전에 mocks 전체를 한 번에 보려면 `--check`를 줍니다. 서버를 띄우지 않고(포트를 쓰지 않음) 요청 때와 같은 검사를 모든 파일에 합니다.

```bash
python3 server.py --check              # MOCKS_DIR, 없으면 server.py 옆의 mocks/
python3 server.py --check ../my-mocks  # 폴더를 직접 줄 때
```

문제가 있을 때(종료 코드 1). 저장소의 샘플 `mocks/`를 일부러 틀리게 고친 사본에서 받은 출력입니다. 마지막 괄호의 폴더 경로는 줄였습니다.

```
오류: ATT-101/attendance/clock-out.POST.json: _mock·body 와 같은 객체에 둘 수 없는 키: "code". 응답 본문은 "body" 안에 넣는다
오류: ATT-101/attendance/clock-out.POST.json: _mock.status: 200~599 의 정수여야 함: "409"
오류: ATT-102/attendance/clock-out.POST.json: _mock.delayMs: 0 이상의 수(밀리초)여야 함: "1000"
오류: ATT-103/_envelope.json: payload: 본문 자리 "{{body}}" 는 문자열 전체여야 함(다른 글자와 섞을 수 없음): "data={{body}}"
오류: ATT-104/attendance/today.GET.json: _cases[0].when: 모르는 키 "header" (쓸 수 있는 키: query, body, headers, params, contains)
오류: common/attendance/clock-in.POST.json: JSON 파싱 실패: Illegal trailing comma before end of object: line 1 column 8 (char 7)
오류: common/users/{id}.GET.json: id: 플레이스홀더 "{{params.id|integer}}": 모르는 필터 "integer" (쓸 수 있는 필터: int, number, bool, string, default:<값>)
오류 7건, 경고 0건 (응답 파일 11개, 껍데기 2개, …/mocks)
```

문제가 없을 때(종료 코드 0). 저장소의 `mocks/`에서 받은 출력입니다.

```
ok: 응답 파일 12개, 껍데기 2개 (…/jira-mock-server/mocks)
```

- 줄은 `오류: <경로>: <문제>`나 `경고: <경로>: <문제>`이고 경로 순서로 나옵니다. 경로는 mocks 기준입니다.
- 경고(응답 파일 이름이 아닌 `.json`, 서버가 읽지 않는 자리의 파일)만 있으면 종료 코드 0입니다. 인자가 틀리면 2입니다.
- `JSON 파싱 실패:` 뒤의 문구는 Python 버전마다 다릅니다(위는 3.15). `NaN`, `Infinity`, `1e999`처럼 double 범위 밖의 실수도 JSON으로 주고받을 수 없어서 오류입니다(`JSON 파싱 실패: 범위 밖의 수 1e999 (double 로 나타낼 수 없다. 문자열로 쓴다)`). 소수점과 지수가 없는 아주 큰 정수는 됩니다(4300자리까지. 더 길면 새 Python은 오류로 봅니다). 짝이 없는 서로게이트(`"\ud800"`)와 200겹을 넘는 중첩도 `JSON 파싱 실패:`입니다.
- 이름은 대소문자까지 봅니다. `_Envelope.json`(껍데기가 아님)과, 실제 파일과 대소문자만 다른 `_mock.file`(`files/Doc.PDF`와 `doc.pdf`)은 오류입니다. macOS에서는 맞던 이름이 Linux CI에서 틀리지 않게 하려는 것입니다.
- 심볼릭 링크는 따라갑니다. 실제 폴더를 먼저 보고, 링크는 아직 보지 않은 폴더를 가리킬 때만 링크의 경로로 봅니다. 링크끼리 대상이 겹쳐도(한 링크가 다른 링크의 대상을 품음) 파일마다 한 번만 봅니다.
- 검사하는 규칙 전체는 [DESIGN §5.6](docs/DESIGN.md#56-형식-검사-validate_spec---check)에 있습니다.

Flutter 앱 저장소의 `dart run mock_server_client:check_e2e_mocks`와는 나눠 맡습니다. 검사기는 테스트 폴더와 목 폴더가 짝이 맞는지, JSON 문법과 폴더 자리, 껍데기 이름, 플레이스홀더의 필터를 보고, 그 밖의 응답 파일 내용은 보지 않습니다. `server.py --check`는 같은 규칙에 내용 검사를 더합니다. 같은 규칙은 같은 판정(같은 파일을 오류나 경고로)을 냅니다. 문구는 문제 설명이 대체로 같지만 줄의 경로 앞부분(검사기는 준 폴더 경로, 서버는 mocks 기준), JSON 오류의 설명, 마지막 요약 줄은 다릅니다. 앱 저장소에서는 둘을 차례로 돌립니다([Flutter 공통 문서](docs/flutter/README.md#기기-없이-검사)).

## v0.2.x에서 올릴 때

> **웹 E2E를 폴더째 돌렸다면 다시 돌립니다.** v0.2.x의 `scripts/flutter-e2e.sh`로 `PLATFORM=web`을 테스트 파일이 둘 이상인 폴더(경로를 뺀 실행 포함)로 돌린 결과는 첫 파일만 돈 것일 수 있습니다. 둘째 파일부터는 돌지 않거나, 돌다가 실패해도 `All tests passed.`와 종료 코드 0으로 끝났습니다. v0.3.0으로 올리고 다시 돌립니다. 원인과 확인한 것은 [Flutter 공통 문서](docs/flutter/README.md#v02x에서-올릴-때)에 있습니다. macOS, Android, iOS와 웹에서 파일 하나만 돌린 결과는 해당하지 않습니다.

v0.3.0부터 잘못 쓴 응답 파일은 조용히 틀린 응답을 주지 않고 500 오류가 됩니다. 올리기 전에 `python3 <이 저장소>/server.py --check <mocks 폴더>`를 돌려 오류가 없는지 봅니다. Flutter 앱 저장소라면 `python3 tool/mock-server/server.py --check e2e/mocks`입니다.

> **주의:** `--check`는 v0.3.0 이후의 `server.py`로 돌립니다. v0.2.x의 `server.py`는 `--check`를 모르고 무시한 채 서버를 띄웁니다(`PORT`를 주지 않으면 3000번). 서브모듈을 먼저 올린 뒤에 돌리고, 명령이 끝나지 않고 `mock-server: http://localhost:…`를 찍으면 Ctrl-C로 끄고 서브모듈의 태그를 확인합니다.

이제 500 오류가 되는 것(예전 동작):

| 쓴 것 | 예전 | 고치는 법 |
|---|---|---|
| `when`에 모르는 키(`header` 등) | 그 키를 무시해서 항목이 모든 요청에 맞음 | `query`, `body`, `headers`, `params`, `contains`만 쓴다. `params`(경로 파라미터)는 v0.3.0에서 생긴 키다. v0.2.x는 무시했다 |
| `_mock`과 다른 키를 같은 객체에: `{"_mock": {"status": 409}, "code": "X"}` | 409와 빈 본문 | 본문을 `body`에 넣는다: `{"_mock": {…}, "body": {"code": "X"}}` |
| `_cases`·`_sequence` 항목에 `body`와 다른 키: `{"title": "t", "body": "내용"}` | `"내용"`만 본문 | 둘 다 본문이면 `{"body": {"title": "t", "body": "내용"}}` |
| `_sequence` 항목에 `when` | `when`을 무시 | `_cases`로 감싼다 |
| `_cases`·`_sequence`가 배열이 아니거나 빈 배열, 같은 객체에 다른 키 | 객체 전체가 본문이거나 다른 키를 무시 | 항목이 하나 이상인 배열로, 다른 키는 항목 안으로 |
| `_cases` 항목이 객체가 아님, `when`이 객체가 아님 | 항목을 건너뛰거나 조건 없이 맞음 | 객체로 쓴다 |
| `_mock` 값의 타입과 범위: `"status": "409"`·`99`·`101`(1xx)·`200.5`, `"delayMs": "1000"`·`-1`, `"envelope": "false"`, `headers`가 객체가 아니거나 값이 객체·불리언, `file`이 문자열이 아니거나 `body`와 같이 씀, 표에 없는 키(`delay`) | 숫자 문자열(`"409"`, `"1000"`)은 숫자로 읽혔음. 그 밖에는 파일 이름 없는 500이거나 틀린 응답(`HTTP/1.1 99`, `200.5`는 200, 문자열 `"false"`는 참, 모르는 키는 무시) | [`_mock` 표](#응답-파일-내용)대로 쓴다. `"409"` 대신 `409` |
| 껍데기에 본문 자리가 없거나 다른 글자와 섞임 | 껍데기만 나가거나 글자 그대로 나감 | 문자열 전체가 `"{{body}}"`인 자리를 둔다 |
| 이번 요청에 쓰지 않는 `_cases`·`_sequence` 항목의 위 문제 | 그 항목에 닿을 때만 드러남 | 파일 전체가 검사되므로 함께 고친다 |
| `NaN`, `Infinity`가 든 응답 파일 | JSON이 아닌 본문(`"a": NaN`)이 나갔다 | 문자열이나 `null`로 쓴다 |
| `1e999`처럼 double 범위 밖의 실수가 든 응답 파일 | `--check`는 `ok`, 요청 때는 `Out of range float values are not JSON compliant: inf` 500이었다 | 문자열로 쓴다. 이제 `--check`도 `JSON 파싱 실패: 범위 밖의 수 …`로 잡는다 |
| 실제 파일과 대소문자만 다른 `_mock.file`(`files/Doc.PDF`와 `doc.pdf`) | macOS에서는 보냈고 Linux에서는 500("찾을 수 없음")이었다 | 이름을 실제와 같게 쓴다 |
| 플레이스홀더에 `\|`를 쓴 것: `{{params.id\|integer}}`, `{{query.a\|default}}` | 경로가 `\|`까지 삼켜서 찾을 수 없는 경로로 남고 글자 그대로 나갔음 | 이제 `\|` 뒤는 필터다. [필터](#응답-파일-내용)(`int`, `number`, `bool`, `string`, `default:<값>`)로 고치거나 `\|`를 뺀다. 뿌리가 `params`, `query`, `headers`, `body`, `status`가 아닌 `{{user.name\|upper}}`는 예전처럼 그대로 나간다 |

오류가 아니지만 달라진 것:

- 껍데기의 `"{{ body }}"`(중괄호 안 공백)도 본문 자리입니다. 예전에는 글자 그대로 나갔습니다.
- 요청 값이 `"{{body}}"`여도 껍데기의 본문 자리가 되지 않습니다.
- `<endpoint>.HEAD.json`이 HEAD 요청에 쓰입니다. 예전에는 `/_mock/routes`에만 나오고 HEAD도 GET 파일로 답했습니다.
- 응답 파일의 500 오류 메시지가 mocks 기준 경로로 시작하고 `x-mock-file`, `x-mock-scope` 헤더가 붙습니다. JSON 파싱 오류의 경로도 절대 경로가 아니라 mocks 기준입니다.
- `check_e2e_mocks`가 맨 앞에 BOM이 있는 JSON을 오류로 치지 않습니다. 서버는 이미 읽고 있었습니다.
- 상태 코드 205는 본문 없이 `content-length: 0`으로 나갑니다. 예전에는 본문을 보냈습니다.
- `_Envelope.json`처럼 대소문자가 다른 껍데기 파일은 어느 OS에서도 쓰지 않습니다(예전에는 macOS에서만 썼습니다). `--check`와 `check_e2e_mocks`가 오류로 찾습니다.
- `python3 server.py`에 `--check`, `--help` 말고 다른 인자를 주면 서버를 띄우지 않고 종료 코드 2로 끝납니다. 예전에는 인자를 무시했습니다.

응답을 고르는 규칙과 치환에서 달라진 것. 예전 동작에 기대던 테스트는 다른 응답을 받습니다.

| 바뀐 것 | 예전 | 할 일 |
|---|---|---|
| HEAD 요청은 `_sequence` 카운터와 시나리오를 바꾸지 않는다(HEAD 파일이든 GET 파일이든) | HEAD도 카운터를 올리고 `_mock.scenario`로 시나리오를 바꿨다 | HEAD로 상태를 넘기던 테스트는 GET 등으로 바꾼다 |
| `when`이 맞은 `_cases` 항목 안의 `_cases`가 불일치면 바깥의 다음 항목을 본다 | 파일 전체가 불일치라 `common`이나 `{}`로 넘어갔다 | 보통은 할 일이 없다. 다음 항목이 기본 항목(`when` 없음)이면 그 응답이 나간다 |
| 응답 파일을 고치면 그 파일의 `_sequence` 카운터가 처음부터다 | 서버를 다시 띄우거나 초기화할 때까지 이어졌다 | 할 일이 없다. 고친 뒤 처음부터 받는다 |
| 바깥 `_sequence`의 항목마다 안쪽 `_sequence`의 카운터가 따로다. `[{"_sequence": ["a1","a2","a3"]}, {"_sequence": ["b1","b2","b3"]}]`는 a1, b1, b2, b3, b3 | 카운터 하나를 같이 써서 a1, b2, b3, b3 | 중첩한 `_sequence`의 순서를 다시 본다 |
| 같은 쿼리 키가 여러 번 오면(`tag=a&tag=b`) `when.query`는 하나라도 같으면 맞는다. 배열(`["a", "b"]`)로 모두 맞출 수 있다. form 본문의 `when.body`도 같다 | 마지막 값만 비교했다 | 첫 값으로 고르던 항목이 있으면 순서를 다시 본다 |
| 점이 든 키(`"page.size"`)는 키 그대로를 먼저 찾는다 | 늘 점에서 나눠 `page` 안의 `size`를 찾았다 | 할 일이 없다. 전에는 맞출 수 없던 키다 |
| 배열 비교는 원소마다 글자로 바꿔 비교한다. `["1"]`은 `[1]`에 맞고 `[true]`는 `[1]`에 맞지 않는다 | 배열만 타입까지 같아야 했다(`[true]`와 `[1]`은 같았다) | 기대값의 배열을 다시 본다 |
| `{{headers.X-User}}`처럼 대문자가 든 헤더 이름도 치환된다 | 글자 그대로 나갔다(소문자만 됐다) | 할 일이 없다 |
| `_mock.headers`의 값과 `_mock.file`의 `{{…}}`를 치환한다 | 글자 그대로 나갔다 | 헤더 값에 `{{`를 글자 그대로 보내야 하면 뿌리가 `params`, `query`, `headers`, `body`가 아닌 꼴로 쓴다 |

서버 운영과 관리 endpoint에서 달라진 것. 테스트가 깨질 수 있는 것부터 적었습니다.

| 바뀐 것 | 예전 | 할 일 |
|---|---|---|
| 티켓 폴더와 시나리오 폴더는 이름이 대소문자까지 같아야 쓴다. macOS에서 소문자 티켓 폴더(`att-101`)나 폴더와 대소문자만 다른 시나리오 이름(`"scenario": "UP"`와 `up/`)은 쓰지 않고 `x-mock-warning`과 로그로 알린다 | macOS(대소문자를 구분하지 않는 파일 시스템)에서는 그 폴더의 응답이 나갔다. Linux에서는 안 나갔다 | 폴더와 이름을 맞춘다. `--check`가 소문자 티켓 폴더를 오류로 찾는다 |
| `/_mock/reset`은 `POST`만 받는다 | 다른 메서드(`GET` 등)도 초기화했다 | `POST`로 부른다. `MockServer.reset`과 Bruno 컬렉션은 이미 `POST`다 |
| 관리 endpoint는 `Origin`이 없거나 이 컴퓨터(`localhost`, `127.0.0.1`, `[::1]`)의 페이지만 부른다. 그 밖은 403 | 어느 페이지나 불렀다 | LAN IP나 다른 호스트로 띄운 웹 앱이면 서버를 `ADMIN_ORIGINS=<그 Origin>`으로 띄운다 |
| 관리 endpoint는 `Host`가 IP 주소나 `localhost`인 요청만 받는다. 호스트 이름(`my-mac.local`, `host.docker.internal`)으로 부르면 403 | 어느 주소로나 불렀다 | base URL을 IP 주소로 바꾸거나 서버를 `ADMIN_ORIGINS=http://<그 이름>:<포트>`로 띄운다. `scripts/flutter-e2e.sh`와 에뮬레이터·시뮬레이터의 기본 주소는 IP라서 할 일이 없다 |
| 요청 본문이 32MiB를 넘으면 413 | 상한이 없었다 | 더 큰 업로드를 시험하면 `MAX_BODY_BYTES`를 올린다 |
| 소켓이 60초 동안 멈추면 연결을 닫는다(쉬는 keep-alive 연결 포함) | 클라이언트가 닫을 때까지 기다렸다 | 보통은 할 일이 없다. `delayMs`와는 상관없다. 바꾸려면 `SOCKET_TIMEOUT` |
| 설정이 틀리거나(`PORT=abc`, 없는 `MOCKS_DIR`, 호스트 이름이 든 `MOCK_HOST`) 포트를 쓸 수 없으면 뜨지 않고 `server.py: …` 한 줄과 종료 코드 2 | traceback으로 끝나거나(`PORT=abc`, 포트 충돌) 조용히 떠서 모든 요청에 `{}`를 줬다(없는 `MOCKS_DIR`, 다른 프로세스가 `127.0.0.1:<포트>`만 잡은 macOS) | 찍힌 값을 고친다 |
| `MOCK_HOST` 환경 변수로 바인딩 주소를 정한다. `HOST`는 읽지 않는다 | 늘 `0.0.0.0` | 이 컴퓨터에서만 받으려면 `MOCK_HOST=127.0.0.1`. 셸의 `HOST`(zsh·tcsh가 넣어 두는 컴퓨터 이름)는 신경 쓰지 않아도 된다. `scripts/flutter-e2e.sh`는 직접 정한다 |

운영에서 오류가 아니지만 달라진 것:

- `Server` 헤더가 `jira-mock-server`입니다. 예전에는 `jira-mock-server Python/<버전>`이었습니다.
- 깨진 요청 줄, 지원하지 않는 메서드 같은 `http.server` 자체 오류도 JSON `{"mockError": …}`와 CORS 헤더로 답하고 콘솔에 한 줄 남깁니다. 예전에는 HTML이었고 로그가 없었습니다.
- 클라이언트가 끊은 연결은 traceback 대신 표준 출력에 `끊김: …` 한 줄로 남습니다. `delayMs`로 기다린 응답을 받기 전에 클라이언트가 닫으면 상태를 바꾸지 않는 응답도 `취소: …` 줄이 남습니다.
- 응답 헤더 `x-mock-warning`이 생겼고 `Access-Control-Expose-Headers`에 들어갑니다.
- 19자리 이상의 `Content-Length`는 400이 아니라 413입니다.
- `delayMs`로 기다리는 응답은 보내기 직전에 연결을 확인합니다. 요청을 보낸 뒤 쓰기 쪽만 닫고(half-close) 응답을 기다리는 클라이언트는 응답을 받지 못하고 `취소:` 줄이 남습니다. 예전에는 상태를 바꾸는 응답만 그랬습니다.
- 읽기 권한 같은 OS 오류의 500 메시지도 mocks 기준 경로만 씁니다. 예전에는 절대 경로가 들어갔습니다.
- 로그에 찍는 경로와 티켓의 제어 문자(줄바꿈, ESC)는 `\x0a`, `\x1b`처럼 찍힙니다.
- 배너에 `listen: <MOCK_HOST>:<포트>` 줄이 생겼습니다. 첫 줄은 그대로입니다.
- 로그 줄을 줄마다 한 번에 씁니다. 예전에는 버퍼 없이(`PYTHONUNBUFFERED=1`) 파일에 받으면 동시에 남긴 두 줄이 한 줄로 붙을 수 있었습니다. `SIGTERM`으로 끝내면 종료 코드 0입니다.
- 로그에 찍는 값의 양방향 제어 문자(U+202E 등)도 `\u202e`처럼 찍힙니다.
- `/_mock/scenario`의 405에 `allow` 헤더가 붙습니다.
- 해석할 수 없는 요청 대상(`GET http://[ HTTP/1.1`)은 JSON 400 오류입니다. 예전에는 응답 없이 끊기고 traceback이 남았습니다. `Content-Length`와 `Transfer-Encoding`이 함께 온 요청 뒤에는 연결을 닫습니다.
- 자동 전환(`_mock.scenario`) 응답의 대기 중에 시나리오를 직접 고르면 직접 고른 것이 남습니다. 예전에는 늦게 보낸 자동 전환이 덮었습니다. 자동 전환 응답을 다 받기 전에는 그 티켓의 다른 요청이 기다리지 않습니다(예전에는 큰 응답을 읽지 않는 클라이언트가 있으면 그 티켓 전체가 소켓 타임아웃까지 기다렸습니다).
- 환경 변수 `STRICT`, `DEFAULT_TICKET`을 읽습니다. 셸에 export해 두었다면 그 값으로 동작하고, 배너에 `  default ticket: …`, `  strict: …` 줄이 붙습니다. `scripts/flutter-e2e.sh`는 `DEFAULT_TICKET`을 비우고 `STRICT`는 그대로 넘깁니다.
- `scripts/flutter-e2e.sh`의 빠진 목 검사는 `-> (없음, ` 로 시작하는 로그 줄을 찾습니다. `STRICT=1`의 404 줄(`-> (없음, 404 STRICT)`)도 잡습니다. 테스트가 실패하면 서버가 만든 오류 응답 줄(응답 파일 오류 500, `STRICT=1`의 404, 관리 endpoint 오류, 400·403·405·413 등)을 끝에 요약해 보여 줍니다. 응답 파일이 정한 상태(5xx 포함)는 넣지 않고, 요약에 나온 줄은 빠진 목 경고에서 다시 찍지 않습니다.
- 서버가 만든 오류의 로그 줄에 티켓이 붙습니다: `500 GET /attendance/today ticket=ATT-104: <목 파일>: <문제>`(시나리오를 고른 티켓은 `ticket=ATT-104 scenario=<이름>:`). 예전에는 `500 GET /attendance/today: …`였습니다. 관리 endpoint의 오류(없는 시나리오 404, 티켓 없는 시나리오 400, 405)와 `..`가 든 경로의 400도 `404 POST /_mock/scenario/clocked-out ticket=ATT-104: 시나리오 폴더가 없음: ATT-104/_scenarios/clocked-out`처럼 한 줄 남깁니다. 예전에는 로그가 없었습니다. 로그 줄을 파싱하는 스크립트가 있으면 고칩니다.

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
  티켓 폴더 이름은 대문자로 만듭니다(`ATT-101`). 서버는 헤더 값을 대문자로 바꾸고 폴더 이름과 대소문자까지 비교하므로, macOS에서도 소문자 폴더(`att-101`)는 쓰지 않고 `x-mock-warning`으로 알립니다. 시나리오 이름도 폴더 이름과 대소문자까지 같아야 합니다.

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

티켓 헤더가 비어 있으면 공통 응답만 씁니다. 헤더를 붙일 수 없는 요청(이미지, 웹뷰)까지 한 티켓으로 보내려면 서버를 `DEFAULT_TICKET=ATT-101`로 띄웁니다. 헤더가 없는 요청만 그 티켓이 됩니다.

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
| 샘플 목 검사 | `python3 -B server.py --check mocks`. 저장소의 `mocks/`가 서버 검사를 통과하는지 |
| mock_server_client | `dart pub get`, `dart analyze --fatal-infos`, `dart format` 검사, `dart test` |
| mock_server_flutter | `flutter pub get`, `flutter analyze --fatal-infos`, `dart format` 검사, `flutter test` |
| Bruno 계약 | 빈 포트로 `server.py`를 띄우고 `bruno/` 컬렉션을 같은 서버에 두 번 돌린다. 3000번 포트는 쓰지 않는다 |
| 문서 링크 | README와 `docs/` 아래 문서의 상대 링크와 앵커(`scripts/check_links.py`) |
| 셸 문법 | `scripts/*.sh`에 `bash -n` |
| shellcheck | `scripts/*.sh`에 `shellcheck -S warning` |

하나가 실패해도 나머지를 돌리고 끝에 통과·실패·건너뜀과 걸린 시간을 표로 보여 줍니다. 실패가 없으면 종료 코드 0입니다. 셸에 export된 서버 설정(`MOCK_HOST`, `MOCKS_DIR`, `TICKET_HEADER`, `SOCKET_TIMEOUT`, `MAX_BODY_BYTES`, `ADMIN_ORIGINS`, `STRICT`, `DEFAULT_TICKET`)과 `E2E_STRICT_LOG`는 맨 처음에 지우므로 결과를 바꾸지 않습니다.

미리 설치할 것:

- Python 3.8 이상. 다른 실행 파일은 `PYTHON=<경로>`로 줍니다. `PYTHON="uv run --python 3.8 python"`처럼 여러 단어 명령도 됩니다. `check.sh`가 그 명령이 가리키는 인터프리터를 찾아 모든 단계에 쓰고, 첫 줄에 경로와 버전을 찍습니다.
- Dart·Flutter SDK. PATH에 없으면 `fvm dart`·`fvm flutter`를 씁니다. `DART`, `FLUTTER`로 직접 줄 수도 있습니다.
- Bruno CLI: `npm i -g @usebruno/cli`. 설치하지 않고 `CHECK_BRU_NPX=1`로 npx에서 받아 써도 됩니다. 다른 위치의 bru는 `BRU=<경로>`로 줍니다.
- shellcheck(선택): `brew install shellcheck`.

도구가 없는 단계는 실패가 아니라 건너뜀으로 끝납니다. 표에서 건너뜀이 없는지도 봅니다. `CHECK_STRICT=1 scripts/check.sh`면 건너뛴 단계도 실패로 칩니다. 이때는 shellcheck도 깔려 있어야 합니다. 옵션과 환경 변수는 `scripts/check.sh --help`에 있습니다.

태그를 달기 전에는 이 README가 약속하는 최소 버전인 Python 3.8로도 한 번 돌립니다. [uv](https://docs.astral.sh/uv/)로 3.8을 설치해 두었으면(`uv python install 3.8`) 아래처럼 줍니다.

```bash
PYTHON="uv run --python 3.8 python" scripts/check.sh   # uv 로 3.8 을 찾아 쓴다
PYTHON="$(uv python find 3.8)" scripts/check.sh         # 3.8 실행 파일의 경로를 줘도 된다
```

`test_server.py`의 `FlutterE2EScriptTest`는 `PLATFORM=macos`로 스크립트를 부르고, `Darwin`을 찍는 가짜 `uname`을 쓰므로 OS와 상관없이 같은 길을 지납니다. macOS에서 `Linux`를 찍는 `uname`을 앞에 두고 돌려 확인했고, 실제 Linux에서는 돌려 보지 않았습니다.
