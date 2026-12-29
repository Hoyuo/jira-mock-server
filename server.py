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
import errno
import ipaddress
import json
import math
import mimetypes
import os
import re
import select
import signal
import socket
import sys
import threading
import time
from contextlib import contextmanager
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
# 플레이스홀더 "{{뿌리.경로|필터|…}}". 1: 뿌리, 2: 점 경로, 3: "|" 로 시작하는 필터들(없으면 빈 문자열). 규칙은 DESIGN §6.1
PH_ANY = re.compile(r"\{\{\s*([a-z]+)\.([^}|\s]+)\s*((?:\|[^|}]*)*)\}\}")
PH_ROOTS = ("params", "query", "headers", "body", "status")  # 치환하는 뿌리. 다른 뿌리의 {{…}} 는 글자 그대로 두고 검사하지 않는다
FILTERS = ("int", "number", "bool", "string", "default")      # 필터 이름. default 만 "default:<값>" 꼴로 값을 붙인다
# "^…$" 꼴 정규식은 모두 fullmatch 로 쓴다. match 의 "$" 는 끝의 줄바꿈 하나를 받아 준다("5\n" 이 숫자 꼴이 된다).
# "^…$" 는 그대로 둔다. mock_server_client 가 같은 패턴을 글자 그대로 옮겨 쓴다(Dart 의 "$" 는 줄바꿈을 받지 않는다)
INT_RE = re.compile(r"^-?[0-9]+$")
NUMBER_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?$")
MIME = {
    ".json": "application/json", ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8", ".xml": "application/xml",
    ".csv": "text/csv; charset=utf-8", ".pdf": "application/pdf",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
    ".zip": "application/zip", ".mp4": "video/mp4",
}
DIAG_HEADERS = ["x-mock-file", "x-mock-scope", "x-mock-scenario", "x-mock-warning"]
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
SURROGATE_RE = re.compile("[\ud800-\udfff]")  # 짝이 없는 서로게이트. 짝이 맞는 것은 json 이 한 글자로 합친다
CTL_RE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")  # 헤더 값에 쓸 수 없는 제어 문자. 탭은 된다
SERVER_OWNED = ("content-length", "transfer-encoding")  # 본문의 길이와 끝은 서버가 정한다. _mock.headers 로 바꾸지 못한다
LINE_MAX = 65536
MAX_TRAILERS = 65536                 # chunked 본문 뒤 트레일러의 합(바이트) 상한. 넘으면 400(DESIGN §7.1)
MAX_COUNTERS = 10000                 # _sequence 카운터 수의 상한. 넘으면 가장 오래 쓰지 않은 것부터 잊는다(DESIGN §3.4)
MAX_DELAY_MS = 10 ** 10              # 이보다 긴 delayMs 는 이만큼(약 115일) 기다린다. time.sleep 이 받는 범위 안이다(DESIGN §6.5)
MAX_JSON_DEPTH = 200                 # 응답 파일과 요청 본문 JSON 의 배열·객체 중첩 상한. 근거는 DESIGN §5.6
DEFAULT_PORT = 3000
DEFAULT_TIMEOUT = 60.0               # SOCKET_TIMEOUT 기본값(초). 근거는 DESIGN §3.3
DEFAULT_MAX_BODY = 32 * 1024 * 1024  # MAX_BODY_BYTES 기본값. 근거는 DESIGN §3.3
WRITE_CHUNK = 64 * 1024              # 응답 본문을 이만큼씩 나눠 쓴다. 소켓 타임아웃이 조각마다 걸린다
# 로그에 그대로 쓰지 않는 글자: C0 제어 문자, DEL, 0x80~0x9F, 줄·문단 구분자, 보이지 않는 서식 문자와 양방향 제어 문자
# (U+061C, U+200B~U+200F, U+202A~U+202E, U+2060~U+2069, U+FEFF). 줄을 거꾸로 보이게 하거나 숨기지 못하게 한다
LOG_CTL_RE = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
WHEN_KEYS = ("query", "body", "headers", "params", "contains")                # when 에 쓸 수 있는 키
MOCK_KEYS = ("status", "delayMs", "headers", "envelope", "file", "scenario")   # _mock 에 쓸 수 있는 키
BODY_SLOT_RE = re.compile(r"^\{\{\s*body\s*\}\}$")  # 껍데기의 본문 자리. 문자열 전체가 이것이어야 한다
BODY_SLOT_ANY = re.compile(r"\{\{\s*body\s*\}\}")
_MISSING = object()
_SLOT = object()  # 치환하기 전에 껍데기의 본문 자리를 바꿔 두는 표시. render 가 건드리지 않는다


class MockError(Exception):
    pass


class ConfigError(Exception):
    """기동할 때의 설정이나 포트 문제. 메시지는 "<환경 변수>=<값>: <문제>" 꼴의 한 줄이다. main 이 찍고 종료 코드 2."""


class BodyError(MockError):
    """요청 본문을 다 읽을 수 없다(끝을 알 수 없음, 시간 초과, 끊김). 400 을 주고 연결을 닫는다."""
    status = 400


class BodyTooLarge(BodyError):
    """요청 본문이 MAX_BODY_BYTES 보다 크다. 읽지 않고 413 을 주고 연결을 닫는다."""
    status = 413


class HeaderError(MockError):
    """응답 헤더로 쓸 수 없는 이름이나 값. 보내기 전에 500 오류로 바꾼다."""


class FileError(MockError):
    """응답 파일이나 껍데기의 문제. 메시지는 mocks 기준 상대 경로로 시작한다: "<경로>: <문제>".
    diag 가 있으면 500 오류에 진단 헤더(x-mock-file, x-mock-scope)로 붙인다."""

    def __init__(self, rel, problem, diag=None):
        super().__init__(f"{rel}: {problem}")
        self.rel = rel
        self.diag = diag


_SAY_LOCK = threading.Lock()


def say(msg):
    """표준 출력에 한 줄 쓴다. 기동 출력과 요청 로그가 같이 쓴다.
    줄은 줄바꿈까지 한 번에 쓰고 잠금 안에서 flush 한다. print 는 본문과 줄바꿈을 따로 쓰므로, 버퍼 없이
    (PYTHONUNBUFFERED=1, scripts/flutter-e2e.sh) 파일에 받으면 여러 스레드의 줄이 한 줄로 붙을 수 있었다.
    표준 출력이 닫혔어도(읽는 쪽이 먼저 끝난 파이프, 닫힌 파일) 예외를 내지 않는다. 로그 때문에 요청 처리가 멈추면 안 된다.
    끊긴 파이프면 그 뒤의 출력은 /dev/null 로 보낸다. 버퍼에 남은 줄 때문에 종료할 때 오류가 나지 않게 하려는 것이다."""
    out = sys.stdout
    if out is None:  # 표준 출력을 닫고 띄우면(python3 server.py >&-) None 이다. print 처럼 조용히 넘어간다
        return
    try:
        with _SAY_LOCK:
            out.write(msg + "\n")
            out.flush()
    except BrokenPipeError:
        try:
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, sys.stdout.fileno())
            os.close(null)
        except (OSError, ValueError, AttributeError):
            pass
    except (OSError, ValueError):
        pass


def escape_log(msg):
    """로그 줄에 넣을 값의 제어 문자(줄바꿈, ESC 등)를 \\xNN 으로 바꾼다. 요청 값으로 가짜 로그 줄이나 터미널 제어를 만들지 못하게."""
    return LOG_CTL_RE.sub(lambda m: "\\x%02x" % ord(m.group()) if ord(m.group()) < 0x100 else "\\u%04x" % ord(m.group()), msg)


def header_names(value):
    """쉼표로 나열한 헤더 이름 목록에서 이름 모양인 것만 소문자로, 처음 나온 순서대로 중복 없이 고른다.
    요청에서 온 값을 응답 헤더로 돌려줄 때 쓴다. 줄바꿈 같은 글자가 응답 헤더에 들어가지 않는다."""
    out = []
    for name in str(value).split(","):
        name = name.strip().lower()
        if TOKEN_RE.fullmatch(name) and name not in out:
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


def default_mocks_dir(mocks_dir=None):
    """mocks 폴더: 인자 → MOCKS_DIR → server.py 옆의 mocks/. 심볼릭 링크를 푼 절대 경로."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.realpath(mocks_dir or os.environ.get("MOCKS_DIR") or os.path.join(here, "mocks"))


def _setting(value, name):
    """설정 값 하나: 인자 → 환경 변수. 앞뒤 공백을 떼고, 빈 문자열은 값이 없는 것(기본값)으로 본다."""
    if value is None:
        value = os.environ.get(name, "")
    return str(value).strip()


def is_loopback_origin(origin):
    """Origin 이 이 컴퓨터의 페이지인가: http(s)://localhost, 127.0.0.0/8, [::1] (포트는 아무것)."""
    m = ORIGIN_RE.fullmatch(origin.strip().lower())
    if not m:
        return False
    host = m.group(1)
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def load_config(port=None, mocks_dir=None, ticket_header=None, quiet=False, host=None,
                timeout=None, max_body=None, admin_origins=None, strict=None, default_ticket=None):
    """설정: 인자 → 환경 변수 → 기본값. 값이 틀리면 ConfigError("<환경 변수>=<값>: <문제>"). 포트는 열지 않는다."""
    v = _setting(port, "PORT")
    if v and not (DIGITS_RE.fullmatch(v) and len(v) <= 5 and int(v) <= 65535):
        raise ConfigError(f"PORT={v}: 0~65535 의 정수여야 함 (0 이면 빈 포트를 고른다)")
    port = int(v) if v else DEFAULT_PORT

    d = default_mocks_dir(mocks_dir)
    if not os.path.isdir(d):
        given = mocks_dir or os.environ.get("MOCKS_DIR") or ""
        raise ConfigError(f"MOCKS_DIR={given}: 목 폴더가 없음 ({d})" if given else
                          f"MOCKS_DIR=: server.py 옆의 mocks/ 가 없음 ({d}). MOCKS_DIR 로 목 폴더를 준다")

    v = _setting(ticket_header, "TICKET_HEADER") or "x-jira-ticket"
    if not TOKEN_RE.fullmatch(v):
        raise ConfigError(f"TICKET_HEADER={v}: HTTP 헤더 이름이 아님 (예: x-jira-ticket)")
    ticket_header = v.lower()

    # 이름이 HOST 가 아닌 것은 tcsh·zsh 가 HOST 에 호스트 이름을 넣어 두고, Node 개발 도구가 HOST=localhost 를 쓰기 때문이다
    v = _setting(host, "MOCK_HOST") or "0.0.0.0"
    if v.lower() == "localhost":
        v = "127.0.0.1"
    try:
        ipaddress.IPv4Address(v)
    except ValueError:
        raise ConfigError(f"MOCK_HOST={v}: IPv4 주소여야 함 (예: 0.0.0.0, 127.0.0.1, localhost)")
    host = v

    v = _setting(timeout, "SOCKET_TIMEOUT")
    try:
        t = float(v) if v else DEFAULT_TIMEOUT
    except ValueError:
        t = -1.0
    if not (math.isfinite(t) and t >= 0):
        raise ConfigError(f"SOCKET_TIMEOUT={v}: 0 이상의 초여야 함 (0 이면 타임아웃 없음)")

    mb = _setting(max_body, "MAX_BODY_BYTES")
    if mb and not (DIGITS_RE.fullmatch(mb) and len(mb) <= 18 and int(mb) > 0):
        raise ConfigError(f"MAX_BODY_BYTES={mb}: 1 이상의 정수(바이트)여야 함")

    origins = []
    raw = _setting(admin_origins, "ADMIN_ORIGINS")
    for o in (x.strip().lower() for x in raw.split(",") if x.strip()):
        if o != "*" and o != "null" and not ORIGIN_RE.fullmatch(o):
            raise ConfigError(f"ADMIN_ORIGINS={raw}: {o} 가 Origin 꼴(http(s)://호스트[:포트])도 *, null 도 아님")
        origins.append(o)

    v = _setting(strict, "STRICT")
    if v not in ("", "0", "1"):
        raise ConfigError(f"STRICT={v}: 0 이나 1 이어야 함 (1 이면 응답 파일이 없는 요청에 200 {{}} 대신 404 오류)")
    strict = v == "1"

    v = _setting(default_ticket, "DEFAULT_TICKET")
    if v and not TICKET_RE.fullmatch(v):
        raise ConfigError(f"DEFAULT_TICKET={v}: 티켓 형식이 아님 (예: PROJ-123)")
    default_ticket = v.upper() or None

    return {
        "port": port,
        "mocks_dir": d,
        "ticket_header": ticket_header,
        "quiet": quiet,
        "host": host,
        "timeout": t or None,  # 0 이면 None(타임아웃 없음)
        "max_body": int(mb) if mb else DEFAULT_MAX_BODY,
        "admin_origins": origins,
        "strict": strict,                  # 응답 파일이 없으면 404 오류(L1)
        "default_ticket": default_ticket,  # 티켓 헤더가 없는 요청의 티켓(L2). 초기화에는 쓰지 않는다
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


class Repeated(list):
    """쿼리나 form 본문에서 같은 키가 두 번 이상 온 값들(B9). 한 번만 온 키는 문자열 그대로다.
    조건 비교에서 기대값이 배열이 아니면 하나라도 같으면 일치, 배열이면 값들과 차례대로 비교한다. 치환은 마지막 값을 쓴다."""


class MultiDict(dict):
    """쿼리나 form 본문. 조건 비교에서는 한 번만 온 키의 값도 값 하나짜리 목록으로 본다(partial_match)."""


def multi_dict(pairs):
    """(키, 값) 목록을 MultiDict 로. 같은 키가 다시 나오면 값들을 Repeated 로 모은다."""
    out = MultiDict()
    for k, v in pairs:
        if k not in out:
            out[k] = v
        elif isinstance(out[k], Repeated):
            out[k].append(v)
        else:
            out[k] = Repeated([out[k], v])
    return out


def get_path(obj, dotted):
    """"a.b.0.c" 같은 점 경로로 값을 꺼낸다. 없으면 _MISSING.
    객체에서는 키 그대로를 먼저 찾는다(B9). 경로 전체가 키로 있으면 그 값이고, 없으면 점에서 나눈 앞부분 가운데
    가장 긴 것부터 키로 보고 나머지를 그 안에서 찾는다. {"page.size": 1} 과 {"page": {"size": 1}} 둘 다 "page.size" 로 찾는다.
    배열에서는 앞부분이 0 이상의 정수(ASCII 숫자)여야 인덱스다."""
    path = str(dotted)
    if isinstance(obj, dict):
        if path in obj:
            return obj[path]
        cut = path.rfind(".")
        while cut > 0:
            if path[:cut] in obj:
                v = get_path(obj[path[:cut]], path[cut + 1:])
                if v is not _MISSING:
                    return v
            cut = path.rfind(".", 0, cut)
        return _MISSING
    if isinstance(obj, list):
        head, dot, rest = path.partition(".")
        if not (DIGITS_RE.fullmatch(head) and int(head) < len(obj)):
            return _MISSING
        return get_path(obj[int(head)], rest) if dot else obj[int(head)]
    return _MISSING


def _filters(text):
    """PH_ANY 의 3번 그룹("|int|default:1")을 필터 목록 ["int", "default:1"] 로."""
    return [f.strip() for f in text.split("|")[1:]]


def placeholder_value(m, ctx):
    """플레이스홀더 하나(PH_ANY 의 match)의 값. 치환하지 않을 것이면 _MISSING(그러면 원문이 남는다).
    뿌리가 ctx 에 없으면 필터도 쓰지 않는다. headers 의 경로는 소문자로 찾는다(요청 헤더 이름은 소문자로 저장, B10).
    Repeated 는 마지막 값을 쓴다. 필터는 왼쪽부터: default:<값> 은 값이 없거나 null 이면 <값>(글자 그대로의 문자열),
    int·number·bool 은 형 변환, string 은 js_str. 값이 없으면 형 변환은 건너뛴다. 바꿀 수 없으면 MockError."""
    root, path = m.group(1), m.group(2)
    if root not in ctx:
        return _MISSING
    v = get_path(ctx[root], path.lower() if root == "headers" else path)
    if isinstance(v, Repeated):
        v = v[-1]
    for f in _filters(m.group(3)):
        name, _, arg = f.partition(":")
        if name == "default":
            if v is _MISSING or v is None:
                v = arg.strip()
        elif v is not _MISSING:
            v = _cast(name, v, m.group(0))
    return v


def _cast(name, v, ph):
    """int, number, bool, string 필터. 숫자 문자열은 INT_RE·NUMBER_RE 꼴만 받는다(공백, 1_000, nan, inf 는 안 된다).
    Python 이 바꾸지 않는 정수 문자열(4300자리 초과, ValueError)도 바꿀 수 없는 값으로 본다."""
    if name == "string":
        return js_str(v)
    text = v if isinstance(v, str) else None
    if name == "int":
        if _is_number(v) and _finite(v) and v == int(v):
            return int(v)
        if text is not None and INT_RE.fullmatch(text):
            try:
                return int(text)
            except ValueError:
                pass
    elif name == "number":
        if _is_number(v) and _finite(v):
            return v
        if text is not None and NUMBER_RE.fullmatch(text):
            try:
                n = int(text) if INT_RE.fullmatch(text) else float(text)
            except ValueError:
                n = math.inf
            if _finite(n):
                return n
    elif name == "bool":
        if isinstance(v, bool):
            return v
        if text in ("true", "1") or (_is_number(v) and v == 1):
            return True
        if text in ("false", "0") or (_is_number(v) and v == 0):
            return False
    raise MockError(f"플레이스홀더 {_show(ph)}: 값 {_show(v)} 를 {name} 로 바꿀 수 없음")


def render(value, ctx):
    """"{{params.id}}" / "{{query.page|default:1|int}}" / "{{headers.x-foo}}" / "{{body.user.name}}" 치환.
    문자열 전체가 플레이스홀더면 값 그대로(형 변환 결과면 JSON 숫자·불리언), 일부면 문자열로 끼워 넣는다."""
    if isinstance(value, str):
        m = PH_ANY.fullmatch(value)
        if m:
            v = placeholder_value(m, ctx)
            return value if v is _MISSING else v
        return render_text(value, ctx)
    if isinstance(value, list):
        return [render(v, ctx) for v in value]
    if isinstance(value, dict):
        return {k: render(v, ctx) for k, v in value.items()}
    return value


def render_text(text, ctx, check=None):
    """문자열 안의 플레이스홀더를 모두 js_str 로 바꿔 끼운 문자열. 응답 헤더 값과 _mock.file 에 쓴다(L4).
    check 를 주면 끼워 넣을 값마다 부른다(값을 거부하려면 MockError)."""
    def sub(mm):
        v = placeholder_value(mm, ctx)
        if v is _MISSING:
            return mm.group(0)
        v = js_str(v)
        if check:
            check(mm.group(0), v)
        return v

    return PH_ANY.sub(sub, text)


def mark_slots(envelope):
    """껍데기에서 값이 본문 자리("{{body}}", 중괄호 안 공백은 된다)인 곳을 표시(_SLOT)로 바꾼다.
    치환하기 전에 부른다. 그래야 요청에서 온 값이 "{{body}}" 여도 본문 자리가 되지 않는다."""
    if isinstance(envelope, str) and BODY_SLOT_RE.fullmatch(envelope):
        return _SLOT
    if isinstance(envelope, list):
        return [mark_slots(v) for v in envelope]
    if isinstance(envelope, dict):
        return {k: mark_slots(v) for k, v in envelope.items()}
    return envelope


def wrap(envelope, body):
    """mark_slots 로 표시한 자리에 본문을 넣는다."""
    if envelope is _SLOT:
        return body
    if isinstance(envelope, list):
        return [wrap(v, body) for v in envelope]
    if isinstance(envelope, dict):
        return {k: wrap(v, body) for k, v in envelope.items()}
    return envelope


def partial_match(actual, expected):
    """기대값이 객체면 부분 일치(재귀, 키는 get_path 의 점 경로). 배열이면 길이가 같고 원소마다 같은 규칙으로 일치.
    그 밖에는 문자열로 비교한다(D7). 실제 값이 Repeated 면 기대값이 배열일 때는 값들과 차례로, 아니면 하나라도 맞으면 일치(B9).
    쿼리와 form 본문(MultiDict)은 한 번만 온 키도 값 하나짜리 Repeated 로 본다. 그래서 ["a"] 는 tag=a 에 맞는다."""
    if isinstance(expected, dict):
        def value(k):
            v = get_path(actual, k)
            return Repeated([v]) if isinstance(actual, MultiDict) and isinstance(v, str) else v
        return all(partial_match(value(k), v) for k, v in expected.items())
    if isinstance(actual, Repeated) and not isinstance(expected, list):
        return any(partial_match(a, expected) for a in actual)
    if actual is _MISSING or actual is None:
        return expected is None
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) \
            and all(partial_match(a, e) for a, e in zip(actual, expected))
    if isinstance(actual, (dict, list)):
        return False
    return js_str(actual) == js_str(expected)


# ---------- 파일 찾기 ----------

def rel_path(path, mocks_dir):
    """mocks 기준 상대 경로. 구분자는 늘 "/" 다. 오류 메시지와 x-mock-file 에 쓴다."""
    return os.path.relpath(path, mocks_dir).replace(os.sep, "/")


def _no_constant(name):
    """json 의 parse_constant. Python 은 NaN, Infinity, -Infinity 를 읽어 주지만 JSON 이 아니다.
    읽어 두면 응답이 JSON 이 아닌 본문이 된다. Dart 의 jsonDecode(검사기)도 이것을 오류로 본다."""
    raise ValueError(f"{name} 는 JSON 이 아님 (NaN, Infinity 는 JSON 에 없다. 문자열이나 null 로 쓴다)")


def _finite_float(text):
    """json 의 parse_float. 1e999 처럼 double 범위 밖의 실수는 float 로 읽으면 inf 가 되고, 응답에 넣으면 JSON 이 아니다.
    정수(소수점과 지수가 없는 수)는 여기를 지나지 않으므로 아주 큰 정수는 그대로 된다(B14)."""
    v = float(text)
    if not math.isfinite(v):
        raise ValueError(f"범위 밖의 수 {text[:40]} (double 로 나타낼 수 없다. 문자열로 쓴다)")
    return v


def _parse_json(text):
    """JSON 글을 값으로. JSON 이 아니면(NaN, 범위 밖의 실수, MAX_JSON_DEPTH 를 넘는 중첩 포함) ValueError.
    중첩을 막는 것은 json 과 render 같은 재귀 함수가 RecursionError 를 내지 않게, 그리고 그 한계가 Python 버전마다
    다르지 않게 하려는 것이다. 깊이는 재귀 없이 한 겹씩 벗기며 센다."""
    too_deep = f"중첩이 너무 깊음 (배열과 객체를 {MAX_JSON_DEPTH}겹까지 쓸 수 있다)"
    try:
        value = json.loads(text, parse_constant=_no_constant, parse_float=_finite_float)
    except RecursionError:
        raise ValueError(too_deep)
    level, depth = [value], 0
    while True:
        level = [v for v in level if isinstance(v, (dict, list))]
        if not level:
            return value
        depth += 1
        if depth > MAX_JSON_DEPTH:
            raise ValueError(too_deep)
        level = [x for v in level for x in (v.values() if isinstance(v, dict) else v)]


def _replace_surrogates(value):
    """문자열과 객체의 키에 든 짝 없는 서로게이트를 U+FFFD 로. UTF-8 로 쓸 수 없어서 응답에 끼면 500 이 된다."""
    if isinstance(value, str):
        return SURROGATE_RE.sub("\ufffd", value)
    if isinstance(value, list):
        return [_replace_surrogates(v) for v in value]
    if isinstance(value, dict):
        return {_replace_surrogates(k): _replace_surrogates(v) for k, v in value.items()}
    return value


def read_json(path, mocks_dir):
    """응답 파일이나 껍데기를 읽는다. 앞에 BOM 이 붙은 UTF-8 도 읽는다(utf-8-sig).
    JSON 이 아니거나(NaN, Infinity, 범위 밖의 실수, 너무 깊은 중첩, 짝 없는 서로게이트 포함) UTF-8 이 아니면
    FileError(mocks 기준 상대 경로)."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            value = _parse_json(f.read())
        if _replace_surrogates(value) != value:
            raise ValueError('짝이 없는 서로게이트(\\ud800~\\udfff)가 있음 (UTF-8 로 쓸 수 없다. 이모지는 글자 그대로 쓴다)')
        return value
    except json.JSONDecodeError as e:
        raise FileError(rel_path(path, mocks_dir), f"JSON 파싱 실패: {e}")
    except UnicodeDecodeError:
        raise FileError(rel_path(path, mocks_dir), "UTF-8 이 아님")
    except ValueError as e:  # _parse_json, 서로게이트. JSONDecodeError, UnicodeDecodeError 도 ValueError 라서 그 뒤에 둔다
        raise FileError(rel_path(path, mocks_dir), f"JSON 파싱 실패: {e}")
    except OSError as e:  # 메시지에 절대 경로가 든 str(e) 대신 이유만 쓴다(C3)
        raise FileError(rel_path(path, mocks_dir), f"읽을 수 없음 ({e.strerror or type(e).__name__})")


def route_of(name):
    """응답 파일 이름 `<이름>.<METHOD>.json` 을 (이름, METHOD) 로 나눈다. 응답 파일이 아니면 None.
    메서드는 대소문자를 가리지 않는다: "login.post.json" → ("login", "POST")."""
    m = ROUTE_FILE_RE.fullmatch(name)
    if m and m.group(2).upper() in METHODS:
        return m.group(1), m.group(2).upper()
    return None


def match_route(base_dir, segments, methods):
    """요청 경로의 응답 파일 `<endpoint>.<METHOD>.json` 을 찾는다. methods 는 받을 METHOD 를 먼저 쓸 순서로 둔 것이다.
    endpoint 의 마지막 세그먼트가 파일 이름이고 그 앞은 폴더다. 정확히 같은 이름을 {param} 보다 먼저 시도하고,
    같은 이름끼리는 methods 의 순서를 따른다(HEAD 요청: HEAD 파일 → GET 파일).
    세그먼트는 폴더에 실제로 있는 이름과 비교만 하고 경로에 이어 붙이지 않는다."""
    def walk(d, i, params):
        seg, last = segments[i], i == len(segments) - 1
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return None
        if i == 0:  # 스코프 바로 아래의 _scenarios 는 시나리오 폴더라서 endpoint 경로로 보지 않는다
            names = [n for n in names if n != SCENARIOS_DIR]
        if last:  # 파일 자리: 받을 메서드의 응답 파일만 보고, 이름에서 ".METHOD.json" 을 뗀 부분을 세그먼트와 비교한다
            routes = [(route_of(n), n) for n in names]
            routes = sorted((r for r in routes if r[0] and r[0][1] in methods), key=lambda r: methods.index(r[0][1]))
            stems = [(r[0], n) for r, n in routes]
        else:     # 폴더 자리
            stems = [(n, n) for n in names]
        exact = [(n, params) for stem, n in stems if stem == seg]
        wild = [(n, {**params, stem[1:-1]: seg}) for stem, n in stems if stem != seg and PARAM_RE.fullmatch(stem)]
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


def ticket_folder(mocks_dir, ticket):
    """티켓 폴더가 이름 그대로 있는가와, 없으면 대소문자만 다른 폴더 이름: (있음, 다른 이름 또는 None).
    폴더 이름을 OS 에 맡기지 않고 여기서 대소문자까지 비교한다. 그래서 대소문자를 구분하지 않는 파일 시스템(macOS 기본)에서도
    Linux 와 결과가 같다(C2)."""
    try:
        names = sorted(os.listdir(mocks_dir))
    except OSError:
        return False, None
    if ticket in names and os.path.isdir(os.path.join(mocks_dir, ticket)):
        return True, None
    other = [n for n in names if n.upper() == ticket.upper() and os.path.isdir(os.path.join(mocks_dir, n))]
    return False, (other[0] if other else None)


def same_but_case(names, name):
    """names 가운데 name 과 대소문자만 다른 이름. 없으면 None. 오류와 경고의 힌트에 쓴다."""
    return next((n for n in names if n != name and n.lower() == name.lower()), None)


def list_scenarios(mocks_dir, ticket):
    """티켓 폴더의 `_scenarios/` 아래 시나리오 이름들. 이름 규칙(영문·숫자·-·_)에 맞는 폴더만 센다.
    티켓 폴더가 이름 그대로 있어야 한다(ticket_folder). 시나리오 이름도 이 목록과 대소문자까지 같아야 쓴다(C5)."""
    if not ticket_folder(mocks_dir, ticket)[0]:
        return []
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
    """찾는 순서대로 보다가 처음 나오는 `_envelope.json` 의 (상대 경로, 내용). 없으면 None.
    본문이 어느 폴더에서 왔는지와는 상관없다. 이름은 폴더 목록과 대소문자까지 비교한다(_Envelope.json 은 껍데기가 아니다)."""
    for scope in scopes:
        d = os.path.join(mocks_dir, scope)
        try:
            names = os.listdir(d)
        except OSError:
            continue
        f = os.path.join(d, ENVELOPE_FILE)
        if ENVELOPE_FILE in names and os.path.isfile(f):
            return rel_path(f, mocks_dir), read_json(f, mocks_dir)
    return None


def case_mismatch(base, rel):
    """base 폴더 기준 상대 경로 rel 의 조각마다 실제 이름과 대소문자까지 같은가. 같거나 없는 이름이면 None,
    대소문자만 다른 조각이 있으면 실제 이름. 대소문자를 가리지 않는 파일 시스템(macOS 기본)에서도 Linux 와 결과가 같게,
    파일 열기를 OS 에 맡기기 전에 본다. ".." 는 위 폴더로 간다."""
    cur = base
    for part in rel.replace(os.sep, "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            cur = os.path.dirname(cur)
            continue
        try:
            names = os.listdir(cur)
        except OSError:
            return None
        if part not in names:
            return same_but_case(names, part)
        cur = os.path.join(cur, part)
    return None


# ---------- 응답 파일 검사 (해석하기 전에) ----------

def _show(v):
    """메시지에 넣을 값. JSON 표기로, 길면 자른다."""
    text = json.dumps(v, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + "…"


def _keys(names):
    return ", ".join(_show(str(n)) for n in names)


def _at(where, key):
    return f"{where}.{key}" if where else key


def _problem(where, msg):
    return f"{where}: {msg}" if where else msg


def validate_spec(spec, check_file=None):
    """응답 정의의 형식 문제를 모두 찾아 ["<자리>: <문제>"] 로 돌려준다. 비어 있으면 문제 없음. 규칙은 DESIGN §5.6.
    구조(_structure_problems)를 본 뒤 파일 안의 모든 문자열 값에서 플레이스홀더의 필터를 본다(validate_placeholders).
    check_file 을 주면 _mock.file 값마다 불러서 돌려준 문제(없으면 None)를 더한다. --check 가 파일이 있는지 본다."""
    return _structure_problems(spec, check_file) + validate_placeholders(spec)


def validate_placeholders(value, where=""):
    """value 안의 모든 문자열 값(객체의 키는 빼고)에서 PH_ROOTS 뿌리의 플레이스홀더를 찾아 필터를 본다.
    필터는 FILTERS 의 이름이어야 하고, default 만 "default:<값>" 꼴로 값을 붙인다. 필터가 없는 플레이스홀더와
    다른 뿌리의 {{…}} 는 보지 않는다. 쓰이지 않을 자리(when 의 값 등)도 본다. 검사기(check.dart)가 같은 규칙으로 본다."""
    out = []
    if isinstance(value, str):
        for m in PH_ANY.finditer(value):
            if m.group(1) not in PH_ROOTS:
                continue
            for f in _filters(m.group(3)):
                name, colon, _ = f.partition(":")
                if name not in FILTERS:
                    problem = f"모르는 필터 {_show(f)} (쓸 수 있는 필터: int, number, bool, string, default:<값>)"
                elif name == "default" and not colon:
                    problem = 'default 는 "default:<값>" 꼴로 쓴다'
                elif name != "default" and colon:
                    problem = f"{name} 필터에는 값을 붙이지 않는다: {_show(f)}"
                else:
                    continue
                out.append(_problem(where, f"플레이스홀더 {_show(m.group(0))}: {problem}"))
    elif isinstance(value, list):
        for i, x in enumerate(value):
            out += validate_placeholders(x, f"{where}[{i}]")
    elif isinstance(value, dict):
        for k, x in value.items():
            out += validate_placeholders(x, _at(where, k))
    return out


def _structure_problems(spec, check_file=None, where="", item=False):
    """pick_response 가 해석하는 자리(최상위, _cases·_sequence 항목)만 보고 본문 안은 보지 않는다. 규칙은 DESIGN §5.4.
      - _cases, _sequence 는 항목이 하나 이상인 배열이고, 같은 객체에 다른 키를 둘 수 없다(_cases 항목의 when 은 된다).
      - _mock 이 있는 객체(항목이면 body 만 있어도)는 _mock, body 말고 다른 키를 둘 수 없다. 본문은 body 에만 넣는다.
      - _cases 항목은 객체이고 when 은 WHEN_KEYS 만 쓰는 객체다. _mock 은 MOCK_KEYS 만 쓰고 값의 타입과 범위가 맞아야 한다."""
    out = []
    if not isinstance(spec, dict):
        return out
    reserved = [k for k in ("_cases", "_sequence") if k in spec]
    if reserved:
        key = reserved[0]
        others = [k for k in spec if k != key]
        if others:
            out.append(_problem(where, f"{key} 와 같은 객체에 둘 수 없는 키: {_keys(others)}"))
        entries, at = spec[key], _at(where, key)
        if not isinstance(entries, list) or not entries:
            out.append(_problem(at, f"항목이 하나 이상인 배열이어야 함: {_show(entries)}"))
            return out
        for i, entry in enumerate(entries):
            eat = f"{at}[{i}]"
            if key == "_cases":
                if not isinstance(entry, dict):
                    out.append(_problem(eat, f'_cases 항목은 객체여야 함({{"when": …, "body": …}}): {_show(entry)}'))
                    continue
                if "when" in entry:
                    out += validate_when(entry["when"], eat + ".when")
                entry = {k: v for k, v in entry.items() if k != "when"}
            out += _structure_problems(entry, check_file, eat, True)
        return out
    if "_mock" in spec or (item and "body" in spec):
        others = [k for k in spec if k not in ("_mock", "body")]
        if others:
            hint = " (when 은 _cases 항목에만 쓴다)" if "when" in others else ""
            out.append(_problem(where, f'_mock·body 와 같은 객체에 둘 수 없는 키: {_keys(others)}. '
                                       f'응답 본문은 "body" 안에 넣는다{hint}'))
        if "_mock" in spec:
            out += validate_meta(spec["_mock"], _at(where, "_mock"), "body" in spec, check_file)
    return out


def validate_when(when, where):
    if not isinstance(when, dict):
        return [_problem(where, f"객체여야 함(쓸 수 있는 키: {', '.join(WHEN_KEYS)}): {_show(when)}")]
    out = []
    unknown = [k for k in when if k not in WHEN_KEYS]
    if unknown:
        out.append(_problem(where, f"모르는 키 {_keys(unknown)} (쓸 수 있는 키: {', '.join(WHEN_KEYS)})"))
    for key in ("query", "headers", "params"):
        if key in when and not isinstance(when[key], dict):
            out.append(_problem(_at(where, key), f"객체여야 함: {_show(when[key])}"))
    if "contains" in when:
        c = when["contains"]
        if not (isinstance(c, str) or (isinstance(c, list) and c and all(isinstance(x, str) for x in c))):
            out.append(_problem(_at(where, "contains"), f"문자열이나 문자열 배열이어야 함: {_show(c)}"))
    return out


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _finite(v):
    """수가 유한한가. 정수는 늘 유한하다. math.isfinite 는 float 로 바꿀 수 없는 큰 정수(10**400)에서 OverflowError 를 낸다."""
    return isinstance(v, int) or math.isfinite(v)


def _header_value_problem(v):
    """응답 헤더 값 하나로 쓸 수 없으면 그 이유. build_headers 와 같은 검사를 응답 파일에서 미리 한다."""
    if not (isinstance(v, str) or _is_number(v)):
        return f"값은 문자열이나 숫자(여러 줄이면 그 배열)여야 함: {_show(v)}"
    v = str(v)
    if CTL_RE.search(v):
        return f"값에 줄바꿈이나 제어 문자가 있음: {_show(v)}"
    try:
        v.encode("latin-1")
    except UnicodeEncodeError:
        return f"값을 latin-1 로 쓸 수 없음(한글 등): {_show(v)}"
    return None


def validate_meta(meta, where, has_body, check_file=None):
    """_mock 의 키, 타입, 범위."""
    if not isinstance(meta, dict):
        return [_problem(where, f"객체여야 함: {_show(meta)}")]
    out = []
    unknown = [k for k in meta if k not in MOCK_KEYS]
    if unknown:
        out.append(_problem(where, f"모르는 키 {_keys(unknown)} (쓸 수 있는 키: {', '.join(MOCK_KEYS)})"))
    if "status" in meta:
        v = meta["status"]
        # 1xx 는 최종 응답이 아니다. 보내면 클라이언트가 그 뒤의 응답을 기다리다 멈춘다(curl, http.client)
        if not (isinstance(v, int) and not isinstance(v, bool) and 200 <= v <= 599):
            out.append(_problem(_at(where, "status"), f"200~599 의 정수여야 함: {_show(v)}"))
    if "delayMs" in meta:
        v = meta["delayMs"]
        if not (_is_number(v) and _finite(v) and v >= 0):
            out.append(_problem(_at(where, "delayMs"), f"0 이상의 수(밀리초)여야 함: {_show(v)}"))
    if "envelope" in meta and not isinstance(meta["envelope"], bool):
        out.append(_problem(_at(where, "envelope"), f"true 나 false 여야 함: {_show(meta['envelope'])}"))
    if "headers" in meta:
        headers, at = meta["headers"], _at(where, "headers")
        if not isinstance(headers, dict):
            out.append(_problem(at, f'객체여야 함({{"이름": "값"}}): {_show(headers)}'))
        else:
            for name, value in headers.items():
                if not TOKEN_RE.fullmatch(name):
                    out.append(_problem(at, f"헤더 이름으로 쓸 수 없음: {_show(name)}"))
                    continue
                values = value if isinstance(value, list) and value else [value]
                for p in filter(None, (_header_value_problem(x) for x in values)):
                    out.append(_problem(_at(at, name), p))
                    break
    if "file" in meta:
        v, at = meta["file"], _at(where, "file")
        if not (isinstance(v, str) and v):
            out.append(_problem(at, f"응답 파일 기준 상대 경로(문자열)여야 함: {_show(v)}"))
        else:
            if has_body:
                out.append(_problem(at, "body 와 같이 쓸 수 없음(파일을 보내면 body 는 쓰지 않는다)"))
            # 치환할 경로는 요청 때만 안다. 치환하지 않는 뿌리의 {{…}} 는 글자 그대로의 경로라 지금 본다
            substituted = any(m.group(1) in PH_ROOTS for m in PH_ANY.finditer(v))
            p = check_file(v) if check_file and not substituted else None
            if p:
                out.append(_problem(at, p))
    if "scenario" in meta:
        v = meta["scenario"]
        if v is not None and not (isinstance(v, str) and SCENARIO_RE.fullmatch(v)):
            out.append(_problem(_at(where, "scenario"), f"영문·숫자·-·_ 로 된 이름이나 null 이어야 함: {_show(v)}"))
    return out


def validate_envelope(env):
    """껍데기의 형식 문제. 본문 자리("{{body}}")가 적어도 하나 있어야 하고, 자리는 문자열 전체여야 한다."""
    out, slots = [], []

    def walk(v, where):
        if isinstance(v, str):
            if BODY_SLOT_RE.fullmatch(v):
                slots.append(where)
            elif BODY_SLOT_ANY.search(v):
                out.append(_problem(where, f'본문 자리 "{{{{body}}}}" 는 문자열 전체여야 함(다른 글자와 섞을 수 없음): {_show(v)}'))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{where}[{i}]")
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, _at(where, k))

    walk(env, "")
    if not slots and not out:
        out.append('본문 자리 "{{body}}" 가 없음. 응답 본문이 들어갈 자리에 "{{body}}" 를 둔다(껍데기가 필요 없으면 파일을 지운다)')
    return out + validate_placeholders(env)


# ---------- 응답 고르기 ----------

def when_matches(when, req):
    if not when:
        return True
    if "query" in when and not partial_match(req["query"], when["query"]):
        return False
    if "body" in when and not partial_match(req["body"], when["body"]):
        return False
    if "params" in when and not partial_match(req["params"], when["params"]):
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


def pick_response(spec, req, seq_key, counters, pending, is_item=False):
    """응답 정의 하나를 (meta, body) 로 푼다. 맞는 게 없으면 None.
      일반 값              → 그대로 본문
      { _mock, body }      → 메타 + 본문
      { _cases: [...] }    → when 이 맞는 첫 항목 (when 없는 항목은 기본값)
      { _sequence: [...] } → 호출 순서대로, 마지막 항목은 반복
    is_item: _cases/_sequence 의 항목이면 `body` 키만 있어도 본문으로 본다.
    파일 최상위에서는 `_mock` 이 있을 때만 그렇게 본다 (실제 응답에 body 필드가 있을 수 있어서).
    spec 은 validate_spec 을 통과한 것이어야 한다. 형식은 다시 보지 않는다.
    _cases 항목의 when 이 맞아도 그 안쪽이 불일치면 다음 항목을 본다(B7).
    _sequence 카운터는 counters 에서 읽기만 하고, 올린 값은 pending 에 모은다. 반영은 응답을 보낸 뒤에 한다(A9 규칙).
    올린 값은 그 항목이 응답으로 정해졌을 때만 pending 에 남는다. 버린 _cases 항목 안에서 올린 값은 버린다.
    seq_key 는 튜플이다. 안으로 내려갈 때마다 ("case", 항목 번호)나 ("seq", 항목 번호)를 붙인다(B8)."""
    if not isinstance(spec, dict):
        return {}, spec
    if "_cases" in spec:
        for i, c in enumerate(spec["_cases"]):
            if when_matches(c.get("when"), req):
                rest = {k: v for k, v in c.items() if k != "when"}
                trial = dict(pending)
                picked = pick_response(rest, req, seq_key + (("case", i),), counters, trial, True)
                if picked is not None:
                    pending.update(trial)
                    return picked
        return None
    if "_sequence" in spec:
        seq = spec["_sequence"]
        n = pending.get(seq_key, counters.get(seq_key, 0))
        i = min(n, len(seq) - 1)
        trial = dict(pending)
        trial[seq_key] = n + 1
        picked = pick_response(seq[i], req, seq_key + (("seq", i),), counters, trial, True)
        if picked is not None:
            pending.update(trial)
        return picked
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
            # NaN 이나 범위 밖의 실수(1e999)가 든 본문은 JSON 으로 보지 않는다(응답에 끼면 JSON 이 아니게 된다).
            # 너무 깊은 본문도 그렇다. 짝 없는 서로게이트는 깨진 UTF-8 바이트처럼 대체 문자로 바꾸고 나머지는 그대로 쓴다
            return _replace_surrogates(_parse_json(raw))
        except ValueError:
            pass
    if "application/x-www-form-urlencoded" in (content_type or ""):
        return multi_dict(parse_qsl(raw, keep_blank_values=True))  # 반복 키는 쿼리와 같이 Repeated
    try:
        return _replace_surrogates(_parse_json(raw))
    except ValueError:
        return raw


# ---------- 응답 만들기 (소켓을 모른다) ----------

def has_body(status):
    """이 상태 코드의 응답에 본문을 둘 수 있는가. 1xx, 204, 205, 304 는 본문이 없다(RFC 9110)."""
    return status >= 200 and status not in (204, 205, 304)


def build_headers(layers, length, defaults=None):
    """응답 헤더를 한 곳에서 조립해 [(이름, 값)] 줄 목록으로 돌려준다. 쓸 수 없는 헤더가 있으면 HeaderError.
    1. 이름을 소문자로 통일한다. 같은 이름은 뒤 층의 값이 앞 층의 값을 덮어쓴다(A3). defaults 는 어느 층에도 없을 때만 쓴다.
    2. content-length, transfer-encoding 은 층에서 빼고, length 가 None 이 아니면 content-length 를 끝에 단다.
    3. 값이 배열이면 값마다 한 줄씩 쓴다(A7). 그 밖의 값은 str() 로 바꾼다.
    4. 이름은 token 이어야 하고, 값은 제어 문자(줄바꿈 등)가 없고 latin-1 로 쓸 수 있어야 한다(A2).
    send_header 가 latin-1 로 쓰므로, 여기를 통과한 줄은 쓰다가 예외가 나지 않는다."""
    merged = {}
    for layer in layers:
        for name, value in layer.items():
            merged[str(name).lower()] = value
    for name, value in (defaults or {}).items():
        merged.setdefault(name, value)
    for name in SERVER_OWNED:
        merged.pop(name, None)
    lines = []
    for name, value in merged.items():
        if not TOKEN_RE.fullmatch(name):
            raise HeaderError(f"응답 헤더 이름으로 쓸 수 없음: {name!r}")
        for v in (value if isinstance(value, list) else [value]):
            v = str(v)
            if CTL_RE.search(v):
                raise HeaderError(f"응답 헤더 {name} 의 값에 줄바꿈이나 제어 문자가 있음: {v!r}")
            try:
                v.encode("latin-1")
            except UnicodeEncodeError:
                raise HeaderError(f"응답 헤더 {name} 의 값을 latin-1 로 쓸 수 없음(파일·폴더 이름은 ASCII 로): {v!r}")
            lines.append((name, v))
    if length is not None:
        lines.append(("content-length", str(length)))
    return lines


class Changes:
    """응답을 보낸 뒤에 반영할 상태 변경(A9 규칙, DESIGN §3.4).
    counters: 올린 _sequence 카운터 {키: 새 값}. scenario: 자동 전환할 이름, None 이면 해제, _MISSING 이면 그대로.
    epoch: 응답을 정할 때의 초기화·고르기 횟수(State.snapshot 의 첫 값) (모든 티켓 초기화 횟수, 그 티켓 초기화 횟수, 그 티켓 직접 고르기 횟수).
    반영할 때 초기화 횟수가 달라졌으면 아무것도, 직접 고르기 횟수만 달라졌으면 자동 전환만 반영하지 않는다."""

    def __init__(self, ticket, counters, scenario, epoch):
        self.ticket = ticket
        self.counters = counters
        self.scenario = scenario
        self.epoch = epoch


class Reply:
    """정해진 응답 하나. 상태 코드, 헤더 줄 [(이름, 값)], 보낼 본문 바이트와 그 밖에 보낼 때 쓰는 값.
    Server, Date 헤더는 헤더 줄에 없으면 보낼 때 단다(Handler._write)."""

    def __init__(self, status, headers, payload):
        self.status = status
        self.headers = headers
        self.payload = payload       # 보낼 바이트. HEAD 나 본문 없는 상태 코드면 b""
        self.log = None              # 보내기 전에 남길 줄
        self.delay = 0.0             # 보내기 전에 기다릴 초(_mock.delayMs)
        self.changes = None          # Changes. 상태를 바꾸지 않는 응답이면 None
        self.lock_key = None         # 고르기~전송~반영을 직렬화할 키 "<티켓 또는 ->|<응답 파일>". changes 가 있을 때만
        self.switch_log = None       # 자동 전환을 반영한 뒤 남길 줄


def make_reply(method, status, layers, body=_MISSING):
    """상태 코드, 헤더 층(뒤가 이긴다), 본문으로 보낼 응답을 만든다. 헤더를 쓸 수 없으면 HeaderError.
    본문이 bytes 면 그대로, 문자열이면 UTF-8, 없으면 0바이트, 그 밖에는 2칸 들여쓴 JSON 이다.
    1xx, 204, 205, 304 는 본문을 빼고, 그 가운데 205 만 content-length: 0 을 단다(204, 304, 1xx 는 길이를 달지 않는다).
    HEAD 는 content-length 만 달고 본문을 보내지 않는다."""
    defaults = {}
    if not has_body(status):
        body = _MISSING
    if isinstance(body, bytes):
        payload = body
    elif body is _MISSING:
        payload = b""
    elif isinstance(body, str):
        payload = body.encode("utf-8")
        defaults["content-type"] = "text/plain; charset=utf-8"
    else:
        payload = json.dumps(body, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")  # NaN 이 있으면 ValueError(500)
        defaults["content-type"] = "application/json; charset=utf-8"
    length = len(payload) if has_body(status) else (0 if status == 205 else None)
    headers = build_headers(layers, length, defaults)
    return Reply(status, headers, b"" if method == "HEAD" else payload)


class Request:
    """응답을 정하는 데 쓰는 요청 정보. 소켓에서 읽는 일은 Handler 가 하고, 아래 함수들은 이것만 본다.
    headers 는 get 과 items 가 있는 것(http.server 의 메시지)이다. raw_body 는 본문을 다 읽은 뒤에 채운다."""

    def __init__(self, method, target, headers, ticket_header, raw_body="", default_ticket=None):
        url = urlsplit(target)
        self.method = method.upper()
        self.pathname = url.path or "/"
        self.query = url.query
        self.headers = headers
        self.raw_body = raw_body
        self.raw_ticket = (headers.get(ticket_header) or "").strip()
        self.header_ticket = self.raw_ticket.upper()  # 헤더로 온 티켓. 초기화는 이것만 본다
        self.ticket = self.header_ticket or default_ticket or ""  # 헤더가 없으면 DEFAULT_TICKET(L2)
        self.cors = cors_headers(headers.get("origin"))  # 응답마다 이것을 바탕으로 쓴다. _mock.headers 는 그 뒤에 합쳐져 이긴다


def error_reply(req, status, message, extra=None):
    """오류 응답 {"mockError": 메시지}. 헤더는 CORS 와 extra 뿐이라 쓸 수 없는 값이 들어가지 않는다."""
    return make_reply(req.method, status, [req.cors, extra or {}], {"mockError": message})


def admin_error(req, status, message, extra=None, body=None):
    """관리 endpoint 의 오류 응답과 로그 줄 "<상태> <METHOD> <경로> ticket=<티켓>: <메시지>".
    테스트가 실패했을 때 scripts/flutter-e2e.sh 가 요약에 보여 준다(시나리오 이름 오타가 흔한 원인이다)."""
    reply = make_reply(req.method, status, [req.cors, extra or {}], body or {"mockError": message})
    reply.log = f"{status} {req.method} {req.pathname} ticket={req.ticket or '-'}: {message}"
    return reply


class State:
    """요청 사이에 남는 상태: _sequence 카운터와 티켓마다 고른 시나리오(DESIGN §3.4).
    lock 은 두 dict 와 초기화 횟수를 바꿀 때 잡는다. hold() 는 키마다의 잠금이다.
      ("file", "<티켓 또는 ->|<응답 파일>"): 상태를 바꾸는 응답의 고르기~대기~전송~반영을 직렬화한다.
      ("gate", <티켓>): 자동 전환을 보내고 반영할 때까지 닫아 두는 문. 그 티켓의 시나리오를 읽거나 직접 고르는 쪽은 이 문을 지난다.
    잠그는 순서는 늘 file → gate → lock 이다. gate 를 잡은 채 file 을 잡지 않으므로 서로 기다리다 멈추지 않는다."""

    def __init__(self):
        self.counters = {}       # _sequence 호출 횟수. 키는 (티켓, 파일, 판, 항목 경로…) 튜플이라 티켓끼리 섞이지 않는다. 쓴 순서대로 둔다
        self.scenarios = {}      # 티켓 → 지금 고른 시나리오 이름. 고르지 않은 티켓은 키가 없다
        self.lock = threading.Lock()
        self._locks = {}         # hold 키 → [Lock, 쓰는 요청 수]. 쓰는 요청이 없으면 지운다
        self._epoch = 0          # 티켓 헤더 없는 초기화 횟수
        self._ticket_epochs = {}  # 티켓 → 그 티켓만 초기화한 횟수
        self._selects = {}       # 티켓 → 그 티켓의 시나리오를 직접 고르거나 해제한 횟수

    @contextmanager
    def hold(self, key):
        with self.lock:
            entry = self._locks.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        entry[0].acquire()  # self.lock 밖에서 기다린다
        try:
            yield
        finally:
            with self.lock:
                entry[0].release()
                entry[1] -= 1
                if entry[1] == 0:
                    del self._locks[key]

    def scenario(self, ticket):
        """그 티켓이 고른 시나리오. 자동 전환을 보내는 중이면 반영될 때까지 기다린다."""
        return self.snapshot(ticket)[1]

    def snapshot(self, ticket):
        """(epoch 값, 고른 시나리오)를 한 번에 읽는다. 자동 전환을 보내는 중이면 반영될 때까지 기다린다.
        둘을 같은 잠금 안에서 읽어야, 읽는 사이에 직접 고른 시나리오를 응답이 보고도 그 응답의 자동 전환을 버리거나
        보지 못하고도 덮는 일이 없다. 카운터는 이것을 부른 뒤에 읽는다(초기화 횟수가 카운터보다 먼저다)."""
        with self.hold(("gate", ticket)) if ticket else _no_lock(), self.lock:
            return ((self._epoch, self._ticket_epochs.get(ticket, 0), self._selects.get(ticket, 0)),
                    self.scenarios.get(ticket) if ticket else None)

    def select(self, ticket, name):
        """직접 고르기(이름) 또는 해제(None). 자동 전환을 보내는 중이면 그 반영이 끝난 뒤에 바꾼다.
        자동 전환 응답을 받은 테스트가 곧바로 고른 시나리오가 늦게 반영된 자동 전환에 덮이지 않게 하려는 것이다.
        고른 횟수를 올려서, 이미 정했지만 아직 보내지 않은 자동 전환 응답(대기 중 등)도 반영할 때 시나리오를 덮지 않게 한다."""
        with self.hold(("gate", ticket)), self.lock:
            self._selects[ticket] = self._selects.get(ticket, 0) + 1
            if name:
                self.scenarios[ticket] = name
            else:
                self.scenarios.pop(ticket, None)

    def reset(self, ticket):
        """초기화. 티켓이 있으면 그 티켓의 카운터와 시나리오만, 없으면 모두."""
        with self.lock:
            if ticket:
                for k in [k for k in self.counters if k[0] == ticket]:
                    del self.counters[k]
                self.scenarios.pop(ticket, None)
                self._ticket_epochs[ticket] = self._ticket_epochs.get(ticket, 0) + 1
            else:
                self.counters.clear()
                self.scenarios.clear()
                self._epoch += 1

    def apply(self, changes):
        """보낸 응답의 상태 변경을 반영한다. 응답을 정한 뒤에 초기화가 있었으면 반영하지 않고 False.
        응답을 정한 뒤에 그 티켓의 시나리오를 직접 골랐으면 카운터만 반영하고 자동 전환은 버린다(이때 "selected").
        카운터: 같은 (티켓, 파일)의 다른 판(고치기 전 파일) 카운터를 지우고, 새 값은 맨 뒤로 옮긴다.
        MAX_COUNTERS 를 넘으면 가장 오래 쓰지 않은(맨 앞) 카운터부터 지운다(B8)."""
        with self.lock:
            now = self._epoch, self._ticket_epochs.get(changes.ticket, 0), self._selects.get(changes.ticket, 0)
            if now[:2] != changes.epoch[:2]:
                return False
            for key, n in changes.counters.items():
                for k in [k for k in self.counters if k[:2] == key[:2] and k[2] != key[2]]:
                    del self.counters[k]
                self.counters.pop(key, None)
                self.counters[key] = n
            while len(self.counters) > MAX_COUNTERS:
                del self.counters[next(iter(self.counters))]
            if changes.scenario is not _MISSING and changes.ticket:
                if now[2] != changes.epoch[2]:
                    return "selected"
                if changes.scenario:
                    self.scenarios[changes.ticket] = changes.scenario
                else:
                    self.scenarios.pop(changes.ticket, None)
            return True


def route(config, state, req):
    """응답 파일을 보기 전에 정해지는 응답: preflight, 티켓 형식 오류, 관리 endpoint. 응답 파일로 정할 요청이면 None.
    관리 endpoint 는 여기서 상태를 바로 바꾼다(초기화, 직접 고르기). 그 응답이 전송되지 않아도 되돌리지 않는다."""
    mocks_dir, method, pathname, ticket = config["mocks_dir"], req.method, req.pathname, req.ticket
    if method == "OPTIONS":
        # CORS preflight. 브라우저가 보내겠다고 한 요청 헤더를 그대로 허용한다.
        # allow-headers 의 "*" 는 Authorization 을 포함하지 않고, 자격 증명이 실린 요청에서는 와일드카드가 아니라
        # 글자 그대로의 "*" 로 읽힌다(Fetch 표준). 그래서 요청한 이름을 돌려준다. Origin 처리는 cors_headers 가 한다.
        asked = header_names(req.headers.get("access-control-request-headers") or "")
        allow = ", ".join(asked) if asked else CORS["access-control-allow-headers"]
        return make_reply(method, 204, [req.cors, {"access-control-allow-headers": allow}])

    if ticket and not TICKET_RE.fullmatch(ticket):
        reply = error_reply(req, 400, f'티켓 형식이 아님: "{req.raw_ticket}" (예: PROJ-123)')
        reply.log = f"400 {method} {pathname} ticket={req.raw_ticket} (형식 오류)"
        return reply

    admin = pathname in ("/_mock/routes", "/_mock/reset") or pathname == "/_mock/scenario" \
        or pathname.startswith("/_mock/scenario/")
    origin = req.headers.get("origin")
    if admin and origin is not None and not admin_origin_allowed(origin, config["admin_origins"]):
        # 브라우저는 다른 origin 의 페이지가 보내는 요청에 Origin 을 단다. 상태를 바꾸기 전에 막는다(C4, DESIGN §9).
        reply = error_reply(req, 403, f"관리 endpoint 는 Origin 이 없는 요청이나 이 컴퓨터(localhost, 127.0.0.1, [::1])의 "
                                      f"페이지에서만 부를 수 있음: Origin {_show(origin)}. 다른 페이지에서 부르려면 서버를 "
                                      f"ADMIN_ORIGINS=<Origin> 으로 띄운다(쉼표로 여럿, * 는 모두)")
        reply.log = f"403 {method} {pathname}: 허용하지 않은 Origin {origin} (ADMIN_ORIGINS)"
        return reply
    host = req.headers.get("host")
    if admin and not admin_host_allowed(host, config["admin_origins"]):
        # DNS rebinding 을 막는다. 공격 페이지가 자기 이름을 이 컴퓨터의 IP 로 바꾸면 그 페이지의 GET 에는 Origin 이 없지만
        # Host 는 그 이름이다. 기기·브라우저·Bruno 는 IP 나 localhost 로 부른다(DESIGN §9).
        reply = error_reply(req, 403, f"관리 endpoint 는 Host 가 IP 주소나 localhost 인 요청에서만 부를 수 있음: "
                                      f"Host {_show(host)}. 이 이름으로 부르려면 서버를 ADMIN_ORIGINS=http://<이 이름>:<포트> 로 "
                                      f"띄운다(쉼표로 여럿, * 는 모두. DNS rebinding 을 막으려는 검사)")
        reply.log = f"403 {method} {pathname}: 허용하지 않은 Host {host} (ADMIN_ORIGINS)"
        return reply

    if pathname == "/_mock/routes":
        tickets = sorted(
            n for n in (os.listdir(mocks_dir) if os.path.isdir(mocks_dir) else [])
            if n != COMMON and os.path.isdir(os.path.join(mocks_dir, n))
        )
        only = dict(parse_qsl(req.query)).get("ticket", "").upper()
        result = {COMMON: list_routes(os.path.join(mocks_dir, COMMON))}
        for t in tickets:
            if not only or t == only:
                result[t] = list_routes(os.path.join(mocks_dir, t))
                for s in list_scenarios(mocks_dir, t):
                    scope = f"{t}/{SCENARIOS_DIR}/{s}"
                    result[scope] = list_routes(os.path.join(mocks_dir, scope))
        return make_reply(method, 200, [req.cors], result)
    if pathname == "/_mock/reset":
        if method != "POST":  # GET 이면 <img> 나 링크 하나로도 초기화된다(C4)
            return admin_error(req, 405, "초기화는 POST /_mock/reset 으로만 된다", {"allow": "POST"})
        # 티켓 헤더가 있으면 그 티켓의 _sequence 카운터와 시나리오만. 없으면 모든 티켓(DEFAULT_TICKET 이 있어도)
        state.reset(req.header_ticket)
        reply = make_reply(method, 200, [req.cors], {"reset": True, "ticket": req.header_ticket or None})
        reply.log = f"reset: {req.header_ticket or '모든 티켓'} (_sequence 카운터, 시나리오)"
        return reply
    if pathname == "/_mock/scenario" or pathname.startswith("/_mock/scenario/"):
        return scenario_admin(config, state, req, unquote(pathname[len("/_mock/scenario"):].strip("/")))
    return None


def host_name(host):
    """Host 헤더 값의 호스트 이름: 소문자로, 포트와 IPv6 의 [] 와 끝의 점을 뗀다. "[::1]:3000" → "::1"."""
    h = host.strip().lower()
    h = h[1:].split("]", 1)[0] if h.startswith("[") else h.split(":", 1)[0]
    return h.rstrip(".")


def admin_host_allowed(host, allowed):
    """관리 endpoint 를 받을 Host 인가: 없거나(HTTP/1.0), IP 주소, localhost, ADMIN_ORIGINS 에 든 Origin 의 호스트 이름(* 는 모두)."""
    if not host or not host.strip() or "*" in allowed:
        return True
    name = host_name(host)
    if name == "localhost":
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return any(name == host_name(m.group(1)) for m in (ORIGIN_RE.fullmatch(o) for o in allowed) if m)


def admin_origin_allowed(origin, allowed):
    """관리 endpoint 를 부른 페이지의 Origin 을 받아 줄까: 이 컴퓨터의 페이지이거나 ADMIN_ORIGINS 에 있으면(* 는 모두)."""
    o = origin.strip().lower()
    return "*" in allowed or o in allowed or is_loopback_origin(o)


def scenario_admin(config, state, req, name):
    """GET /_mock/scenario: 지금 상태, POST /_mock/scenario/{이름}: 고르기, DELETE /_mock/scenario: 기본으로."""
    method, ticket = req.method, req.ticket
    if not ticket:
        return admin_error(req, 400, f"시나리오는 티켓마다 고른다: {config['ticket_header']} 헤더가 필요함")
    available = list_scenarios(config["mocks_dir"], ticket)
    if method == "GET" and not name:
        return make_reply(method, 200, [req.cors], {"ticket": ticket, "scenario": state.scenario(ticket), "scenarios": available})
    if method == "POST" and name:
        if name not in available:
            other = same_but_case(available, name)
            hint = f" (대소문자만 다른 {other} 가 있음. 이름은 대소문자까지 같게 쓴다)" if other else ""
            message = f"시나리오 폴더가 없음: {ticket}/{SCENARIOS_DIR}/{name}{hint}"
            return admin_error(req, 404, message, body={"mockError": message, "scenarios": available})
        state.select(ticket, name)
        reply = make_reply(method, 200, [req.cors], {"ticket": ticket, "scenario": name})
        reply.log = f"scenario: {ticket} -> {name}"
        return reply
    if method == "DELETE" and not name:
        state.select(ticket, None)
        reply = make_reply(method, 200, [req.cors], {"ticket": ticket, "scenario": None})
        reply.log = f"scenario: {ticket} -> (기본)"
        return reply
    return admin_error(req, 405, "GET /_mock/scenario, POST /_mock/scenario/{이름}, DELETE /_mock/scenario 만 된다",
                       {"allow": "POST" if name else "GET, DELETE"})


def resolve(config, req, active, counters, epoch):
    """응답 파일로 보낼 응답을 정한다. 소켓을 모르고 상태를 바꾸지 않는다.
    active 는 그 티켓이 고른 시나리오, counters 는 _sequence 카운터(읽기만), epoch 는 State.snapshot 이 준 초기화·고르기 횟수다.
    순서: 경로 검사 → 스코프 순회(응답 파일 찾기, 응답 고르기) → 메타 적용 → 치환과 껍데기 → 헤더 조립.
    응답 파일의 오류와 쓸 수 없는 헤더는 500 오류 응답이 된다. 바꿀 상태는 Reply.changes 에 담는다."""
    who = (req.ticket or "-") + (f" scenario={active}" if active else "")
    try:
        segments = segments_of(req.pathname)
    except MockError as e:
        reply = error_reply(req, 400, str(e))
        reply.log = f"400 {req.method} {req.pathname} ticket={who}: {e}"
        return reply
    try:
        return _resolve(config, req, segments, active, counters, epoch)
    except Exception as e:  # noqa: BLE001 — 목 서버는 죽지 않고 원인을 응답으로 알린다
        # 예외 메시지에 mocks 폴더의 절대 경로가 들어 있으면 상대 경로로 바꾼다(C3). 알려진 곳은 FileError 가 이미 상대 경로다
        msg = str(e).replace(config["mocks_dir"] + os.sep, "").replace(config["mocks_dir"], ".")
        reply = None
        if getattr(e, "diag", None):  # 응답 파일의 오류면 어느 파일인지 진단 헤더로도 알린다
            try:
                reply = error_reply(req, 500, msg, e.diag)
            except HeaderError:  # 파일 이름을 헤더로 쓸 수 없으면(한글 이름) 헤더 없이
                reply = None
        if reply is None:
            reply = error_reply(req, 500, msg)
        reply.log = f"500 {req.method} {req.pathname} ticket={who}: {msg}"
        return reply


def _resolve(config, req, segments, active, counters, epoch):
    mocks_dir, method, pathname, ticket = config["mocks_dir"], req.method, req.pathname, req.ticket
    base = {
        "params": {},
        "query": multi_dict(parse_qsl(req.query, keep_blank_values=True)),  # 반복 키는 Repeated(B9)
        "headers": {k.lower(): v for k, v in req.headers.items()},
        "body": parse_body(req.raw_body, req.headers.get("content-type")),
        "raw_body": req.raw_body,
    }

    # 시나리오 → 티켓 → common 순서로, 파일이 있고 그 안의 조건까지 맞는 첫 응답을 쓴다.
    # HEAD 는 한 스코프 안에서 <endpoint>.HEAD.json 을 먼저, 없으면 <endpoint>.GET.json 을 쓴다.
    # 티켓 폴더와 시나리오 폴더는 이름이 대소문자까지 같을 때만 스코프에 넣는다(C2, C5). 아니면 알린다(응답은 다음 스코프에서).
    lookup = ("HEAD", "GET") if method == "HEAD" else (method,)
    exists, other = ticket_folder(mocks_dir, ticket) if ticket else (True, None)
    scenarios = list_scenarios(mocks_dir, ticket) if ticket and exists and active else []
    scopes = scopes_of(ticket if exists else None, active if active in scenarios else None)
    who = (ticket or "-") + (f" scenario={active}" if active else "")
    warn_header, warn_log = [], []
    if not exists:
        if other:
            warn_header.append(f"ticket folder {other} differs in case from {ticket}; not used")
            warn_log.append(f"경고: 티켓 폴더 {other} 는 대소문자가 달라 쓰지 않음. {ticket} 로 바꾼다")
        else:
            warn_header.append(f"no ticket folder {ticket}; only common is used")
            warn_log.append(f"경고: mocks 에 {ticket} 폴더가 없어 common 만 봄")
    elif active and active not in scenarios:
        near = same_but_case(scenarios, active)
        warn_header.append(f"no scenario folder {ticket}/{SCENARIOS_DIR}/{active}; skipped" + (f" (found {near})" if near else ""))
        warn_log.append(f"경고: {ticket}/{SCENARIOS_DIR}/{active} 폴더가 없어 시나리오 스코프를 건너뜀"
                        + (f" (대소문자만 다른 {near} 가 있음)" if near else ""))
    scenario_header = {"x-mock-scenario": active} if active else {}
    if warn_header:  # 값은 ASCII 다. 폴더 이름이 ASCII 가 아니면 \u 꼴로 바꿔 넣는다
        scenario_header["x-mock-warning"] = "; ".join(warn_header).encode("ascii", "backslashreplace").decode("ascii")
    warn_suffix = f" ({'; '.join(warn_log)})" if warn_log else ""
    found = None
    for scope in scopes:
        hit = match_route(os.path.join(mocks_dir, scope), segments, lookup)
        if not hit:
            continue
        file, params = hit
        rel = rel_path(file, mocks_dir)
        diag = {"x-mock-file": rel, "x-mock-scope": scope}
        try:
            spec = read_json(file, mocks_dir)
        except FileError as e:
            e.diag = diag
            raise
        problems = validate_spec(spec)  # 해석하기 전에 형식을 본다. 쓰지 않을 항목의 문제도 오류다
        if problems:
            more = f" (외 {len(problems) - 1}건. python3 server.py --check 로 모두 본다)" if len(problems) > 1 else ""
            raise FileError(rel, problems[0] + more, diag)
        ctx = {**base, "params": params}
        try:
            st = os.stat(file)
            version = (st.st_mtime_ns, st.st_size)  # 파일을 고치면 카운터가 처음부터다(B8)
        except OSError:
            version = None
        seq_key = (ticket or "-", file, version)
        pending = {}  # 이 스코프에서 올릴 카운터. 불일치로 다음 스코프로 넘어가면 버린다
        picked = pick_response(spec, ctx, seq_key, counters, pending)
        if picked is not None:
            found = (file, scope, ctx, picked[0], picked[1], pending)
            break

    # 정의되지 않은 endpoint는 200 + 빈 JSON. 콘솔과 x-mock-file 헤더로만 알린다. STRICT=1 이면 404 오류(L1).
    if not found:
        none = {"x-mock-file": "none", "x-mock-scope": "none"}
        if config["strict"]:
            reply = error_reply(req, 404, f"응답 파일이 없음: {method} {pathname} (찾아본 곳: {' → '.join(scopes)}. "
                                          "파일이 없거나 _cases 의 조건이 맞지 않음. 서버가 STRICT=1 이라 200 {} 대신 오류)",
                                {**none, **scenario_header})
            reply.log = f"404 {method} {pathname} ticket={who} -> (없음, 404 STRICT)" + warn_suffix
            return reply
        reply = make_reply(method, 200, [req.cors, none, scenario_header], {})
        reply.log = f"200 {method} {pathname} ticket={who} -> (없음, {{}})" + warn_suffix
        return reply

    file, scope, ctx, meta, body, pending = found
    rel = rel_path(file, mocks_dir)
    try:
        reply = _reply_from(config, req, scopes, scenario_header, file, rel, scope, ctx, meta, body)
    except FileError as e:
        e.diag = e.diag or {"x-mock-file": rel, "x-mock-scope": scope}
        raise
    except Exception as e:  # noqa: BLE001 — 어느 응답 파일에서 난 오류인지 메시지에 붙인다
        raise FileError(rel, str(e), {"x-mock-file": rel, "x-mock-scope": scope})
    switch_to = meta.get("scenario", _MISSING)  # 이 응답을 보낸 뒤 고를 시나리오. null 이면 기본으로
    reply.log = f"{reply.status} {method} {pathname} ticket={who} -> {rel}" + warn_suffix
    if method == "HEAD":  # HEAD 는 카운터와 시나리오를 바꾸지 않는다(B13). 고르기는 지금 상태로 한다
        pending, switch_to = {}, _MISSING
    switching = switch_to is not _MISSING and bool(ticket)  # 티켓 없는 요청에서는 시나리오를 바꾸지 않는다
    if pending or switching:
        reply.changes = Changes(ticket, pending, switch_to if switching else _MISSING, epoch)
        reply.lock_key = f"{ticket or '-'}|{file}"
    if switching:
        names = list_scenarios(mocks_dir, ticket)
        missing = switch_to and switch_to not in names
        near = same_but_case(names, switch_to) if missing else None
        reply.switch_log = (f"scenario: {ticket} -> {switch_to or '(기본)'} ({rel})"
                            + (f" 경고: {ticket}/{SCENARIOS_DIR}/{switch_to} 폴더가 없어 응답은 그대로" if missing else "")
                            + (f" (대소문자만 다른 {near} 폴더가 있음. 이름은 대소문자까지 같게 쓴다)" if near else ""))
    return reply


def _reply_from(config, req, scopes, scenario_header, file, rel, scope, ctx, meta, body):
    """찾은 응답(메타, 본문)으로 보낼 응답을 만든다: 파일 읽기 또는 치환과 껍데기, 대기, 헤더 조립.
    메타는 validate_spec 을 통과한 것이라 타입을 다시 보지 않는다."""
    mocks_dir = config["mocks_dir"]
    status = meta.get("status", 200)
    layers = [req.cors, {"x-mock-file": rel, "x-mock-scope": scope}, scenario_header]
    if "file" in meta:
        # JSON 대신 파일을 그대로 보낸다 (PDF, 이미지 등). mocks 폴더 밖은 막는다.
        # 경로의 플레이스홀더도 치환한다(L4). 끼워 넣는 요청 값은 파일 이름 한 조각이어야 한다(다른 폴더로 가지 못하게)
        name = render_text(meta["file"], ctx, _file_segment)
        target = os.path.realpath(os.path.join(os.path.dirname(file), name))
        near = case_mismatch(os.path.dirname(file), name)
        if near:
            raise FileError(rel, f"_mock.file 의 대소문자가 실제와 다름: {name} ({near} 가 있음. 이름은 대소문자까지 같게 쓴다)")
        if not target.startswith(mocks_dir + os.sep) or not os.path.isfile(target):
            raise FileError(rel, f"_mock.file 을 찾을 수 없거나 mocks 폴더 밖: {name}")
        try:
            with open(target, "rb") as f:
                body = f.read()
        except OSError as e:  # str(e) 에는 절대 경로가 들어 있다(C3)
            raise FileError(rel, f"_mock.file 을 읽을 수 없음 ({e.strerror or type(e).__name__}): {name}")
        ext = os.path.splitext(target)[1].lower()
        layers.append({"content-type": MIME.get(ext) or mimetypes.guess_type(target)[0] or "application/octet-stream"})
    else:
        body = render(body, ctx) if body is not _MISSING else _MISSING
        if meta.get("envelope", status < 400) and body is not _MISSING:
            found = find_envelope(mocks_dir, scopes)
            if found is not None:
                env_rel, env = found
                problems = validate_envelope(env)
                if problems:
                    raise FileError(env_rel, problems[0])
                # 본문 자리는 치환하기 전에 표시해 둔다. 요청 값이 "{{body}}" 여도 본문 자리가 되지 않는다
                body = wrap(render(mark_slots(env), {**ctx, "status": {"code": status}}), body)

    # _mock.headers 의 값도 치환한다(L4). 이름은 치환하지 않는다. 값은 늘 문자열이 된다(js_str)
    extra = {k: ([_header_text(x, ctx) for x in v] if isinstance(v, list) else _header_text(v, ctx))
             for k, v in (meta.get("headers") or {}).items()}
    # _mock.headers 로 준 헤더도 브라우저 JS 가 읽을 수 있게 노출 목록에 더한다. _mock.headers 에 노출 목록을 직접 쓰면 그 값이 이긴다.
    layers.append({"access-control-expose-headers": ", ".join(header_names(", ".join(DIAG_HEADERS + [str(k) for k in extra])))})
    layers.append(extra)
    reply = make_reply(req.method, status, layers, body)
    reply.delay = min(meta.get("delayMs", 0), MAX_DELAY_MS) / 1000  # 큰 정수를 나누면 OverflowError 라 먼저 줄인다
    return reply


def _header_text(value, ctx):
    return render_text(value, ctx) if isinstance(value, str) else value


def _file_segment(ph, value):
    """_mock.file 에 끼워 넣을 요청 값의 검사: /, \\, NUL 이 있거나 "." ".." 이면 거부한다."""
    if any(c in value for c in "/\\\0") or value in (".", ".."):
        raise MockError(f"_mock.file 의 {_show(ph)} 에 넣을 값 {_show(value)} 는 파일 이름 한 조각이 아님(/, \\, NUL, . , .. 은 안 된다)")


# ---------- HTTP ----------

def _broken(e, timeout):
    """끊긴 연결 예외를 로그에 쓸 말로. socket.timeout 은 3.8 에서 TimeoutError 가 아니라서 따로 본다."""
    if isinstance(e, socket.timeout):
        return f"{timeout:g}초 동안 보내거나 받지 못함 (SOCKET_TIMEOUT)" if timeout else "시간 초과"
    return f"연결이 끊김 ({type(e).__name__})"


DISCONNECTS = (ConnectionError, socket.timeout)  # 끊긴 연결: traceback 없이 한 줄로 남긴다(A6)


def make_handler(config):
    state = State()
    timeout = config["timeout"]

    def log(msg):
        """요청 로그 한 줄. 요청에서 온 값(경로, 티켓, 요청 줄)이 들어가므로 제어 문자를 이스케이프한다(C3)."""
        if not config["quiet"]:
            say(escape_log(msg))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "jira-mock-server"

        def setup(self):
            # 소켓 타임아웃(A5). 읽기마다, 응답 조각(WRITE_CHUNK)을 쓸 때마다 걸린다. 대기(delayMs)와 잠금 기다림에는 걸리지 않는다
            self.timeout = timeout
            super().setup()

        def version_string(self):  # http.server 가 붙이는 "Python/<버전>" 을 뺀다(C3). 오류 응답도 이것을 쓴다
            return self.server_version

        def log_message(self, *args):  # 기본 접근 로그는 끄고 아래 log() 로 남긴다
            pass

        def log_error(self, *args):
            # http.server 는 요청을 읽다가 시간이 다 됐을 때만 부른다(send_error 는 아래에서 바꿨다).
            # 요청 줄을 받기 전의 시간 초과는 쉬고 있던 keep-alive 연결이라 남기지 않는다.
            if self.raw_requestline:
                log(f"시간 초과: {self._request_line()}: {timeout:g}초 동안 요청의 나머지가 오지 않아 연결을 닫음 (SOCKET_TIMEOUT)")

        def _request_line(self):
            return self.raw_requestline.decode("latin-1").rstrip("\r\n")[:200] or "-"

        def handle_one_request(self):
            self.raw_requestline = b""  # log_error 가 쉬던 연결과 요청 도중을 가른다
            try:
                super().handle_one_request()
            except ConnectionError as e:  # 요청을 받다가 끊김. 쉬던 연결을 클라이언트가 닫은 것이면 남기지 않는다
                self.close_connection = True
                if self.raw_requestline:
                    log(f"끊김: {self._request_line()}: 요청을 받는 중 {_broken(e, timeout)}")

        def send_error(self, code, message=None, explain=None):
            """http.server 가 스스로 내는 오류(깨진 요청 줄 400, 너무 긴 요청 줄 414, 지원하지 않는 메서드 501 등)도
            다른 오류처럼 JSON {"mockError"} 와 CORS 헤더로 보내고 한 줄 남긴다(A6). 본문을 읽지 않았으므로 연결을 닫는다."""
            code = int(code)
            msg = message or (self.responses.get(code) or ("오류",))[0]
            reply = make_reply((self.command or "").upper(), code, [cors_headers(None), {"connection": "close"}],
                               {"mockError": msg})
            self.close_connection = True
            if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
                # 3.8 은 요청 줄을 해석하기 전의 버전을 HTTP/0.9 로 두고 상태 줄과 헤더를 쓰지 않는다. 늘 상태 줄을 쓴다
                self.request_version = "HTTP/1.1"
            log(f"{code} {self._request_line()}: {msg}")
            try:
                self._write(reply)
            except DISCONNECTS:
                pass

        def handle_expect_100(self):
            """Expect: 100-continue 로 본문을 보내기 전에 묻는 클라이언트에게, 상한을 넘으면 100 대신 413 을 준다."""
            try:
                self._declared_length()
            except BodyError as e:
                req = self._new_request()
                if req is not None:
                    self._reject(req, e)
                return False
            return super().handle_expect_100()

        def _new_request(self):
            """지금 요청의 Request. 요청 대상을 해석할 수 없으면(urlsplit 의 ValueError. "http://[" 같은 것) JSON 400 오류를
            주고 연결을 닫은 뒤 None. 본문을 읽기 전이라 연결을 계속 쓸 수 없다."""
            try:
                return Request(self.command, self.path, self.headers, config["ticket_header"],
                               default_ticket=config["default_ticket"])
            except ValueError as e:
                self.send_error(400, f"요청 대상을 해석할 수 없음: {_show(self.path[:200])} ({e})")
                return None

        def _write(self, reply, last=None, finish=None):
            """정해진 응답을 그대로 쓴다. 헤더는 build_headers 를 지났으므로 쓰다가 인코딩 예외가 나지 않는다.
            Server, Date 는 응답에 없을 때만 단다(_mock.headers 가 이긴다).
            본문은 WRITE_CHUNK 씩 나눠 쓴다. 소켓 타임아웃이 조각마다 걸리므로, 큰 파일도 느린 기기가 받는 동안 끊지 않는다.
            last 를 주면 마지막 쓰기(본문의 마지막 조각, 본문이 없으면 헤더)와 finish() 를 그 잠금 안에서 하고
            finish() 의 값을 돌려준다. 클라이언트는 마지막 바이트를 받아야 응답을 다 받으므로, 그 앞의 조각을 쓰는 동안은
            잠금을 쥐지 않는다(읽지 않는 클라이언트가 잠금을 붙잡지 않게)."""
            self.send_response_only(reply.status)
            names = {name for name, _ in reply.headers}
            if "server" not in names:
                self.send_header("Server", self.version_string())
            if "date" not in names:
                self.send_header("Date", self.date_time_string())
            for name, value in reply.headers:
                self.send_header(name, value)
            view = memoryview(reply.payload)
            tail = (len(view) - 1) // WRITE_CHUNK * WRITE_CHUNK if len(view) else 0  # 마지막 조각의 시작
            if len(view):
                self.end_headers()
                for i in range(0, tail, WRITE_CHUNK):
                    self.wfile.write(view[i:i + WRITE_CHUNK])
            with last if last is not None else _no_lock():
                if len(view):
                    self.wfile.write(view[tail:])
                else:
                    self.end_headers()
                return finish() if finish else None

        def _peer_closed(self):
            """클라이언트가 연결을 닫았는가(FIN 또는 RST). 기다리지 않고, 다음 요청의 바이트를 읽어 가지 않는다(MSG_PEEK).
            반만 닫고(쓰기만 닫고) 응답을 기다리는 클라이언트도 닫은 것으로 본다."""
            try:
                if not select.select([self.connection], [], [], 0)[0]:
                    return False
                return self.connection.recv(1, socket.MSG_PEEK) == b""
            except (OSError, ValueError):
                return True

        def _deliver(self, req, reply):
            """응답 하나를 보낸다: 대기 → (상태를 바꾸거나 기다린 응답이면) 연결 확인 → 전송 → 반영.
            반영은 전송이 예외 없이 끝난 뒤에만 한다. 쓰다가 끊긴 연결은 traceback 없이 한 줄로 남긴다(A6).
            자동 전환이 있으면 마지막 쓰기~반영 동안 그 티켓의 문을 닫아, 응답을 받은 클라이언트의 다음 요청이 바뀐 시나리오를
            보게 한다. 그 앞의 조각을 쓰는 동안은 문을 열어 둔다. 응답을 다 받기 전의 요청은 바뀌기 전의 시나리오를 본다."""
            if reply.delay:
                time.sleep(reply.delay)
            if reply.log:
                log(reply.log)
            if getattr(self, "close_after", False) and all(n != "connection" for n, _ in reply.headers):
                reply.headers = reply.headers + [("connection", "close")]  # send_header 가 close_connection 도 켠다
            changes = reply.changes
            gate = state.hold(("gate", changes.ticket)) if changes is not None and changes.scenario is not _MISSING else None
            applied, error, cancelled = None, None, False
            if (changes is not None or reply.delay) and self._peer_closed():
                cancelled = True
            else:
                try:
                    applied = self._write(reply, gate, (lambda: state.apply(changes)) if changes is not None else None)
                except DISCONNECTS as e:
                    error = e
                else:
                    applied = True if changes is None else applied
            tail = " (_sequence 카운터와 시나리오는 그대로)" if changes is not None else ""
            if cancelled or error is not None:
                self.close_connection = True
            if cancelled:
                log(f"취소: {req.method} {req.pathname}: 응답을 보내기 전에 클라이언트가 연결을 닫음{tail}")
            elif error is not None:
                log(f"끊김: {req.method} {req.pathname}: 응답을 보내는 중 {_broken(error, timeout)}{tail}")
            elif not applied:
                log(f"반영 안 함: {req.method} {req.pathname}: 응답을 정한 뒤 초기화됨 (_sequence 카운터와 시나리오는 그대로)")
            elif applied == "selected":
                log(f"자동 전환 안 함: {req.method} {req.pathname}: 응답을 정한 뒤 {changes.ticket} 의 시나리오를 직접 고름 "
                    f"(직접 고른 것이 이긴다. _sequence 카운터는 반영함)")
            elif reply.switch_log:
                log(reply.switch_log)

        def _respond_from_mocks(self, req):
            """응답 파일로 답한다. 상태를 바꾸는 응답이면 그 키의 잠금 안에서 다시 정하고, 대기·전송·반영까지 잠금을 쥔다.
            처음 정한 키와 잠근 뒤 다시 정한 키가 다르면(그사이 시나리오가 바뀜) 새 키로 다시 한다."""
            def decide():
                epoch, active = state.snapshot(req.ticket)  # 카운터를 읽기 전에 잡는다
                return resolve(config, req, active, state.counters, epoch)

            reply = decide()
            for _ in range(8):
                if reply.lock_key is None:
                    return self._deliver(req, reply)
                with state.hold(("file", reply.lock_key)):
                    again = decide()
                    if again.lock_key == reply.lock_key:
                        return self._deliver(req, again)
                reply = again
            if reply.lock_key is None:
                return self._deliver(req, reply)
            reply = error_reply(req, 500, "응답 파일을 고르는 동안 시나리오가 계속 바뀌어 응답을 정하지 못함")
            reply.log = f"500 {req.method} {req.pathname} ticket={req.ticket or '-'}: 시나리오가 계속 바뀜"
            return self._deliver(req, reply)

        def _declared_length(self):
            """Content-Length 의 값(없으면 0). 틀리면 BodyError, MAX_BODY_BYTES 보다 크면 BodyTooLarge. 본문은 읽지 않는다."""
            lengths = {v.strip() for v in self.headers.get_all("content-length") or []}
            if len(lengths) > 1:
                raise BodyError(f"Content-Length 가 여러 개이고 값이 다름: {', '.join(sorted(lengths))[:60]!r}")
            n = lengths.pop() if lengths else "0"
            if not DIGITS_RE.fullmatch(n):
                raise BodyError(f"Content-Length 가 0 이상의 정수가 아님: {n[:20]!r}")
            if len(n) > 18 or int(n) > config["max_body"]:
                raise self._too_large(n if len(n) <= 18 else n[:18] + "…")
            return int(n)

        def _too_large(self, size):
            return BodyTooLarge(f"본문이 너무 큼: {size}바이트 (상한 {config['max_body']}바이트. 서버를 MAX_BODY_BYTES 로 띄워 바꾼다)")

        def _read_body(self):
            """요청 본문을 끝까지 읽는다. 끝을 알 수 없거나, 시간 안에 다 오지 않거나, 상한을 넘으면 BodyError.
            같은 연결의 다음 요청이 남은 본문과 섞이지 않도록, 응답을 정하기 전에 꼭 한 번 부른다."""
            codings = [c.strip().lower() for c in (self.headers.get("transfer-encoding") or "").split(",") if c.strip()]
            if codings:
                if codings[-1] != "chunked":
                    raise BodyError(f"Transfer-Encoding 의 마지막이 chunked 가 아님: {', '.join(codings)[:60]!r}")
                chunks, total = [], 0
                while True:
                    size = self._line().split(b";")[0].strip()
                    if not HEX_RE.fullmatch(size):
                        raise BodyError(f"chunk 크기가 16진수가 아님: {size[:20].decode('latin-1')!r}")
                    n = int(size, 16)
                    if n == 0:
                        break
                    total += n
                    if total > config["max_body"]:  # 데이터를 읽기 전에 선언한 크기로 정한다
                        raise self._too_large(f"{total} 이상")
                    chunks.append(self._read(n))
                    if self._line() not in (b"\r\n", b"\n"):
                        raise BodyError("chunk 데이터가 선언한 크기에서 끝나지 않음")
                trailers, line = 0, self._line()
                while line not in (b"\r\n", b"\n"):  # 트레일러는 빈 줄까지 읽고 버린다
                    trailers += len(line)
                    if trailers > MAX_TRAILERS:
                        raise BodyError(f"chunked 본문의 트레일러가 너무 김 (상한 {MAX_TRAILERS}바이트)")
                    line = self._line()
                data = b"".join(chunks)
            else:
                n = self._declared_length()
                data = self._read(n) if n > 0 else b""
            return data.decode("utf-8", errors="replace")

        def _line(self):
            try:
                line = self.rfile.readline(LINE_MAX + 1)
            except DISCONNECTS as e:
                raise BodyError(f"chunked 본문을 받는 중 {_broken(e, timeout)}")
            if not line.endswith(b"\n"):
                raise BodyError("chunked 본문이 끝나기 전에 연결이 닫혔거나 줄이 너무 김")
            return line

        def _read(self, n):
            try:
                data = self.rfile.read(n)
            except DISCONNECTS as e:
                raise BodyError(f"본문을 다 받지 못함: {_broken(e, timeout)}")
            if len(data) < n:
                raise BodyError(f"본문이 선언한 길이({n}바이트)보다 짧은 채로 연결이 닫힘")
            return data

        def _reject(self, req, e):
            """본문을 다 읽지 못한 요청에 오류(400, 413)를 주고 연결을 닫는다. 남은 본문이 다음 요청으로 읽히면 안 된다."""
            reply = error_reply(req, e.status, str(e), {"connection": "close"})
            reply.log = f"{e.status} {req.method} {req.pathname}: {e}"
            self.close_connection = True
            return self._deliver(req, reply)

        def _handle(self):
            req = self._new_request()
            if req is None:
                return
            # Content-Length 와 Transfer-Encoding 이 함께 오면 chunked 로 읽지만, 본문의 끝을 앞의 프록시와 다르게 보았을 수
            # 있어서 응답한 뒤 연결을 닫는다(RFC 9112 §6.3). 같은 연결의 다음 요청으로 남은 바이트를 읽지 않게.
            self.close_after = "transfer-encoding" in self.headers and "content-length" in self.headers
            # 본문은 어느 분기로 가든 맨 먼저 한 번 읽는다. 읽지 않고 응답하면 남은 본문이 같은 연결의 다음 요청을 깨뜨린다.
            try:
                req.raw_body = self._read_body()
            except BodyError as e:
                return self._reject(req, e)
            reply = route(config, state, req)
            if reply is None:
                return self._respond_from_mocks(req)
            return self._deliver(req, reply)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle

    Handler.mock_log = staticmethod(log)
    return Handler


@contextmanager
def _no_lock():
    yield


class MockHTTPServer(ThreadingHTTPServer):
    """연결마다 스레드 하나. 핸들러 밖으로 나온 끊긴 연결 예외도 traceback 없이 한 줄로 남긴다(A6)."""
    daemon_threads = True
    request_queue_size = 128  # 한꺼번에 붙는 연결이 accept 전에 버려지지 않게(socketserver 기본은 5)

    def __init__(self, address, handler):
        self.mock_log = handler.mock_log
        super().__init__(address, handler)

    def handle_error(self, request, client_address):
        e = sys.exc_info()[1]
        if isinstance(e, DISCONNECTS):
            self.mock_log(f"끊김: {client_address[0]}: {type(e).__name__}")
            return
        super().handle_error(request, client_address)  # 그 밖의 예외는 서버의 결함이므로 traceback 을 남긴다


def _port_holder(host, port):
    """bind 가 성공해도 요청이 다른 프로세스로 가는 경우를 찾는다. 이미 연결을 받는 루프백 주소를 돌려준다(없으면 None).
    macOS 는 다른 프로세스가 127.0.0.1:<포트> 만 잡고 있어도 0.0.0.0:<포트> bind 를 받아 준다(C1).
    연결을 받는 프로세스만 걸린다. 끝난 서버가 남긴 TIME_WAIT 는 연결을 받지 않으므로 곧바로 다시 띄워도 걸리지 않는다."""
    if host == "0.0.0.0" or host.startswith("127."):
        targets = [host if host != "0.0.0.0" else "127.0.0.1", "::1"]  # localhost 가 ::1 로 먼저 갈 수 있다
    else:
        targets = [host]
    for addr in targets:
        s = socket.socket(socket.AF_INET6 if ":" in addr else socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.5)
        try:
            s.connect((addr, port))
            return addr
        except OSError:
            pass
        finally:
            s.close()
    return None


def create_server(port=None, mocks_dir=None, ticket_header=None, quiet=False, host=None):
    """설정을 읽고 서버 소켓을 연다. 설정이 틀리거나 포트를 쓸 수 없으면 ConfigError(한 줄)."""
    config = load_config(port, mocks_dir, ticket_header, quiet, host)
    host, port = config["host"], config["port"]
    if port:
        holder = _port_holder(host, port)
        if holder:
            where = f"[{holder}]" if ":" in holder else holder
            raise ConfigError(f"PORT={port}: 다른 프로세스가 {where}:{port} 에서 이미 연결을 받고 있음"
                              f"{' (localhost 요청이 그쪽으로 갈 수 있다)' if holder in ('127.0.0.1', '::1') else ''}. "
                              "그 프로세스를 끝내거나 다른 PORT 를 준다(PORT=0 이면 빈 포트)")
    try:
        httpd = MockHTTPServer((host, port), make_handler(config))
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            raise ConfigError(f"PORT={port}: {host}:{port} 를 다른 프로세스가 쓰고 있음. "
                              "그 프로세스를 끝내거나 다른 PORT 를 준다(PORT=0 이면 빈 포트)")
        if e.errno == errno.EADDRNOTAVAIL:
            raise ConfigError(f"MOCK_HOST={host}: 이 컴퓨터의 주소가 아님")
        if e.errno == errno.EACCES:
            raise ConfigError(f"PORT={port}: {host}:{port} 에 열 권한이 없음 (1024 아래 포트는 관리자 권한이 필요하다)")
        raise ConfigError(f"PORT={port}: {host}:{port} 에 열 수 없음 ({e.strerror or e})")
    return httpd, config


# ---------- --check: mocks 전체 검사 ----------

def check_mocks(mocks_dir):
    """mocks 폴더 전체를 서버를 띄우지 않고 검사한다. (오류 목록, 경고 목록, 응답 파일 수, 껍데기 수).
    목록의 항목은 (mocks 기준 상대 경로, 메시지)다. 응답 파일과 껍데기는 요청 때와 같은 함수(validate_spec,
    validate_envelope)로 보고, 폴더 자리 규칙은 mock_server_client 의 check_e2e_mocks 와 같게 본다."""
    errors, warnings = [], []
    counts = {"routes": 0, "envelopes": 0}
    if not os.path.isdir(mocks_dir):
        return [(mocks_dir, "목 폴더가 없음")], [], 0, 0

    for name in sorted(os.listdir(mocks_dir)):
        if name == COMMON or name.startswith(".") or not os.path.isdir(os.path.join(mocks_dir, name)):
            continue
        if not TICKET_RE.fullmatch(name):
            errors.append((name, "티켓 폴더 이름이 아님 (예: ATT-104, 공통은 common)"))
        elif name != name.upper():
            errors.append((name, f"티켓 폴더는 대문자여야 함 → {name.upper()} (서버는 티켓을 대문자로 바꿔 찾는다)"))
        sdir = os.path.join(mocks_dir, name, SCENARIOS_DIR)
        for s in sorted(os.listdir(sdir)) if os.path.isdir(sdir) else []:
            if os.path.isdir(os.path.join(sdir, s)) and not SCENARIO_RE.fullmatch(s):
                warnings.append((f"{name}/{SCENARIOS_DIR}/{s}", "시나리오 이름은 영문·숫자·-·_ 만 쓸 수 있음 (서버가 이 폴더를 보지 않음)"))

    # 실제 폴더를 먼저 모두 보고(링크는 따라가지 않는다), 폴더 심볼릭 링크는 그다음에 아직 보지 않은 폴더를 가리킬 때만
    # 링크 자리에서 본다. 그래야 링크가 이름 순서로 먼저 나와도 파일의 자리(껍데기인가 등)를 서버가 쓰는 실제 자리로 판정하고,
    # mocks 밖을 가리키는 링크도 보고, 위쪽 폴더를 가리키는 링크에서 끝없이 돌지 않는다.
    seen, links = set(), [mocks_dir]
    while links:
        top = links.pop(0)
        if os.path.realpath(top) in seen:
            continue
        for root, dirs, files in os.walk(top):
            real = os.path.realpath(root)
            if real in seen:  # 앞서 다른 링크로 본 폴더(링크 안의 링크 대상과 겹침). 아래도 이미 보았다
                dirs[:] = []
                continue
            seen.add(real)
            dirs.sort()  # 숨은 폴더도 본다. check_e2e_mocks 와 같다
            links += [os.path.join(root, d) for d in dirs if os.path.islink(os.path.join(root, d))]
            for f in sorted(files):
                if f.lower().endswith(".json"):
                    _check_file(mocks_dir, os.path.join(root, f), errors, warnings, counts)
    return errors, warnings, counts["routes"], counts["envelopes"]


def _check_file(mocks_dir, path, errors, warnings, counts):
    rel = rel_path(path, mocks_dir)
    parts = rel.split("/")
    dirs, name = parts[:-1], parts[-1]
    try:
        value = read_json(path, mocks_dir)
    except FileError as e:
        errors.append((rel, str(e)[len(rel) + 2:]))
        return
    except OSError as e:
        errors.append((rel, f"읽을 수 없음 ({e.strerror})"))
        return
    # 서버가 읽지 않는 자리: mocks 바로 아래, common/_scenarios/, <티켓>/_scenarios/ 바로 아래
    if not dirs:
        warnings.append((rel, "티켓 폴더 밖이라 서버가 읽지 않음 (mocks/<티켓>/ 이나 mocks/common/ 에 둔다)"))
        return
    if len(dirs) >= 2 and dirs[1] == SCENARIOS_DIR:
        if dirs[0] == COMMON:
            warnings.append((rel, "common 에는 시나리오가 없어 서버가 읽지 않음 (시나리오는 mocks/<티켓>/_scenarios/<이름>/ 에 둔다)"))
            return
        if len(dirs) == 2:
            warnings.append((rel, "_scenarios 바로 아래 파일은 서버가 읽지 않음 (_scenarios/<이름>/ 안에 둔다)"))
            return
    if name != ENVELOPE_FILE and name.lower() == ENVELOPE_FILE:
        errors.append((rel, f"껍데기 파일 이름은 {ENVELOPE_FILE} 이다(대소문자까지). 서버가 이 파일을 읽지 않음"))
        return
    if name == ENVELOPE_FILE:
        if len(dirs) == 1 or (len(dirs) == 3 and dirs[0] != COMMON and dirs[1] == SCENARIOS_DIR):
            counts["envelopes"] += 1
            errors.extend((rel, p) for p in validate_envelope(value))
        else:
            warnings.append((rel, "_envelope.json 은 티켓·common·시나리오 폴더 바로 아래에서만 읽는다"))
        return
    if not route_of(name):
        warnings.append((rel, f"응답 파일 이름이 아님 (<endpoint>.<METHOD>.json, METHOD: {' '.join(METHODS)}). "
                              "_mock.file 로 보내는 파일이면 괜찮다"))
        return
    counts["routes"] += 1
    try:
        rel.encode("latin-1")
    except UnicodeEncodeError:
        errors.append((rel, "파일·폴더 이름은 영문으로 짓는다. 이름이 응답 헤더 x-mock-file 에 들어가서 요청이 500 오류가 된다"))

    def check_file(target):
        full = os.path.realpath(os.path.join(os.path.dirname(path), target))
        near = case_mismatch(os.path.dirname(path), target)
        if near:
            return f"대소문자가 실제와 다름: {target} ({near} 가 있음. 이름은 대소문자까지 같게 쓴다)"
        if not full.startswith(mocks_dir + os.sep) or not os.path.isfile(full):
            return f"파일이 없거나 mocks 폴더 밖: {target}"
        return None

    errors.extend((rel, p) for p in validate_spec(value, check_file))


CHECK_USAGE = """사용: python3 server.py --check [MOCKS_DIR]

서버를 띄우지 않고 mocks 폴더 전체를 검사한다. MOCKS_DIR 을 빼면 환경 변수 MOCKS_DIR, 그것도 없으면 server.py 옆의 mocks/.
  - 모든 *.json 이 UTF-8 JSON 이다(앞의 BOM 은 된다)
  - 응답 파일(<endpoint>.<METHOD>.json)과 껍데기(_envelope.json)의 내용이 요청 때의 검사를 통과한다
  - 폴더 자리 규칙(티켓 폴더 이름, 서버가 읽지 않는 자리)은 mock_server_client 의 check_e2e_mocks 와 같다
문제는 mocks 기준 상대 경로와 함께 모두 찍는다. 오류가 있으면 종료 코드 1, 없으면 0(경고만 있어도 0). 인자 오류는 2.
"""


def run_check(args):
    """--check 뒤의 인자로 검사를 돌리고 종료 코드를 돌려준다."""
    if len(args) > 1 or (args and args[0].startswith("-")):
        print(CHECK_USAGE, file=sys.stderr, end="")
        return 2
    mocks_dir = default_mocks_dir(args[0] if args else None)
    errors, warnings, routes, envelopes = check_mocks(mocks_dir)
    lines = sorted([(rel, 0, i, f"오류: {rel}: {msg}") for i, (rel, msg) in enumerate(errors)]
                   + [(rel, 1, i, f"경고: {rel}: {msg}") for i, (rel, msg) in enumerate(warnings)])
    for line in lines:
        say(line[3])
    seen = f"응답 파일 {routes}개, 껍데기 {envelopes}개"
    if errors:
        say(f"오류 {len(errors)}건, 경고 {len(warnings)}건 ({seen}, {mocks_dir})")
        return 1
    say(f"ok: {seen}" + (f", 경고 {len(warnings)}건" if warnings else "") + f" ({mocks_dir})")
    return 0


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "--check":
        return run_check(args[1:])
    if args and args[0] in ("-h", "--help"):
        say("사용: python3 server.py              서버를 띄운다(환경 변수는 README 의 표)\n"
            "      python3 server.py --check [MOCKS_DIR]  서버를 띄우지 않고 mocks 를 검사한다")
        return 0
    if args:
        print(f"server.py: 모르는 인자: {' '.join(args)}\n{CHECK_USAGE}", file=sys.stderr, end="")
        return 2
    try:
        httpd, config = create_server()
    except ConfigError as e:  # traceback 없이 한 줄(C1). 배너를 찍기 전이라 첫 줄을 기다리는 쪽은 서버가 끝난 것으로 안다
        print(f"server.py: {escape_log(str(e))}", file=sys.stderr)
        return 2
    port = httpd.server_address[1]
    # 첫 줄의 모양은 그대로 둔다. PORT=0 으로 띄운 쪽이 이 줄에서 포트를 읽고 파이프를 닫을 수 있다. 경고는 그 뒤에 찍는다.
    say(f"mock-server: http://localhost:{port}\n"
        f"  mocks: {config['mocks_dir']}\n"
        f"  ticket header: {config['ticket_header']}\n"
        f"  listen: {config['host']}:{port}\n"
        f"  routes: http://localhost:{port}/_mock/routes"
        + (f"\n  default ticket: {config['default_ticket']} (티켓 헤더가 없는 요청)" if config["default_ticket"] else "")
        + ("\n  strict: 응답 파일이 없으면 404 오류 (STRICT=1)" if config["strict"] else ""))
    for line in startup_warnings(config["mocks_dir"]):
        say(f"  경고: {escape_log(line)}")
    # SIGTERM(스크립트의 kill)도 Ctrl-C 와 같은 길로 끝낸다: 듣던 소켓을 닫고 종료 코드 0.
    # 처리기 안에서 httpd.shutdown() 을 부르면 serve_forever 를 도는 이 스레드가 자기를 기다리다 멈추므로 예외를 낸다.
    # 신호 처리기는 메인 스레드에서만 걸 수 있다(다른 스레드에서 main() 을 부르면 ValueError).
    in_main = threading.current_thread() is threading.main_thread()
    if in_main:
        signal.signal(signal.SIGTERM, _interrupt)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    httpd.server_close()
    if not in_main:  # 다른 스레드에서 부른 쪽(끝내는 것은 그쪽 몫)은 프로세스를 끝내지 않는다
        return 0
    # 인터프리터 종료(표준 출력 flush, 스레드 정리)를 거치지 않고 바로 끝낸다. 표준 출력이 아무도 읽지 않는 파이프라
    # 요청 스레드가 say 의 flush 에서 막혀 있으면, 종료 중의 flush 가 그 스레드를 기다려 프로세스가 끝나지 않았다(E18).
    # 줄은 say 가 쓸 때마다 flush 하므로 여기서 버리는 것은 막혀 있던 줄뿐이다. 여기서는 say 를 부르지 않는다(_SAY_LOCK).
    os._exit(0)


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def startup_warnings(mocks_dir):
    """기동할 때 알릴 것: 쓰이지 않는 티켓 폴더(대문자가 아닌 이름, C2)."""
    out = []
    for name in sorted(os.listdir(mocks_dir)):
        if name != name.upper() and TICKET_RE.fullmatch(name) and os.path.isdir(os.path.join(mocks_dir, name)):
            out.append(f"티켓 폴더 {name} 는 대문자가 아니라 쓰이지 않음 → {name.upper()} 로 바꾼다 "
                       "(서버는 티켓을 대문자로 바꾸고 폴더 이름을 대소문자까지 비교한다)")
    return out


if __name__ == "__main__":
    sys.exit(main())
