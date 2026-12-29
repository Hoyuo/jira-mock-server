"""목 서버 테스트. 실행: python3 -m unittest -v"""
import http.client
import io
import json
import os
import re
import select
import shutil
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import quote

import server
from server import MAX_JSON_DEPTH, create_server

SERVER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")
# 서버가 읽는 설정 환경 변수. 이 셸에 export 된 값이 결과를 바꾸지 않게 비운다(빈 값은 기본값).
# PORT 는 넣지 않는다. 비우면 3000(사용자 서버 자리)이 되므로 서버를 띄우는 곳마다 직접 준다.
CLEAN_SETTINGS = {"MOCK_HOST": "", "MOCKS_DIR": "", "TICKET_HEADER": "", "SOCKET_TIMEOUT": "", "MAX_BODY_BYTES": "",
                  "ADMIN_ORIGINS": "", "STRICT": "", "DEFAULT_TICKET": ""}


def server_env(**settings):
    """별도 프로세스로 띄울 server.py 의 환경: 지금 환경에서 설정 변수를 비우고(CLEAN_SETTINGS) settings 를 얹는다."""
    env = dict(os.environ)
    env.update(CLEAN_SETTINGS)
    env.update(settings)
    return env


def raw_request(method, path, headers=None, body=b"", close=False):
    """요청 하나를 바이트로 만든다. headers 와 body 를 그대로 쓰므로 틀린 Content-Length 나 chunked 본문도 만들 수 있다.
    body 가 있고 headers 에 Content-Length 도 Transfer-Encoding 도 없으면 Content-Length 를 붙인다."""
    headers = dict(headers or {})
    lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1"] + [f"{k}: {v}" for k, v in headers.items()]
    if body and not any(k.lower() in ("content-length", "transfer-encoding") for k in headers):
        lines.append(f"Content-Length: {len(body)}")
    if close:
        lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


class _Replay(io.BytesIO):
    """받아 둔 바이트에서 응답을 차례로 읽게 한다. HTTPResponse 가 다 읽고 닫아도 다음 응답을 읽을 수 있게 close 를 무시한다."""

    def close(self):
        pass

    def makefile(self, *args, **kwargs):
        return self

class MockServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mocks_dir = tempfile.mkdtemp(prefix="mock-server-test-")
        w = cls.write
        w("common/_envelope.json", {"code": "OK", "data": "{{body}}"})
        w("common/attendance/clock-out.POST.json", {"clockedOutAt": "common"})
        w("common/me.GET.json", {"name": "common-me"})
        w("common/users/{id}.GET.json", {"id": "{{params.id}}", "label": "user-{{params.id}}", "page": "{{query.page}}"})
        w("common/users/me.GET.json", {"id": "exact-me"})
        w("ATT-1/attendance/clock-out.POST.json", {"_mock": {"status": 409}, "body": {"code": "ALREADY"}})
        w("ATT-2/_envelope.json", {"result": True, "payload": "{{body}}"})
        w("ATT-2/me.GET.json", {"name": "att2-me"})
        w("ATT-3/me.GET.json", {"_mock": {"status": 201, "headers": {"x-custom": "yes"}, "envelope": False}, "body": {"raw": True}})
        w("ATT-4/me.GET.json", "{ broken")
        w("common/graphql.POST.json", {"_cases": [
            {"when": {"body": {"operationName": "Me"}}, "body": {"me": {"id": 1}}},
            {"when": {"body": {"variables.id": 7}}, "body": {"post": {"id": 7}}},
            {"when": {"contains": "createExpense"}, "body": {"createExpense": {"ok": True}}},
        ]})
        with mock.patch.dict(os.environ, CLEAN_SETTINGS):
            cls.httpd, _ = create_server(port=0, mocks_dir=cls.mocks_dir, quiet=True, host="127.0.0.1")
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.mocks_dir, ignore_errors=True)

    @classmethod
    def write(cls, rel, value):
        path = os.path.join(cls.mocks_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(value, bytes) else "w"
        with open(path, mode, **({} if mode == "wb" else {"encoding": "utf-8"})) as f:
            f.write(value if isinstance(value, (str, bytes)) else json.dumps(value, ensure_ascii=False))

    def call(self, method, url, ticket=None, body=None, content_type="application/json", headers=None, port=None):
        h = dict(headers or {})
        if ticket:
            h["X-Jira-Ticket"] = ticket
        data = None
        if body is not None:
            data = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")
            h["Content-Type"] = content_type
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=10)
        conn.request(method, url, body=data, headers=h)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw
        return res.status, {k.lower(): v for k, v in res.getheaders()}, parsed, raw

    def raw_exchange(self, data, timeout=5, port=None):
        """data 를 연결 하나로 그대로 보내고, 서버가 연결을 닫을 때까지 받은 바이트를 그대로 돌려준다.
        서버가 닫아야 끝나므로 마지막 요청은 close=True 로 만든다. timeout 안에 닫지 않으면 socket.timeout 으로 실패한다."""
        received = b""
        with socket.create_connection(("127.0.0.1", port or self.port), timeout=timeout) as s:
            s.sendall(data)
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                received += chunk
        return received

    def exchange(self, data, timeout=5, port=None, methods=()):
        """data 를 연결 하나로 그대로 보내고, 서버가 연결을 닫을 때까지 받은 응답을 차례로 돌려준다.
        응답마다 (상태 코드, 헤더 dict(이름은 소문자), 파싱한 본문). 같은 연결에 요청을 여러 개 이어 보내는 테스트에 쓴다.
        서버가 닫아야 끝나므로 마지막 요청은 close=True 로 만든다. timeout 안에 닫지 않으면 socket.timeout 으로 실패한다.
        methods 는 요청마다의 메서드다(빠지면 GET). HEAD 응답은 content-length 가 있어도 본문이 없으므로 HEAD 를 알려 줘야
        다음 응답의 바이트를 본문으로 읽지 않는다."""
        received = self.raw_exchange(data, timeout, port)
        stream, out = _Replay(received), []
        while stream.tell() < len(received):
            res = http.client.HTTPResponse(stream, method=methods[len(out)] if len(out) < len(methods) else "GET")
            res.begin()
            raw = res.read()
            try:
                parsed = json.loads(raw) if raw else None
            except ValueError:
                parsed = raw
            out.append((res.status, {k.lower(): v for k, v in res.getheaders()}, parsed))
        return out

    def header_lines(self, method, path, ticket=None, headers=None):
        """요청 하나를 보내고 받은 바이트를 직접 나눈다: (상태 줄, [(이름 소문자, 값)], 본문 바이트).
        헤더를 dict 로 합치지 않으므로 같은 이름이 몇 번 나왔는지 볼 수 있다."""
        h = dict(headers or {})
        if ticket:
            h["X-Jira-Ticket"] = ticket
        raw = self.raw_exchange(raw_request(method, path, h, close=True))
        head, _, body = raw.partition(b"\r\n\r\n")
        status_line, *lines = head.decode("latin-1").split("\r\n")
        return status_line, [(k.strip().lower(), v.strip()) for k, v in (ln.split(":", 1) for ln in lines)], body

    def spawn(self, stdout, port, **extra_env):
        """server.py 를 별도 프로세스로 띄운다. 표준 출력은 stdout, 표준 오류는 임시 파일로 받는다.
        SIGINT 로 끝낼 수 있게 띄운다(이 테스트 프로세스가 SIGINT 를 무시하는 채로 시작했어도).
        PORT 는 늘 넘긴다(3000 은 사용자 서버 자리). 설정 변수는 비우고(server_env) MOCK_HOST 는 127.0.0.1 로 둔다."""
        env = server_env(PORT=str(port), MOCKS_DIR=self.mocks_dir, MOCK_HOST="127.0.0.1")
        env.update(extra_env)
        err = tempfile.TemporaryFile()
        self.addCleanup(err.close)
        old = signal.signal(signal.SIGINT, signal.default_int_handler)  # 잡는 핸들러는 exec 할 때 기본으로 돌아간다
        try:
            proc = subprocess.Popen([sys.executable, SERVER_PY], stdout=stdout, stderr=err, env=env)
        finally:
            signal.signal(signal.SIGINT, old)
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        return proc, err

    def stop(self, proc, err):
        """SIGINT 로 끝내고 (종료 코드, 표준 오류 내용)을 돌려준다."""
        proc.send_signal(signal.SIGINT)
        code = proc.wait(timeout=10)
        err.seek(0)
        return code, err.read().decode("utf-8", errors="replace")

    def launch(self, **extra_env):
        """server.py 를 PORT=0 으로 띄우고 배너 첫 줄에서 포트를 읽는다. (proc, err, 표준 출력 파일 경로, 포트).
        표준 출력은 파일로 받으므로 로그 줄을 나중에 읽을 수 있다(read_out)."""
        fd, out = tempfile.mkstemp(prefix="mock-server-out-")
        self.addCleanup(os.remove, out)
        with os.fdopen(fd, "wb") as f:
            proc, err = self.spawn(f, 0, PYTHONUNBUFFERED="1", **extra_env)
        deadline = time.time() + 10
        while True:
            m = re.match(r"^mock-server: http://localhost:(\d+)$", self.read_out(out).split("\n", 1)[0])
            if m:
                return proc, err, out, int(m.group(1))
            self.assertIsNone(proc.poll(), "서버가 뜨지 않고 끝났다: " + self.read_out(out))
            self.assertLess(time.time(), deadline, "10초 안에 배너가 없다")
            time.sleep(0.05)

    @staticmethod
    def read_out(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def extra_server(self, quiet=True, **env):
        """설정을 바꾼 서버를 이 프로세스에 하나 더 띄우고 포트를 돌려준다. 설정은 load_config 가 읽는 환경 변수로 준다.
        포트는 늘 0(빈 포트)이다."""
        with mock.patch.dict(os.environ, {**CLEAN_SETTINGS, **env}):
            httpd, _ = create_server(port=0, mocks_dir=self.mocks_dir, quiet=quiet, host="127.0.0.1")
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        def stop():
            httpd.shutdown()
            httpd.server_close()

        self.addCleanup(stop)
        return httpd.server_address[1]

    def captured_log(self):
        """quiet 가 아닌 서버의 로그 줄을 모은다. 테스트가 끝날 때까지 server.say 를 바꿔 끼운다."""
        lines = []
        patcher = mock.patch("server.say", lines.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        return lines

    def wait_until(self, check, timeout=5, msg=""):
        deadline = time.time() + timeout
        while not check():
            self.assertLess(time.time(), deadline, msg)
            time.sleep(0.02)

    # ---- 기본 ----

    def test_헤더_없으면_공통_응답을_공통_껍데기에_싸서_준다(self):
        status, headers, body, _ = self.call("POST", "/attendance/clock-out")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"code": "OK", "data": {"clockedOutAt": "common"}})
        self.assertEqual(headers["x-mock-scope"], "common")

    def test_티켓_응답이_공통보다_우선하고_4xx는_껍데기_없음(self):
        status, _, body, _ = self.call("POST", "/attendance/clock-out", "ATT-1")
        self.assertEqual(status, 409)
        self.assertEqual(body, {"code": "ALREADY"})

    def test_티켓_폴더에_없는_endpoint는_공통으로(self):
        status, _, body, _ = self.call("GET", "/me", "ATT-1")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"code": "OK", "data": {"name": "common-me"}})

    def test_티켓_헤더_대소문자_무시(self):
        self.assertEqual(self.call("POST", "/attendance/clock-out", "att-1")[0], 409)

    def test_티켓_envelope가_공통_envelope를_덮어씀(self):
        self.assertEqual(self.call("GET", "/me", "ATT-2")[2], {"result": True, "payload": {"name": "att2-me"}})
        self.assertEqual(self.call("POST", "/attendance/clock-out", "ATT-2")[2],
                         {"result": True, "payload": {"clockedOutAt": "common"}})

    def test_mock으로_상태코드_헤더_껍데기끄기(self):
        status, headers, body, _ = self.call("GET", "/me", "ATT-3")
        self.assertEqual(status, 201)
        self.assertEqual(headers["x-custom"], "yes")
        self.assertEqual(body, {"raw": True})

    def test_경로_파라미터_쿼리_치환과_정확한_경로_우선(self):
        self.assertEqual(self.call("GET", "/users/42?page=3")[2]["data"], {"id": "42", "label": "user-42", "page": "3"})
        self.assertEqual(self.call("GET", "/users/me")[2]["data"], {"id": "exact-me"})

    def test_어디에도_없는_endpoint는_200과_빈_JSON(self):
        for ticket in ("ATT-1", None):
            status, headers, body, _ = self.call("GET", "/nope", ticket)
            self.assertEqual(status, 200)
            self.assertEqual(body, {})
            self.assertEqual(headers["x-mock-file"], "none")

    def test_메서드가_다르면_매칭하지_않음(self):
        self.assertEqual(self.call("GET", "/attendance/clock-out")[2], {})

    def test_파일을_추가하면_재시작_없이_응답(self):
        self.assertEqual(self.call("GET", "/brand-new", "ATT-9")[2], {})
        self.write("ATT-9/brand-new.GET.json", {"fresh": True})
        status, _, body, _ = self.call("GET", "/brand-new", "ATT-9")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"], {"fresh": True})

    # ---- 응답 파일 이름: <endpoint>.<METHOD>.json ----

    def test_같은_endpoint도_메서드마다_파일이_따로(self):
        for m in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            self.write(f"common/orders.{m}.json", {"method": m})
        for m in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            _, headers, body, _ = self.call(m, "/orders")
            self.assertEqual(body["data"], {"method": m})
            self.assertEqual(headers["x-mock-file"], f"common/orders.{m}.json")

    def test_endpoint의_슬래시는_폴더_마지막_세그먼트가_파일_이름(self):
        self.write("common/users/{id}/posts.GET.json", {"owner": "{{params.id}}"})
        self.write("common/users.GET.json", ["u1", "u2"])
        _, headers, body, _ = self.call("GET", "/users/7/posts")
        self.assertEqual(body["data"], {"owner": "7"})
        self.assertEqual(headers["x-mock-file"], "common/users/{id}/posts.GET.json")
        self.assertEqual(self.call("GET", "/users")[2]["data"], ["u1", "u2"], "users.GET.json 과 users/ 폴더는 같이 있어도 된다")

    def test_폴더_안에_METHOD_json만_두는_구조는_읽지_않음(self):
        self.write("common/legacy/GET.json", {"old": True})
        self.assertEqual(self.call("GET", "/legacy")[2], {})
        self.assertNotIn("GET /legacy", self.call("GET", "/_mock/routes")[2]["common"])

    def test_파일_이름의_메서드는_대소문자_무시_경로는_구분(self):
        self.write("common/lower-case.post.json", {"ok": True})
        self.assertEqual(self.call("POST", "/lower-case")[2]["data"], {"ok": True})
        self.assertIn("POST /lower-case", self.call("GET", "/_mock/routes")[2]["common"])
        self.assertEqual(self.call("POST", "/Lower-Case")[2], {})
        self.assertEqual(self.call("GET", "/ME")[2], {})

    def test_endpoint_이름에_점이_있어도_됨(self):
        self.write("common/v1/items.json.GET.json", {"dotted": True})
        self.assertEqual(self.call("GET", "/v1/items.json")[2]["data"], {"dotted": True})
        self.assertIn("GET /v1/items.json", self.call("GET", "/_mock/routes")[2]["common"])
        self.assertEqual(self.call("GET", "/v1/items")[2], {})

    def test_정확한_이름에_그_메서드_파일이_없으면_param_파일로(self):
        self.write("common/users/{id}.DELETE.json", {"deleted": "{{params.id}}"})
        self.assertEqual(self.call("DELETE", "/users/me")[2]["data"], {"deleted": "me"})

    def test_정확한_이름의_폴더가_막다른_길이면_param_폴더로(self):
        self.write("common/teams/core/members.GET.json", ["exact"])
        self.write("common/teams/{team}/settings.GET.json", {"team": "{{params.team}}"})
        self.assertEqual(self.call("GET", "/teams/core/members")[2]["data"], ["exact"])
        self.assertEqual(self.call("GET", "/teams/core/settings")[2]["data"], {"team": "core"})

    def test_한_티켓에만_있는_endpoint는_다른_티켓에_안_보임(self):
        self.write("ATT-10/only-here.GET.json", {"mine": True})
        self.assertEqual(self.call("GET", "/only-here", "ATT-10")[2]["data"], {"mine": True})
        for ticket in ("ATT-11", None):
            _, headers, body, _ = self.call("GET", "/only-here", ticket)
            self.assertEqual((body, headers["x-mock-file"]), ({}, "none"))

    def test_티켓의_param_파일이_공통의_정확한_이름보다_먼저(self):
        self.write("ATT-12/users/{id}.GET.json", {"from": "ticket", "id": "{{params.id}}"})
        _, headers, body, _ = self.call("GET", "/users/me", "ATT-12")
        self.assertEqual(body["data"], {"from": "ticket", "id": "me"})
        self.assertEqual(headers["x-mock-scope"], "ATT-12")

    def test_공통_endpoint를_한_티켓에서만_404로_없앰(self):
        self.write("ATT-6/me.GET.json", {"_mock": {"status": 404}})
        status, _, _, raw = self.call("GET", "/me", "ATT-6")
        self.assertEqual((status, raw), (404, b""))
        self.assertEqual(self.call("GET", "/me", "ATT-1")[0], 200, "다른 티켓은 그대로 공통 응답")

    def test_루트_경로에는_응답_파일을_둘_수_없음(self):
        self.write("common/GET.json", {"root": True})
        self.write("common/.GET.json", {"root": True})
        self.assertEqual(self.call("GET", "/")[2], {})

    def test_티켓_형식이_아니면_400(self):
        self.assertEqual(self.call("GET", "/me", "../etc")[0], 400)
        self.assertEqual(self.call("GET", "/me", "common")[0], 400)

    def test_폴더를_벗어나는_경로는_400(self):
        self.assertEqual(self.call("GET", "/users/..%2F..%2Fsecret")[0], 400)
        self.assertEqual(self.call("GET", "/../secret")[0], 400)

    def test_밑줄로_시작하는_경로도_endpoint(self):
        self.write("common/_search.GET.json", {"hits": 1})
        status, _, body, _ = self.call("GET", "/_search")
        self.assertEqual(status, 200)
        self.assertEqual(body["data"], {"hits": 1})
        self.assertEqual(self.call("GET", "/_envelope.json")[2], {})

    def test_JSON이_깨져_있으면_500과_원인(self):
        status, _, body, _ = self.call("GET", "/me", "ATT-4")
        self.assertEqual(status, 500)
        self.assertIn("JSON 파싱 실패", body["mockError"])

    def test_routes는_티켓별_endpoint_목록(self):
        body = self.call("GET", "/_mock/routes")[2]
        self.assertIn("GET /me", body["common"])
        self.assertIn("POST /attendance/clock-out", body["ATT-1"])
        self.assertEqual(sorted(self.call("GET", "/_mock/routes?ticket=att-2")[2]), ["ATT-2", "common"])

    def test_OPTIONS는_CORS_허용(self):
        status, headers, _, _ = self.call("OPTIONS", "/me")
        self.assertEqual(status, 204)
        self.assertEqual(headers["access-control-allow-origin"], "*")

    # ---- _cases ----

    def test_cases_요청_본문별_응답_로그인_계정(self):
        self.write("common/login.POST.json", {"_cases": [
            {"when": {"body": {"email": "locked@x.com"}}, "_mock": {"status": 423}, "body": {"code": "LOCKED"}},
            {"when": {"body": {"email": "new@x.com"}}, "body": {"firstLogin": True}},
            {"body": {"token": "ok-{{body.email}}"}},
        ]})
        status, _, body, _ = self.call("POST", "/login", body={"email": "locked@x.com", "pw": "1"})
        self.assertEqual((status, body), (423, {"code": "LOCKED"}))
        self.assertEqual(self.call("POST", "/login", body={"email": "new@x.com"})[2]["data"], {"firstLogin": True})
        self.assertEqual(self.call("POST", "/login", body={"email": "a@x.com"})[2]["data"], {"token": "ok-a@x.com"})

    def test_cases_GraphQL_operationName_점경로_contains(self):
        q = lambda b: self.call("POST", "/graphql", body=b)[2]  # noqa: E731
        self.assertEqual(q({"operationName": "Me", "query": "query Me { me { id } }"})["data"], {"me": {"id": 1}})
        self.assertEqual(q({"query": "{ post(id: $id) }", "variables": {"id": 7}})["data"], {"post": {"id": 7}})
        self.assertEqual(q({"query": "mutation { createExpense(x: 1) { ok } }"})["data"], {"createExpense": {"ok": True}})
        self.assertEqual(q({"query": "{ other }"}), {})

    def test_cases_쿼리_헤더로_고르고_안맞으면_common으로(self):
        self.write("common/items.GET.json", {"_cases": [{"body": ["common"]}]})
        self.write("ATT-5/items.GET.json", {"_cases": [
            {"when": {"query": {"status": "done"}}, "body": ["done-1"]},
            {"when": {"headers": {"Accept-Language": "en"}}, "body": ["english"]},
        ]})
        self.assertEqual(self.call("GET", "/items?status=done", "ATT-5")[2]["data"], ["done-1"])
        self.assertEqual(self.call("GET", "/items", "ATT-5", headers={"Accept-Language": "en"})[2]["data"], ["english"])
        self.assertEqual(self.call("GET", "/items?status=open", "ATT-5")[2]["data"], ["common"])

    def test_form_urlencoded_본문도_비교(self):
        self.write("common/oauth/token.POST.json",
                   {"_cases": [{"when": {"body": {"grant_type": "refresh_token"}}, "body": {"refreshed": True}}]})
        body = self.call("POST", "/oauth/token", body="grant_type=refresh_token&x=1",
                         content_type="application/x-www-form-urlencoded")[2]
        self.assertEqual(body["data"], {"refreshed": True})

    def test_form_타입이어도_JSON_본문이면_JSON으로(self):
        body = self.call("POST", "/graphql", body={"operationName": "Me"},
                         content_type="application/x-www-form-urlencoded")[2]
        self.assertEqual(body["data"], {"me": {"id": 1}})

    def test_JSON이_아닌_요청_본문도_500이_아님(self):
        self.assertEqual(self.call("POST", "/login", body="{not json")[0], 200)

    def test_숫자와_불리언은_JS처럼_문자열_비교(self):
        self.write("common/flags.POST.json", {"_cases": [{"when": {"body": {"on": "true", "n": "7"}}, "body": {"hit": 1}}]})
        self.assertEqual(self.call("POST", "/flags", body={"on": True, "n": 7.0})[2]["data"], {"hit": 1})

    # ---- _sequence ----

    def test_sequence_순서대로_마지막_반복_티켓별_카운터(self):
        self.write("common/profile.GET.json", {"_sequence": [
            {"_mock": {"status": 401}, "body": {"code": "TOKEN_EXPIRED"}},
            {"body": {"name": "after-refresh"}},
        ]})
        self.call("POST", "/_mock/reset")
        self.assertEqual(self.call("GET", "/profile", "ATT-7")[0], 401)
        self.assertEqual(self.call("GET", "/profile", "ATT-8")[0], 401, "다른 티켓은 처음부터")
        self.assertEqual(self.call("GET", "/profile", "ATT-7")[2]["data"], {"name": "after-refresh"})
        self.assertEqual(self.call("GET", "/profile", "ATT-7")[2]["data"], {"name": "after-refresh"})
        self.call("POST", "/_mock/reset")
        self.assertEqual(self.call("GET", "/profile", "ATT-7")[0], 401, "reset 후 처음부터")

    # ---- 시나리오: {티켓}/_scenarios/{이름}/ 이 티켓 폴더보다 먼저 ----

    def test_시나리오를_고르면_그_폴더가_먼저_해제하면_원래대로(self):
        self.write("ATT-20/state.GET.json", {"n": 1})
        self.write("ATT-20/_scenarios/2/state.GET.json", {"n": 2})
        _, headers, body, _ = self.call("GET", "/state", "ATT-20")
        self.assertEqual((body["data"], headers["x-mock-file"]), ({"n": 1}, "ATT-20/state.GET.json"))
        self.assertNotIn("x-mock-scenario", headers)
        status, _, body, _ = self.call("POST", "/_mock/scenario/2", "ATT-20")
        self.assertEqual((status, body), (200, {"ticket": "ATT-20", "scenario": "2"}))
        _, headers, body, _ = self.call("GET", "/state", "ATT-20")
        self.assertEqual(body["data"], {"n": 2})
        self.assertEqual(headers["x-mock-file"], "ATT-20/_scenarios/2/state.GET.json")
        self.assertEqual((headers["x-mock-scope"], headers["x-mock-scenario"]), ("ATT-20/_scenarios/2", "2"))
        self.assertEqual(self.call("DELETE", "/_mock/scenario", "ATT-20")[2], {"ticket": "ATT-20", "scenario": None})
        self.assertEqual(self.call("GET", "/state", "ATT-20")[2]["data"], {"n": 1})

    def test_시나리오_폴더에_없는_endpoint는_티켓_그다음_common(self):
        self.write("ATT-21/only-ticket.GET.json", {"from": "ticket"})
        self.write("ATT-21/_scenarios/x/other.GET.json", {"from": "scenario"})
        self.call("POST", "/_mock/scenario/x", "ATT-21")
        _, headers, body, _ = self.call("GET", "/only-ticket", "ATT-21")
        self.assertEqual((body["data"], headers["x-mock-scope"], headers["x-mock-scenario"]), ({"from": "ticket"}, "ATT-21", "x"))
        _, headers, body, _ = self.call("GET", "/me", "ATT-21")
        self.assertEqual((body["data"], headers["x-mock-scope"]), ({"name": "common-me"}, "common"))
        _, headers, body, _ = self.call("GET", "/nothing", "ATT-21")
        self.assertEqual((body, headers["x-mock-file"], headers["x-mock-scenario"]), ({}, "none", "x"))

    def test_시나리오는_티켓마다_따로(self):
        for t in ("ATT-22", "ATT-23"):
            self.write(f"{t}/state.GET.json", {"n": 1})
            self.write(f"{t}/_scenarios/2/state.GET.json", {"n": 2})
        self.call("POST", "/_mock/scenario/2", "ATT-22")
        self.assertEqual(self.call("GET", "/state", "ATT-22")[2]["data"], {"n": 2})
        self.assertEqual(self.call("GET", "/state", "ATT-23")[2]["data"], {"n": 1}, "다른 티켓은 그대로")
        self.assertNotIn("x-mock-scenario", self.call("GET", "/me")[1], "티켓이 없으면 시나리오도 없다")

    def test_없는_시나리오를_고르면_404와_고를_수_있는_목록(self):
        self.write("ATT-24/_scenarios/a/x.GET.json", {})
        self.write("ATT-24/_scenarios/b/x.GET.json", {})
        self.write("ATT-24/_scenarios/한글/x.GET.json", {})
        status, _, body, _ = self.call("POST", "/_mock/scenario/c", "ATT-24")
        self.assertEqual(status, 404)
        self.assertEqual(body["scenarios"], ["a", "b"], "이름 규칙(영문·숫자·-·_)에 맞지 않는 폴더는 시나리오로 세지 않는다")
        self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-24")[2],
                         {"ticket": "ATT-24", "scenario": None, "scenarios": ["a", "b"]})

    def test_시나리오_API는_티켓_헤더가_필요하고_메서드를_가림(self):
        self.assertEqual(self.call("POST", "/_mock/scenario/a")[0], 400)
        self.assertEqual(self.call("GET", "/_mock/scenario")[0], 400)
        self.assertEqual(self.call("PUT", "/_mock/scenario/a", "ATT-24")[0], 405)
        self.assertEqual(self.call("POST", "/_mock/scenario", "ATT-24")[0], 405)

    def test_응답의_mock_scenario로_다음_응답을_바꿈(self):
        # 퇴근하면 done 시나리오로 넘어가서 다시 퇴근하면 409, 오늘 상태도 바뀐다. 취소(null)하면 기본으로.
        self.write("ATT-25/work/today.GET.json", {"state": "WORKING"})
        self.write("ATT-25/work/clock-out.POST.json", {"_mock": {"scenario": "done"}, "body": {"ok": True}})
        self.write("ATT-25/_scenarios/done/work/today.GET.json", {"state": "OFF"})
        self.write("ATT-25/_scenarios/done/work/clock-out.POST.json", {"_mock": {"status": 409}, "body": {"code": "ALREADY"}})
        self.write("ATT-25/_scenarios/done/work/cancel.POST.json", {"_mock": {"scenario": None}, "body": {"canceled": True}})
        self.assertEqual(self.call("GET", "/work/today", "ATT-25")[2]["data"], {"state": "WORKING"})
        status, headers, _, _ = self.call("POST", "/work/clock-out", "ATT-25")
        self.assertEqual(status, 200)
        self.assertNotIn("x-mock-scenario", headers, "헤더는 이 응답을 고를 때의 시나리오")
        self.assertEqual(self.call("GET", "/work/today", "ATT-25")[2]["data"], {"state": "OFF"}, "다른 endpoint도 바뀐다")
        self.assertEqual(self.call("POST", "/work/clock-out", "ATT-25")[0], 409)
        self.assertEqual(self.call("POST", "/work/cancel", "ATT-25")[0], 200)
        self.assertEqual(self.call("GET", "/work/today", "ATT-25")[2]["data"], {"state": "WORKING"}, "null 이면 기본으로")

    def test_mock_scenario_이름이_틀리면_500이고_시나리오는_그대로(self):
        self.write("ATT-26/bad.GET.json", {"_mock": {"scenario": "띄어 쓴 이름"}, "body": {}})
        self.write("ATT-26/newline.GET.json", {"_mock": {"scenario": "s\n"}, "body": {}})
        for path in ("/bad", "/newline"):  # 끝의 줄바꿈이 헤더로 나가면 응답이 깨진다
            status, _, body, _ = self.call("GET", path, "ATT-26")
            self.assertEqual(status, 500, path)
            self.assertIn("_mock.scenario", body["mockError"])
        self.assertIsNone(self.call("GET", "/_mock/scenario", "ATT-26")[2]["scenario"])

    def test_시나리오의_envelope가_티켓_envelope보다_먼저(self):
        self.write("ATT-27/_envelope.json", {"layer": "ticket", "v": "{{body}}"})
        self.write("ATT-27/_scenarios/s/_envelope.json", {"layer": "scenario", "v": "{{body}}"})
        self.assertEqual(self.call("GET", "/me", "ATT-27")[2], {"layer": "ticket", "v": {"name": "common-me"}})
        self.call("POST", "/_mock/scenario/s", "ATT-27")
        self.assertEqual(self.call("GET", "/me", "ATT-27")[2], {"layer": "scenario", "v": {"name": "common-me"}})

    def test_요청_경로로는_시나리오_폴더에_닿지_않음(self):
        self.write("ATT-28/_scenarios/s/secret.GET.json", {"hidden": True})
        self.assertEqual(self.call("GET", "/_scenarios/s/secret", "ATT-28")[2], {})

    def test_routes에_시나리오_폴더가_따로_나옴(self):
        self.write("ATT-29/visible.GET.json", {})
        self.write("ATT-29/_scenarios/s/secret.GET.json", {})
        body = self.call("GET", "/_mock/routes?ticket=ATT-29")[2]
        self.assertEqual(sorted(body), ["ATT-29", "ATT-29/_scenarios/s", "common"])
        self.assertEqual(body["ATT-29"], ["GET /visible"], "티켓 목록에는 시나리오 파일이 섞이지 않는다")
        self.assertEqual(body["ATT-29/_scenarios/s"], ["GET /secret"])

    def test_reset은_그_티켓의_카운터와_시나리오만_지움(self):
        for t in ("ATT-31", "ATT-310"):  # 키 앞부분이 겹치는 티켓끼리도 섞이지 않아야 한다
            self.write(f"{t}/count.GET.json", {"_sequence": [{"body": 1}, {"body": 2}]})
            self.write(f"{t}/_scenarios/s/other.GET.json", {})
            self.call("POST", "/_mock/scenario/s", t)
            self.call("GET", "/count", t)  # 1 을 받았으니 다음은 2
        status, _, body, _ = self.call("POST", "/_mock/reset", "ATT-31")
        self.assertEqual((status, body), (200, {"reset": True, "ticket": "ATT-31"}))
        self.assertEqual(self.call("GET", "/count", "ATT-31")[2]["data"], 1, "이 티켓은 처음부터")
        self.assertIsNone(self.call("GET", "/_mock/scenario", "ATT-31")[2]["scenario"])
        self.assertEqual(self.call("GET", "/count", "ATT-310")[2]["data"], 2, "다른 티켓의 카운터는 그대로")
        self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-310")[2]["scenario"], "s", "다른 티켓의 시나리오도 그대로")
        self.call("POST", "/_mock/reset")
        self.assertIsNone(self.call("GET", "/_mock/scenario", "ATT-310")[2]["scenario"], "헤더 없는 reset 은 모든 티켓")

    # ---- 파일, 기타 ----

    def test_mock_file은_파일을_그대로_보내고_밖은_막음(self):
        self.write("common/files/report.pdf", b"%PDF-1.4 fake")
        self.write("common/files/report.GET.json", {"_mock": {"file": "report.pdf"}})
        _, headers, _, raw = self.call("GET", "/files/report")
        self.assertEqual(headers["content-type"], "application/pdf")
        self.assertEqual(raw, b"%PDF-1.4 fake")
        self.write("common/evil.GET.json", {"_mock": {"file": "../../../etc/hosts"}})
        self.assertEqual(self.call("GET", "/evil")[0], 500)

    def test_껍데기와_mock_file은_이름을_대소문자까지_비교(self):
        # 대소문자를 가리지 않는 파일 시스템(macOS 기본)에서도 Linux 와 같은 결과여야 한다
        self.write("ATT-142/_Envelope.json", {"wrapped": "{{body}}"})
        self.write("ATT-142/me.GET.json", {"a": 1})
        self.assertEqual(self.call("GET", "/me", "ATT-142")[2], {"code": "OK", "data": {"a": 1}},
                         "_Envelope.json 은 껍데기가 아니다. common 의 껍데기를 쓴다")
        self.write("ATT-142/files/doc.pdf", b"%PDF")
        for path, name, near in (("/doc", "files/Doc.PDF", "doc.pdf"), ("/dir", "Files/doc.pdf", "files")):
            self.write(f"ATT-142{path}.GET.json", {"_mock": {"file": name}})
            with self.subTest(name):
                status, _, body, _ = self.call("GET", path, "ATT-142")
                self.assertEqual(status, 500)
                self.assertEqual(body["mockError"], f"ATT-142{path}.GET.json: _mock.file 의 대소문자가 실제와 다름: {name} "
                                                    f"({near} 가 있음. 이름은 대소문자까지 같게 쓴다)")
        self.write("ATT-142/ok.GET.json", {"_mock": {"file": "files/../files/doc.pdf"}})
        self.assertEqual(self.call("GET", "/ok", "ATT-142")[3], b"%PDF")

    def test_최상위_배열과_body_필드가_있는_일반_응답은_그대로(self):
        self.write("common/arr.GET.json", [1, 2])
        self.write("common/post.GET.json", {"title": "t", "body": "content"})
        self.assertEqual(self.call("GET", "/arr")[2]["data"], [1, 2])
        self.assertEqual(self.call("GET", "/post")[2]["data"], {"title": "t", "body": "content"})

    def test_HEAD는_본문_없이_GET과_같은_상태(self):
        status, headers, _, raw = self.call("HEAD", "/me")
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"")
        self.assertEqual(headers["x-mock-file"], "common/me.GET.json")

    # ---- 응답 헤더 조립과 전송 (A2, A3, A4, A7) ----

    def test_latin1로_못_쓰는_헤더_값은_보내기_전에_500(self):
        self.write("ATT-60/note.GET.json", {"_mock": {"headers": {"x-note": "한글"}}, "body": {}})
        self.write("ATT-60/crlf.GET.json", {"_mock": {"headers": {"x-note": "a\r\nx-injected: 1"}}, "body": {}})
        self.write("ATT-60/한글.GET.json", {"ok": True})  # x-mock-file 에 한글이 들어간다
        for path, name in (("/note", "x-note"), ("/crlf", "x-note"), ("/" + quote("한글"), "x-mock-file")):
            with self.subTest(path):
                raw = self.raw_exchange(raw_request("GET", path, {"X-Jira-Ticket": "ATT-60"}, close=True))
                self.assertTrue(raw.startswith(b"HTTP/1.1 500 "), raw[:120])
                self.assertEqual(len(re.findall(rb"(?m)^HTTP/1\.1 ", raw)), 1, "상태 줄은 하나")
                self.assertNotIn(b"x-injected", raw.partition(b"\r\n\r\n")[0], "줄바꿈이 헤더를 늘리지 않는다")
                body = json.loads(raw.partition(b"\r\n\r\n")[2])
                self.assertIn(name, body["mockError"])
                res = self.exchange(raw_request("GET", path, {"X-Jira-Ticket": "ATT-60"}) + raw_request("GET", "/me", close=True))
                self.assertEqual([r[0] for r in res], [500, 200], "같은 연결의 다음 요청도 정상")

    def test_mock_headers의_이름은_대소문자와_상관없이_기본_헤더를_덮어씀(self):
        self.write("ATT-61/csv.GET.json", {"_mock": {"envelope": False, "headers": {
            "Content-Type": "text/csv", "Access-Control-Allow-Origin": "http://fixed.test",
            "Content-Length": "999", "Date": "fixed"}}, "body": "a,b"})
        status_line, lines, body = self.header_lines("GET", "/csv", "ATT-61", {"Origin": "http://localhost:5173"})
        self.assertTrue(status_line.startswith("HTTP/1.1 200"), status_line)
        names = [n for n, _ in lines]
        for name in ("content-type", "access-control-allow-origin", "content-length", "date", "server"):
            self.assertEqual(names.count(name), 1, name)
        d = dict(lines)
        self.assertEqual((d["content-type"], d["access-control-allow-origin"], d["date"]),
                         ("text/csv", "http://fixed.test", "fixed"))
        self.assertEqual((d["content-length"], body), ("3", b"a,b"), "content-length 는 서버가 정한다")

    def test_204_205_304는_본문을_보내지_않아_같은_연결의_다음_응답이_멀쩡함(self):
        for status in (304, 204, 205):
            self.write(f"ATT-62/s{status}.GET.json", {"_mock": {"status": status}, "body": {"x": 1}})
            with self.subTest(status):
                raw = self.raw_exchange(raw_request("GET", f"/s{status}", {"X-Jira-Ticket": "ATT-62"}, close=True))
                head, _, rest = raw.partition(b"\r\n\r\n")
                self.assertTrue(head.startswith(b"HTTP/1.1 %d " % status), head[:40])
                self.assertEqual(rest, b"", "본문이 없다")
                if status == 205:  # 본문이 없다는 것을 길이로 알린다. 없으면 keep-alive 클라이언트가 연결이 닫히기를 기다린다
                    self.assertIn(b"\r\ncontent-length: 0\r\n", head.lower() + b"\r\n")
                elif status == 204:
                    self.assertNotIn(b"\r\ncontent-length:", head.lower(), "204 에는 content-length 를 달지 않는다")
                res = self.exchange(raw_request("GET", f"/s{status}", {"X-Jira-Ticket": "ATT-62"})
                                    + raw_request("GET", "/me", close=True))
                self.assertEqual([r[0] for r in res], [status, 200])
                self.assertEqual(res[1][2], {"code": "OK", "data": {"name": "common-me"}})

    def test_1xx_상태는_응답_파일_오류(self):
        # 1xx 는 최종 응답이 아니라서 클라이언트가 그 뒤의 응답을 기다리다 멈춘다(curl, http.client). 형식 검사에서 막는다
        self.write("ATT-62/s101.GET.json", {"_mock": {"status": 101}, "body": {"x": 1}})
        status, headers, body, _ = self.call("GET", "/s101", "ATT-62")
        self.assertEqual((status, headers["x-mock-file"]), (500, "ATT-62/s101.GET.json"))
        self.assertEqual(body["mockError"], "ATT-62/s101.GET.json: _mock.status: 200~599 의 정수여야 함: 101")

    def test_mock_headers의_배열_값은_한_줄씩(self):
        self.write("ATT-63/cookie.GET.json", {"_mock": {"headers": {"Set-Cookie": ["a=1; Path=/", "b=2"]}}, "body": {}})
        _, lines, _ = self.header_lines("GET", "/cookie", "ATT-63")
        self.assertEqual([v for n, v in lines if n == "set-cookie"], ["a=1; Path=/", "b=2"])
        self.assertIn("set-cookie", dict(lines)["access-control-expose-headers"].split(", "))

    # ---- 상태는 응답을 보낸 뒤에 바뀐다 (A9) ----

    def test_응답을_받기_전에_연결을_닫으면_카운터와_시나리오가_그대로(self):
        self.write("ATT-64/seq.GET.json", {"_sequence": [{"_mock": {"delayMs": 300}, "body": 1}, {"body": 2}]})
        self.write("ATT-64/switch.POST.json", {"_mock": {"delayMs": 300, "scenario": "s"}, "body": {}})
        self.write("ATT-64/_scenarios/s/other.GET.json", {})
        for how in ("FIN", "RST"):
            with self.subTest(how):
                self.call("POST", "/_mock/reset", "ATT-64")
                for method, path in (("GET", "/seq"), ("POST", "/switch")):
                    s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
                    s.sendall(raw_request(method, path, {"X-Jira-Ticket": "ATT-64"}))
                    time.sleep(0.1)  # 서버가 요청을 읽고 대기에 들어간 뒤에 닫는다
                    if how == "RST":
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    s.close()
                time.sleep(0.6)  # 서버가 대기를 마치고 보내려 할 때까지
                scenario = self.call("GET", "/_mock/scenario", "ATT-64")[2]["scenario"]
                self.assertEqual((scenario, self.call("GET", "/seq", "ATT-64")[2]["data"]), (None, 1),
                                 "시나리오는 그대로이고 다시 보내면 같은 항목")

    def test_오류로_바뀐_응답은_카운터와_시나리오를_넘기지_않음(self):
        self.write("ATT-65/seq.GET.json", {"_sequence": [
            {"_mock": {"headers": {"x-note": "한글"}, "scenario": "s"}, "body": 1}, {"body": 2}]})
        self.write("ATT-65/_scenarios/s/other.GET.json", {})
        for _ in range(2):
            raw = self.raw_exchange(raw_request("GET", "/seq", {"X-Jira-Ticket": "ATT-65"}, close=True))
            self.assertTrue(raw.startswith(b"HTTP/1.1 500 "), raw[:60])
        self.assertIsNone(self.call("GET", "/_mock/scenario", "ATT-65")[2]["scenario"])

    def slow_apply(self, seconds=0.3):
        """State.apply 를 늦춘다. 응답을 보낸 뒤 반영하기 전의 틈을 넓혀서 그 틈에 온 요청을 본다."""
        apply = server.State.apply

        def slow(state, changes):
            time.sleep(seconds)
            return apply(state, changes)

        return mock.patch.object(server.State, "apply", slow)

    def test_반영이_늦어도_응답을_받은_다음_요청은_바뀐_상태를_봄(self):
        self.write("ATT-68/go.POST.json", {"_mock": {"scenario": "s"}, "body": {}})
        self.write("ATT-68/state.GET.json", {"n": 1})
        self.write("ATT-68/_scenarios/s/state.GET.json", {"n": 2})
        self.write("ATT-68/count.GET.json", {"_sequence": [{"body": 1}, {"body": 2}]})
        self.write("ATT-68/go204.POST.json", {"_mock": {"status": 204, "scenario": "s"}})  # 본문이 없으면 헤더가 마지막 쓰기다
        self.call("POST", "/_mock/reset", "ATT-68")
        with self.slow_apply():
            self.assertEqual(self.call("POST", "/go", "ATT-68")[0], 200)  # 응답은 받았고 서버는 아직 반영 전
            self.assertEqual(self.call("GET", "/state", "ATT-68")[2]["data"], {"n": 2}, "시나리오를 읽는 쪽은 반영을 기다린다")
            self.assertEqual([self.call("GET", "/count", "ATT-68")[2]["data"] for _ in range(2)], [1, 2],
                             "같은 응답 파일은 반영을 기다린다")
        self.call("POST", "/_mock/reset", "ATT-68")
        with self.slow_apply():
            self.assertEqual(self.call("POST", "/go204", "ATT-68")[0], 204)
            self.assertEqual(self.call("GET", "/state", "ATT-68")[2]["data"], {"n": 2})

    def test_자동_전환_응답을_받은_뒤의_직접_고르기가_이긴다(self):
        self.write("ATT-70/go.POST.json", {"_mock": {"scenario": "s"}, "body": {}})
        self.write("ATT-70/_scenarios/s/x.GET.json", {})
        self.write("ATT-70/_scenarios/t/x.GET.json", {})
        for name, admin, expected in (("해제", ("DELETE", "/_mock/scenario"), None),
                                      ("고르기", ("POST", "/_mock/scenario/t"), "t")):
            with self.subTest(name):
                self.call("POST", "/_mock/reset", "ATT-70")
                with self.slow_apply():
                    self.assertEqual(self.call("POST", "/go", "ATT-70")[0], 200)  # 서버는 아직 반영 전
                    self.assertEqual(self.call(*admin, "ATT-70")[0], 200)
                time.sleep(0.4)
                self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-70")[2]["scenario"], expected)

    def test_자동_전환_응답을_정한_뒤_보내기_전의_직접_고르기가_이긴다(self):
        # 대기(delayMs) 중에 직접 고른 시나리오를 늦게 보낸 자동 전환이 덮지 않는다. 카운터는 그대로 오른다
        self.write("ATT-140/go.POST.json", {"_sequence": [{"_mock": {"scenario": "s", "delayMs": 500}, "body": 1},
                                                        {"body": 2}]})
        self.write("ATT-140/_scenarios/s/x.GET.json", {})
        self.write("ATT-140/_scenarios/t/x.GET.json", {})
        for name, admin, expected in (("고르기", ("POST", "/_mock/scenario/t"), "t"), ("해제", ("DELETE", "/_mock/scenario"), None)):
            with self.subTest(name):
                self.call("POST", "/_mock/reset", "ATT-140")
                got = {}
                t = threading.Thread(target=lambda: got.update(r=self.call("POST", "/go", "ATT-140")))
                t.start()
                time.sleep(0.2)  # 서버가 응답을 정하고 대기하는 중
                self.assertEqual(self.call(*admin, "ATT-140")[0], 200)
                t.join()
                self.assertEqual(got["r"][2]["data"], 1)
                self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-140")[2]["scenario"], expected)
                self.assertEqual(self.call("POST", "/go", "ATT-140")[2]["data"], 2, "카운터는 반영된다")

    def test_읽지_않는_클라이언트의_자동_전환_응답이_그_티켓의_다른_요청을_막지_않음(self):
        port = self.extra_server(SOCKET_TIMEOUT="3")
        self.big_file("ATT-141/big.bin")
        self.write("ATT-141/big.GET.json", {"_mock": {"scenario": "b", "file": "big.bin"}})
        self.write("ATT-141/_scenarios/b/x.GET.json", {"n": 2})
        self.write("ATT-141/x.GET.json", {"n": 1})
        self.call("POST", "/_mock/reset", "ATT-141", port=port)
        self.stalled_request(port, "/big", "ATT-141")  # 이 응답의 쓰기가 멈춘다
        time.sleep(0.3)
        for method, path, key, expected in (("GET", "/x", "data", {"n": 1}), ("GET", "/_mock/scenario", "scenario", None)):
            with self.subTest(path):
                start = time.time()
                status, _, body, _ = self.call(method, path, "ATT-141", port=port)
                self.assertLess(time.time() - start, 1.0, "다 보내지 못한 자동 전환 응답이 그 티켓의 문을 쥐고 있다")
                self.assertEqual((status, body[key]), (200, expected), "다 보내기 전이라 시나리오는 그대로")

    def test_보내는_사이_초기화하면_반영하지_않음(self):
        self.write("ATT-69/count.GET.json", {"_sequence": [{"body": 1}, {"body": 2}]})
        with self.slow_apply():
            self.assertEqual(self.call("GET", "/count", "ATT-69")[2]["data"], 1)  # 서버는 아직 반영 전
            self.call("POST", "/_mock/reset", "ATT-69")
        time.sleep(0.4)
        self.assertEqual(self.call("GET", "/count", "ATT-69")[2]["data"], 1, "초기화 전에 정한 응답은 카운터를 올리지 않는다")

    def test_다음_스코프로_넘어간_응답_파일의_카운터는_오르지_않음(self):
        self.write("ATT-66/pick.GET.json", {"_sequence": [{"_cases": [{"when": {"query": {"k": "1"}}, "body": "first"}]},
                                                         {"body": "second"}]})
        self.write("common/pick.GET.json", {"from": "common"})
        self.assertEqual(self.call("GET", "/pick", "ATT-66")[2]["data"], {"from": "common"})
        self.assertEqual(self.call("GET", "/pick?k=1", "ATT-66")[2]["data"], "first", "넘어간 호출은 세지 않는다")

    # ---- 응답 파일 읽기 (B12) ----

    def test_BOM이_붙은_JSON도_읽음(self):
        bom = b"\xef\xbb\xbf"
        self.write("ATT-67/bom.GET.json", bom + json.dumps({"ok": True}).encode("utf-8"))
        self.write("ATT-67/_envelope.json", bom + json.dumps({"wrapped": "{{body}}"}).encode("utf-8"))
        status, _, body, _ = self.call("GET", "/bom", "ATT-67")
        self.assertEqual((status, body), (200, {"wrapped": {"ok": True}}))

    def test_NaN과_Infinity가_든_응답_파일은_500이고_요청_본문의_NaN은_JSON으로_읽지_않음(self):
        for name, text in (("nan", '{"a": NaN}'), ("inf", '[1, -Infinity]')):
            self.write(f"ATT-143/{name}.GET.json", text)
            with self.subTest(name):
                status, _, body, raw = self.call("GET", f"/{name}", "ATT-143")
                self.assertEqual(status, 500, raw)
                self.assertTrue(body["mockError"].startswith(f"ATT-143/{name}.GET.json: JSON 파싱 실패: "), body)
                self.assertIn("JSON 이 아님", body["mockError"])
        self.write("ATT-143/echo.POST.json", {"x": "{{body.x}}"})
        status, _, body, raw = self.call("POST", "/echo", "ATT-143", body='{"x": NaN}')
        self.assertEqual((status, body), (200, {"code": "OK", "data": {"x": "{{body.x}}"}}),
                         "NaN 이 든 요청 본문은 JSON 으로 보지 않는다. 응답은 늘 JSON 이다")

    def test_짝이_없는_서로게이트는_응답_파일이면_JSON_오류이고_요청_본문이면_대체_문자(self):
        """"\\ud800" 처럼 짝이 없는 서로게이트는 UTF-8 로 쓸 수 없다. 응답을 만들다가 500 이 나지 않게 읽을 때 가린다."""
        for name, text in (("value", '{"a": ["\\ud800"]}'), ("key", '{"\\udc00": 1}')):
            self.write(f"ATT-145/{name}.GET.json", text)
            status, headers, body, _ = self.call("GET", f"/{name}", "ATT-145")
            self.assertEqual(status, 500, name)
            self.assertIn(f"ATT-145/{name}.GET.json: JSON 파싱 실패: 짝이 없는 서로게이트", body["mockError"])
            self.assertEqual(headers["x-mock-file"], f"ATT-145/{name}.GET.json")
        self.write("ATT-145/pair.GET.json", '{"_mock": {"envelope": false}, "body": "\\ud83d\\ude00"}')
        self.assertEqual(self.call("GET", "/pair", "ATT-145")[3].decode("utf-8"), "\U0001f600")

        self.write("ATT-145/echo.POST.json", {"_cases": [
            {"when": {"body": {"kind": "a"}}, "_mock": {"envelope": False}, "body": {"x": "{{body.x}}", "all": "{{body.o}}"}}]})
        status, _, body, _ = self.call("POST", "/echo", "ATT-145",
                                       body='{"kind": "a", "x": "\\ud800!", "o": {"\\udfff": ["\\ud800"]}}')
        self.assertEqual((status, body), (200, {"x": "\ufffd!", "all": {"\ufffd": ["\ufffd"]}}),
                         "나머지 필드의 비교와 치환은 그대로 된다")

    def test_너무_깊은_JSON은_응답_파일이면_오류이고_요청_본문이면_원문_문자열(self):
        def nested(n):
            return "[" * n + "]" * n
        self.write("ATT-146/ok.GET.json", nested(MAX_JSON_DEPTH))
        self.assertEqual(self.call("GET", "/ok", "ATT-146")[0], 200)
        for name, n in (("over", MAX_JSON_DEPTH + 1), ("huge", 200000)):  # huge 는 Python 의 json 이 RecursionError 를 낸다
            self.write(f"ATT-146/{name}.GET.json", nested(n))
            status, headers, body, _ = self.call("GET", f"/{name}", "ATT-146")
            self.assertEqual(status, 500, name)
            self.assertIn(f"ATT-146/{name}.GET.json: JSON 파싱 실패: 중첩이 너무 깊음", body["mockError"])
            self.assertEqual(headers["x-mock-file"], f"ATT-146/{name}.GET.json")

        self.write("ATT-146/echo.POST.json", {"_mock": {"envelope": False}, "body": {"first": "{{body.0}}"}})
        for n in (MAX_JSON_DEPTH + 1, 200000):
            status, _, body, _ = self.call("POST", "/echo", "ATT-146", body=nested(n))
            self.assertEqual((status, body), (200, {"first": "{{body.0}}"}), "JSON 으로 보지 않는다(응답 파일 탓 500 이 아니다)")
        # 상한까지의 본문은 껍데기와 응답 정의 안에 끼워도 응답으로 쓸 수 있다
        self.write("ATT-146/wrap.POST.json", '{"a": ' * 100 + '"{{body.0}}"' + "}" * 100)
        self.assertEqual(self.call("POST", "/wrap", "ATT-146", body=nested(MAX_JSON_DEPTH))[0], 200)

    def test_범위_밖_실수_1e999는_JSON이_아님(self):
        # float 로 읽으면 inf 가 된다. 응답에 넣으면 JSON 이 아니라서 요청 때 500 이었고 --check 는 ok 였다(E19)
        for name, text in (("big", '{"a": 1e999}'), ("neg", '[-1e999]')):
            self.write(f"ATT-144/{name}.GET.json", text)
            with self.subTest(name):
                status, _, body, raw = self.call("GET", f"/{name}", "ATT-144")
                self.assertEqual(status, 500, raw)
                self.assertTrue(body["mockError"].startswith(f"ATT-144/{name}.GET.json: JSON 파싱 실패: "), body)
                self.assertIn("범위", body["mockError"])
        self.write("ATT-144/int.GET.json", '{"a": 1' + "0" * 400 + '}')
        status, _, body, raw = self.call("GET", "/int", "ATT-144")
        self.assertEqual((status, body), (200, {"code": "OK", "data": {"a": 10 ** 400}}), "아주 큰 정수는 그대로 정수다(B14)")
        self.write("ATT-144/echo.POST.json", {"x": "{{body.x}}"})
        status, _, body, raw = self.call("POST", "/echo", "ATT-144", body='{"x": 1e999}')
        self.assertEqual((status, body), (200, {"code": "OK", "data": {"x": "{{body.x}}"}}),
                         "1e999 가 든 요청 본문은 JSON 으로 보지 않는다(응답 파일 탓 500 이 아니다)")

    # ---- 응답 파일 검사 (validate_spec) ----

    def assert_spec_error(self, method, path, ticket, rel, *parts):
        """잘못 쓴 응답 파일은 500 오류이고, 메시지는 mocks 기준 상대 경로로 시작하고 무엇이 틀렸는지가 든다."""
        status, headers, body, _ = self.call(method, path, ticket)
        self.assertEqual(status, 500, (path, body))
        self.assertTrue(body["mockError"].startswith(rel + ": "), body["mockError"])
        for p in parts:
            self.assertIn(p, body["mockError"])
        return headers, body["mockError"]

    def test_when의_모르는_키는_500이고_쓸_수_있는_키를_알려줌(self):
        self.write("ATT-71/typo.GET.json", {"_cases": [{"when": {"header": {"x": "1"}}, "body": "hit"}, {"body": "default"}]})
        self.write("ATT-71/param.GET.json", {"_cases": [{"when": {"param": {"id": "999"}}, "body": "hit"}, {"body": "x"}]})
        self.write("ATT-71/scalar.GET.json", {"_cases": [{"when": "always", "body": "hit"}]})
        self.write("ATT-71/contains.GET.json", {"_cases": [{"when": {"contains": 5}, "body": "hit"}]})
        self.write("ATT-71/params.GET.json", {"_cases": [{"when": {"params": "999"}, "body": "hit"}]})
        for path, key in (("/typo", '"header"'), ("/param", '"param"')):
            with self.subTest(path):
                self.assert_spec_error("GET", path, "ATT-71", f"ATT-71{path}.GET.json",
                                       "_cases[0].when", key, "(쓸 수 있는 키: query, body, headers, params, contains)")
        self.assert_spec_error("GET", "/params", "ATT-71", "ATT-71/params.GET.json", "_cases[0].when.params: 객체여야 함")
        self.assert_spec_error("GET", "/scalar", "ATT-71", "ATT-71/scalar.GET.json", "_cases[0].when", "객체")
        self.assert_spec_error("GET", "/contains", "ATT-71", "ATT-71/contains.GET.json", "_cases[0].when.contains")

    def test_항목에서_body와_다른_키를_섞으면_500(self):
        self.write("ATT-72/cases.GET.json", {"_cases": [{"title": "t", "body": "content"}]})
        self.write("ATT-72/seq.GET.json", {"_sequence": [{"title": "t", "body": "content"}]})
        self.write("ATT-72/when.GET.json", {"_sequence": [{"when": {"query": {"a": "1"}}, "body": 1}]})
        self.write("ATT-72/ok.GET.json", {"_cases": [{"when": {"query": {"a": "1"}}, "title": "t"}, {"body": {"body": "real"}}]})
        self.assert_spec_error("GET", "/cases", "ATT-72", "ATT-72/cases.GET.json", "_cases[0]", '"title"', "body")
        self.assert_spec_error("GET", "/seq", "ATT-72", "ATT-72/seq.GET.json", "_sequence[0]", '"title"')
        self.assert_spec_error("GET", "/when", "ATT-72", "ATT-72/when.GET.json", "_sequence[0]", '"when"')
        # 예약 키가 없는 항목은 그대로 본문이고(when 은 뺀다), 실제 body 필드는 body 안에 넣는다
        self.assertEqual(self.call("GET", "/ok?a=1", "ATT-72")[2]["data"], {"title": "t"})
        self.assertEqual(self.call("GET", "/ok", "ATT-72")[2]["data"], {"body": "real"})

    def test_mock과_본문_필드를_섞으면_500이고_mock만_있으면_본문_없음(self):
        self.write("ATT-73/top.POST.json", {"_mock": {"status": 409}, "code": "X"})
        self.write("ATT-73/item.POST.json", {"_sequence": [{"_mock": {"status": 409}, "code": "X"}]})
        self.write("ATT-73/gone.GET.json", {"_mock": {"status": 404}})
        self.assert_spec_error("POST", "/top", "ATT-73", "ATT-73/top.POST.json", '"code"', "body")
        self.assert_spec_error("POST", "/item", "ATT-73", "ATT-73/item.POST.json", "_sequence[0]", '"code"')
        status, _, _, raw = self.call("GET", "/gone", "ATT-73")
        self.assertEqual((status, raw), (404, b""))

    def test_형식이_틀린_예약_키는_500(self):
        cases = {
            "empty-seq": ({"_sequence": []}, "_sequence"),
            "cases-object": ({"_cases": {"when": {}, "body": 1}}, "_cases"),
            "cases-scalar-item": ({"_cases": [1]}, "_cases[0]"),
            "cases-and-mock": ({"_cases": [{"body": 1}], "_mock": {"status": 201}}, '"_mock"'),
            "seq-and-extra": ({"_sequence": [1], "note": "x"}, '"note"'),
            "cases-and-seq": ({"_cases": [{"body": 1}], "_sequence": [1]}, "_sequence"),
            "nested": ({"_cases": [{"_sequence": "x"}]}, "_cases[0]._sequence"),
            "empty-cases": ({"_cases": []}, "_cases"),
            "when-query": ({"_cases": [{"when": {"query": "a=1"}, "body": 1}]}, "_cases[0].when.query"),
            "when-headers": ({"_cases": [{"when": {"headers": ["x"]}, "body": 1}]}, "_cases[0].when.headers"),
        }
        for name, (spec, part) in cases.items():
            self.write(f"ATT-74/{name}.GET.json", spec)
            with self.subTest(name):
                self.assert_spec_error("GET", f"/{name}", "ATT-74", f"ATT-74/{name}.GET.json", part)

    def test_껍데기의_본문_자리는_공백을_허용하고_없으면_500(self):
        self.write("ATT-75/_envelope.json", {"d": "{{ body }}"})
        self.write("ATT-75/me.GET.json", {"ok": True})
        self.assertEqual(self.call("GET", "/me", "ATT-75")[2], {"d": {"ok": True}})
        self.write("ATT-76/_envelope.json", {"code": "OK"})
        self.write("ATT-76/me.GET.json", {"ok": True})
        self.assert_spec_error("GET", "/me", "ATT-76", "ATT-76/_envelope.json", "{{body}}")
        self.assertEqual(self.call("POST", "/attendance/clock-out", "ATT-76")[0], 500, "common 응답도 이 껍데기를 쓴다")
        self.write("ATT-78/_envelope.json", {"data": "data: {{body}}"})
        self.write("ATT-78/me.GET.json", {"ok": True})
        self.assert_spec_error("GET", "/me", "ATT-78", "ATT-78/_envelope.json", "data", "문자열 전체")

    def test_요청_값이_본문_자리_모양이어도_본문으로_바뀌지_않음(self):
        self.write("ATT-77/_envelope.json", {"echo": "{{query.v}}", "data": "{{body}}"})
        self.write("ATT-77/me.GET.json", {"ok": True})
        body = self.call("GET", "/me?v=" + quote("{{body}}"), "ATT-77")[2]
        self.assertEqual(body, {"echo": "{{body}}", "data": {"ok": True}})

    def test_mock_값의_타입과_범위가_틀리면_500(self):
        cases = {
            "status-str": ({"status": "abc"}, "_mock.status"),
            "status-low": ({"status": 99}, "_mock.status"),
            "status-high": ({"status": 600}, "_mock.status"),
            "status-bool": ({"status": True}, "_mock.status"),
            "status-float": ({"status": 200.5}, "_mock.status"),
            "delay-str": ({"delayMs": "abc"}, "_mock.delayMs"),
            "delay-neg": ({"delayMs": -1}, "_mock.delayMs"),
            "envelope-str": ({"envelope": "false"}, "_mock.envelope"),
            "headers-list": ({"headers": ["x-a: 1"]}, "_mock.headers"),
            "headers-obj-value": ({"headers": {"x-a": {"v": 1}}}, "_mock.headers.x-a"),
            "headers-name": ({"headers": {"bad name": "1"}}, "_mock.headers"),
            "headers-name-newline": ({"headers": {"x-a\n": "1"}}, "_mock.headers"),
            "headers-null": ({"headers": {"x-a": None}}, "_mock.headers.x-a"),
            "file-empty": ({"file": ""}, "_mock.file"),
            "file-num": ({"file": 5}, "_mock.file"),
            "scenario-num": ({"scenario": 5}, "_mock.scenario"),
            "file-with-body": ({"file": "a.pdf"}, "_mock.file"),
            "unknown-key": ({"delay": 100}, '"delay"'),
        }
        for name, (meta, part) in cases.items():
            self.write(f"ATT-79/{name}.GET.json", {"_mock": meta, "body": {}})
            with self.subTest(name):
                headers, _ = self.assert_spec_error("GET", f"/{name}", "ATT-79", f"ATT-79/{name}.GET.json", part)
                self.assertEqual(headers.get("x-mock-file"), f"ATT-79/{name}.GET.json", "오류에도 어느 파일인지 진단 헤더가 붙는다")
        for name, meta in (("not-object", True), ("null", None)):
            self.write(f"ATT-79/{name}.GET.json", {"_mock": meta, "body": {}})
            self.assert_spec_error("GET", f"/{name}", "ATT-79", f"ATT-79/{name}.GET.json", "_mock", "객체")
        with self.assertRaises(server.HeaderError):  # 끝에 줄바꿈이 붙은 이름은 헤더 이름이 아니다
            server.build_headers([{"x-a\n": "1"}], None)
        self.write("ATT-79/ok.GET.json", {"_mock": {"status": 201, "delayMs": 0.5, "envelope": False,
                                                    "headers": {"x-n": 3, "set-cookie": ["a=1", "b=2"]}}, "body": {"ok": 1}})
        status, headers, body, _ = self.call("GET", "/ok", "ATT-79")
        self.assertEqual((status, headers["x-n"], body), (201, "3", {"ok": 1}), "숫자 헤더 값은 그대로 된다")

    def test_HEAD는_HEAD_응답_파일을_먼저_쓰고_없으면_GET(self):
        self.write("ATT-80/x.GET.json", {"_mock": {"headers": {"x-from": "get"}}, "body": {"m": "get"}})
        self.write("ATT-80/x.HEAD.json", {"_mock": {"headers": {"x-from": "head"}}, "body": {}})
        self.write("ATT-80/y.GET.json", {"m": "ticket-get"})
        self.write("common/y.HEAD.json", {"_mock": {"status": 204}})
        status, headers, _, raw = self.call("HEAD", "/x", "ATT-80")
        self.assertEqual((status, headers["x-mock-file"], headers["x-from"], raw), (200, "ATT-80/x.HEAD.json", "head", b""))
        self.assertEqual(self.call("GET", "/x", "ATT-80")[1]["x-from"], "get")
        self.assertEqual(self.call("HEAD", "/y", "ATT-80")[1]["x-mock-file"], "ATT-80/y.GET.json", "스코프가 먼저다")
        self.assertEqual(self.call("HEAD", "/y")[1]["x-mock-file"], "common/y.HEAD.json")

    # ---- 연결 재사용: 본문은 어느 분기로 가든 먼저 읽는다 ----

    def test_본문이_있는_요청이_어느_분기로_끝나도_같은_연결의_다음_요청은_정상(self):
        body = b'{"operationName": "Me", "pad": "' + b"x" * 64 + b'"}'
        cases = [
            ("reset", raw_request("POST", "/_mock/reset", {"X-Jira-Ticket": "ATT-40"}, body), 200),
            ("routes", raw_request("POST", "/_mock/routes", None, body), 200),
            ("scenario 404", raw_request("POST", "/_mock/scenario/none", {"X-Jira-Ticket": "ATT-40"}, body), 404),
            ("OPTIONS", raw_request("OPTIONS", "/me", None, body), 204),
            ("티켓 형식 400", raw_request("POST", "/me", {"X-Jira-Ticket": "../etc"}, body), 400),
            ("경로 검사 400", raw_request("POST", "/../secret", None, body), 400),
            ("응답 파일", raw_request("POST", "/graphql", None, body), 200),
        ]
        for name, first, status in cases:
            with self.subTest(name):
                res = self.exchange(first + raw_request("GET", "/me", close=True))
                self.assertEqual([r[0] for r in res], [status, 200])
                self.assertEqual(res[1][2], {"code": "OK", "data": {"name": "common-me"}})

    def test_chunked_본문은_확장과_트레일러까지_읽음(self):
        body = b'{"operationName": "Me"}'
        chunked = (b"5;ext=1\r\n" + body[:5] + b"\r\n" + b"%x\r\n" % len(body[5:]) + body[5:] + b"\r\n"
                   + b"0\r\nX-Checksum: abc\r\n\r\n")
        res = self.exchange(raw_request("POST", "/graphql", {"Transfer-Encoding": "chunked"}, chunked)
                            + raw_request("GET", "/me", close=True))
        self.assertEqual([r[0] for r in res], [200, 200])
        self.assertEqual(res[0][2]["data"], {"me": {"id": 1}})
        self.assertEqual(res[1][2]["data"], {"name": "common-me"})

    def test_chunked_트레일러의_합이_상한을_넘으면_400을_주고_연결을_닫음(self):
        head = b"POST /attendance/clock-out HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n"
        line = b"a: " + b"b" * 1019 + b"\r\n"  # 1024바이트
        ok = self.exchange(head + line * 60 + b"\r\n" + raw_request("GET", "/me", close=True))
        self.assertEqual([r[0] for r in ok], [200, 200])
        # 빈 줄(끝)을 보내지 않는다. 상한이 없으면 서버가 다음 줄을 끝없이 기다린다
        out = self.exchange(head + line * 65)
        self.assertEqual([r[0] for r in out], [400])
        self.assertIn("트레일러", out[0][2]["mockError"])
        self.assertEqual(out[0][1]["connection"], "close")

    def test_본문이_어디서_끝나는지_모르면_JSON_400을_주고_연결을_닫음(self):
        # 서버가 읽지 않은 바이트를 남긴 채 닫으면 RST 로 400 을 못 받을 수 있어서, 서버가 읽는 데까지만 보낸다.
        te = {"Transfer-Encoding": "chunked"}
        cases = {
            "Content-Length 가 숫자가 아님": raw_request("POST", "/login", {"Content-Length": "abc"}),
            "Content-Length 가 음수": raw_request("POST", "/login", {"Content-Length": "-5"}),
            "Content-Length 가 둘이고 값이 다름": raw_request("POST", "/login", {"Content-Length": "3", "content-length": "5"}),
            "chunk 크기가 16진수가 아님": raw_request("POST", "/login", te, b"zz\r\n"),
            "chunk 크기가 음수": raw_request("POST", "/login", te, b"-1\r\n"),
            "chunk 데이터가 크기보다 김": raw_request("POST", "/login", te, b"3\r\nabcX\r\n"),
            "chunked 가 마지막 코딩이 아님": raw_request("POST", "/login", {"Transfer-Encoding": "chunked, gzip"}),
        }
        for name, data in cases.items():
            with self.subTest(name):
                res = self.exchange(data)  # Connection: close 없이 보낸다. 서버가 닫아야 끝난다
                self.assertEqual(len(res), 1)
                status, headers, body = res[0]
                self.assertEqual(status, 400)
                self.assertEqual(headers["connection"], "close")
                self.assertEqual(headers["access-control-allow-origin"], "*")
                self.assertIsInstance(body["mockError"], str)

    ME = {"code": "OK", "data": {"name": "common-me"}}  # common/me.GET.json 을 껍데기에 싼 본문

    def test_오류_응답_뒤에도_같은_연결의_다음_요청은_정상(self):
        self.write("ATT-130/bad.GET.json", {"_mock": {"status": "409"}, "body": {}})
        self.write("ATT-130/f/{id}.POST.json", {"id": "{{params.id|int}}"})
        cases = [
            ("응답 파일 JSON 오류 500", raw_request("GET", "/me", {"X-Jira-Ticket": "ATT-4"}), 500),
            ("응답 파일 형식 오류 500", raw_request("GET", "/bad", {"X-Jira-Ticket": "ATT-130"}), 500),
            ("치환 실패 500", raw_request("POST", "/f/abc", {"X-Jira-Ticket": "ATT-130"}, b"{}"), 500),
            ("reset GET 405", raw_request("GET", "/_mock/reset", {"X-Jira-Ticket": "ATT-130"}), 405),
            ("관리 endpoint Origin 403", raw_request("POST", "/_mock/reset", {"X-Jira-Ticket": "ATT-130",
                                                                             "Origin": "http://evil.example"}), 403),
            ("시나리오 티켓 없음 400", raw_request("GET", "/_mock/scenario"), 400),
            ("시나리오 메서드 405", raw_request("PUT", "/_mock/scenario", {"X-Jira-Ticket": "ATT-130"}), 405),
        ]
        for name, first, status in cases:
            with self.subTest(name):
                res = self.exchange(first + raw_request("GET", "/me", close=True))
                self.assertEqual([r[0] for r in res], [status, 200])
                self.assertIn("mockError", res[0][2])
                self.assertNotIn("connection", res[0][1], "오류여도 연결을 닫겠다고 하지 않는다")
                self.assertEqual(res[1][2], self.ME)

    def test_STRICT_404_뒤에도_같은_연결의_다음_요청은_정상(self):
        port = self.extra_server(STRICT="1")
        res = self.exchange(raw_request("GET", "/nope") + raw_request("GET", "/nope", {"X-Jira-Ticket": "ATT-999"})
                            + raw_request("GET", "/me", close=True), port=port)
        self.assertEqual([r[0] for r in res], [404, 404, 200])
        self.assertIn("no ticket folder ATT-999", res[1][1]["x-mock-warning"])
        self.assertEqual(res[2][2], self.ME)

    def test_HEAD_뒤의_다음_응답은_HEAD의_content_length만큼_밀리지_않음(self):
        self.write("ATT-131/doc.GET.json", {"_mock": {"file": "doc.bin"}})
        self.write("ATT-131/doc.bin", b"0123456789" * 100)
        self.write("ATT-131/bad.GET.json", "{ broken")
        t = {"X-Jira-Ticket": "ATT-131"}
        for name, head in (("응답 파일", raw_request("HEAD", "/me")), ("_mock.file", raw_request("HEAD", "/doc", t)),
                           ("오류 500", raw_request("HEAD", "/bad", t)), ("없는 endpoint", raw_request("HEAD", "/nope"))):
            with self.subTest(name):
                data = head + raw_request("GET", "/me", close=True)
                raw = self.raw_exchange(data)
                first, _, rest = raw.partition(b"\r\n\r\n")
                self.assertRegex(first.split(b"\r\n")[0], rb"^HTTP/1\.1 (200|500) ")
                self.assertGreater(int(re.search(rb"(?mi)^content-length: (\d+)", first).group(1)), 0,
                                   "HEAD 도 GET 과 같은 content-length 를 단다")
                self.assertTrue(rest.startswith(b"HTTP/1.1 200 "), "본문 없이 바로 다음 응답: " + repr(rest[:40]))
                res = self.exchange(data, methods=["HEAD"])
                self.assertEqual([r[2] for r in res], [None, self.ME])

    def test_mock_file_뒤에도_같은_연결의_다음_요청은_정상(self):
        payload = b"%PDF\r\n\r\nHTTP/1.1 200 OK\r\ncontent-length: 0\r\n\r\n" + bytes(range(256)) * 300  # 응답처럼 보이는 바이트
        self.write("ATT-132/files/a.pdf", payload)
        self.write("ATT-132/a.GET.json", {"_mock": {"file": "files/a.pdf"}})
        self.write("ATT-132/empty.GET.json", {"_mock": {"file": "files/empty.txt"}})
        self.write("ATT-132/files/empty.txt", b"")
        t = {"X-Jira-Ticket": "ATT-132"}
        res = self.exchange(raw_request("GET", "/a", t) + raw_request("GET", "/empty", t) + raw_request("GET", "/a", t)
                            + raw_request("GET", "/me", close=True))
        self.assertEqual([r[0] for r in res], [200, 200, 200, 200])
        self.assertEqual([r[2] for r in res], [payload, None, payload, self.ME])
        self.assertEqual((res[1][1]["content-length"], res[1][1]["content-type"]), ("0", "text/plain; charset=utf-8"))

    def test_관리_endpoint를_이어_불러도_같은_연결에서_차례로_반영(self):
        self.write("ATT-133/_scenarios/s/who.GET.json", {"who": "s"})
        self.write("ATT-133/who.GET.json", {"who": "ticket"})
        self.write("ATT-133/n.GET.json", {"_sequence": ["n1", "n2"]})
        t = {"X-Jira-Ticket": "ATT-133"}
        reqs = [("POST", "/_mock/reset"), ("GET", "/n"), ("POST", "/_mock/scenario/s"), ("GET", "/_mock/scenario"),
                ("GET", "/who"), ("GET", "/_mock/routes?ticket=att-133"), ("DELETE", "/_mock/scenario"), ("GET", "/who"),
                ("OPTIONS", "/who"), ("POST", "/_mock/reset"), ("GET", "/n")]
        data = b"".join(raw_request(m, p, t) for m, p in reqs) + raw_request("GET", "/me", close=True)
        res = self.exchange(data)
        self.assertEqual([r[0] for r in res], [200, 200, 200, 200, 200, 200, 200, 200, 204, 200, 200, 200])
        bodies = [r[2] for r in res]
        self.assertEqual(bodies[1]["data"], "n1")
        self.assertEqual(bodies[3]["scenario"], "s")
        self.assertEqual(bodies[4]["data"], {"who": "s"}, "앞 요청이 고른 시나리오를 다음 요청이 본다")
        self.assertEqual(sorted(bodies[5]), ["ATT-133", "ATT-133/_scenarios/s", "common"])
        self.assertEqual(bodies[7]["data"], {"who": "ticket"})
        self.assertIsNone(bodies[8])
        self.assertEqual(bodies[10]["data"], "n1", "같은 연결의 초기화 뒤에는 처음부터")
        self.assertEqual(bodies[11], self.ME)

    def test_서버가_닫는_오류_뒤의_요청에는_응답하지_않음(self):
        port = self.extra_server(MAX_BODY_BYTES="1000")
        nxt = raw_request("GET", "/me", close=True)
        cases = {
            "본문 상한 413": (raw_request("POST", "/login", {"Content-Length": "1001"}), 413),
            "100-continue 413": (raw_request("POST", "/login", {"Content-Length": "5000", "Expect": "100-continue"}), 413),
            "Content-Length 오류 400": (raw_request("POST", "/login", {"Content-Length": "abc"}), 400),
            "요청 줄 오류 400": (b"GARBAGE\r\n\r\n", 400),
        }
        for name, (first, status) in cases.items():
            with self.subTest(name):
                res = self.exchange(first + nxt, port=port)
                self.assertEqual([(r[0], r[1].get("connection")) for r in res], [(status, "close")],
                                 "뒤에 붙인 요청은 본문의 일부일 수 있어 읽지 않고 닫는다")
        res = self.exchange(raw_request("GET", "/me").replace(b"HTTP/1.1", b"HTTP/1.0") + nxt)
        self.assertEqual([r[0] for r in res], [200], "HTTP/1.0 은 keep-alive 를 달라고 하지 않으면 한 번에 닫는다")

    # ---- CORS ----

    def test_preflight는_요청한_헤더_이름을_그대로_허용(self):
        status, headers, _, _ = self.call("OPTIONS", "/me", headers={
            "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, X-Jira-Ticket, content-type"})
        self.assertEqual(status, 204)
        self.assertEqual(headers["access-control-allow-headers"], "authorization, x-jira-ticket, content-type")
        self.assertEqual(headers["access-control-allow-origin"], "http://localhost:5173")
        self.assertIn("POST", headers["access-control-allow-methods"].split(", "))
        self.assertEqual(self.call("OPTIONS", "/me")[1]["access-control-allow-headers"], "*", "요청한 헤더가 없으면 *")

    def test_preflight는_헤더_이름_모양이_아닌_값을_돌려주지_않음(self):
        # 헤더 줄 이어쓰기(obs-fold)로 값에 줄바꿈을 넣어도 응답 헤더가 늘어나지 않는다
        data = (b"OPTIONS /me HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"Access-Control-Request-Headers: x-a, bad name\r\n x-injected: 1, x-b\r\nConnection: close\r\n\r\n")
        (status, headers, _), = self.exchange(data)
        self.assertEqual(status, 204)
        self.assertEqual(headers["access-control-allow-headers"], "x-a, x-b")
        self.assertNotIn("x-injected", headers)

    def test_Origin이_있으면_그_값과_credentials를_돌려준다(self):
        # 브라우저는 자격 증명(쿠키, withCredentials)이 실린 요청에 "*" 를 받아 주지 않는다
        origin = {"Origin": "http://localhost:5173"}
        self.write("ATT-42/me.GET.json", {"name": "att42"})
        responses = {
            "응답 파일": self.call("GET", "/me", "ATT-42", headers=origin),
            "없는 endpoint": self.call("GET", "/nope", headers=origin),
            "관리 endpoint": self.call("GET", "/_mock/routes", headers=origin),
            "시나리오": self.call("GET", "/_mock/scenario", "ATT-42", headers=origin),
            "티켓 형식 오류": self.call("GET", "/me", "bad ticket", headers=origin),
            "500": self.call("GET", "/me", "ATT-4", headers=origin),
            "preflight": self.call("OPTIONS", "/me", headers={
                **origin, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Jira-Ticket, content-type"}),
        }
        for name, (status, headers, _, _) in responses.items():
            with self.subTest(name, status=status):
                self.assertEqual(headers["access-control-allow-origin"], "http://localhost:5173")
                self.assertEqual(headers["access-control-allow-credentials"], "true")
                self.assertEqual(headers["vary"], "Origin")
        self.assertEqual(responses["preflight"][0], 204)
        self.assertEqual(responses["preflight"][1]["access-control-allow-headers"], "x-jira-ticket, content-type")
        # IPv6 와 https 도 그대로
        for value in ("http://[::1]:8080", "https://app.example.test", "http://127.0.0.1:61234"):
            with self.subTest(value):
                self.assertEqual(self.call("GET", "/me", headers={"Origin": value})[1]["access-control-allow-origin"], value)

    def test_Origin이_없거나_모양이_다르면_별표이고_credentials_없음(self):
        for name, headers in {"Origin 없음": {}, "null": {"Origin": "null"}, "다른 scheme": {"Origin": "file://x"},
                              "경로가 붙음": {"Origin": "http://a.test/path"}, "공백": {"Origin": "http://a b"}}.items():
            with self.subTest(name):
                _, h, _, _ = self.call("GET", "/me", headers=headers)
                self.assertEqual(h["access-control-allow-origin"], "*")
                self.assertNotIn("access-control-allow-credentials", h)
                self.assertEqual(h["vary"], "Origin", "Origin 에 따라 응답이 달라지므로 늘 단다")
        _, h, _, _ = self.call("OPTIONS", "/me")
        self.assertEqual((h["access-control-allow-origin"], h.get("access-control-allow-credentials")), ("*", None))

    def test_Origin_줄바꿈은_응답_헤더로_가지_않음(self):
        # 헤더 줄 이어쓰기(obs-fold)로 Origin 값에 줄바꿈을 넣어도 돌려주지 않는다
        data = (b"GET /me HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"Origin: http://a.test\r\n x-injected: 1\r\nConnection: close\r\n\r\n")
        (status, headers, _), = self.exchange(data)
        self.assertEqual(status, 200)
        self.assertEqual(headers["access-control-allow-origin"], "*")
        self.assertNotIn("x-injected", headers)
        self.assertNotIn("access-control-allow-credentials", headers)

    def test_본문_오류_400도_Origin을_돌려준다(self):
        data = raw_request("POST", "/login", {"Origin": "http://localhost:5173", "Content-Length": "abc"})
        (status, headers, _), = self.exchange(data)
        self.assertEqual(status, 400)
        self.assertEqual(headers["access-control-allow-origin"], "http://localhost:5173")
        self.assertEqual(headers["access-control-allow-credentials"], "true")

    def test_mock_headers의_allow_origin이_이긴다(self):
        self.write("ATT-43/me.GET.json", {"_mock": {"headers": {"access-control-allow-origin": "http://fixed.test"}}, "body": {}})
        _, headers, _, _ = self.call("GET", "/me", "ATT-43", headers={"Origin": "http://localhost:5173"})
        self.assertEqual(headers["access-control-allow-origin"], "http://fixed.test")

    def test_mock_headers로_준_헤더도_브라우저에_노출(self):
        self.write("ATT-41/me.GET.json", {"_mock": {"headers": {"X-Request-Id": "r-1", "x-total-count": "3"}}, "body": {}})
        _, headers, _, _ = self.call("GET", "/me", "ATT-41")
        self.assertEqual(headers["access-control-expose-headers"],
                         "x-mock-file, x-mock-scope, x-mock-scenario, x-mock-warning, x-request-id, x-total-count")
        self.assertEqual(headers["x-request-id"], "r-1")
        self.assertEqual(self.call("GET", "/nope")[1]["access-control-expose-headers"],
                         "x-mock-file, x-mock-scope, x-mock-scenario, x-mock-warning")

    # ---- 자원 상한: 소켓 타임아웃, 본문 상한, 동시 연결 (A5) ----

    def test_본문을_다_보내지_않으면_소켓_타임아웃_뒤에_400을_주고_닫음(self):
        port = self.extra_server(SOCKET_TIMEOUT="0.5")
        started = time.time()
        (status, headers, body), = self.exchange(raw_request("POST", "/login", {"Content-Length": "10"}) + b"abc",
                                                 port=port)
        self.assertEqual((status, headers["connection"]), (400, "close"))
        self.assertIn("0.5", body["mockError"])
        self.assertLess(time.time() - started, 4)

    def test_요청_없이_붙잡은_연결은_소켓_타임아웃_뒤에_닫힘(self):
        port = self.extra_server(SOCKET_TIMEOUT="0.5")
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            self.assertEqual(s.recv(1), b"", "서버가 연결을 닫는다")
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(b"GET /me HTTP/1.1\r\nHost: x\r\n")  # 헤더를 끝내지 않는다
            self.assertEqual(s.recv(1), b"")

    def test_delayMs는_소켓_타임아웃보다_길어도_응답함(self):
        port = self.extra_server(SOCKET_TIMEOUT="0.3")
        self.write("ATT-81/slow.GET.json", {"_mock": {"delayMs": 800}, "body": {"ok": 1}})
        status, _, body, _ = self.call("GET", "/slow", "ATT-81", port=port)
        self.assertEqual((status, body["data"]), (200, {"ok": 1}))

    def big_file(self, rel, size=16 * 1024 * 1024):
        """커널 송수신 버퍼보다 큰 파일. 읽지 않는 클라이언트에게 보내면 서버의 쓰기가 멈춘다."""
        self.write(rel, b"x" * size)
        return size

    def stalled_request(self, port, path, ticket):
        """요청을 보내고 응답을 읽지 않는 연결. 수신 버퍼를 작게 해서 서버의 쓰기가 곧 막히게 한다."""
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        s.settimeout(5)
        s.connect(("127.0.0.1", port))
        s.sendall(raw_request("GET", path, {"X-Jira-Ticket": ticket}))
        self.addCleanup(s.close)
        return s

    def test_응답을_읽지_않는_클라이언트도_소켓_타임아웃_뒤에_잠금을_놓음(self):
        port = self.extra_server(SOCKET_TIMEOUT="0.5")
        size = self.big_file("ATT-82/big.bin")
        self.write("ATT-82/big.GET.json", {"_sequence": [{"_mock": {"file": "big.bin"}}, {"body": "second"}]})
        self.stalled_request(port, "/big", "ATT-82")  # 이 응답의 쓰기가 (ATT-82, big.GET.json) 잠금을 쥔 채 멈춘다
        time.sleep(0.2)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        conn.request("GET", "/big", headers={"X-Jira-Ticket": "ATT-82"})
        res = conn.getresponse()
        self.assertEqual((res.status, len(res.read())), (200, size), "끊긴 앞 응답은 카운터를 올리지 않았다")
        conn.close()
        self.assertEqual(self.call("GET", "/big", "ATT-82", port=port)[2]["data"], "second")

    def test_본문_상한을_넘으면_413을_주고_연결을_닫음(self):
        port = self.extra_server(MAX_BODY_BYTES="1000")
        te = {"Transfer-Encoding": "chunked"}
        cases = {
            "Content-Length": raw_request("POST", "/login", {"Content-Length": "1001"}),
            "Content-Length 19자리": raw_request("POST", "/login", {"Content-Length": "9" * 30}),
            "chunk 크기 합": raw_request("POST", "/login", te, b"3e8\r\n" + b"a" * 1000 + b"\r\n1\r\n"),
            "Expect: 100-continue": raw_request("POST", "/login", {"Content-Length": "5000", "Expect": "100-continue"}),
        }
        for name, data in cases.items():  # 서버가 읽는 데까지만 보낸다(읽지 않은 바이트가 남으면 RST 가 413 을 앞지를 수 있다)
            with self.subTest(name):
                raw = self.raw_exchange(data, port=port)
                self.assertTrue(raw.startswith(b"HTTP/1.1 413 "), raw[:80])
                (status, headers, body), = self.exchange(data, port=port)
                self.assertEqual((status, headers["connection"]), (413, "close"))
                self.assertIn("MAX_BODY_BYTES", body["mockError"])
        res = self.exchange(raw_request("POST", "/login", None, b"a" * 1000) + raw_request("GET", "/me", close=True),
                            port=port)
        self.assertEqual([r[0] for r in res], [200, 200], "상한과 같은 본문은 받는다")

    def test_느린_연결이_여럿_있어도_다른_요청은_바로_응답(self):
        self.assertIsInstance(self.httpd, socketserver.ThreadingMixIn)
        held = []
        for _ in range(30):
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            s.sendall(b"POST /login HTTP/1.1\r\nContent-Length: 100\r\n\r\nab")  # 본문을 다 보내지 않는다
            held.append(s)
        try:
            started = time.time()
            self.assertEqual(self.call("GET", "/me")[0], 200)
            self.assertLess(time.time() - started, 2)
        finally:
            for s in held:
                s.close()

    # ---- 끊긴 연결과 http.server 자체 오류 (A6) ----

    def test_응답을_쓰다_끊긴_연결은_traceback_없이_한_줄로_남음(self):
        self.big_file("ATT-83/big.bin")
        self.write("ATT-83/big.GET.json", {"_mock": {"file": "big.bin"}})
        proc, err, out, port = self.launch()
        s = self.stalled_request(port, "/big", "ATT-83")
        s.recv(1024)  # 응답이 나오기 시작한 뒤에
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        s.close()  # RST
        self.wait_until(lambda: "끊김: GET /big" in self.read_out(out), msg=self.read_out(out))
        self.assertEqual(self.call("GET", "/me", port=port)[0], 200)
        code, stderr = self.stop(proc, err)
        self.assertEqual((code, stderr), (0, ""))

    def test_서버가_만든_오류는_관리_endpoint_것까지_ticket과_함께_한_줄_남음(self):
        # 관리 endpoint 오류(시나리오 이름 오타 404, 티켓 없는 400, 405)와 경로 검사 400 은 로그가 없어서
        # flutter-e2e.sh 의 실패 요약에 나오지 않았다. 응답 파일 오류 500 줄에는 ticket= 이 없었다(E20)
        log = self.captured_log()
        port = self.extra_server(quiet=False)
        self.write("ATT-145/bad.GET.json", {"_mock": {"status": "500"}})
        self.write("ATT-145/_scenarios/s1/x.GET.json", {})
        cases = [
            ("GET", "/bad", "ATT-145", 500,
             '500 GET /bad ticket=ATT-145: ATT-145/bad.GET.json: _mock.status: 200~599 의 정수여야 함: "500"'),
            ("POST", "/_mock/scenario/nope", "ATT-145", 404,
             "404 POST /_mock/scenario/nope ticket=ATT-145: 시나리오 폴더가 없음: ATT-145/_scenarios/nope"),
            ("POST", "/_mock/scenario/s1", None, 400,
             "400 POST /_mock/scenario/s1 ticket=-: 시나리오는 티켓마다 고른다: x-jira-ticket 헤더가 필요함"),
            ("GET", "/_mock/reset", None, 405, "405 GET /_mock/reset ticket=-: 초기화는 POST /_mock/reset 으로만 된다"),
            ("PUT", "/_mock/scenario", "ATT-145", 405,
             "405 PUT /_mock/scenario ticket=ATT-145: GET /_mock/scenario, POST /_mock/scenario/{이름}, "
             "DELETE /_mock/scenario 만 된다"),
            ("GET", "/a/../b", None, 400, "400 GET /a/../b ticket=-: 허용하지 않는 경로: /a/../b"),
        ]
        for method, url, ticket, status, line in cases:
            with self.subTest(url):
                self.assertEqual(self.call(method, url, ticket, port=port)[0], status)
                self.wait_until(lambda: line in log, msg=str(log))
        self.assertEqual(self.call("POST", "/_mock/scenario/s1", "ATT-145", port=port)[0], 200)
        self.assertEqual(self.call("GET", "/bad", "ATT-145", port=port)[0], 500)
        self.wait_until(lambda: any(ln.startswith("500 GET /bad ticket=ATT-145 scenario=s1: ATT-145/bad.GET.json: ")
                                    for ln in log), msg=str(log))

    def test_http_server가_스스로_내는_오류도_JSON과_CORS와_한_줄_로그(self):
        log = self.captured_log()
        port = self.extra_server(quiet=False)
        cases = {
            "깨진 요청 줄": (b"GARBAGE\r\n\r\n", 400),
            "지원하지 않는 메서드": (b"PROPFIND /x HTTP/1.1\r\nHost: x\r\n\r\n", 501),
            "너무 긴 요청 줄": (b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n", 414),
        }
        for name, (data, status) in cases.items():
            with self.subTest(name):
                (got, headers, body), = self.exchange(data, port=port)
                self.assertEqual((got, headers["connection"]), (status, "close"))
                self.assertEqual(headers["access-control-allow-origin"], "*")
                self.assertIsInstance(body["mockError"], str)
                self.wait_until(lambda: any(ln.startswith(f"{status} ") for ln in log), msg=str(log))

    def test_해석할_수_없는_요청_대상은_JSON_400을_주고_연결을_닫음(self):
        log = self.captured_log()
        port = self.extra_server(quiet=False)
        for name, head in (("GET", b"GET http://[ HTTP/1.1\r\nHost: x\r\n\r\n"),
                           ("100-continue", b"POST http://[ HTTP/1.1\r\nHost: x\r\nContent-Length: 999999999\r\n"
                                            b"Expect: 100-continue\r\n\r\n")):
            with self.subTest(name):
                err = io.StringIO()
                with mock.patch("sys.stderr", err):
                    res = self.exchange(head + raw_request("GET", "/me", close=True), port=port)
                self.assertEqual(len(res), 1, "본문을 읽지 않았으므로 뒤의 요청에는 응답하지 않고 닫는다")
                (status, headers, body), = res
                self.assertEqual((status, headers["connection"], headers["access-control-allow-origin"]), (400, "close", "*"))
                self.assertTrue(body["mockError"].startswith("요청 대상을 해석할 수 없음: "), body)
                self.assertNotIn("Traceback", err.getvalue())
        self.wait_until(lambda: sum(ln.startswith("400 ") and "http://[" in ln for ln in log) == 2, msg=str(log))

    def test_Content_Length와_Transfer_Encoding이_함께_온_요청은_응답한_뒤_연결을_닫음(self):
        # 둘이 함께 오면 chunked 로 읽지만, 앞의 프록시와 본문의 끝을 달리 볼 수 있어서 연결을 계속 쓰지 않는다(RFC 9112 §6.3)
        data = raw_request("POST", "/login", {"Content-Length": "3", "Transfer-Encoding": "chunked"},
                           b"3\r\nabc\r\n0\r\n\r\n") + raw_request("GET", "/me", close=True)
        res = self.exchange(data)
        self.assertEqual(len(res), 1, "뒤에 붙인 요청에는 응답하지 않는다")
        self.assertEqual((res[0][0], res[0][1]["connection"]), (200, "close"))

    def test_대기_중에_닫은_요청은_상태를_바꾸지_않아도_취소로_남음(self):
        log = self.captured_log()
        port = self.extra_server(quiet=False)
        self.write("ATT-84/slow.GET.json", {"_mock": {"delayMs": 400}, "body": {}})
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(raw_request("GET", "/slow", {"X-Jira-Ticket": "ATT-84"}))
        time.sleep(0.1)
        s.close()
        self.wait_until(lambda: any(ln.startswith("취소: GET /slow") for ln in log), msg=str(log))

    # ---- 기동 검사 (C1) ----

    def test_설정_값이_틀리면_ConfigError(self):
        a_file = os.path.join(self.mocks_dir, "common", "me.GET.json")
        cases = {
            "PORT": ["abc", "70000", "-1", "1.5"],
            "MOCKS_DIR": [os.path.join(self.mocks_dir, "nope"), a_file],
            "TICKET_HEADER": ["x ticket", "x:ticket"],
            "MOCK_HOST": ["not-an-ip", "999.1.1.1", "::1"],
            "SOCKET_TIMEOUT": ["abc", "-1", "nan"],
            "MAX_BODY_BYTES": ["abc", "0", "-5", "1.5"],
            "ADMIN_ORIGINS": ["ftp://x", "http://a.test/path"],
            "STRICT": ["yes", "2", "true"],
            "DEFAULT_TICKET": ["bad", "ATT-", "ATT-1/x"],
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(name=name, value=value), mock.patch.dict(os.environ, {**CLEAN_SETTINGS, name: value}):
                    with self.assertRaises(server.ConfigError) as cm:
                        server.load_config(mocks_dir=None if name == "MOCKS_DIR" else self.mocks_dir)
                    self.assertTrue(str(cm.exception).startswith(name + "="), str(cm.exception))
        with mock.patch.dict(os.environ, {"PORT": "", **CLEAN_SETTINGS}):
            config = server.load_config(mocks_dir=self.mocks_dir)  # 빈 값은 기본값이다. 바인딩은 하지 않는다
        self.assertEqual((config["port"], config["ticket_header"], config["host"], config["strict"], config["default_ticket"]),
                         (3000, "x-jira-ticket", "0.0.0.0", False, None))

    def test_MOCK_HOST로_바인딩_주소를_정하고_HOST는_읽지_않음(self):
        # HOST 는 tcsh 와 zsh 가 호스트 이름을 넣어 두는 변수라 읽지 않는다. 셸이 export 해 두어도 결과가 같다
        for value, expected in (("127.0.0.1", "127.0.0.1"), ("localhost", "127.0.0.1"), ("", "0.0.0.0")):
            env = {**CLEAN_SETTINGS, "MOCK_HOST": value, "HOST": "my-mac.local"}
            with self.subTest(value), mock.patch.dict(os.environ, env):
                httpd, config = create_server(port=0, mocks_dir=self.mocks_dir, quiet=True)
                httpd.server_close()
                self.assertEqual((config["host"], httpd.server_address[0]), (expected, expected))

    def test_CLEAN_SETTINGS는_서버가_읽는_설정_변수를_모두_비움(self):
        # 셸에 export 된 설정이 테스트 결과를 바꾸지 않게 한다. PORT 는 서버를 띄우는 곳마다 직접 준다
        with open(SERVER_PY, encoding="utf-8") as f:
            names = set(re.findall(r'(?:_setting\(\w+, |os\.environ\.get\()"([A-Z_]+)"', f.read()))
        self.assertIn("MOCKS_DIR", names)
        self.assertEqual(names - {"PORT"}, set(CLEAN_SETTINGS))

    # ---- 진단: 폴더가 없거나 대소문자가 다른 티켓 (C2) ----

    def test_폴더가_없는_티켓은_진단_헤더와_로그로_알림(self):
        log = self.captured_log()
        port = self.extra_server(quiet=False)
        for path, file in (("/me", "common/me.GET.json"), ("/nope", "none")):
            with self.subTest(path):
                _, headers, _, _ = self.call("GET", path, "ATT-85", port=port)
                self.assertEqual(headers["x-mock-file"], file, "응답은 그대로 common")
                self.assertIn("ATT-85", headers["x-mock-warning"])
                self.wait_until(lambda: any(f"GET {path} ticket=ATT-85" in ln and "ATT-85 폴더가 없" in ln for ln in log),
                                msg=str(log))
        self.assertTrue(any("-> (없음, {})" in ln for ln in log), "빠진 목 검사가 찾는 글자는 그대로")
        self.assertNotIn("x-mock-warning", self.call("GET", "/me", "ATT-2")[1])

    def test_대소문자가_다른_티켓_폴더는_쓰지_않고_알림(self):
        self.write("att-86/me.GET.json", {"name": "lower"})
        _, headers, body, _ = self.call("GET", "/me", "ATT-86")
        self.assertEqual((body["data"], headers["x-mock-scope"]), ({"name": "common-me"}, "common"),
                         "OS 와 상관없이 티켓 폴더 이름은 대소문자까지 같아야 한다")
        self.assertIn("att-86", headers["x-mock-warning"])

    def test_소문자_티켓_폴더는_기동할_때_경고(self):
        mocks = tempfile.mkdtemp(prefix="mock-lower-")
        self.addCleanup(shutil.rmtree, mocks, True)
        os.makedirs(os.path.join(mocks, "att-1"))
        os.makedirs(os.path.join(mocks, "common"))
        proc, err, out, _ = self.launch(MOCKS_DIR=mocks)
        self.wait_until(lambda: "att-1" in self.read_out(out), msg=self.read_out(out))
        lines = self.read_out(out).splitlines()
        self.assertRegex(lines[0], r"^mock-server: http://localhost:\d+$", "경고는 배너 첫 줄 뒤에")
        self.assertTrue(any("경고" in ln and "att-1" in ln and "ATT-1" in ln for ln in lines[1:]), lines)
        self.assertEqual(self.stop(proc, err), (0, ""))

    # ---- 내부 정보와 로그 위조 (C3) ----

    def test_읽을_수_없는_파일의_500에_절대_경로가_없음(self):
        self.write("ATT-87/locked.GET.json", {"a": 1})
        self.write("ATT-87/file.GET.json", {"_mock": {"file": "locked.bin"}})
        self.write("ATT-87/locked.bin", b"x")
        self.write("ATT-88/_envelope.json", {"d": "{{body}}"})
        self.write("ATT-88/me.GET.json", {"a": 1})
        locked = [os.path.join(self.mocks_dir, p) for p in ("ATT-87/locked.GET.json", "ATT-87/locked.bin", "ATT-88/_envelope.json")]
        for p in locked:
            os.chmod(p, 0)
            self.addCleanup(os.chmod, p, 0o644)
        for path, ticket, rel in (("/locked", "ATT-87", "ATT-87/locked.GET.json"), ("/file", "ATT-87", "ATT-87/file.GET.json"),
                                  ("/me", "ATT-88", "ATT-88/_envelope.json")):
            with self.subTest(path=path, ticket=ticket):
                status, _, body, _ = self.call("GET", path, ticket)
                self.assertEqual(status, 500)
                self.assertTrue(body["mockError"].startswith(rel + ": "), body)
                for absolute in (self.mocks_dir, os.path.realpath(self.mocks_dir)):
                    self.assertNotIn(absolute, body["mockError"])

    def test_Server_헤더에_Python_버전이_없음(self):
        self.assertEqual(self.call("GET", "/me")[1]["server"], "jira-mock-server")
        self.assertEqual(self.call("OPTIONS", "/me")[1]["server"], "jira-mock-server")

    def test_로그에_찍는_요청_값의_제어_문자는_이스케이프(self):
        log = self.captured_log()
        port = self.extra_server(quiet=False)
        bad = re.compile("[\x00-\x1f\x7f-\x9f  ]")
        requests = [
            b"GET /a\x1b[31mred HTTP/1.1\r\nHost: x\r\nX-Jira-Ticket: ATT-89\r\nConnection: close\r\n\r\n",
            b"GET /me HTTP/1.1\r\nHost: x\r\nX-Jira-Ticket: ATT-1\r\n 200 GET /fake ticket=ATT-1 -> forged\r\nConnection: close\r\n\r\n",
            b"GET /\xc2\x85x HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n",
        ]
        for data in requests:
            self.raw_exchange(data, port=port)
        self.wait_until(lambda: len(log) >= 3, msg=str(log))
        for ln in log:
            self.assertIsNone(bad.search(ln), repr(ln))
        self.assertTrue(any("\\x1b[31mred" in ln for ln in log), log)
        self.assertFalse(any(ln.startswith("200 GET /fake") for ln in log))

    # ---- 관리 endpoint 와 바인딩 (C4) ----

    def test_reset은_POST만_받음(self):
        self.write("ATT-90/count.GET.json", {"_sequence": [{"body": 1}, {"body": 2}]})
        self.call("POST", "/_mock/reset", "ATT-90")
        self.assertEqual(self.call("GET", "/count", "ATT-90")[2]["data"], 1)
        for method in ("GET", "PUT", "DELETE", "PATCH", "HEAD"):
            with self.subTest(method):
                self.assertEqual(self.call(method, "/_mock/reset", "ATT-90")[0], 405)
        self.assertEqual(self.call("GET", "/count", "ATT-90")[2]["data"], 2, "초기화되지 않았다")

    def test_관리_endpoint는_루프백이_아닌_Origin을_막음(self):
        self.write("ATT-91/_scenarios/s/x.GET.json", {})
        self.write("ATT-91/_scenarios/t/x.GET.json", {})
        self.write("ATT-91/count.GET.json", {"_sequence": [{"body": 1}, {"body": 2}]})
        self.call("POST", "/_mock/reset", "ATT-91")
        self.call("POST", "/_mock/scenario/s", "ATT-91")
        self.call("GET", "/count", "ATT-91")
        for origin in ("http://evil.example", "http://192.168.0.10:8080", "null", "http://localhost.evil.example",
                       "http://127.0.0.1.evil.example"):
            for method, path in (("POST", "/_mock/reset"), ("POST", "/_mock/scenario/t"), ("DELETE", "/_mock/scenario"),
                                 ("GET", "/_mock/scenario"), ("GET", "/_mock/routes")):
                with self.subTest(origin=origin, method=method, path=path):
                    status, _, body, _ = self.call(method, path, "ATT-91", headers={"Origin": origin})
                    self.assertEqual(status, 403)
                    self.assertIn("ADMIN_ORIGINS", body["mockError"])
        self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-91")[2]["scenario"], "s", "시나리오는 그대로")
        self.assertEqual(self.call("GET", "/count", "ATT-91")[2]["data"], 2, "카운터도 그대로")
        status, headers, _, _ = self.call("GET", "/x", "ATT-91", headers={"Origin": "http://evil.example"})
        self.assertEqual((status, headers["access-control-allow-origin"]), (200, "http://evil.example"),
                         "일반 endpoint 는 어느 Origin 에도 그대로")

    def test_관리_endpoint는_IP나_localhost가_아닌_Host를_막음(self):
        # DNS rebinding: 공격 페이지가 자기 이름을 이 컴퓨터의 IP 로 바꾸면 그 페이지의 GET 은 같은 origin 이라 Origin 이 없다.
        # 그 요청의 Host 는 공격 페이지의 이름이다
        self.write("ATT-144/_scenarios/s/x.GET.json", {})
        self.call("POST", "/_mock/reset", "ATT-144")
        self.call("POST", "/_mock/scenario/s", "ATT-144")
        for host in ("evil.example", "evil.example:3000", "localhost.evil.example", "127.0.0.1.evil.example", "my-mac.local:1234"):
            for method, path in (("GET", "/_mock/routes"), ("GET", "/_mock/scenario"), ("POST", "/_mock/reset"),
                                 ("DELETE", "/_mock/scenario")):
                with self.subTest(host=host, method=method, path=path):
                    status, _, body, _ = self.call(method, path, "ATT-144", headers={"Host": host})
                    self.assertEqual(status, 403)
                    self.assertIn(f"Host {json.dumps(host)}", body["mockError"])
                    self.assertIn("ADMIN_ORIGINS", body["mockError"])
        self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-144")[2]["scenario"], "s", "시나리오는 그대로")
        # 실기기·에뮬레이터·시뮬레이터·웹·Bruno 가 쓰는 주소: IP 리터럴과 localhost
        for host in ("127.0.0.1:5", "localhost:3000", "LOCALHOST", "localhost.", "[::1]:3000", "10.0.2.2:3000",
                     "192.168.0.10", "[fe80::1]"):
            with self.subTest(host=host):
                self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-144", headers={"Host": host})[0], 200)
        (status, _, body), = self.exchange(b"GET /_mock/routes HTTP/1.0\r\n\r\n")
        self.assertEqual(status, 200, "Host 가 없는 요청(HTTP/1.0)은 막지 않는다")
        self.assertEqual(self.call("GET", "/me", headers={"Host": "evil.example"})[0], 200, "일반 endpoint 는 그대로")

    def test_ADMIN_ORIGINS의_호스트_이름은_관리_endpoint의_Host로도_받음(self):
        port = self.extra_server(ADMIN_ORIGINS="http://my-mac.local:8080")
        for host, status in (("my-mac.local:1234", 200), ("MY-MAC.local", 200), ("other.local", 403)):
            with self.subTest(host):
                self.assertEqual(self.call("GET", "/_mock/routes", headers={"Host": host}, port=port)[0], status)
        port = self.extra_server(ADMIN_ORIGINS="*")
        self.assertEqual(self.call("GET", "/_mock/routes", headers={"Host": "evil.example"}, port=port)[0], 200)

    def test_웹_E2E처럼_루프백_페이지는_관리_endpoint를_부름(self):
        self.write("ATT-92/_scenarios/s/x.GET.json", {})
        for origin in ("http://localhost:5555", "http://127.0.0.1:5555", "http://[::1]:5555", "http://localhost"):
            with self.subTest(origin):
                h = {"Origin": origin}
                status, headers, _, _ = self.call("OPTIONS", "/_mock/reset", headers={
                    **h, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-jira-ticket"})
                self.assertEqual((status, headers["access-control-allow-origin"], headers["access-control-allow-headers"]),
                                 (204, origin, "x-jira-ticket"))
                self.assertEqual(self.call("POST", "/_mock/reset", "ATT-92", headers=h)[2], {"reset": True, "ticket": "ATT-92"})
                self.assertEqual(self.call("POST", "/_mock/scenario/s", "ATT-92", headers=h)[0], 200)
                status, headers, body, _ = self.call("GET", "/_mock/scenario", "ATT-92", headers=h)
                self.assertEqual((status, body["scenario"], headers["access-control-allow-credentials"]), (200, "s", "true"))
                self.assertEqual(self.call("GET", "/_mock/routes?ticket=ATT-92", headers=h)[0], 200)
                self.assertEqual(self.call("DELETE", "/_mock/scenario", "ATT-92", headers=h)[0], 200)

    def test_ADMIN_ORIGINS로_허용할_Origin을_더함(self):
        port = self.extra_server(ADMIN_ORIGINS="http://192.168.0.10:8080, https://qa.example.test")
        for origin, status in (("http://192.168.0.10:8080", 200), ("https://qa.example.test", 200),
                               ("http://localhost:1", 200), ("http://evil.example", 403)):
            with self.subTest(origin):
                self.assertEqual(self.call("POST", "/_mock/reset", headers={"Origin": origin}, port=port)[0], status)
        port = self.extra_server(ADMIN_ORIGINS="*")
        self.assertEqual(self.call("POST", "/_mock/reset", headers={"Origin": "http://evil.example"}, port=port)[0], 200)

    # ---- 시나리오 이름의 대소문자 (C5) ----

    def test_대소문자가_다른_시나리오_이름은_폴더와_맞추지_않음(self):
        log = self.captured_log()
        port = self.extra_server(quiet=False)
        self.write("ATT-93/_scenarios/up/state.GET.json", {"n": "up"})
        self.write("ATT-93/state.GET.json", {"n": "base"})
        self.write("ATT-93/go.POST.json", {"_mock": {"scenario": "UP"}, "body": {}})
        self.assertEqual(self.call("POST", "/go", "ATT-93", port=port)[0], 200)
        self.wait_until(lambda: any(ln.startswith("scenario: ATT-93 -> UP") for ln in log), msg=str(log))
        switch = [ln for ln in log if ln.startswith("scenario: ATT-93 -> UP")][0]
        self.assertIn("폴더가 없어", switch)
        self.assertIn("up", switch.split("폴더가 없어", 1)[1], "대소문자만 다른 폴더를 알려 준다")
        _, headers, body, _ = self.call("GET", "/state", "ATT-93", port=port)
        self.assertEqual((body["data"], headers["x-mock-scope"], headers["x-mock-scenario"]), ({"n": "base"}, "ATT-93", "UP"),
                         "OS 와 상관없이 시나리오 폴더는 이름이 정확히 같을 때만 쓴다")
        self.assertIn("UP", headers["x-mock-warning"])
        status, _, body, _ = self.call("POST", "/_mock/scenario/UP", "ATT-93", port=port)
        self.assertEqual((status, body["scenarios"]), (404, ["up"]))
        self.assertIn("up", body["mockError"])

    # ---- 표준 출력이 닫혀도 응답한다 ----

    def assert_serves(self, port):
        status, headers, body, _ = self.call("GET", "/nope", port=port)  # 로그를 남기는 요청
        self.assertEqual((status, body, headers["x-mock-file"]), (200, {}, "none"))
        self.assertEqual(self.call("GET", "/me", "ATT-4", port=port)[0], 500)  # 예외 처리의 로그도 지난다
        self.assertEqual(self.call("POST", "/_mock/reset", body={"x": 1}, port=port)[2], {"reset": True, "ticket": None})
        self.assertEqual(self.call("GET", "/me", port=port)[2], {"code": "OK", "data": {"name": "common-me"}})

    def test_첫_줄만_읽고_표준_출력_파이프를_닫아도_응답(self):
        proc, err = self.spawn(subprocess.PIPE, 0)
        self.assertTrue(select.select([proc.stdout], [], [], 10)[0], "10초 안에 기동 출력이 없다")
        first = proc.stdout.readline().decode("utf-8")
        m = re.match(r"^mock-server: http://localhost:(\d+)$", first.strip())
        self.assertIsNotNone(m, first)
        proc.stdout.close()  # 남은 기동 출력도 읽지 않고 닫는다. 이제 서버의 출력은 끊긴 파이프로 간다
        self.assert_serves(int(m.group(1)))
        self.assertEqual(self.stop(proc, err), (0, ""), "끊긴 파이프 때문에 종료 코드나 표준 오류가 달라지지 않는다")

    def test_표준_출력이_처음부터_닫힌_파이프여도_뜸(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        r, w = os.pipe()
        os.close(r)
        try:
            proc, err = self.spawn(w, port)
        finally:
            os.close(w)
        deadline = time.time() + 10
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                self.assertIsNone(proc.poll(), "서버가 기동 출력에서 죽었다")
                self.assertLess(time.time(), deadline, "서버가 뜨지 않았다")
                time.sleep(0.05)
        self.assert_serves(port)
        self.assertEqual(self.stop(proc, err), (0, ""))

    def test_표준_출력이_None이어도_응답(self):
        # python3 server.py >&- 로 띄우면 sys.stdout 이 None 이다. print 는 조용히 넘어가지만 write 는 AttributeError 다
        with mock.patch.dict(os.environ, CLEAN_SETTINGS):
            httpd, _ = create_server(port=0, mocks_dir=self.mocks_dir, quiet=False, host="127.0.0.1")
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with mock.patch("sys.stdout", None):
                server.say("배너")
                self.assert_serves(httpd.server_address[1])
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_표준_출력이_닫힌_파일이어도_응답(self):
        closed = io.StringIO()
        closed.close()
        with mock.patch.dict(os.environ, CLEAN_SETTINGS):
            httpd, _ = create_server(port=0, mocks_dir=self.mocks_dir, quiet=False, host="127.0.0.1")
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with mock.patch("sys.stdout", closed):
                self.assert_serves(httpd.server_address[1])
        finally:
            httpd.shutdown()
            httpd.server_close()


    def test_SIGTERM이면_Ctrl_C처럼_끝나고_남긴_로그는_그대로(self):
        # 스크립트(flutter-e2e.sh, check.sh)는 kill(SIGTERM)로 끝내고 기다린 뒤 로그를 옮긴다
        proc, err, out, port = self.launch()
        self.assertEqual(self.call("GET", "/nope", port=port)[0], 200)
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=10), 0)
        err.seek(0)
        self.assertEqual(err.read(), b"")
        self.assertIn("200 GET /nope ticket=- -> (없음, {})\n", self.read_out(out))

    def test_여러_스레드가_동시에_남긴_로그_줄이_섞이지_않음(self):
        # flutter-e2e.sh 처럼 PYTHONUNBUFFERED=1 로 파일에 받으면 print 의 본문과 줄바꿈이 따로 써져 줄이 붙을 수 있었다.
        # 빠진 목 검사와 사람이 읽는 서버 로그는 줄 단위다
        code = ("import sys, threading\nsys.path.insert(0, sys.argv[1])\nimport server\n"
                "def work(i):\n    for j in range(300):\n        server.say('%02d-%04d ' % (i, j) + 'x' * 200)\n"
                "ts = [threading.Thread(target=work, args=(i,)) for i in range(16)]\n"
                "[t.start() for t in ts]\n[t.join() for t in ts]\n")
        with tempfile.TemporaryFile() as out:
            subprocess.run([sys.executable, "-B", "-c", code, os.path.dirname(SERVER_PY)], stdout=out, timeout=60,
                           env=server_env(PYTHONUNBUFFERED="1"), check=True)
            out.seek(0)
            lines = out.read().decode("utf-8").split("\n")
        self.assertEqual(lines[-1], "")
        bad = [ln[:40] for ln in lines[:-1] if not re.fullmatch(r"\d\d-\d{4} x{200}", ln)]
        self.assertEqual((len(lines) - 1, bad[:3], len(bad)), (16 * 300, [], 0))

    # ---- 비교·치환 규칙 (B7~B10, B13) ----

    def test_안쪽_cases가_불일치면_바깥의_다음_항목으로(self):
        self.write("ATT-94/pick.GET.json", {"_cases": [
            {"when": {"query": {"x": "1"}}, "_cases": [{"when": {"query": {"y": "1"}}, "body": "inner"}]},
            {"body": "next"},
        ]})
        self.assertEqual(self.call("GET", "/pick?x=1&y=1", "ATT-94")[2]["data"], "inner")
        status, headers, body, _ = self.call("GET", "/pick?x=1", "ATT-94")
        self.assertEqual((status, headers["x-mock-file"], body.get("data")), (200, "ATT-94/pick.GET.json", "next"))

    def test_버린_cases_항목_안의_sequence_카운터는_오르지_않음(self):
        self.write("ATT-94/seqpick.GET.json", {"_cases": [
            {"when": {"query": {"x": "1"}}, "_sequence": [
                {"_cases": [{"when": {"query": {"y": "1"}}, "body": "s1"}]},
                {"body": "s2"},
            ]},
            {"body": "next"},
        ]})
        self.call("POST", "/_mock/reset", "ATT-94")
        self.assertEqual(self.call("GET", "/seqpick?x=1", "ATT-94")[2]["data"], "next")
        self.assertEqual(self.call("GET", "/seqpick?x=1&y=1", "ATT-94")[2]["data"], "s1", "버린 항목의 카운터가 올랐다")

    def test_응답_파일을_고치면_sequence가_처음부터(self):
        rel = "ATT-95/seq.GET.json"
        self.write(rel, {"_sequence": ["a", "b"]})
        path = os.path.join(self.mocks_dir, rel)
        self.call("POST", "/_mock/reset", "ATT-95")
        self.assertEqual([self.call("GET", "/seq", "ATT-95")[2]["data"] for _ in range(2)], ["a", "b"])
        self.write(rel, {"_sequence": ["a", "b"]})
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5 * 10 ** 9))  # 같은 내용이어도 수정 시각이 바뀌면 새 파일이다
        self.assertEqual([self.call("GET", "/seq", "ATT-95")[2]["data"] for _ in range(3)], ["a", "b", "b"])

    def test_바깥_sequence의_항목마다_안쪽_sequence_카운터가_따로(self):
        self.write("ATT-95/nested.GET.json", {"_sequence": [
            {"_sequence": ["a1", "a2", "a3"]},
            {"_sequence": ["b1", "b2", "b3"]},
        ]})
        self.call("POST", "/_mock/reset", "ATT-95")
        got = [self.call("GET", "/nested", "ATT-95")[2]["data"] for _ in range(5)]
        self.assertEqual(got, ["a1", "b1", "b2", "b3", "b3"])

    def test_sequence_카운터_수에_상한이_있어_가장_오래된_것부터_잊음(self):
        self.write("common/capped.GET.json", {"_sequence": ["first", "second"]})
        with mock.patch.object(server, "MAX_COUNTERS", 3, create=True):
            port = self.extra_server()
            got = lambda t: self.call("GET", "/capped", t, port=port)[2]["data"]  # noqa: E731
            self.assertEqual([got("ATT-96"), got("ATT-96")], ["first", "second"])
            for t in ("ATT-97", "ATT-98", "ATT-99"):  # 티켓마다 카운터 하나. 넷째에서 ATT-96 이 밀려난다
                got(t)
            self.assertEqual(got("ATT-96"), "first", "상한을 넘었는데 가장 오래된 카운터가 남아 있다")
            self.assertEqual(got("ATT-99"), "second", "최근 카운터는 남는다")

    def test_점이_든_키는_키_그대로_먼저_찾음(self):
        self.write("ATT-120/dots.POST.json", {"_cases": [
            {"when": {"body": {"page.size": 10}}, "body": {"hit": "body"}},
            {"when": {"query": {"page.size": "5"}}, "body": {"hit": "query", "size": "{{query.page.size}}"}},
        ]})
        self.assertEqual(self.call("POST", "/dots", "ATT-120", body={"page.size": 10})[2]["data"], {"hit": "body"})
        self.assertEqual(self.call("POST", "/dots?page.size=5", "ATT-120", body={})[2]["data"], {"hit": "query", "size": "5"})
        self.assertEqual(self.call("POST", "/dots", "ATT-120", body={"page": {"size": 10}})[2]["data"], {"hit": "body"},
                         "키가 없으면 예전처럼 점 경로")

    def test_반복된_쿼리_키는_하나라도_같으면_일치하고_배열로도_맞춤(self):
        self.write("ATT-120/tags.GET.json", {"_cases": [
            {"when": {"query": {"tag": ["a", "b"]}}, "body": {"hit": "both", "last": "{{query.tag}}"}},
            {"when": {"query": {"tag": "a"}}, "body": {"hit": "any"}},
        ]})
        self.assertEqual(self.call("GET", "/tags?tag=a&tag=b", "ATT-120")[2]["data"], {"hit": "both", "last": "b"})
        self.assertEqual(self.call("GET", "/tags?tag=c&tag=a", "ATT-120")[2]["data"], {"hit": "any"})
        self.assertEqual(self.call("GET", "/tags?tag=a", "ATT-120")[2]["data"], {"hit": "any"})
        self.write("ATT-120/one.GET.json", {"_cases": [{"when": {"query": {"tag": ["a"]}}, "body": "one"}]})
        self.assertEqual(self.call("GET", "/one?tag=a", "ATT-120")[2]["data"], "one", "한 번만 온 키도 값 하나짜리 목록")
        self.assertEqual(self.call("GET", "/one?tag=a&tag=a", "ATT-120")[2], {}, "값 수가 다르면 불일치")
        self.write("ATT-120/form.POST.json", {"_cases": [{"when": {"body": {"k": ["1", "2"]}}, "body": "form"}]})
        self.assertEqual(self.call("POST", "/form", "ATT-120", body="k=1&k=2",
                                   content_type="application/x-www-form-urlencoded")[2]["data"], "form", "form 본문도 같다")
        self.assertEqual(self.call("POST", "/form", "ATT-120", body={"k": "1"})[2], {}, "JSON 본문의 문자열은 배열과 다르다")
        self.assertEqual(self.call("GET", "/tags?tag=c", "ATT-120")[2], {}, "맞는 값이 없으면 불일치")

    def test_배열은_원소마다_스칼라와_같은_규칙으로_비교(self):
        self.write("ATT-120/arr.POST.json", {"_cases": [
            {"when": {"body": {"ids": ["1", "2"]}}, "body": "ids"},
            {"when": {"body": {"flags": [True]}}, "body": "flags"},
        ]})
        self.assertEqual(self.call("POST", "/arr", "ATT-120", body={"ids": [1, 2.0]})[2]["data"], "ids")
        self.assertEqual(self.call("POST", "/arr", "ATT-120", body={"flags": [1]})[2], {}, "1 과 true 는 다르다(D7)")
        self.assertEqual(self.call("POST", "/arr", "ATT-120", body={"ids": [1]})[2], {}, "길이가 다르면 불일치(L7)")

    def test_headers_플레이스홀더는_대소문자를_가리지_않음(self):
        self.write("ATT-121/who.GET.json", {"user": "{{headers.X-User}}", "line": "user={{headers.X-User}}"})
        body = self.call("GET", "/who", "ATT-121", headers={"x-user": "kim"})[2]
        self.assertEqual(body["data"], {"user": "kim", "line": "user=kim"})

    def test_HEAD는_sequence_카운터를_올리지_않음(self):
        self.write("ATT-122/count.GET.json", {"_sequence": [{"body": "first"}, {"body": "second"}]})
        self.write("ATT-122/hcount.HEAD.json", {"_sequence": [
            {"_mock": {"headers": {"x-item": "1"}}}, {"_mock": {"headers": {"x-item": "2"}}}]})
        self.call("POST", "/_mock/reset", "ATT-122")
        self.call("HEAD", "/count", "ATT-122")
        self.call("HEAD", "/count", "ATT-122")
        self.assertEqual(self.call("GET", "/count", "ATT-122")[2]["data"], "first", "GET 파일로 답한 HEAD 가 카운터를 올렸다")
        items = [self.call("HEAD", "/hcount", "ATT-122")[1]["x-item"] for _ in range(2)]
        self.assertEqual(items, ["1", "1"], "HEAD 파일의 _sequence 카운터가 올랐다")

    def test_HEAD는_시나리오를_바꾸지_않음(self):
        self.write("ATT-123/go.GET.json", {"_mock": {"scenario": "next"}, "body": {}})
        self.write("ATT-123/hgo.HEAD.json", {"_mock": {"scenario": "next"}})
        self.write("ATT-123/_scenarios/next/x.GET.json", {})
        self.call("POST", "/_mock/reset", "ATT-123")
        for path in ("/go", "/hgo"):
            with self.subTest(path):
                self.assertEqual(self.call("HEAD", path, "ATT-123")[0], 200)
                self.assertIsNone(self.call("GET", "/_mock/scenario", "ATT-123")[2]["scenario"])
        self.call("GET", "/go", "ATT-123")
        self.assertEqual(self.call("GET", "/_mock/scenario", "ATT-123")[2]["scenario"], "next", "GET 은 그대로 바꾼다")

    # ---- 설정으로 켜는 기능과 치환 (L1~L4, when.params) ----

    def test_when_params로_경로_파라미터를_비교(self):
        self.write("ATT-124/users/{id}.GET.json", {"_cases": [
            {"when": {"params": {"id": "1"}}, "body": "one"},
            {"when": {"params": {"id": 2}}, "body": "two"},
            {"body": "other"},
        ]})
        got = lambda p: self.call("GET", p, "ATT-124")[2]["data"]  # noqa: E731
        self.assertEqual([got("/users/1"), got("/users/2"), got("/users/3")], ["one", "two", "other"])

    def test_STRICT면_응답_파일이_없는_요청은_404_오류(self):
        self.write("ATT-125/only.GET.json", {"_cases": [{"when": {"query": {"a": "1"}}, "body": "a"}]})
        log = self.captured_log()
        port = self.extra_server(quiet=False, STRICT="1")
        status, headers, body, _ = self.call("GET", "/nope", "ATT-125", port=port)
        self.assertEqual(status, 404)
        self.assertEqual((headers["x-mock-file"], headers["x-mock-scope"]), ("none", "none"))
        self.assertTrue(body["mockError"].startswith("응답 파일이 없음: GET /nope (찾아본 곳: ATT-125 → common."),
                        body["mockError"])
        self.assertEqual(self.call("GET", "/only?a=2", "ATT-125", port=port)[0], 404, "조건이 맞지 않아도 없음")
        self.assertEqual(self.call("GET", "/only?a=1", "ATT-125", port=port)[2]["data"], "a")
        status, headers, _, _ = self.call("GET", "/nope", "ATT-999", port=port)
        self.assertEqual(status, 404)
        self.assertIn("no ticket folder ATT-999", headers["x-mock-warning"], "경고 헤더는 그대로 붙는다")
        self.wait_until(lambda: any("404 GET /nope ticket=ATT-125 -> (없음, 404 STRICT)" == ln for ln in log), msg=str(log))
        self.assertEqual(self.call("GET", "/nope", "ATT-125")[:3:2], (200, {}), "기본은 200 {} (D6)")

    def test_DEFAULT_TICKET은_티켓_헤더가_없는_요청의_티켓(self):
        self.write("ATT-126/dt.GET.json", {"who": "ATT-126"})
        self.write("ATT-126/seq.GET.json", {"_sequence": ["s1", "s2"]})
        self.write("ATT-126/_scenarios/later/dt.GET.json", {"who": "later"})
        port = self.extra_server(DEFAULT_TICKET=" att-126 ")
        call = lambda *a, **k: self.call(*a, port=port, **k)  # noqa: E731
        status, headers, body, _ = call("GET", "/dt")
        self.assertEqual((status, headers["x-mock-scope"], body["data"]), (200, "ATT-126", {"who": "ATT-126"}))
        self.assertEqual(call("GET", "/dt", "ATT-1")[1]["x-mock-scope"], "none", "헤더가 있으면 헤더의 티켓")
        self.assertEqual(call("GET", "/dt", "bad")[0], 400, "형식이 틀린 헤더는 그대로 400")
        self.assertEqual(call("POST", "/_mock/scenario/later")[2], {"ticket": "ATT-126", "scenario": "later"})
        self.assertEqual(call("GET", "/dt")[2]["data"], {"who": "later"})
        self.assertEqual(call("GET", "/seq")[2]["data"], "s1")
        self.assertEqual(call("POST", "/_mock/reset")[2], {"reset": True, "ticket": None}, "헤더 없는 초기화는 모든 티켓")
        self.assertEqual(call("GET", "/dt")[2]["data"], {"who": "ATT-126"})
        self.assertEqual(call("GET", "/seq")[2]["data"], "s1")
        self.assertEqual(self.call("GET", "/dt")[1]["x-mock-scope"], "none", "기본은 티켓 없음(D4)")

    def test_STRICT와_DEFAULT_TICKET을_함께_쓰면_기본_티켓의_스코프에서_찾고_없으면_404(self):
        self.write("ATT-134/dt.GET.json", {"who": "ATT-134"})
        self.write("ATT-134/only.GET.json", {"_cases": [{"when": {"query": {"a": "1"}}, "body": "a"}]})
        self.write("ATT-134/_scenarios/s/dt.GET.json", {"who": "s"})
        port = self.extra_server(STRICT="1", DEFAULT_TICKET="att-134")
        call = lambda *a, **k: self.call(*a, port=port, **k)  # noqa: E731
        status, headers, body, _ = call("GET", "/dt")
        self.assertEqual((status, headers["x-mock-scope"], body["data"]), (200, "ATT-134", {"who": "ATT-134"}))
        self.assertEqual(call("GET", "/me")[2]["data"], {"name": "common-me"}, "기본 티켓에 없으면 common")
        for path in ("/nope", "/only?a=2"):
            with self.subTest(path):
                status, headers, body, _ = call("GET", path)
                self.assertEqual((status, headers["x-mock-file"]), (404, "none"))
                self.assertIn("(찾아본 곳: ATT-134 → common.", body["mockError"])
        self.assertIn("(찾아본 곳: ATT-1 → common.", call("GET", "/nope", "ATT-1")[2]["mockError"], "헤더가 있으면 헤더의 티켓")
        self.assertEqual(call("GET", "/nope", "bad")[0], 400, "형식이 틀린 헤더는 404 보다 먼저 400")
        call("POST", "/_mock/scenario/s")
        status, headers, body, _ = call("GET", "/nope")
        self.assertEqual((status, headers["x-mock-scenario"]), (404, "s"))
        self.assertIn("(찾아본 곳: ATT-134/_scenarios/s → ATT-134 → common.", body["mockError"])
        self.assertEqual(call("GET", "/dt")[2]["data"], {"who": "s"})
        self.assertEqual(call("POST", "/_mock/reset")[2], {"reset": True, "ticket": None})
        self.assertEqual(call("GET", "/dt")[2]["data"], {"who": "ATT-134"}, "헤더 없는 초기화는 기본 티켓도 지운다")

    def test_TICKET_HEADER로_바꾼_이름의_헤더로_티켓을_받음(self):
        self.write("ATT-135/who.GET.json", {"who": "ATT-135"})
        self.write("ATT-135/n.GET.json", {"_sequence": ["n1", "n2"]})
        self.write("ATT-135/_scenarios/s/who.GET.json", {"who": "s"})
        port = self.extra_server(TICKET_HEADER="X-Tenant")
        call = lambda path, method="GET", **h: self.call(method, path, headers=h, port=port)  # noqa: E731
        status, headers, body, _ = call("/who", **{"X-Tenant": "att-135"})
        self.assertEqual((status, headers["x-mock-scope"], body["data"]), (200, "ATT-135", {"who": "ATT-135"}))
        self.assertEqual(call("/who", **{"x-tenant": " ATT-135 "})[1]["x-mock-scope"], "ATT-135", "이름은 대소문자 무시")
        self.assertEqual(call("/who", **{"X-Jira-Ticket": "ATT-135"})[1]["x-mock-scope"], "none", "옛 이름은 보지 않는다")
        self.assertEqual(call("/who", **{"X-Tenant": "nope"})[0], 400)
        status, _, body, _ = call("/_mock/scenario", **{"X-Jira-Ticket": "ATT-135"})
        self.assertEqual(status, 400)
        self.assertIn("x-tenant 헤더가 필요함", body["mockError"], "오류 문구도 바꾼 이름을 말한다")
        self.assertEqual(call("/_mock/scenario/s", "POST", **{"X-Tenant": "ATT-135"})[2], {"ticket": "ATT-135", "scenario": "s"})
        self.assertEqual(call("/who", **{"X-Tenant": "ATT-135"})[2]["data"], {"who": "s"})
        self.assertEqual(call("/n", **{"X-Tenant": "ATT-135"})[2]["data"], "n1")
        self.assertEqual(call("/_mock/reset", "POST", **{"X-Tenant": "ATT-135"})[2], {"reset": True, "ticket": "ATT-135"})
        self.assertEqual(call("/n", **{"X-Tenant": "ATT-135"})[2]["data"], "n1", "바꾼 이름의 헤더로 그 티켓만 초기화")
        self.assertEqual(call("/who", **{"X-Tenant": "ATT-135"})[2]["data"], {"who": "ATT-135"})

    def test_치환_필터로_기본값과_형_변환(self):
        self.write("ATT-127/f/{id}.POST.json", {
            "id": "{{params.id|int}}", "page": "{{ query.page | default:1 | int }}", "ratio": "{{query.r|number}}",
            "on": "{{query.on|bool}}", "n": "{{body.n|string}}", "nick": "{{body.nick|default:없음}}",
            "label": "id={{params.id|int}}, page={{query.page|default:1}}", "keep": "{{query.x|int}}",
            "app": "{{user.name|upper}}"})
        status, _, body, _ = self.call("POST", "/f/42?r=1.5&on=true", "ATT-127", body={"n": 7, "nick": None})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"], {"id": 42, "page": 1, "ratio": 1.5, "on": True, "n": "7", "nick": "없음",
                                        "label": "id=42, page=1", "keep": "{{query.x|int}}", "app": "{{user.name|upper}}"})
        self.assertEqual(self.call("POST", "/f/7?page=3&r=2&on=0", "ATT-127", body={})[2]["data"]["page"], 3)
        for path, value in (("/f/abc?r=1", '"abc"'), ("/f/1?r=1_000", '"1_000"'), ("/f/1?r=nan", '"nan"'),
                            ("/f/1?r=1&on=yes", '"yes"'), ("/f/%201?r=1", '" 1"')):
            with self.subTest(path):
                self.assert_spec_error("POST", path, "ATT-127", "ATT-127/f/{id}.POST.json", value, "로 바꿀 수 없음")

    def test_필터를_잘못_쓰면_500(self):
        self.write("ATT-127/bad.GET.json", {"_cases": [{"body": {"a": "{{params.id|integer}}"}}]})
        self.write("ATT-127/nodef.GET.json", ["{{query.a|default}}"])
        self.write("ATT-127/arg.GET.json", {"_mock": {"headers": {"x-a": "{{query.a|int:3}}"}}, "body": 1})
        self.assert_spec_error("GET", "/bad", "ATT-127", "ATT-127/bad.GET.json",
                               '_cases[0].body.a: 플레이스홀더 "{{params.id|integer}}": 모르는 필터 "integer"')
        self.assert_spec_error("GET", "/nodef", "ATT-127", "ATT-127/nodef.GET.json", '[0]: 플레이스홀더', "default:<값>")
        self.assert_spec_error("GET", "/arg", "ATT-127", "ATT-127/arg.GET.json", '_mock.headers.x-a: ', "값을 붙이지 않는다")

    def test_mock_headers와_mock_file도_치환(self):
        self.write("ATT-128/loc/{id}.POST.json", {"_mock": {"status": 201, "headers": {
            "Location": "/users/{{params.id}}", "x-n": ["a-{{query.q}}", 5], "x-whole": "{{query.q|int}}"}}, "body": {}})
        self.write("ATT-128/files/doc-1.txt", "one")
        self.write("ATT-128/doc/{id}.GET.json", {"_mock": {"file": "../files/doc-{{params.id}}.txt"}})
        self.write("ATT-128/q.GET.json", {"_mock": {"file": "files/{{query.f}}"}})
        status, lines, _ = self.header_lines("POST", "/loc/9?q=12", "ATT-128")
        self.assertIn("201", status)
        self.assertIn(("location", "/users/9"), lines)
        self.assertEqual([v for k, v in lines if k == "x-n"], ["a-12", "5"])
        self.assertIn(("x-whole", "12"), lines)
        self.assertEqual(self.call("GET", "/doc/1", "ATT-128")[3], b"one")
        self.assertEqual(self.call("GET", "/q?f=doc-1.txt", "ATT-128")[3], b"one")
        self.assert_spec_error("GET", "/doc/2", "ATT-128", "ATT-128/doc/{id}.GET.json", "files/doc-2.txt")
        for f in ("../ATT-2/me.GET.json", "..", "a%00b"):
            with self.subTest(f):
                self.assert_spec_error("GET", "/q?f=" + f, "ATT-128", "ATT-128/q.GET.json", "파일 이름 한 조각이 아님")
        self.write("ATT-128/inj.GET.json", {"_mock": {"headers": {"x-q": "{{query.q}}"}}, "body": 1})
        self.assert_spec_error("GET", "/inj?q=a%0d%0ax-injected:1", "ATT-128", "ATT-128/inj.GET.json", "제어 문자")

class ValueRulesTest(unittest.TestCase):
    """README 와 DESIGN §5.5, §6.1 이 든 값의 예를 소켓 없이 render, partial_match 로 확인한다."""

    def test_필터의_예(self):
        ok = {
            "int": [("42", 42), ("-3", -3), ("042", 42), (4.0, 4)],
            "number": [("1.5", 1.5), ("2", 2), ("1e3", 1000.0), ("-0.5", -0.5)],
            "bool": [("true", True), ("1", True), (1, True), ("false", False), ("0", False), (0, False)],
            "string": [(7, "7"), (7.0, "7"), (True, "true")],
        }
        bad = {
            "int": ["4.5", " 4", "abc", "1_000", True],
            "number": ["nan", "inf", "1_000", ".5", " 1"],
            "bool": ["yes", "True", 2],
        }
        for name, cases in ok.items():
            for value, expected in cases:
                with self.subTest(name=name, value=value):
                    got = server.render("{{query.v|%s}}" % name, {"query": {"v": value}})
                    self.assertEqual((got, type(got)), (expected, type(expected)))
        for name, values in bad.items():
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(server.MockError) as cm:
                    server.render("{{query.v|%s}}" % name, {"query": {"v": value}})
                self.assertIn(f"를 {name} 로 바꿀 수 없음", str(cm.exception))

    def test_default는_문자열이고_형은_뒤의_필터가_정함(self):
        ctx = {"query": {"page": "3"}, "body": {"nick": None}}
        self.assertEqual(server.render("{{query.page|default:1}}", ctx), "3")
        self.assertEqual(server.render("{{query.x|default:1}}", ctx), "1")
        self.assertEqual(server.render("{{query.x|default:1|int}}", ctx), 1)
        self.assertEqual(server.render("{{ query.page | default:1 | int }}", ctx), 3)
        self.assertEqual(server.render("{{body.nick|default: 없음 }}", ctx), "없음")
        self.assertEqual(server.render("{{query.x|int}}", ctx), "{{query.x|int}}", "값이 없으면 원문")
        self.assertEqual(server.render("p={{query.x|default:1|int}}", ctx), "p=1")
        self.assertEqual(server.render("{{user.name|default:x}}", ctx), "{{user.name|default:x}}", "모르는 뿌리는 그대로")

    def test_조건_비교의_예(self):
        q = server.multi_dict
        cases = [
            (q([("tag", "a"), ("tag", "b")]), {"tag": ["a", "b"]}, True),
            (q([("tag", "b"), ("tag", "a")]), {"tag": ["a", "b"]}, False),
            (q([("tag", "c"), ("tag", "a")]), {"tag": "a"}, True),
            (q([("tag", "a")]), {"tag": ["a"]}, True),
            (q([("tag", "a"), ("tag", "a")]), {"tag": ["a"]}, False),
            ({"tag": "a"}, {"tag": ["a"]}, False),
            ({"ids": [1, 2.0]}, {"ids": ["1", "2"]}, True),
            ({"flags": [1]}, {"flags": [True]}, False),
            ({"ids": [1]}, {"ids": ["1", "2"]}, False),
            ({"page.size": 10}, {"page.size": 10}, True),
            ({"page": {"size": 10}}, {"page.size": "10"}, True),
            ({"a.b": {"c": 1}}, {"a.b.c": 1}, True),
            ({"n": 7.0, "on": True}, {"n": "7", "on": "true"}, True),
            ({}, {"authorization": None}, True),
        ]
        for actual, expected, result in cases:
            with self.subTest(actual=actual, expected=expected):
                self.assertIs(server.partial_match(actual, expected), result)

    def test_껍데기의_본문_자리에는_필터를_붙일_수_없음(self):
        env = server.mark_slots({"data": "{{body}}", "x": "{{body|string}}", "y": "{{ body }}"})
        self.assertIs(env["data"], server._SLOT)
        self.assertIs(env["y"], server._SLOT)
        self.assertEqual(server.render(env, {"body": {"a": 1}})["x"], "{{body|string}}")
        self.assertEqual(server.validate_envelope({"data": "{{body}}", "x": "{{body|string}}"}), [])


def nested(keys, leaf):
    """keys 순서대로 중첩한 객체. nested(["a", "b"], 1) == {"a": {"b": 1}}"""
    for k in reversed(keys):
        leaf = {k: leaf}
    return leaf


class PureFunctionTest(unittest.TestCase):
    """응답을 정하는 함수를 소켓 없이 직접 부른다(DESIGN §3.2). 소켓 테스트가 다루지 않는 경계값을 본다:
    빈 값, 아주 큰 수, 깊은 점 경로, 유니코드 키, 필터 조합. 기대값은 DESIGN(§3.4, §5.5, §5.6, §6.1, §7.3)에서 가져온다."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mock-pure-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, rel, value):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
        return os.path.realpath(path)

    def config(self, **settings):
        with mock.patch.dict(os.environ, CLEAN_SETTINGS):
            return server.load_config(port=0, mocks_dir=self.dir, quiet=True, host="127.0.0.1", **settings)

    @staticmethod
    def request(method, target, headers=None, body="", config=None):
        """Handler 가 넘기는 것과 같은 Request. 헤더는 http.server 처럼 이름의 대소문자를 가리지 않는 메시지로 준다."""
        text = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items()) + "\r\n"
        msg = http.client.parse_headers(io.BytesIO(text.encode("latin-1")))
        config = config or {"ticket_header": "x-jira-ticket", "default_ticket": None}
        return server.Request(method, target, msg, config["ticket_header"], body, config["default_ticket"])

    def resolve(self, config, method, target, headers=None, body="", active=None, counters=None, epoch=(0, 0)):
        return server.resolve(config, self.request(method, target, headers, body, config), active,
                              {} if counters is None else counters, epoch)

    # ---- build_headers, make_reply (§7.3) ----

    def test_build_headers는_이름을_소문자로_합치고_뒤의_층이_이김(self):
        lines = server.build_headers([{"Content-Type": "a", "X-One": "1"}, {"content-type": "b", "X-Two": 2}],
                                     5, {"content-type": "default", "vary": "Origin"})
        self.assertEqual(lines, [("content-type", "b"), ("x-one", "1"), ("x-two", "2"), ("vary", "Origin"),
                                 ("content-length", "5")], "처음 나온 자리에 마지막 값, 기본값은 없을 때만, 길이는 끝")
        self.assertEqual(server.build_headers([], None), [], "층도 길이도 없으면 빈 목록")
        self.assertEqual(server.build_headers([], 0), [("content-length", "0")])
        owned = server.build_headers([{"Content-Length": "999", "TRANSFER-ENCODING": "chunked", "x": ""}], None)
        self.assertEqual(owned, [("x", "")], "길이와 끝은 서버가 정한다. 빈 값은 그대로")
        self.assertEqual(server.build_headers([{"set-cookie": "old"}, {"Set-Cookie": ["a=1", "b=2", 3]}], 1),
                         [("set-cookie", "a=1"), ("set-cookie", "b=2"), ("set-cookie", "3"), ("content-length", "1")])
        self.assertEqual(server.build_headers([{"x": "a\tb", "y": "café"}], None), [("x", "a\tb"), ("y", "café")],
                         "탭과 latin-1 글자는 된다")

    def test_build_headers는_쓸_수_없는_이름과_값을_보내기_전에_막음(self):
        for layer, part in (({"bad name": "v"}, "이름"), ({"x-한": "v"}, "이름"), ({"": "v"}, "이름"),
                            ({"x": "a\nb"}, "제어 문자"), ({"x": "a\rb"}, "제어 문자"), ({"x": "\x7f"}, "제어 문자"),
                            ({"x": "\x00"}, "제어 문자"), ({"x": "한글"}, "latin-1"), ({"x": ["ok", "한"]}, "latin-1"),
                            ({"x": " "}, "latin-1")):
            with self.subTest(layer), self.assertRaises(server.HeaderError) as cm:
                server.build_headers([layer], 0)
            self.assertIn(part, str(cm.exception))

    def test_make_reply의_본문과_길이(self):
        r = server.make_reply("GET", 200, [], {"이름": "김", "n": 10 ** 30})
        self.assertEqual(json.loads(r.payload), {"이름": "김", "n": 10 ** 30})
        self.assertIn("김".encode("utf-8"), r.payload, "한글을 \\u 로 바꾸지 않는다")
        self.assertEqual(dict(r.headers)["content-length"], str(len(r.payload)), "길이는 글자 수가 아니라 바이트 수")
        self.assertEqual(dict(r.headers)["content-type"], "application/json; charset=utf-8")
        r = server.make_reply("GET", 200, [], "한")
        self.assertEqual((r.payload, dict(r.headers)), ("한".encode("utf-8"),
                                                        {"content-type": "text/plain; charset=utf-8", "content-length": "3"}))
        r = server.make_reply("GET", 200, [], b"\x00\xff")
        self.assertEqual(r.headers, [("content-length", "2")], "bytes 에는 기본 Content-Type 을 달지 않는다")
        for body, payload in ((None, b"null"), (0, b"0"), ("", b""), ({}, b"{}"), ([], b"[]")):
            with self.subTest(body=body):
                r = server.make_reply("GET", 200, [], body)
                self.assertEqual((r.payload, dict(r.headers)["content-length"]), (payload, str(len(payload))))
        r = server.make_reply("GET", 200, [])
        self.assertEqual((r.payload, r.headers), (b"", [("content-length", "0")]), "본문 없음은 0바이트, Content-Type 없음")
        big = "x" * (4 * 1024 * 1024 + 1)
        self.assertEqual(dict(server.make_reply("GET", 200, [], big).headers)["content-length"], str(len(big)))
        r = server.make_reply("GET", 200, [{"Content-Type": "text/csv"}], "a,b")
        self.assertEqual([v for n, v in r.headers if n == "content-type"], ["text/csv"], "층의 값이 기본값을 이긴다")

    def test_make_reply는_본문_없는_상태와_HEAD를_가림(self):
        for status in (204, 304):
            with self.subTest(status=status):
                r = server.make_reply("GET", status, [], {"x": 1})
                self.assertEqual((r.status, r.payload, r.headers), (status, b"", []), "본문도 길이도 Content-Type 도 없다")
        r = server.make_reply("GET", 205, [], {"x": 1})
        self.assertEqual((r.payload, r.headers), (b"", [("content-length", "0")]), "205 는 본문이 없고 길이 0 을 단다")
        for status in (200, 206, 299, 404, 599):
            with self.subTest(status=status):
                self.assertEqual(server.make_reply("GET", status, [], {"x": 1}).payload, b'{\n  "x": 1\n}')
        get = server.make_reply("GET", 200, [{"x-a": "1"}], {"이름": "김"})
        head = server.make_reply("HEAD", 200, [{"x-a": "1"}], {"이름": "김"})
        self.assertEqual((head.payload, head.headers), (b"", get.headers), "HEAD 는 같은 헤더(길이까지)에 본문만 없다")
        self.assertEqual(server.make_reply("HEAD", 304, [], {"x": 1}).headers, [])
        self.assertEqual(server.make_reply("HEAD", 200, [], b"abc").headers, [("content-length", "3")])

    # ---- route (§4, §8.1) ----

    def test_route는_응답_파일로_정할_요청이면_None(self):
        config, state = self.config(), server.State()
        for method, target, headers in (("GET", "/me", {}), ("GET", "/me", {"X-Jira-Ticket": "   "}),
                                        ("POST", "/x", {"x-jira-ticket": "a-0"}),
                                        ("GET", "/x", {"X-Jira-Ticket": "A" * 500 + "-" + "9" * 500}),
                                        ("GET", "/_mock/routes/", {}), ("GET", "/_mock/other", {}),
                                        ("GET", "/_mock", {}), ("GET", "/_mock/scenariox", {"X-Jira-Ticket": "ATT-1"})):
            with self.subTest(method=method, target=target, headers=headers):
                self.assertIsNone(server.route(config, state, self.request(method, target, headers)))

    def test_route의_티켓_형식_오류는_헤더_원문을_알림(self):
        config, state = self.config(), server.State()
        for raw in ("ATT", "ATT-", "-1", "1ATT-1", "ATT-1-2", "ATT_1", "ÄTT-1", "ATT-²", "ATT 1", "../ATT-1", "ATT-1\t2"):
            with self.subTest(raw=raw):
                r = server.route(config, state, self.request("GET", "/me", {"X-Jira-Ticket": raw}))
                self.assertEqual(r.status, 400)
                self.assertEqual(json.loads(r.payload)["mockError"], f'티켓 형식이 아님: "{raw}" (예: PROJ-123)')
                self.assertEqual(r.log, f"400 GET /me ticket={raw} (형식 오류)")
                self.assertIsNone(r.changes, "상태를 바꾸지 않는다")

    def test_route의_routes는_티켓_쿼리를_대소문자_없이_거름(self):
        config = self.config()
        self.write("common/a.GET.json", {})
        self.write("ATT-1/b.POST.json", {})
        self.write("ATT-1/_scenarios/s/c.GET.json", {})
        self.write("ATT-2/d.GET.json", {})
        got = lambda target: json.loads(server.route(config, server.State(), self.request("GET", target)).payload)  # noqa: E731
        self.assertEqual(sorted(got("/_mock/routes")), ["ATT-1", "ATT-1/_scenarios/s", "ATT-2", "common"])
        self.assertEqual(got("/_mock/routes?ticket=att-1"),
                         {"common": ["GET /a"], "ATT-1": ["POST /b"], "ATT-1/_scenarios/s": ["GET /c"]})
        self.assertEqual(got("/_mock/routes?ticket="), got("/_mock/routes"), "빈 값은 거르지 않는다")
        self.assertEqual(sorted(got("/_mock/routes?ticket=ATT-9")), ["common"])

    def test_route의_초기화는_그_티켓의_상태만_지우고_반영_전_응답을_무효로_함(self):
        config, state = self.config(default_ticket="ATT-1"), server.State()
        state.counters.update({("ATT-1", "f", None): 3, ("ATT-2", "f", None): 4})
        state.scenarios.update({"ATT-1": "s", "ATT-2": "t"})
        before = state.snapshot("ATT-1")[0]
        r = server.route(config, state, self.request("POST", "/_mock/reset", {"X-Jira-Ticket": "att-1"}, config=config))
        self.assertEqual(json.loads(r.payload), {"reset": True, "ticket": "ATT-1"})
        self.assertEqual((state.counters, state.scenarios), ({("ATT-2", "f", None): 4}, {"ATT-2": "t"}))
        self.assertFalse(state.apply(server.Changes("ATT-1", {("ATT-1", "f", None): 9}, "s", before)),
                         "초기화 전에 정한 응답의 변경은 반영하지 않는다")
        self.assertTrue(state.apply(server.Changes("ATT-2", {("ATT-2", "f", None): 5}, server._MISSING, state.snapshot("ATT-2")[0])))
        r = server.route(config, state, self.request("POST", "/_mock/reset", config=config))
        self.assertEqual(json.loads(r.payload), {"reset": True, "ticket": None}, "헤더가 없으면 기본 티켓이 있어도 모두")
        self.assertEqual((state.counters, state.scenarios), ({}, {}))
        r = server.route(config, state, self.request("GET", "/_mock/reset", config=config))
        self.assertEqual((r.status, dict(r.headers)["allow"]), (405, "POST"))

    def test_route의_시나리오_이름은_퍼센트_인코딩을_풀고_대소문자까지_비교(self):
        config, state = self.config(), server.State()
        self.write("ATT-1/_scenarios/Late/x.GET.json", {})
        call = lambda method, target: server.route(  # noqa: E731
            config, state, self.request(method, target, {"X-Jira-Ticket": "ATT-1"}))
        for target, hint in (("/_mock/scenario/late", "Late"), ("/_mock/scenario/%EC%8B%9C", None),
                             ("/_mock/scenario/..", None)):
            with self.subTest(target):
                r = call("POST", target)
                body = json.loads(r.payload)
                self.assertEqual((r.status, body["scenarios"]), (404, ["Late"]))
                self.assertEqual(hint is not None, "대소문자만 다른" in body["mockError"])
        self.assertEqual(state.scenarios, {}, "못 고르면 그대로")
        self.assertEqual(json.loads(call("POST", "/_mock/scenario/Late/").payload)["scenario"], "Late", "끝의 / 는 뗀다")
        self.assertEqual(json.loads(call("GET", "/_mock/scenario/").payload)["scenario"], "Late")
        self.assertEqual(call("POST", "/_mock/scenario").status, 405, "이름 없는 POST")
        self.assertEqual(call("DELETE", "/_mock/scenario/Late").status, 405, "이름 있는 DELETE")
        self.assertEqual(state.scenarios, {"ATT-1": "Late"})

    # ---- resolve (§3.4, §4) ----

    def test_resolve는_상태를_바꾸지_않고_바꿀_것을_Changes에_담음(self):
        config = self.config()
        seq = self.write("ATT-1/n.GET.json", {"_sequence": ["n1", "n2", {"_mock": {"scenario": "s"}, "body": "n3"}]})
        st = os.stat(seq)
        key = ("ATT-1", seq, (st.st_mtime_ns, st.st_size))
        counters = {}
        a = self.resolve(config, "GET", "/n", {"X-Jira-Ticket": "ATT-1"}, counters=counters, epoch=(3, 4))
        b = self.resolve(config, "GET", "/n", {"X-Jira-Ticket": "ATT-1"}, counters=counters, epoch=(3, 4))
        self.assertEqual(counters, {}, "카운터를 읽기만 한다")
        self.assertEqual((a.payload, b.payload), (b"n1", b"n1"), "같은 상태면 같은 응답(문자열 본문은 그대로 보낸다)")
        self.assertEqual((a.changes.ticket, a.changes.counters, a.changes.epoch), ("ATT-1", {key: 1}, (3, 4)))
        self.assertIs(a.changes.scenario, server._MISSING)
        self.assertEqual(a.lock_key, "ATT-1|" + seq)
        last = self.resolve(config, "GET", "/n", {"X-Jira-Ticket": "ATT-1"}, counters={key: 10 ** 12})
        self.assertEqual((last.payload, last.changes.counters, last.changes.scenario), (b"n3", {key: 10 ** 12 + 1}, "s"),
                         "아주 큰 카운터도 마지막 항목에 머문다")
        self.assertIn("scenario: ATT-1 -> s", last.switch_log)
        self.assertIn("폴더가 없어 응답은 그대로", last.switch_log)
        head = self.resolve(config, "HEAD", "/n", {"X-Jira-Ticket": "ATT-1"}, counters={key: 2})
        self.assertEqual((head.payload, head.changes, head.lock_key), (b"", None, None), "HEAD 는 바꾸지 않는다")

    def test_resolve는_티켓_없는_요청의_자동_전환을_담지_않음(self):
        config = self.config()
        self.write("common/go.POST.json", {"_mock": {"scenario": "s"}, "body": 1})
        self.write("common/plain.GET.json", {"a": 1})
        r = self.resolve(config, "POST", "/go")
        self.assertEqual((r.status, r.changes, r.lock_key, r.switch_log), (200, None, None, None))
        r = self.resolve(config, "GET", "/plain", {"X-Jira-Ticket": "ATT-1"})
        self.assertEqual((r.changes, r.lock_key), (None, None), "상태를 바꾸지 않는 응답은 잠그지 않는다")
        r = self.resolve(config, "POST", "/go", {"X-Jira-Ticket": "ATT-1"})
        self.assertEqual((r.changes.scenario, r.changes.counters), ("s", {}))

    def test_resolve의_경로_검사와_빈_쿼리_값(self):
        config = self.config()
        self.write("common/users/{id}.GET.json", {"id": "{{params.id}}", "page": "{{query.page|default:1|int}}"})
        for target in ("/users/a%2Fb", "/users/%2E%2E", "/users/a%5Cb", "/users/a%00b", "/./users/1"):
            with self.subTest(target):
                self.assertEqual(self.resolve(config, "GET", target).status, 400)
        r = self.resolve(config, "GET", "/users/%E2%9C%93?page=7")
        self.assertEqual(json.loads(r.payload), {"id": "✓", "page": 7}, "유니코드 경로 파라미터")
        self.assertEqual(json.loads(self.resolve(config, "GET", "/users///2/").payload)["id"], "2", "빈 조각은 버린다")
        self.assertEqual(self.resolve(config, "GET", "/users/2?page").status, 500, "= 없는 키도 빈 값이다")
        r = self.resolve(config, "GET", "/users/2?page=")
        self.assertEqual(r.status, 500, "빈 값은 값이 있는 것이라 default 를 쓰지 않고 int 가 실패한다")
        msg = json.loads(r.payload)["mockError"]
        self.assertTrue(msg.startswith('common/users/{id}.GET.json: 플레이스홀더 "{{query.page|default:1|int}}": '
                                       '값 "" 를 int 로 바꿀 수 없음'), msg)
        self.assertNotIn(self.dir, msg)
        self.assertEqual(dict(r.headers)["x-mock-file"], "common/users/{id}.GET.json")

    def test_resolve의_STRICT는_조건이_맞지_않아도_404(self):
        self.write("common/only.GET.json", {"_cases": [{"when": {"query": {"a": ""}}, "body": "empty"}]})
        strict, normal = self.config(strict="1"), self.config()
        self.assertEqual(self.resolve(strict, "GET", "/only?a=").payload, b"empty", "빈 값끼리는 일치")
        for target in ("/only", "/only?a=x", "/"):
            with self.subTest(target):
                r = self.resolve(strict, "GET", target)
                self.assertEqual((r.status, dict(r.headers)["x-mock-file"]), (404, "none"))
                self.assertTrue(r.log.endswith("-> (없음, 404 STRICT)"), r.log)
                r = self.resolve(normal, "GET", target)
                self.assertEqual((r.status, r.payload), (200, b"{}"))

    def test_resolve의_아주_긴_delayMs는_기다릴_수_있는_가장_긴_시간으로(self):
        config = self.config()
        for ms, seconds in ((0, 0), (1.5, 0.0015), (60000, 60), (server.MAX_DELAY_MS, server.MAX_DELAY_MS / 1000),
                            (1e308, server.MAX_DELAY_MS / 1000), (10 ** 400, server.MAX_DELAY_MS / 1000)):
            with self.subTest(ms=str(ms)[:20]):
                self.write("common/slow.GET.json", {"_mock": {"delayMs": ms}, "body": 1})
                r = self.resolve(config, "GET", "/slow")
                self.assertEqual((r.status, r.delay), (200, seconds))
        # 상한만큼 실제로 잘 수 있어야 한다. 이 Python 의 time.sleep 이 곧바로 오류를 내지 않고 자는지 본다
        # (macOS 의 3.8 은 1e8초를 넘으면 OSError, 3.15 는 약 9.2e9초를 넘으면 OverflowError)
        code = "import server, time; time.sleep(server.MAX_DELAY_MS / 1000)"
        with self.assertRaises(subprocess.TimeoutExpired):
            subprocess.run([sys.executable, "-B", "-c", code], cwd=os.path.dirname(SERVER_PY), timeout=1,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # ---- validate_spec (§5.6) ----

    def test_validate_spec의_경계(self):
        ok = [None, "", 0, [], {}, "{{user.x|upper}}", {"{{query.a|bad}}": 1},
              {"_mock": {"status": 200}}, {"_mock": {"status": 599}}, {"_mock": {"delayMs": 0}},
              {"_mock": {"delayMs": 0.5}}, {"_mock": {"delayMs": 1e308}}, {"_mock": {"delayMs": 10 ** 400}},
              {"_mock": {"scenario": None}},
              {"_mock": {"headers": {"x": "", "y": 0, "z": ["a", 1], "w": "café"}}},
              {"_cases": [{"when": {"contains": ""}, "body": 1}, {"when": {}, "body": 2}]},
              {"_sequence": [1]}, {"title": "t", "body": "본문 필드"}]
        for spec in ok:
            with self.subTest(spec=spec):
                self.assertEqual(server.validate_spec(spec), [])
        bad = [
            ({"_cases": []}, "_cases: 항목이 하나 이상인 배열이어야 함: []"),
            ({"_sequence": {}}, "_sequence: 항목이 하나 이상인 배열이어야 함: {}"),
            ({"_mock": {"status": 99}}, "_mock.status: 200~599 의 정수여야 함: 99"),
            ({"_mock": {"status": 100}}, "_mock.status: 200~599 의 정수여야 함: 100"),
            ({"_mock": {"status": 199}}, "_mock.status: 200~599 의 정수여야 함: 199"),
            ({"_mock": {"status": 600}}, "_mock.status: 200~599 의 정수여야 함: 600"),
            ({"_mock": {"status": 200.0}}, "_mock.status: 200~599 의 정수여야 함: 200.0"),
            ({"_mock": {"status": True}}, "_mock.status: 200~599 의 정수여야 함: true"),
            ({"_mock": {"delayMs": -0.001}}, "_mock.delayMs: 0 이상의 수(밀리초)여야 함: -0.001"),
            ({"_mock": {"delayMs": float("inf")}}, "_mock.delayMs: 0 이상의 수(밀리초)여야 함: Infinity"),
            ({"_mock": {"delayMs": float("nan")}}, "_mock.delayMs: 0 이상의 수(밀리초)여야 함: NaN"),
            ({"_mock": {"scenario": ""}}, '_mock.scenario: 영문·숫자·-·_ 로 된 이름이나 null 이어야 함: ""'),
            ({"_mock": {"scenario": "시나리오"}}, '_mock.scenario: 영문·숫자·-·_ 로 된 이름이나 null 이어야 함: "시나리오"'),
            ({"_mock": {"file": ""}}, '_mock.file: 응답 파일 기준 상대 경로(문자열)여야 함: ""'),
            ({"_mock": {"headers": {"x": []}}}, "_mock.headers.x: 값은 문자열이나 숫자(여러 줄이면 그 배열)여야 함: []"),
            ({"_mock": {"headers": {"x": [None]}}}, "_mock.headers.x: 값은 문자열이나 숫자(여러 줄이면 그 배열)여야 함: null"),
            ({"_mock": {"headers": {"이름": "v"}}}, '_mock.headers: 헤더 이름으로 쓸 수 없음: "이름"'),
            ({"_cases": [{"when": {"contains": []}, "body": 1}]}, "_cases[0].when.contains: 문자열이나 문자열 배열이어야 함: []"),
            ({"_sequence": [{"_cases": [{"when": {"query": []}, "body": 1}]}]}, "_sequence[0]._cases[0].when.query: 객체여야 함: []"),
            ({"_cases": [{"body": 1, "이름": 2}]},
             '_cases[0]: _mock·body 와 같은 객체에 둘 수 없는 키: "이름". 응답 본문은 "body" 안에 넣는다'),
            (nested(["사용자", "이름"], "{{body.a|bad}}"),
             '사용자.이름: 플레이스홀더 "{{body.a|bad}}": 모르는 필터 "bad" (쓸 수 있는 필터: int, number, bool, string, default:<값>)'),
        ]
        for spec, problem in bad:
            with self.subTest(problem=problem):
                self.assertEqual(server.validate_spec(spec), [problem])

    def test_validate_spec은_문제를_모두_찾고_file_검사는_치환할_경로를_건너뜀(self):
        seen = []
        check = lambda target: seen.append(target) or ("없음" if target == "nope.pdf" else None)  # noqa: E731
        spec = {"_sequence": [
            {"_mock": {"file": "a.pdf"}},
            {"_mock": {"file": "{{params.id}}.pdf"}},
            {"_mock": {"file": "nope.pdf", "status": 0}, "body": {"x": "{{query.a|int:1}}"}},
            {"_mock": {"delay": 1}},
            {"_mock": {"file": "{{user.x}}.pdf"}},
        ]}
        self.assertEqual(server.validate_spec(spec, check), [
            "_sequence[2]._mock.status: 200~599 의 정수여야 함: 0",
            "_sequence[2]._mock.file: body 와 같이 쓸 수 없음(파일을 보내면 body 는 쓰지 않는다)",
            "_sequence[2]._mock.file: 없음",
            '_sequence[3]._mock: 모르는 키 "delay" (쓸 수 있는 키: status, delayMs, headers, envelope, file, scenario)',
            '_sequence[2].body.x: 플레이스홀더 "{{query.a|int:1}}": int 필터에는 값을 붙이지 않는다: "int:1"',
        ])
        self.assertEqual(seen, ["a.pdf", "nope.pdf", "{{user.x}}.pdf"], "치환할 경로는 요청 때만 안다. 다른 뿌리는 글자 그대로다")

    # ---- render, js_str, get_path (§5.5, §6.1) ----

    def test_render의_필터_조합(self):
        ctx = {"query": server.multi_dict([("n", "1"), ("n", "2"), ("e", ""), ("f", "2.0"), ("g", "2.5"), ("one", "1")]),
               "body": {"x": 7.0, "nil": None, "flag": True}, "headers": {"x-a": "12"}}
        cases = [
            ("{{query.n|int}}", 2),                       # 반복 키는 마지막 값
            ("{{query.zz|default:0|int|string}}", "0"),
            ("{{query.zz|int|default:5}}", "5"),          # 값이 없으면 int 를 건너뛰고 default 는 문자열
            ("{{query.zz|default:5|default:6}}", "5"),
            ("{{query.zz|default:}}", ""),
            ("{{query.zz|default:a:b}}", "a:b"),
            ("{{query.e|default:9}}", ""),                # 빈 문자열은 값이다
            ("{{body.nil|default:9|number}}", 9),
            ("{{query.f|number|int}}", 2),
            ("{{query.one|bool|string}}", "true"),
            ("{{body.x|string|int}}", 7),
            ("{{body.flag|string|bool}}", True),
            ("{{body.flag|bool|bool}}", True),
            ("{{headers.X-A|int}}", 12),
            ("{{ headers.x-a | number | string }}", "12"),
            ("n={{query.n|int}}&e={{query.e}}&z={{query.zz}}", "n=2&e=&z={{query.zz}}"),
        ]
        for text, expected in cases:
            with self.subTest(text):
                got = server.render(text, ctx)
                self.assertEqual((got, type(got)), (expected, type(expected)))
        for text in ("{{query.g|number|int}}", "{{query.e|int}}", "{{query.e|default:1|int}}",
                     "{{query.n|bool}}", "{{body.flag|int}}", "x{{query.g|int}}"):
            with self.subTest(text), self.assertRaises(server.MockError):
                server.render(text, ctx)

    def test_render의_아주_큰_수(self):
        q = lambda v, f: server.render("{{query.v|%s}}" % f, {"query": {"v": v}})  # noqa: E731
        big = "9" * 400
        self.assertEqual(q(big, "int"), int(big), "float 로 나타낼 수 없을 만큼 긴 정수 문자열도 정수")
        self.assertEqual(q("-" + big, "int"), -int(big))
        self.assertEqual(q("1e308", "number"), 1e308)
        self.assertEqual(q(big, "number"), int(big), "소수점과 지수가 없으면 정수(float 로 바꿀 수 없을 만큼 커도)")
        for f in ("int", "number"):  # Python 은 4300자리를 넘는 정수 문자열을 바꾸지 않는다(3.8.14 이후의 보안 패치 포함)
            with self.subTest("5000자리 " + f), self.assertRaises(server.MockError) as cm:
                q("9" * 5000, f)
            self.assertIn(f"를 {f} 로 바꿀 수 없음", str(cm.exception))
        for f in ("int", "number", "string|int"):
            with self.subTest(f):
                self.assertEqual(server.render("{{body.n|%s}}" % f, {"body": {"n": 10 ** 400}}), 10 ** 400)
        for v, f in (("1e309", "number"), ("-1e309", "number"), (big + ".0", "number"), (float("inf"), "int"),
                     (float("nan"), "number"), (-float("inf"), "number")):
            with self.subTest(v=v, f=f), self.assertRaises(server.MockError):
                q(v, f)
        self.assertEqual(q(1e300, "int"), int(1e300), "소수 부분이 0 인 아주 큰 실수도 int")
        self.assertEqual(q(2.0 ** 53 + 2, "int"), 2 ** 53 + 2)
        self.assertEqual(server.render("{{body.n}}", {"body": {"n": 10 ** 40}}), 10 ** 40, "통째로면 타입 그대로")
        self.assertEqual(server.render("n={{body.n}}", {"body": {"n": 10 ** 40}}), "n=1" + "0" * 40)

    def test_js_str의_경계(self):
        cases = [(True, "true"), (False, "false"), (None, "null"), (0, "0"), (-0.0, "0"), (7.0, "7"), (0.1, "0.1"),
                 (2.0 ** 53, "9007199254740992"), (1e20, "100000000000000000000"),
                 (1e21, "1" + "0" * 21),                 # JS String() 은 "1e+21". 정수인 실수는 정수 표기라는 규칙을 따른다(§5.5)
                 (10 ** 30, "1" + "0" * 30), ("", ""), ("한", "한"),
                 ({"이름": "김", "a": [1, None]}, '{"이름":"김","a":[1,null]}'), ([], "[]"), ({}, "{}")]
        for v, expected in cases:
            with self.subTest(v=v):
                self.assertEqual(server.js_str(v), expected)

    def test_숫자_꼴과_본문_자리와_파일_이름은_끝의_줄바꿈을_받지_않음(self):
        ph = server.PH_ANY.fullmatch("{{query.n|int}}")
        for name in ("int", "number"):
            with self.subTest(name), self.assertRaises(server.MockError):
                server._cast(name, "5\n", ph.group(0))
        self.assertEqual(server.mark_slots({"d": "{{body}}\n"}), {"d": "{{body}}\n"}, "본문 자리가 아니다")
        self.assertTrue(server.validate_envelope({"d": "{{body}}\n"})[0].startswith("d: 본문 자리"))
        self.assertIsNone(server.route_of("a.GET.json\n"))
        self.assertIsNone(server.PARAM_RE.fullmatch("{id}\n"))
        self.assertIsNone(server.TOKEN_RE.fullmatch("x-a\n"))
        self.assertIsNone(server.TICKET_RE.fullmatch("ATT-1\n"))

    def test_escape_log는_양방향_서식_문자도_이스케이프(self):
        self.assertEqual(server.escape_log("a\u202eb\u2066c\u200fd\u061ce\ufeff한글"),
                         "a\\u202eb\\u2066c\\u200fd\\u061ce\\ufeff한글")

    def test_시나리오_관리_endpoint의_405는_Allow를_단다(self):
        config, state = self.config(), server.State()
        self.write("ATT-1/_scenarios/s/x.GET.json", {})
        for method, target, allow in (("PUT", "/_mock/scenario", "GET, DELETE"), ("POST", "/_mock/scenario", "GET, DELETE"),
                                      ("GET", "/_mock/scenario/s", "POST"), ("DELETE", "/_mock/scenario/s", "POST")):
            with self.subTest(method=method, target=target):
                r = server.route(config, state, self.request(method, target, {"X-Jira-Ticket": "ATT-1"}))
                self.assertEqual((r.status, dict(r.headers).get("allow")), (405, allow))

    def test_render의_깊은_점_경로와_유니코드_키(self):
        keys = ["k%d" % i for i in range(300)]
        body = nested(keys, {"items": [{"이름": "김"}, {"이름": "이"}]})
        path = ".".join(keys)
        self.assertEqual(server.render("{{body.%s.items.1.이름}}" % path, {"body": body}), "이")
        self.assertEqual(server.render("{{body.%s.items.2.이름}}" % path, {"body": body}),
                         "{{body.%s.items.2.이름}}" % path, "없는 인덱스는 원문")
        for p in ("items.-1", "items.x", "items. 0"):
            with self.subTest(p):
                self.assertEqual(server.render("{{body.%s}}" % p, {"body": {"items": [1]}}), "{{body.%s}}" % p)
        ctx = {"body": {"사용자": {"이름": "김"}, "사용자.이름": "점이 든 키"}, "query": server.multi_dict([("이름", "박")])}
        self.assertEqual(server.render("{{body.사용자.이름}}", ctx), "점이 든 키", "키 그대로를 먼저 찾는다")
        self.assertEqual(server.render({"{{query.이름}}": ["{{query.이름}}", {"k": "{{body.사용자}}"}]}, ctx),
                         {"{{query.이름}}": ["박", {"k": {"이름": "김"}}]}, "키는 치환하지 않고 값은 타입 그대로")
        self.assertEqual(server.render("{{body.a}}", {"body": {"a": "{{body.b}}", "b": 1}}), "{{body.b}}", "한 번만 치환")
        self.assertEqual(server.get_path({"a.b": {"c": 1}, "a": {"b.c": 2}}, "a.b.c"), 1, "앞부분은 긴 것부터")
        self.assertEqual(server.get_path({"a.b": {"x": 1}, "a": {"b": {"c": 2}}}, "a.b.c"), 2, "긴 앞부분에 없으면 짧은 것")
        self.assertIs(server.get_path("text", "a"), server._MISSING)

    # ---- partial_match (§5.5) ----

    def test_partial_match의_경계(self):
        q = server.multi_dict
        keys = ["k%d" % i for i in range(300)]
        deep = nested(keys, {"id": 1})
        cases = [
            # 빈 값
            ({}, {}, True), (server._MISSING, {}, True), ("x", {}, True),
            (q([("a", "")]), {"a": ""}, True), ({}, {"a": ""}, False), ({"a": ""}, {"a": None}, False),
            ({"a": None}, {"a": None}, True), ({"a": []}, {"a": []}, True), ({}, {"a": []}, False),
            (q([("a", "x")]), {"a": []}, False), ({"a": ""}, {"a": []}, False),
            # 아주 큰 수(문자열 비교, §5.5 의 5)
            ({"n": 10 ** 30}, {"n": "1" + "0" * 30}, True), ({"n": 1e20}, {"n": "100000000000000000000"}, True),
            ({"n": 0.1 + 0.2}, {"n": "0.3"}, False), ({"n": 2 ** 53 + 1}, {"n": 2 ** 53 + 1}, True),
            ({"n": 2 ** 53 + 1}, {"n": float(2 ** 53 + 1)}, False),
            # 깊은 점 경로
            (deep, {".".join(keys) + ".id": "1"}, True), (deep, {".".join(keys) + ".id": "2"}, False),
            (deep, nested(keys, {"id": 1}), True), (deep, {".".join(keys[:150]): nested(keys[150:], {"id": 1})}, True),
            ({"a": [{"b": [{"c": 1}]}]}, {"a.0.b.0.c": 1}, True), ({"a": [{"b": [{"c": 1}]}]}, {"a.0.b.1.c": None}, True),
            # 유니코드 키
            ({"사용자": {"이름": "김"}}, {"사용자.이름": "김"}, True), (q([("이름", "김"), ("이름", "이")]), {"이름": "이"}, True),
            ({"사용자": {"이름": "김"}}, {"사용자": {"이름": "이"}}, False), ({"é": 1}, {"e": 1}, False),
            # 배열 안의 객체는 부분 일치, 길이는 같아야
            ({"a": [{"id": 1, "x": 2}]}, {"a": [{"id": 1}]}, True), ({"a": [{"id": 1}, {"id": 2}]}, {"a": [{"id": 1}]}, False),
            ({"a": {"b": 1}}, {"a": "x"}, False), ({"a": [1]}, {"a": "1"}, False),
        ]
        for actual, expected, result in cases:
            with self.subTest(actual=str(actual)[:80], expected=str(expected)[:80]):
                self.assertIs(server.partial_match(actual, expected), result)

    def test_when_matches의_헤더_이름과_contains(self):
        req = {"query": server.multi_dict([]), "params": {}, "body": server._MISSING, "raw_body": "한글 createExpense",
               "headers": {"x-user": "김", "authorization": "Bearer t"}}
        for when, result in (({}, True), (None, True), ({"headers": {"X-USER": "김"}}, True),
                             ({"headers": {"x-none": None}}, True), ({"headers": {"Authorization": None}}, False),
                             ({"contains": ["한글", "createExpense"]}, True), ({"contains": ["한글", "없음"]}, False),
                             ({"contains": ""}, True), ({"body": None}, True), ({"body": {}}, True),
                             ({"query": {}, "params": {}, "contains": "한"}, True)):
            with self.subTest(when=when):
                self.assertIs(server.when_matches(when, req), result)

class CheckCommandTest(unittest.TestCase):
    """python3 server.py --check [MOCKS_DIR]: 서버를 띄우지 않고 mocks 전체를 검사한다."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mock-check-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, rel, value):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(value if isinstance(value, bytes) else
                    (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).encode("utf-8"))

    def run_check(self, *args, **env):
        e = server_env(PORT="0", **env)  # --check 가 서버를 띄우는 회귀가 있어도 3000번을 쓰지 않게
        p = subprocess.run([sys.executable, SERVER_PY, "--check", *args], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=e, timeout=30)
        return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")

    def test_저장소_mocks는_문제_없음(self):
        code, out, err = self.run_check(os.path.join(os.path.dirname(SERVER_PY), "mocks"))
        self.assertEqual((code, err), (0, ""), out)
        self.assertRegex(out.splitlines()[-1], r"^ok: 응답 파일 \d+개, 껍데기 \d+개")
        self.assertNotIn("mock-server:", out, "서버를 띄우지 않는다")

    def test_문제를_파일_상대_경로와_함께_모두_찍고_1로_끝남(self):
        self.write("common/_envelope.json", {"code": "OK"})
        self.write("common/ok.GET.json", {"_mock": {"status": 201}, "body": {}})
        self.write("ATT-1/broken.GET.json", "{ broken")
        self.write("ATT-1/b.GET.json", {"_cases": [{"when": {"header": {}}, "body": 1}], "x": 1})
        self.write("ATT-1/_scenarios/s/c.POST.json", {"_mock": {"status": "abc", "file": "nope.pdf"}})
        self.write("ATT-1/notes.json", {})
        code, out, err = self.run_check(self.dir)
        self.assertEqual(code, 1, out + err)
        lines = out.splitlines()
        problems = [ln for ln in lines if ln.startswith(("오류: ", "경고: "))]
        self.assertEqual(problems, sorted(problems, key=lambda ln: ln.split(": ")[1]), "파일 경로 순서")
        for rel, part in (("ATT-1/broken.GET.json", "JSON"), ("ATT-1/b.GET.json", "_cases[0].when"),
                          ("ATT-1/b.GET.json", '"x"'), ("ATT-1/_scenarios/s/c.POST.json", "_mock.status"),
                          ("ATT-1/_scenarios/s/c.POST.json", "_mock.file"), ("common/_envelope.json", "{{body}}")):
            self.assertTrue(any(ln.startswith("오류: " + rel + ": ") and part in ln for ln in lines), (rel, part, out))
        self.assertTrue(any(ln.startswith("경고: ATT-1/notes.json: ") for ln in lines), out)
        self.assertFalse([ln for ln in problems if os.path.basename(self.dir) in ln], "경로는 mocks 기준 상대 경로")
        self.assertRegex(lines[-1], r"^오류 6건, 경고 1건")

    def test_필터와_치환할_mock_file을_요청_때와_같이_봄(self):
        self.write("common/files/a.txt", "a")
        self.write("common/f/{id}.GET.json", {"_mock": {"file": "../files/{{params.id}}.txt"}})
        self.write("common/ok.GET.json", {"n": "{{query.n|default:0|int}}", "app": "{{user.x|upper}}"})
        self.write("common/_envelope.json", {"data": "{{body}}", "c": "{{status.code|str}}"})
        self.write("ATT-1/bad.GET.json", {"_cases": [{"when": {"params": {"id": "1"}}, "body": "{{query.a|integer}}"}]})
        code, out, _ = self.run_check(self.dir)
        self.assertEqual(code, 1, out)
        problems = [ln for ln in out.splitlines() if ln.startswith(("오류: ", "경고: "))]
        self.assertEqual(problems, [
            '오류: ATT-1/bad.GET.json: _cases[0].body: 플레이스홀더 "{{query.a|integer}}": 모르는 필터 "integer" '
            '(쓸 수 있는 필터: int, number, bool, string, default:<값>)',
            '오류: common/_envelope.json: c: 플레이스홀더 "{{status.code|str}}": 모르는 필터 "str" '
            '(쓸 수 있는 필터: int, number, bool, string, default:<값>)',
        ], out)

    def test_껍데기와_mock_file의_대소문자만_다른_이름은_오류(self):
        self.write("ATT-1/_Envelope.json", {"data": "{{body}}"})
        self.write("ATT-1/files/doc.pdf", "x")
        self.write("ATT-1/doc.GET.json", {"_mock": {"file": "files/Doc.PDF"}})
        self.write("ATT-1/raw.GET.json", {"_mock": {"file": "{{user.x}}.pdf"}})  # 치환하지 않는 뿌리는 글자 그대로의 경로다
        code, out, _ = self.run_check(self.dir)
        self.assertEqual(code, 1, out)
        problems = [ln for ln in out.splitlines() if ln.startswith(("오류: ", "경고: "))]
        self.assertEqual(problems, [
            "오류: ATT-1/_Envelope.json: 껍데기 파일 이름은 _envelope.json 이다(대소문자까지). 서버가 이 파일을 읽지 않음",
            "오류: ATT-1/doc.GET.json: _mock.file: 대소문자가 실제와 다름: files/Doc.PDF (doc.pdf 가 있음. 이름은 대소문자까지 같게 쓴다)",
            "오류: ATT-1/raw.GET.json: _mock.file: 파일이 없거나 mocks 폴더 밖: {{user.x}}.pdf",
        ], out)

    def test_심볼릭_링크로_먼저_만난_폴더도_실제_자리의_규칙으로_검사(self):
        # A-1/shared 는 이름 순서로 common 보다 먼저 나온다. 링크 자리에서 먼저 보고 실제 자리를 건너뛰면
        # 서버가 쓰는 common/_envelope.json 의 오류를 놓친다
        self.write("common/_envelope.json", {"no": "slot"})
        self.write("A-1/me.GET.json", {})
        os.symlink(os.path.join("..", "common"), os.path.join(self.dir, "A-1", "shared"))
        os.symlink("..", os.path.join(self.dir, "common", "up"))  # 위쪽 폴더를 가리키는 링크(끝없이 돌면 안 됨)
        code, out, err = self.run_check(self.dir)
        self.assertEqual(code, 1, out + err)
        problems = [ln for ln in out.splitlines() if ln.startswith(("오류: ", "경고: "))]
        self.assertEqual(problems, ['오류: common/_envelope.json: 본문 자리 "{{body}}" 가 없음. '
                                    '응답 본문이 들어갈 자리에 "{{body}}" 를 둔다(껍데기가 필요 없으면 파일을 지운다)'])

    def test_심볼릭_링크를_따라가되_같은_폴더는_한_번만_봄(self):
        outside = tempfile.mkdtemp(prefix="mock-check-outside-")
        self.addCleanup(shutil.rmtree, outside, True)
        with open(os.path.join(outside, "x.GET.json"), "w", encoding="utf-8") as f:
            json.dump({"_mock": {"status": 0}}, f)
        with open(os.path.join(outside, "secret.txt"), "w", encoding="utf-8") as f:
            f.write("s")
        self.write("common/ok.GET.json", {"a": 1})
        self.write("ATT-1/real/y.GET.json", {"_mock": {"delayMs": -1}})
        os.symlink(outside, os.path.join(self.dir, "ATT-1", "linked"))                     # mocks 밖의 폴더
        os.symlink(os.path.join(outside, "x.GET.json"), os.path.join(self.dir, "ATT-1", "file.GET.json"))  # 파일 링크
        os.symlink(self.dir, os.path.join(self.dir, "ATT-1", "loop"))                      # 위쪽 폴더(끝없이 돌면 안 됨)
        os.symlink(os.path.join(self.dir, "ATT-1"), os.path.join(self.dir, "ATT-2"))       # 같은 폴더를 가리키는 티켓 폴더
        os.symlink(os.path.join(outside, "secret.txt"), os.path.join(self.dir, "common", "secret.txt"))
        self.write("common/s.GET.json", {"_mock": {"file": "secret.txt"}})                 # 링크를 풀면 mocks 밖
        code, out, err = self.run_check(self.dir)
        self.assertEqual(code, 1, out + err)
        problems = [ln for ln in out.splitlines() if ln.startswith(("오류: ", "경고: "))]
        self.assertEqual(problems, [
            "오류: ATT-1/file.GET.json: _mock.status: 200~599 의 정수여야 함: 0",
            "오류: ATT-1/linked/x.GET.json: _mock.status: 200~599 의 정수여야 함: 0",
            "오류: ATT-1/real/y.GET.json: _mock.delayMs: 0 이상의 수(밀리초)여야 함: -1",
            "오류: common/s.GET.json: _mock.file: 파일이 없거나 mocks 폴더 밖: secret.txt",
        ], out)
        self.assertRegex(out.splitlines()[-1], r"^오류 4건, 경고 0건 \(응답 파일 5개, 껍데기 0개, ")

    def test_겹친_링크_대상은_이름_순서와_상관없이_한_번만_봄(self):
        # 바깥 링크가 안쪽 링크의 대상을 품으면, 이름 순서로 안쪽이 먼저일 때 같은 파일을 두 번 보았다(E21)
        for inner_name, outer_name in (("ATT-2", "ATT-3"), ("ATT-3", "ATT-2")):
            with self.subTest(inner=inner_name):
                mocks = tempfile.mkdtemp(prefix="mock-check-nest-")
                outside = tempfile.mkdtemp(prefix="mock-check-nest-out-")
                self.addCleanup(shutil.rmtree, mocks, True)
                self.addCleanup(shutil.rmtree, outside, True)
                os.makedirs(os.path.join(outside, "inner"))
                with open(os.path.join(outside, "inner", "f.GET.json"), "w", encoding="utf-8") as f:
                    json.dump({"_mock": {"status": 0}}, f)
                os.makedirs(os.path.join(mocks, "common"))
                with open(os.path.join(mocks, "common", "a.GET.json"), "w", encoding="utf-8") as f:
                    json.dump({}, f)
                os.symlink(os.path.join(outside, "inner"), os.path.join(mocks, inner_name))
                os.symlink(outside, os.path.join(mocks, outer_name))
                code, out, err = self.run_check(mocks)
                self.assertEqual(code, 1, out + err)
                problems = [ln for ln in out.splitlines() if ln.startswith(("오류: ", "경고: "))]
                self.assertEqual(len(problems), 1, out)
                self.assertRegex(out.splitlines()[-1], r"^오류 1건, 경고 0건 \(응답 파일 2개, 껍데기 0개, ")

    def test_짝이_없는_서로게이트와_너무_깊은_중첩은_JSON_파싱_실패(self):
        self.write("ATT-1/sur.GET.json", '{"a": "\\ud800"}')
        self.write("ATT-1/deep.GET.json", "[" * 200000 + "]" * 200000)
        self.write("ATT-1/over.GET.json", "[" * (MAX_JSON_DEPTH + 1) + "]" * (MAX_JSON_DEPTH + 1))
        code, out, err = self.run_check(self.dir)
        self.assertEqual(code, 1, err)
        self.assertIn("오류: ATT-1/sur.GET.json: JSON 파싱 실패: 짝이 없는 서로게이트", out)
        self.assertIn("오류: ATT-1/deep.GET.json: JSON 파싱 실패: 중첩이 너무 깊음", out)
        self.assertIn("오류: ATT-1/over.GET.json: JSON 파싱 실패: 중첩이 너무 깊음", out)

    def test_범위_밖_실수는_JSON_파싱_실패(self):
        self.write("common/ok.GET.json", {"a": 10 ** 400})
        self.write("ATT-1/big.GET.json", '{"a": 1e999}')
        code, out, err = self.run_check(self.dir)
        self.assertEqual(code, 1, out + err)
        problems = [ln for ln in out.splitlines() if ln.startswith(("오류: ", "경고: "))]
        self.assertEqual(len(problems), 1, out)
        self.assertTrue(problems[0].startswith("오류: ATT-1/big.GET.json: JSON 파싱 실패: "), out)
        self.assertIn("범위", problems[0])

    def test_모르는_인자는_서버를_띄우지_않고_2(self):
        for args in (["--chek"], ["--check", "a", "b"], ["--check", "--quiet"]):
            with self.subTest(args):
                p = subprocess.run([sys.executable, SERVER_PY, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   env=server_env(PORT="0"), timeout=30)
                self.assertEqual(p.returncode, 2)
                self.assertNotIn(b"mock-server:", p.stdout)
                self.assertIn("--check", p.stderr.decode("utf-8"))

    def test_인자가_없으면_MOCKS_DIR_없는_폴더면_1(self):
        self.write("common/a.GET.json", {"a": 1})
        code, out, _ = self.run_check(MOCKS_DIR=self.dir)
        self.assertEqual(code, 0, out)
        code, out, err = self.run_check(os.path.join(self.dir, "nope"))
        self.assertEqual(code, 1)
        self.assertIn("목 폴더가 없음", out + err)


class StartupTest(unittest.TestCase):
    """python3 server.py 를 띄울 때의 설정 검사와 포트 점검(C1). 모든 실행에 PORT 를 직접 준다(3000 은 쓰지 않는다)."""

    def setUp(self):
        self.mocks = tempfile.mkdtemp(prefix="mock-startup-")
        self.addCleanup(shutil.rmtree, self.mocks, True)
        os.makedirs(os.path.join(self.mocks, "common"))

    def run_server(self, port, timeout=5, **env):
        """server.py 를 띄워 끝날 때까지 기다린다. (종료 코드, 표준 출력, 표준 오류). timeout 안에 끝나지 않으면(떠 버리면) 실패."""
        e = server_env(PORT=str(port), MOCKS_DIR=self.mocks, MOCK_HOST="0.0.0.0")
        e.update(env)
        proc = subprocess.Popen([sys.executable, SERVER_PY], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            self.fail(f"서버가 오류로 끝나지 않고 떴다: {out.decode('utf-8', 'replace')[:200]}")
        return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def assert_one_line_error(self, code, out, err, *parts):
        self.assertEqual(code, 2, out + err)
        self.assertNotIn("mock-server:", out, "배너를 찍지 않는다")
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        for part in parts:
            self.assertIn(part, err)

    def free_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertNotEqual(port, 3000)
        return port

    def test_설정_값이_틀리면_traceback_없이_한_줄과_종료_코드_2(self):
        for port, env, part in (("abc", {}, "PORT=abc"), ("70000", {}, "PORT=70000"),
                                (0, {"MOCKS_DIR": os.path.join(self.mocks, "nope")}, "MOCKS_DIR="),
                                (0, {"TICKET_HEADER": "x ticket"}, "TICKET_HEADER="),
                                (0, {"MOCK_HOST": "my-mac.local"}, "MOCK_HOST=my-mac.local")):
            with self.subTest(part):
                self.assert_one_line_error(*self.run_server(port, **env), part)

    def test_포트를_다른_프로세스가_쓰면_한_줄로_알림(self):
        for holder_host in ("127.0.0.1", "0.0.0.0"):  # 127.0.0.1 만 잡으면 macOS 에서는 0.0.0.0 바인딩이 성공한다
            with self.subTest(holder_host), socket.socket() as holder:
                holder.bind((holder_host, 0))
                holder.listen(1)
                port = holder.getsockname()[1]
                self.assertNotEqual(port, 3000)
                self.assert_one_line_error(*self.run_server(port), str(port))

    def test_같은_포트로_곧바로_다시_띄워도_뜸(self):
        port = self.free_port()
        for _ in range(2):
            e = server_env(PORT=str(port), MOCKS_DIR=self.mocks, MOCK_HOST="0.0.0.0", PYTHONUNBUFFERED="1")
            proc = subprocess.Popen([sys.executable, SERVER_PY], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e)
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 10)[0], "10초 안에 기동 출력이 없다")
                self.assertEqual(proc.stdout.readline().decode().strip(), f"mock-server: http://localhost:{port}",
                                 proc.stderr.read1(2000) if proc.poll() is not None else "")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/x")
                conn.getresponse().read()
                conn.close()  # 서버 쪽에 TIME_WAIT 가 남을 수 있는 연결을 하나 남긴다
            finally:
                proc.send_signal(signal.SIGINT)
                proc.communicate(timeout=10)

    def test_메인_스레드가_아닌_곳에서_main을_불러도_뜸(self):
        # signal.signal 은 메인 스레드에서만 된다. 고치기 전에는 ValueError 로 그 스레드가 죽고 서버가 뜨지 않았다(E23)
        port = self.free_port()
        code = ("import sys, threading; sys.path.insert(0, sys.argv[1]); import server; "
                "t = threading.Thread(target=server.main, args=([],), daemon=True); t.start(); t.join()")
        e = server_env(PORT=str(port), MOCKS_DIR=self.mocks, MOCK_HOST="127.0.0.1", PYTHONUNBUFFERED="1")
        proc = subprocess.Popen([sys.executable, "-c", code, os.path.dirname(SERVER_PY)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e)
        try:
            self.assertTrue(select.select([proc.stdout], [], [], 10)[0], "10초 안에 기동 출력이 없다")
            self.assertEqual(proc.stdout.readline().decode().strip(), f"mock-server: http://localhost:{port}")
            deadline = time.time() + 5
            while True:
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    conn.request("GET", "/x")
                    self.assertEqual(conn.getresponse().status, 200)
                    conn.close()
                    break
                except OSError:
                    self.assertIsNone(proc.poll(), proc.stderr.read().decode("utf-8", "replace"))
                    self.assertLess(time.time(), deadline, "5초 안에 응답하지 않았다")
                    time.sleep(0.05)
        finally:
            proc.kill()
            proc.communicate()

    def test_읽지_않는_파이프에_로그가_막혀도_SIGTERM_SIGINT로_끝남(self):
        # 표준 출력이 버퍼를 쓰는, 아무도 읽지 않는 파이프면 요청 스레드가 로그 flush 에서 막힌다. 그때 SIGTERM 을 받으면
        # 종료 중 표준 출력 flush 가 그 스레드를 기다려 끝나지 않았다(E18). 신호 전에 파이프가 찬 것을 확인한다.
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(sig=sig):
                port = self.free_port()
                e = server_env(PORT=str(port), MOCKS_DIR=self.mocks, MOCK_HOST="127.0.0.1")
                e.pop("PYTHONUNBUFFERED", None)
                proc = subprocess.Popen([sys.executable, SERVER_PY], stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=e)
                try:
                    deadline = time.time() + 10
                    while True:
                        try:
                            socket.create_connection(("127.0.0.1", port), timeout=1).close()
                            break
                        except OSError:
                            self.assertLess(time.time(), deadline, "10초 안에 뜨지 않았다")
                            time.sleep(0.05)
                    path = "/" + "a" * 4000
                    blocked = False
                    for _ in range(200):  # 줄 하나가 4KB 남짓. 200줄이면 64KB 파이프를 넘는다
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                        try:
                            conn.request("GET", path)
                            conn.getresponse().read()
                        except (socket.timeout, OSError):
                            blocked = True
                            break
                        finally:
                            conn.close()
                    self.assertTrue(blocked, "파이프가 차지 않았다(로그가 막히지 않음)")
                    proc.send_signal(sig)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.fail(f"{sig.name} 뒤 5초 안에 끝나지 않았다")
                    self.assertEqual(proc.returncode, 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    proc.stdout.close()


SCRIPT_REL =os.path.join("tool", "mock-server", "scripts", "flutter-e2e.sh")

# 가짜 flutter. 받은 인자를 한 줄에 하나씩 남기고, STUB_GET 이 있으면 그 경로를 MOCK_BASE_URL 로 요청한다.
# http.client 는 프록시 환경 변수를 보지 않으므로 이 요청은 프록시와 상관없이 서버에 바로 간다.
FAKE_FLUTTER = """#!/bin/sh
printf '%s\\n' "$@" > "$STUB_ARGS"
if [ -n "${STUB_GET:-}" ]; then
  for a in "$@"; do
    case "$a" in --dart-define=MOCK_BASE_URL=*) base="${a#--dart-define=MOCK_BASE_URL=}";; esac
  done
  "$STUB_PYTHON" - "$base" "$STUB_GET" <<'EOF' || exit 9
import http.client, sys, urllib.parse
u = urllib.parse.urlsplit(sys.argv[1])
c = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
c.request("GET", sys.argv[2])
c.getresponse().read()
EOF
fi
# STUB_RAW 가 있으면 그 바이트를 요청 줄째 그대로 보낸다(http.client 가 막는 깨진 요청 줄).
if [ -n "${STUB_RAW:-}" ]; then
  for a in "$@"; do
    case "$a" in --dart-define=MOCK_BASE_URL=*) base="${a#--dart-define=MOCK_BASE_URL=}";; esac
  done
  "$STUB_PYTHON" - "$base" "$STUB_RAW" <<'EOF' || exit 9
import socket, sys, urllib.parse
u = urllib.parse.urlsplit(sys.argv[1])
with socket.create_connection((u.hostname, u.port), timeout=5) as s:
    s.sendall(sys.argv[2].encode("latin-1") + b"\\r\\n\\r\\n")
    while s.recv(65536):
        pass
EOF
fi
# 스크립트가 만든 진입 파일은 끝날 때 지워지므로, 있는 동안 STUB_COPY 로 복사해 둔다.
if [ -n "${STUB_COPY:-}" ]; then
  for a in "$@"; do
    case "$a" in *.flutter_e2e_*.dart) cp "${a#--target=}" "$STUB_COPY";; esac
  done
fi
exit "${STUB_EXIT:-0}"
"""

# 가짜 chromedriver. --version 에 버전을 찍고, --port=<n> 이면 그 포트에서 /status 에 ready 로 답한다.
FAKE_CHROMEDRIVER = """#!/usr/bin/env python3
import http.server, sys
if "--version" in sys.argv:
    print("ChromeDriver 157.0.1.2 (fake)")
    sys.exit(0)
port = int([a for a in sys.argv if a.startswith("--port=")][0].split("=", 1)[1])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"value": {"ready":true}}'
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
"""


class FlutterE2EScriptTest(unittest.TestCase):
    """scripts/flutter-e2e.sh 를 앱 저장소처럼 꾸민 임시 폴더에서 가짜 flutter 로 돌린다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="flutter-e2e-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = os.path.join(self.tmp, "my app")  # 공백이 든 앱 경로
        os.makedirs(os.path.join(self.app, "e2e", "mocks", "common"))
        os.makedirs(os.path.join(self.app, "tool"))
        with open(os.path.join(self.app, "pubspec.yaml"), "w", encoding="utf-8") as f:
            f.write("name: app\n")
        # 서브모듈 자리. 스크립트는 심볼릭 링크를 따라가 server.py 를 찾는다.
        os.symlink(os.path.dirname(SERVER_PY), os.path.join(self.app, "tool", "mock-server"))
        self.flutter = os.path.join(self.tmp, "fake-flutter")
        with open(self.flutter, "w", encoding="utf-8") as f:
            f.write(FAKE_FLUTTER)
        os.chmod(self.flutter, 0o755)
        # PLATFORM=macos 는 uname -s 가 Darwin 일 때만 돈다. Darwin 을 찍는 가짜 uname 을 PATH 앞에 두어
        # 다른 OS 에서도 같은 길을 지나게 한다(기기 확인은 macos 가 가장 적다: adb·xcrun·chromedriver 가 필요 없다).
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        with open(os.path.join(self.bin, "uname"), "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho Darwin\n")
        os.chmod(os.path.join(self.bin, "uname"), 0o755)
        self.args_file = os.path.join(self.tmp, "args.txt")
        self.log_out = os.path.join(self.tmp, "mock-server.log")

    def run_script(self, *args, **extra_env):
        env = {k: v for k, v in os.environ.items()
               if k.lower() not in ("no_proxy", "http_proxy", "https_proxy", "all_proxy", "cdpath")}
        for k in ("E2E_STRICT_LOG", "DEVICE", "PORT", "WEB_HEADLESS", "CHROMEDRIVER", "CHROME_EXECUTABLE", *CLEAN_SETTINGS):
            env.pop(k, None)  # 이 셸에 export 된 값이 결과를 바꾸지 않게
        env.update(PLATFORM="macos", PATH=self.bin + os.pathsep + env.get("PATH", os.defpath),
                   FLUTTER=self.flutter, PYTHON=sys.executable, STUB_PYTHON=sys.executable,
                   STUB_ARGS=self.args_file, E2E_LOG_OUT=self.log_out, CURL_HOME=self.tmp)
        env.update(extra_env)
        # 상대 경로로 부른다. CDPATH 는 상대 경로 cd 에만 쓰인다.
        proc = subprocess.Popen(["/bin/bash", SCRIPT_REL] + list(args), cwd=self.app, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            out, err = proc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            self.fail("스크립트가 60초 안에 끝나지 않았다")
        return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def recorded_args(self):
        with open(self.args_file, encoding="utf-8") as f:
            return f.read().splitlines()

    def test_프록시_curlrc_CDPATH가_있어도_자기_서버에_바로_붙음(self):
        dead = "http://127.0.0.1:9"
        with open(os.path.join(self.tmp, ".curlrc"), "w", encoding="utf-8") as f:
            # --noproxy 로는 막지 못하는 설정도 둔다. -q 가 ~/.curlrc 를 아예 읽지 않아야 통과한다.
            f.write(f'proxy = {dead}\nconnect-to = "::127.0.0.1:9"\n')
        os.makedirs(os.path.join(self.tmp, "elsewhere"))
        code, out, err = self.run_script(
            "integration_test/att_104", "--plain-name", "퇴근 a",
            http_proxy=dead, ALL_PROXY=dead, all_proxy=dead,
            CDPATH=".:" + os.path.join(self.tmp, "elsewhere"))
        self.assertEqual(code, 0, err)
        args = self.recorded_args()
        self.assertEqual(args[0:2], ["test", "integration_test/att_104"])
        m = re.match(r"^--dart-define=MOCK_BASE_URL=http://127\.0\.0\.1:(\d+)$", args[2])
        self.assertIsNotNone(m, args)
        self.assertNotEqual(m.group(1), "3000")
        self.assertEqual(args[3:], ["-d", "macos", "--plain-name", "퇴근 a"], "PLATFORM=macos 면 DEVICE 를 빼도 -d macos")
        with self.assertRaises(OSError, msg="끝난 뒤에는 서버가 내려가 있다"):
            socket.create_connection(("127.0.0.1", int(m.group(1))), timeout=1).close()
        self.assertTrue(os.path.exists(self.log_out))

    def test_엄격_모드면_목_없는_요청이_로그에_있을_때_3(self):
        code, _, err = self.run_script(STUB_GET="/nope")
        self.assertEqual(code, 0, err)
        self.assertIn("-> (없음, {})", err)
        code, _, err = self.run_script(STUB_GET="/nope", E2E_STRICT_LOG="1")
        self.assertEqual(code, 3, err)
        self.assertEqual(self.recorded_args()[1], "integration_test")

    def test_DEFAULT_TICKET은_비우고_STRICT는_넘기며_404도_빠진_목으로_잡음(self):
        code, _, err = self.run_script(STUB_GET="/nope", DEFAULT_TICKET="ATT-1", STRICT="1", E2E_STRICT_LOG="1")
        self.assertEqual(code, 3, err)
        self.assertIn("404 GET /nope ticket=- -> (없음, 404 STRICT)", err, "헤더 없는 요청에 기본 티켓을 쓰지 않는다")
        self.assertIn("flutter-e2e: 경고: 목 파일이 없는 요청이 있음 (위 줄. 서버는 200 {} 를, STRICT=1 이면 404 오류를 준다)", err)

    def mock_file(self, rel, value):
        path = os.path.join(self.app, "e2e", "mocks", rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(value, f)

    def test_테스트가_실패하면_서버_로그의_오류_응답을_요약해_보여줌(self):
        self.mock_file("common/broken.GET.json", {"_mock": {"status": "500"}})
        code, _, err = self.run_script(STUB_GET="/broken", STUB_EXIT="1")
        self.assertEqual(code, 1, err)
        self.assertIn(f"flutter-e2e: 테스트가 실패함. 서버 로그의 오류 응답 1줄 (전체: {self.log_out}):\n"
                      "  500 GET /broken ticket=-: common/broken.GET.json: _mock.status: 200~599 의 정수여야 함: \"500\"\n",
                      err)
        code, _, err = self.run_script(STUB_GET="/nope", STRICT="1", STUB_EXIT="1")
        self.assertEqual(code, 1, err)
        self.assertIn("서버 로그의 오류 응답 1줄", err)
        self.assertIn("  404 GET /nope ticket=- -> (없음, 404 STRICT)\n", err)
        self.assertEqual(err.count("404 GET /nope ticket=- -> (없음, 404 STRICT)"), 1,
                         "실패 요약에 찍은 STRICT 404 줄은 빠진 목 경고에서 다시 찍지 않는다(E22)\n" + err)
        self.assertIn("flutter-e2e: 경고: 목 파일이 없는 요청이 있음", err)
        code, _, err = self.run_script(STUB_GET="/nope", STRICT="1")
        self.assertEqual(code, 0, err)
        self.assertEqual(err.count("404 GET /nope ticket=- -> (없음, 404 STRICT)"), 1, "통과하면 경고에만 찍는다\n" + err)
        code, _, err = self.run_script(STUB_GET="/broken")
        self.assertEqual(code, 0, err)
        self.assertNotIn("테스트가 실패함", err, "테스트가 통과하면 요약하지 않는다(앱이 일부러 부른 500 일 수 있다)")
        for status in (409, 500, 503):
            self.mock_file(f"common/s{status}.GET.json", {"_mock": {"status": status}, "body": {"code": "X"}})
            with self.subTest(status=status):
                code, _, err = self.run_script(STUB_GET=f"/s{status}", STUB_EXIT="1")
                self.assertEqual(code, 1, err)
                self.assertNotIn("테스트가 실패함", err, "응답 파일이 일부러 정한 상태(5xx 포함)는 서버 오류가 아니다(E22)")

    def test_실패_요약에_관리_endpoint_오류와_화살표가_든_요청_줄_오류도_나옴(self):
        code, _, err = self.run_script(STUB_GET="/_mock/reset", STUB_EXIT="1")
        self.assertEqual(code, 1, err)
        self.assertIn("서버 로그의 오류 응답 1줄", err)
        self.assertIn("  405 GET /_mock/reset ticket=-: 초기화는 POST /_mock/reset 으로만 된다\n", err)
        # 요청 줄이 깨진 400 은 줄에 " -> " 가 있어도 서버가 만든 오류다(고치기 전의 정규식은 이 줄을 버렸다)
        code, _, err = self.run_script(STUB_RAW="GET /a -> b HTTP/1.1", STUB_EXIT="1")
        self.assertEqual(code, 1, err)
        self.assertIn("서버 로그의 오류 응답 1줄", err)
        self.assertIn("  400 GET /a -> b HTTP/1.1: ", err)

    def write_test(self, rel):
        path = os.path.join(self.app, "integration_test", rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("void main() {}\n")

    def assert_binding_first(self, entry, files):
        """진입 파일의 main 첫 줄이 IntegrationTestWidgetsFlutterBinding.ensureInitialized() 이고 group 보다 먼저다.
        group 안에서 처음 부르면 바인딩이 만드는 tearDownAll(결과 보고)이 첫 그룹에 붙어, flutter drive(웹)는
        첫 파일이 끝나자마자 결과를 받고 끝난다(뒤 파일은 돌지 않는데 통과)."""
        self.assertIn("import 'package:integration_test/integration_test.dart';", entry)
        body = entry.split("void main() {", 1)[1]
        first = body.strip().splitlines()[0]
        self.assertEqual(first, "IntegrationTestWidgetsFlutterBinding.ensureInitialized();", entry)
        self.assertLess(body.index("ensureInitialized"), body.index("group("), entry)
        for i, rel in enumerate(files, 1):
            self.assertIn(f"  group('{rel}', () {{\n    t{i}.main();\n  }});", entry)

    def test_macOS_여러_파일_진입_파일은_바인딩을_group_밖에서_먼저_초기화(self):
        files = ["att_104/a_test.dart", "att_104/b_test.dart", "att_105/c_test.dart"]
        for rel in files:
            self.write_test(rel)
        copy = os.path.join(self.tmp, "entry.dart")
        code, _, err = self.run_script(STUB_COPY=copy)
        self.assertEqual(code, 0, err)
        self.assertIn("테스트 파일 3개를", err)
        with open(copy, encoding="utf-8") as f:
            self.assert_binding_first(f.read(), files)

    def test_웹_진입_파일도_바인딩을_group_밖에서_먼저_초기화(self):
        files = ["att_104/a_test.dart", "att_105/c_test.dart"]
        for rel in files:
            self.write_test(rel)
        driver = os.path.join(self.bin, "chromedriver")
        chrome = os.path.join(self.bin, "chrome")
        with open(driver, "w", encoding="utf-8") as f:
            f.write(FAKE_CHROMEDRIVER.replace("/usr/bin/env python3", sys.executable, 1))
        with open(chrome, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho 'Google Chrome 157.0.8103.81'\n")
        os.chmod(driver, 0o755)
        os.chmod(chrome, 0o755)
        copy = os.path.join(self.tmp, "entry.dart")
        code, _, err = self.run_script(STUB_COPY=copy, PLATFORM="web", CHROMEDRIVER=driver, CHROME_EXECUTABLE=chrome)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.recorded_args()[0], "drive")
        with open(copy, encoding="utf-8") as f:
            self.assert_binding_first(f.read(), files)

    def test_셸이_MOCK_HOST나_HOST를_export해도_자기_서버에_붙음(self):
        # 셸이 바인딩 주소 변수에 호스트 이름을 export 해 두어도 스크립트는 서버의 바인딩 주소를 직접 정한다.
        # HOST(zsh·tcsh 가 넣어 두는 변수)는 서버가 읽지 않는다
        code, _, err = self.run_script(STUB_GET="/nope", HOST="my-mac.local", MOCK_HOST="my-mac.local")
        self.assertEqual(code, 0, err)
        self.assertIn("-> (없음, {})", err)


if __name__ == "__main__":
    unittest.main()
