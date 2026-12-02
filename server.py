#!/usr/bin/env python3
"""의존성 없는 JSON 목 서버. Android·iOS·웹 앱의 E2E 테스트가 같이 쓴다.

요청 헤더의 티켓 번호가 응답 폴더를 고르고, endpoint 하나가 JSON 파일 하나다.

    mocks/{티켓}/_scenarios/{시나리오}/<endpoint>.<METHOD>.json    그 티켓이 시나리오를 골랐으면 가장 먼저
    mocks/{티켓}/<endpoint>.<METHOD>.json                          그다음
    mocks/common/<endpoint>.<METHOD>.json                          티켓 폴더에도 없을 때

시나리오는 티켓마다 따로 고른다: POST /_mock/scenario/{이름}, DELETE /_mock/scenario,
또는 응답 파일의 "_mock": {"scenario": "이름"} 으로 그 응답을 보낸 뒤 바꾼다.
파일은 요청마다 다시 읽으므로 JSON을 추가하거나 고쳐도 재시작할 필요가 없다.
Python 3.8 이상, 표준 라이브러리만 쓴다.
"""
import json
import mimetypes
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit

COMMON = "common"
ENVELOPE_FILE = "_envelope.json"
SCENARIOS_DIR = "_scenarios"
METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]
TICKET_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*-[0-9]+$")
SCENARIO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
PARAM_RE = re.compile(r"^\{[A-Za-z0-9_]+\}$")
ROUTE_FILE_RE = re.compile(r"^(.+)\.([A-Za-z]+)\.json$", re.IGNORECASE)
PH = r"\{\{\s*([a-z]+)\.([^}\s]+)\s*\}\}"
PH_WHOLE = re.compile("^" + PH + "$")
PH_ANY = re.compile(PH)
MIME = {
    ".json": "application/json", ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8", ".xml": "application/xml",
    ".csv": "text/csv; charset=utf-8", ".pdf": "application/pdf",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
    ".zip": "application/zip", ".mp4": "video/mp4",
}
DIAG_HEADERS = ["x-mock-file", "x-mock-scope", "x-mock-scenario"]
CORS = {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": ", ".join(METHODS) + ", OPTIONS",
    "access-control-allow-headers": "*",
    "access-control-expose-headers": ", ".join(DIAG_HEADERS),
    "vary": "Origin",
}
# 응답 헤더로 돌려줄 수 있는 Origin 모양: http(s)://호스트[:포트]. 호스트는 이름, IPv4, [IPv6].
# 이 모양이 아니면("null", 다른 scheme, 줄바꿈이 든 값) 돌려주지 않고 "*" 를 쓴다.
ORIGIN_RE = re.compile(r"^https?://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(:[0-9]{1,5})?$")
TOKEN_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")  # HTTP 헤더 이름에 쓸 수 있는 글자(RFC 9110 token)
HEX_RE = re.compile(rb"^[0-9A-Fa-f]+$")
DIGITS_RE = re.compile(r"^[0-9]+$")
LINE_MAX = 65536
_MISSING = object()


class MockError(Exception):
    pass


class BodyError(MockError):
    """요청 본문이 어디서 끝나는지 알 수 없다. 400 을 주고 연결을 닫는다."""


def say(msg):
    """표준 출력에 한 줄 쓴다. 기동 출력과 요청 로그가 같이 쓴다.
    표준 출력이 닫혔어도(읽는 쪽이 먼저 끝난 파이프, 닫힌 파일) 예외를 내지 않는다. 로그 때문에 요청 처리가 멈추면 안 된다.
    끊긴 파이프면 그 뒤의 출력은 /dev/null 로 보낸다. 버퍼에 남은 줄 때문에 종료할 때 오류가 나지 않게 하려는 것이다."""
    try:
        print(msg, flush=True)
    except BrokenPipeError:
        try:
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, sys.stdout.fileno())
            os.close(null)
        except (OSError, ValueError, AttributeError):
            pass
    except (OSError, ValueError):
        pass


def header_names(value):
    """쉼표로 나열한 헤더 이름 목록에서 이름 모양인 것만 소문자로, 처음 나온 순서대로 중복 없이 고른다.
    요청에서 온 값을 응답 헤더로 돌려줄 때 쓴다. 줄바꿈 같은 글자가 응답 헤더에 들어가지 않는다."""
    out = []
    for name in str(value).split(","):
        name = name.strip().lower()
        if TOKEN_RE.match(name) and name not in out:
            out.append(name)
    return out


def cors_headers(origin):
    """요청의 Origin 값에 맞춘 CORS 응답 헤더.
    브라우저는 자격 증명(쿠키, withCredentials)이 실린 요청에 "*" 를 받아 주지 않는다.
    그래서 Origin 이 있으면 그 값을 그대로 허용하고 Allow-Credentials 를 단다. 없거나 ORIGIN_RE 모양이 아니면 "*" 다.
    응답이 Origin 에 따라 달라지므로 Vary: Origin 은 Origin 이 없을 때도 단다(캐시가 "*" 응답을 다른 Origin 에 주지 않게)."""
    origin = (origin or "").strip()
    if not ORIGIN_RE.fullmatch(origin):
        return dict(CORS)
    return {**CORS, "access-control-allow-origin": origin, "access-control-allow-credentials": "true"}


def load_config(port=None, mocks_dir=None, ticket_header=None, quiet=False):
    here = os.path.dirname(os.path.abspath(__file__))
    return {
        "port": int(port if port is not None else os.environ.get("PORT", 3000)),
        "mocks_dir": os.path.realpath(mocks_dir or os.environ.get("MOCKS_DIR") or os.path.join(here, "mocks")),
        "ticket_header": (ticket_header or os.environ.get("TICKET_HEADER") or "x-jira-ticket").lower(),
        "quiet": quiet,
    }


# ---------- 값 다루기 ----------

def js_str(v):
    """JS의 String(v)처럼 문자열로 바꾼다. 조건 비교와 템플릿 치환이 Node 판과 같게 동작하도록."""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return str(v)


def get_path(obj, dotted):
    """"a.b.0.c" 같은 점 경로로 값을 꺼낸다. 없으면 _MISSING."""
    cur = obj
    for k in str(dotted).split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        elif isinstance(cur, list) and k.isdigit() and int(k) < len(cur):
            cur = cur[int(k)]
        else:
            return _MISSING
    return cur


def render(value, ctx):
    """"{{params.id}}" / "{{query.page}}" / "{{headers.x-foo}}" / "{{body.user.name}}" 치환.
    문자열 전체가 플레이스홀더면 값 그대로, 일부면 문자열로 끼워 넣는다."""
    if isinstance(value, str):
        m = PH_WHOLE.match(value)
        if m:
            v = get_path(ctx.get(m.group(1)), m.group(2))
            return value if v is _MISSING else v

        def sub(mm):
            v = get_path(ctx.get(mm.group(1)), mm.group(2))
            return mm.group(0) if v is _MISSING else js_str(v)

        return PH_ANY.sub(sub, value)
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    return value


def wrap(envelope, body):
    """공통 응답 껍데기 안의 "{{body}}" 자리에 본문을 넣는다."""
    if envelope == "{{body}}":
        return body
    if isinstance(envelope, list):
        return [wrap(v, body) for v in envelope]
    if isinstance(envelope, dict):
        return {k: wrap(v, body) for k, v in envelope.items()}
    return envelope


def partial_match(actual, expected):
    """기대값이 객체면 부분 일치(재귀), 아니면 문자열로 비교. 키는 점 경로를 허용한다."""
    if isinstance(expected, dict):
        return all(partial_match(get_path(actual, k), v) for k, v in expected.items())
    if actual is _MISSING or actual is None:
        return expected is None
    if isinstance(actual, (dict, list)):
        return actual == expected
    return js_str(actual) == js_str(expected)


# ---------- 파일 찾기 ----------

def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        raise MockError(f"JSON 파싱 실패: {path}: {e}")


def route_of(name):
    """응답 파일 이름 `<이름>.<METHOD>.json` 을 (이름, METHOD) 로 나눈다. 응답 파일이 아니면 None.
    메서드는 대소문자를 가리지 않는다: "login.post.json" → ("login", "POST")."""
    m = ROUTE_FILE_RE.match(name)
    if m and m.group(2).upper() in METHODS:
        return m.group(1), m.group(2).upper()
    return None


def match_route(base_dir, segments, method):
    """요청 경로의 응답 파일 `<endpoint>.<METHOD>.json` 을 찾는다.
    endpoint 의 마지막 세그먼트가 파일 이름이고 그 앞은 폴더다. 정확히 같은 이름을 {param} 보다 먼저 시도한다.
    세그먼트는 폴더에 실제로 있는 이름과 비교만 하고 경로에 이어 붙이지 않는다."""
    def walk(d, i, params):
        seg, last = segments[i], i == len(segments) - 1
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return None
        if i == 0:  # 스코프 바로 아래의 _scenarios 는 시나리오 폴더라서 endpoint 경로로 보지 않는다
            names = [n for n in names if n != SCENARIOS_DIR]
        if last:  # 파일 자리: 이 메서드의 응답 파일만 보고, 이름에서 ".METHOD.json" 을 뗀 부분을 세그먼트와 비교한다
            routes = [(route_of(n), n) for n in names]
            stems = [(r[0], n) for r, n in routes if r and r[1] == method]
        else:     # 폴더 자리
            stems = [(n, n) for n in names]
        exact = [(n, params) for stem, n in stems if stem == seg]
        wild = [(n, {**params, stem[1:-1]: seg}) for stem, n in stems if stem != seg and PARAM_RE.match(stem)]
        for name, matched in exact + wild:
            path = os.path.join(d, name)
            if last:
                if os.path.isfile(path):
                    return path, matched
            elif os.path.isdir(path):
                hit = walk(path, i + 1, matched)
                if hit:
                    return hit
        return None

    return walk(base_dir, 0, {}) if segments else None  # 루트 경로(/)에는 파일 이름이 될 세그먼트가 없다


def list_routes(base_dir):
    """폴더 안의 모든 "METHOD /경로" 목록. /_mock/routes 에 쓴다."""
    out = []
    for root, dirs, files in os.walk(base_dir):
        if root == base_dir:  # 시나리오 폴더는 /_mock/routes 에서 따로 센다
            dirs[:] = [d for d in dirs if d != SCENARIOS_DIR]
        rel = os.path.relpath(root, base_dir).replace(os.sep, "/")
        prefix = "" if rel == "." else "/" + rel
        for f in files:
            route = route_of(f)
            if route:
                out.append(f"{route[1]} {prefix}/{route[0]}")
    return sorted(out)


def list_scenarios(mocks_dir, ticket):
    """티켓 폴더의 `_scenarios/` 아래 시나리오 이름들. 이름 규칙(영문·숫자·-·_)에 맞는 폴더만 센다."""
    d = os.path.join(mocks_dir, ticket, SCENARIOS_DIR)
    try:
        names = os.listdir(d)
    except OSError:
        return []
    return sorted(n for n in names if SCENARIO_RE.fullmatch(n) and os.path.isdir(os.path.join(d, n)))


def scopes_of(ticket, scenario):
    """응답을 찾는 폴더 순서(mocks 기준 상대 경로): 고른 시나리오 → 티켓 → common."""
    if not ticket:
        return [COMMON]
    first = [f"{ticket}/{SCENARIOS_DIR}/{scenario}"] if scenario else []
    return first + [ticket, COMMON]


def find_envelope(mocks_dir, scopes):
    """찾는 순서대로 보다가 처음 나오는 `_envelope.json`. 본문이 어느 폴더에서 왔는지와는 상관없다."""
    for scope in scopes:
        f = os.path.join(mocks_dir, scope, ENVELOPE_FILE)
        if os.path.isfile(f):
            return read_json(f)
    return None


# ---------- 응답 고르기 ----------

def when_matches(when, req):
    if not when:
        return True
    if "query" in when and not partial_match(req["query"], when["query"]):
        return False
    if "body" in when and not partial_match(req["body"], when["body"]):
        return False
    if "headers" in when:
        for k, v in when["headers"].items():
            if not partial_match(req["headers"].get(k.lower(), _MISSING), v):
                return False
    if "contains" in when:
        items = when["contains"] if isinstance(when["contains"], list) else [when["contains"]]
        if not all(js_str(s) in req["raw_body"] for s in items):
            return False
    return True


def pick_response(spec, req, seq_key, counters, lock, is_item=False):
    """응답 정의 하나를 (meta, body) 로 푼다. 맞는 게 없으면 None.
      일반 값              → 그대로 본문
      { _mock, body }      → 메타 + 본문
      { _cases: [...] }    → when 이 맞는 첫 항목 (when 없는 항목은 기본값)
      { _sequence: [...] } → 호출 순서대로, 마지막 항목은 반복
    is_item: _cases/_sequence 의 항목이면 `body` 키만 있어도 본문으로 본다.
    파일 최상위에서는 `_mock` 이 있을 때만 그렇게 본다 (실제 응답에 body 필드가 있을 수 있어서)."""
    if not isinstance(spec, dict):
        return {}, spec
    if isinstance(spec.get("_cases"), list):
        for i, c in enumerate(spec["_cases"]):
            if isinstance(c, dict) and when_matches(c.get("when"), req):
                rest = {k: v for k, v in c.items() if k != "when"}
                return pick_response(rest, req, f"{seq_key}#case{i}", counters, lock, True)
        return None
    seq = spec.get("_sequence")
    if isinstance(seq, list) and seq:
        with lock:
            n = counters.get(seq_key, 0)
            counters[seq_key] = n + 1
        return pick_response(seq[min(n, len(seq) - 1)], req, f"{seq_key}#seq", counters, lock, True)
    if "_mock" in spec or (is_item and "body" in spec):
        return spec.get("_mock") or {}, spec.get("body", _MISSING)
    return {}, spec


def segments_of(raw_path):
    segs = [unquote(s) for s in raw_path.split("/") if s]
    for s in segs:
        if s in (".", "..") or "/" in s or "\\" in s or "\0" in s:
            raise MockError(f"허용하지 않는 경로: {raw_path}")
    return segs


def parse_body(raw, content_type):
    if not raw:
        return _MISSING
    # content-type 이 틀린 클라이언트가 있어서(curl -d 등) JSON처럼 생겼으면 먼저 JSON으로 읽는다.
    if re.match(r"^\s*[\[{]", raw):
        try:
            return json.loads(raw)
        except ValueError:
            pass
    if "application/x-www-form-urlencoded" in (content_type or ""):
        return dict(parse_qsl(raw, keep_blank_values=True))
    try:
        return json.loads(raw)
    except ValueError:
        return raw


# ---------- HTTP ----------

def make_handler(config):
    counters = {}  # _sequence 호출 횟수. 키가 "티켓|파일…" 이라서 티켓끼리 섞이지 않는다.
    scenarios = {}  # 티켓 → 지금 고른 시나리오 이름. 고르지 않은 티켓은 키가 없다.
    lock = threading.Lock()
    mocks_dir = config["mocks_dir"]

    def log(msg):
        if not config["quiet"]:
            say(msg)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "jira-mock-server"

        def log_message(self, *args):  # 기본 접근 로그는 끄고 아래 log() 로 남긴다
            pass

        def _cors(self):
            """이 요청의 Origin 에 맞춘 CORS 헤더. 응답마다 이것을 바탕으로 쓴다. _mock.headers 는 그 뒤에 합쳐져 이긴다."""
            return cors_headers(self.headers.get("origin"))

        def _send(self, status, headers, body=_MISSING):
            headers = dict(headers)
            if isinstance(body, bytes):
                payload = body
            elif body is _MISSING:
                payload = b""
            elif isinstance(body, str):
                payload = body.encode("utf-8")
                headers.setdefault("content-type", "text/plain; charset=utf-8")
            else:
                payload = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
                headers.setdefault("content-type", "application/json; charset=utf-8")
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, str(v))
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _line(self):
            line = self.rfile.readline(LINE_MAX + 1)
            if not line.endswith(b"\n"):
                raise BodyError("chunked 본문이 끝나기 전에 연결이 닫혔거나 줄이 너무 김")
            return line

        def _read(self, n):
            try:
                data = self.rfile.read(n)
            except (OverflowError, MemoryError):
                raise BodyError(f"본문이 너무 큼: {n}바이트")
            if len(data) < n:
                raise BodyError(f"본문이 선언한 길이({n}바이트)보다 짧은 채로 연결이 닫힘")
            return data

        def _read_body(self):
            """요청 본문을 끝까지 읽는다. 본문이 어디서 끝나는지 알 수 없으면 BodyError.
            같은 연결의 다음 요청이 남은 본문과 섞이지 않도록, 응답을 정하기 전에 꼭 한 번 부른다."""
            codings = [c.strip().lower() for c in (self.headers.get("transfer-encoding") or "").split(",") if c.strip()]
            if codings:
                if codings[-1] != "chunked":
                    raise BodyError(f"Transfer-Encoding 의 마지막이 chunked 가 아님: {', '.join(codings)[:60]!r}")
                chunks = []
                while True:
                    size = self._line().split(b";")[0].strip()
                    if not HEX_RE.match(size):
                        raise BodyError(f"chunk 크기가 16진수가 아님: {size[:20].decode('latin-1')!r}")
                    n = int(size, 16)
                    if n == 0:
                        break
                    chunks.append(self._read(n))
                    if self._line() not in (b"\r\n", b"\n"):
                        raise BodyError("chunk 데이터가 선언한 크기에서 끝나지 않음")
                while self._line() not in (b"\r\n", b"\n"):  # 트레일러는 빈 줄까지 읽고 버린다
                    pass
                data = b"".join(chunks)
            else:
                lengths = {v.strip() for v in self.headers.get_all("content-length") or []}
                if len(lengths) > 1:
                    raise BodyError(f"Content-Length 가 여러 개이고 값이 다름: {', '.join(sorted(lengths))[:60]!r}")
                n = lengths.pop() if lengths else "0"
                if not DIGITS_RE.match(n):
                    raise BodyError(f"Content-Length 가 0 이상의 정수가 아님: {n[:20]!r}")
                if len(n) > 18:
                    raise BodyError(f"본문이 너무 큼: Content-Length {n[:20]}…")
                data = self._read(int(n)) if int(n) > 0 else b""
            return data.decode("utf-8", errors="replace")

        def _scenario(self, method, ticket, name):
            """GET /_mock/scenario: 지금 상태, POST /_mock/scenario/{이름}: 고르기, DELETE /_mock/scenario: 기본으로."""
            if not ticket:
                return self._send(400, self._cors(), {"mockError": f"시나리오는 티켓마다 고른다: {config['ticket_header']} 헤더가 필요함"})
            available = list_scenarios(mocks_dir, ticket)
            if method == "GET" and not name:
                return self._send(200, self._cors(), {"ticket": ticket, "scenario": scenarios.get(ticket), "scenarios": available})
            if method == "POST" and name:
                if name not in available:
                    return self._send(404, self._cors(), {
                        "mockError": f"시나리오 폴더가 없음: {ticket}/{SCENARIOS_DIR}/{name}", "scenarios": available})
                with lock:
                    scenarios[ticket] = name
                log(f"scenario: {ticket} -> {name}")
                return self._send(200, self._cors(), {"ticket": ticket, "scenario": name})
            if method == "DELETE" and not name:
                with lock:
                    scenarios.pop(ticket, None)
                log(f"scenario: {ticket} -> (기본)")
                return self._send(200, self._cors(), {"ticket": ticket, "scenario": None})
            return self._send(405, self._cors(), {
                "mockError": "GET /_mock/scenario, POST /_mock/scenario/{이름}, DELETE /_mock/scenario 만 된다"})

        def _handle(self):
            method = self.command.upper()
            url = urlsplit(self.path)
            pathname = url.path or "/"
            raw_ticket = (self.headers.get(config["ticket_header"]) or "").strip()
            ticket = raw_ticket.upper()

            # 본문은 어느 분기로 가든 맨 먼저 한 번 읽는다. 읽지 않고 응답하면 남은 본문이 같은 연결의 다음 요청을 깨뜨린다.
            try:
                raw_body = self._read_body()
            except BodyError as e:
                log(f"400 {method} {pathname}: {e}")
                self.close_connection = True
                return self._send(400, {**self._cors(), "connection": "close"}, {"mockError": str(e)})

            if method == "OPTIONS":
                # CORS preflight. 브라우저가 보내겠다고 한 요청 헤더를 그대로 허용한다.
                # allow-headers 의 "*" 는 Authorization 을 포함하지 않고, 자격 증명이 실린 요청에서는 와일드카드가 아니라
                # 글자 그대로의 "*" 로 읽힌다(Fetch 표준). 그래서 요청한 이름을 돌려준다. Origin 처리는 _cors 가 한다.
                asked = header_names(self.headers.get("access-control-request-headers") or "")
                allow = ", ".join(asked) if asked else CORS["access-control-allow-headers"]
                return self._send(204, {**self._cors(), "access-control-allow-headers": allow})

            if ticket and not TICKET_RE.match(ticket):
                log(f"400 {method} {pathname} ticket={raw_ticket} (형식 오류)")
                return self._send(400, self._cors(), {"mockError": f'티켓 형식이 아님: "{raw_ticket}" (예: PROJ-123)'})

            # 관리용 endpoint
            if pathname == "/_mock/routes":
                tickets = sorted(
                    n for n in (os.listdir(mocks_dir) if os.path.isdir(mocks_dir) else [])
                    if n != COMMON and os.path.isdir(os.path.join(mocks_dir, n))
                )
                only = dict(parse_qsl(url.query)).get("ticket", "").upper()
                result = {COMMON: list_routes(os.path.join(mocks_dir, COMMON))}
                for t in tickets:
                    if not only or t == only:
                        result[t] = list_routes(os.path.join(mocks_dir, t))
                        for s in list_scenarios(mocks_dir, t):
                            scope = f"{t}/{SCENARIOS_DIR}/{s}"
                            result[scope] = list_routes(os.path.join(mocks_dir, scope))
                return self._send(200, self._cors(), result)
            if pathname == "/_mock/reset":
                with lock:
                    if ticket:  # 그 티켓의 _sequence 카운터와 시나리오만. 다른 티켓은 그대로 둔다
                        for k in [k for k in counters if k.startswith(ticket + "|")]:
                            del counters[k]
                        scenarios.pop(ticket, None)
                    else:       # 티켓 헤더가 없으면 모든 티켓
                        counters.clear()
                        scenarios.clear()
                log(f"reset: {ticket or '모든 티켓'} (_sequence 카운터, 시나리오)")
                return self._send(200, self._cors(), {"reset": True, "ticket": ticket or None})
            if pathname == "/_mock/scenario" or pathname.startswith("/_mock/scenario/"):
                return self._scenario(method, ticket, unquote(pathname[len("/_mock/scenario"):].strip("/")))

            try:
                segments = segments_of(pathname)
            except MockError as e:
                return self._send(400, self._cors(), {"mockError": str(e)})

            try:
                req = {
                    "params": {},
                    "query": dict(parse_qsl(url.query, keep_blank_values=True)),
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": parse_body(raw_body, self.headers.get("content-type")),
                    "raw_body": raw_body,
                }

                # 시나리오 → 티켓 → common 순서로, 파일이 있고 그 안의 조건까지 맞는 첫 응답을 쓴다.
                lookup_method = "GET" if method == "HEAD" else method
                active = scenarios.get(ticket) if ticket else None
                scopes = scopes_of(ticket, active)
                who = (ticket or "-") + (f" scenario={active}" if active else "")
                scenario_header = {"x-mock-scenario": active} if active else {}
                found = None
                for scope in scopes:
                    hit = match_route(os.path.join(mocks_dir, scope), segments, lookup_method)
                    if not hit:
                        continue
                    file, params = hit
                    ctx = {**req, "params": params}
                    picked = pick_response(read_json(file), ctx, f"{ticket or '-'}|{file}", counters, lock)
                    if picked is not None:
                        found = (file, scope, ctx, picked[0], picked[1])
                        break

                # 정의되지 않은 endpoint는 200 + 빈 JSON. 콘솔과 x-mock-file 헤더로만 알린다.
                if not found:
                    log(f"200 {method} {pathname} ticket={who} -> (없음, {{}})")
                    return self._send(200, {**self._cors(), "x-mock-file": "none", "x-mock-scope": "none", **scenario_header}, {})

                file, scope, ctx, meta, body = found
                status = int(meta.get("status", 200))
                rel = os.path.relpath(file, mocks_dir).replace(os.sep, "/")
                headers = {**self._cors(), "x-mock-file": rel, "x-mock-scope": scope, **scenario_header}
                switch_to = meta.get("scenario", _MISSING)  # 이 응답을 보낸 뒤 고를 시나리오. null 이면 기본으로
                if switch_to is not _MISSING and switch_to is not None and not (
                        isinstance(switch_to, str) and SCENARIO_RE.fullmatch(switch_to)):
                    raise MockError(f"_mock.scenario 는 영문·숫자·-·_ 로 된 이름이나 null 이어야 함: {switch_to!r}")

                if meta.get("file"):
                    # JSON 대신 파일을 그대로 보낸다 (PDF, 이미지 등). mocks 폴더 밖은 막는다.
                    target = os.path.realpath(os.path.join(os.path.dirname(file), meta["file"]))
                    if not target.startswith(mocks_dir + os.sep) or not os.path.isfile(target):
                        raise MockError(f"_mock.file 을 찾을 수 없거나 mocks 폴더 밖: {meta['file']}")
                    with open(target, "rb") as f:
                        body = f.read()
                    ext = os.path.splitext(target)[1].lower()
                    headers["content-type"] = MIME.get(ext) or mimetypes.guess_type(target)[0] or "application/octet-stream"
                else:
                    body = render(body, ctx) if body is not _MISSING else _MISSING
                    use_envelope = meta.get("envelope", status < 400)
                    if use_envelope and body is not _MISSING:
                        env = find_envelope(mocks_dir, scopes)
                        if env is not None:
                            body = wrap(render(env, {**ctx, "status": {"code": status}}), body)

                if meta.get("delayMs"):
                    time.sleep(float(meta["delayMs"]) / 1000)

                log(f"{status} {method} {pathname} ticket={who} -> {rel}")
                if switch_to is not _MISSING and ticket:
                    with lock:
                        if switch_to:
                            scenarios[ticket] = switch_to
                        else:
                            scenarios.pop(ticket, None)
                    missing = switch_to and switch_to not in list_scenarios(mocks_dir, ticket)
                    log(f"scenario: {ticket} -> {switch_to or '(기본)'} ({rel})"
                        + (f" 경고: {ticket}/{SCENARIOS_DIR}/{switch_to} 폴더가 없어 응답은 그대로" if missing else ""))
                extra = dict(meta.get("headers") or {})
                # _mock.headers 로 준 헤더도 브라우저 JS 가 읽을 수 있게 노출 목록에 더한다. _mock.headers 에 노출 목록을 직접 쓰면 그 값이 이긴다.
                headers["access-control-expose-headers"] = ", ".join(header_names(", ".join(DIAG_HEADERS + [str(k) for k in extra])))
                headers.update(extra)
                if status == 204:
                    body = _MISSING
                return self._send(status, headers, body)
            except Exception as e:  # noqa: BLE001 — 목 서버는 죽지 않고 원인을 응답으로 알린다
                log(f"500 {method} {pathname}: {e}")
                return self._send(500, self._cors(), {"mockError": str(e)})

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle

    return Handler


def create_server(port=None, mocks_dir=None, ticket_header=None, quiet=False, host="0.0.0.0"):
    config = load_config(port, mocks_dir, ticket_header, quiet)
    httpd = ThreadingHTTPServer((host, config["port"]), make_handler(config))
    httpd.daemon_threads = True
    return httpd, config


def main():
    httpd, config = create_server()
    port = httpd.server_address[1]
    # 첫 줄의 모양은 그대로 둔다. PORT=0 으로 띄운 쪽이 이 줄에서 포트를 읽고 파이프를 닫을 수 있다.
    say(f"mock-server: http://localhost:{port}\n"
        f"  mocks: {config['mocks_dir']}\n"
        f"  ticket header: {config['ticket_header']}\n"
        f"  routes: http://localhost:{port}/_mock/routes")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    sys.exit(main())
