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
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from server import create_server

SERVER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")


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

    def exchange(self, data, timeout=5):
        """data 를 연결 하나로 그대로 보내고, 서버가 연결을 닫을 때까지 받은 응답을 차례로 돌려준다.
        응답마다 (상태 코드, 헤더 dict(이름은 소문자), 파싱한 본문). 같은 연결에 요청을 여러 개 이어 보내는 테스트에 쓴다.
        서버가 닫아야 끝나므로 마지막 요청은 close=True 로 만든다. timeout 안에 닫지 않으면 socket.timeout 으로 실패한다."""
        received = b""
        with socket.create_connection(("127.0.0.1", self.port), timeout=timeout) as s:
            s.sendall(data)
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                received += chunk
        stream, out = _Replay(received), []
        while stream.tell() < len(received):
            res = http.client.HTTPResponse(stream)
            res.begin()
            raw = res.read()
            try:
                parsed = json.loads(raw) if raw else None
            except ValueError:
                parsed = raw
            out.append((res.status, {k.lower(): v for k, v in res.getheaders()}, parsed))
        return out

    def spawn(self, stdout, port):
        """server.py 를 별도 프로세스로 띄운다. 표준 출력은 stdout, 표준 오류는 임시 파일로 받는다.
        SIGINT 로 끝낼 수 있게 띄운다(이 테스트 프로세스가 SIGINT 를 무시하는 채로 시작했어도)."""
        env = dict(os.environ, PORT=str(port), MOCKS_DIR=self.mocks_dir)
        env.pop("TICKET_HEADER", None)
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

    def test_본문이_어디서_끝나는지_모르면_JSON_400을_주고_연결을_닫음(self):
        # 서버가 읽지 않은 바이트를 남긴 채 닫으면 RST 로 400 을 못 받을 수 있어서, 서버가 읽는 데까지만 보낸다.
        te = {"Transfer-Encoding": "chunked"}
        cases = {
            "Content-Length 가 숫자가 아님": raw_request("POST", "/login", {"Content-Length": "abc"}),
            "Content-Length 가 음수": raw_request("POST", "/login", {"Content-Length": "-5"}),
            "Content-Length 가 둘이고 값이 다름": raw_request("POST", "/login", {"Content-Length": "3", "content-length": "5"}),
            "Content-Length 가 너무 큼": raw_request("POST", "/login", {"Content-Length": "9" * 30}),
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
                         "x-mock-file, x-mock-scope, x-mock-scenario, x-request-id, x-total-count")
        self.assertEqual(headers["x-request-id"], "r-1")
        self.assertEqual(self.call("GET", "/nope")[1]["access-control-expose-headers"],
                         "x-mock-file, x-mock-scope, x-mock-scenario")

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

    def test_표준_출력이_닫힌_파일이어도_응답(self):
        closed = io.StringIO()
        closed.close()
        httpd, _ = create_server(port=0, mocks_dir=self.mocks_dir, quiet=False, host="127.0.0.1")
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with mock.patch("sys.stdout", closed):
                self.assert_serves(httpd.server_address[1])
        finally:
            httpd.shutdown()
            httpd.server_close()


SCRIPT_REL = os.path.join("tool", "mock-server", "scripts", "flutter-e2e.sh")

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
exit 0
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
        self.args_file = os.path.join(self.tmp, "args.txt")
        self.log_out = os.path.join(self.tmp, "mock-server.log")

    def run_script(self, *args, **extra_env):
        env = {k: v for k, v in os.environ.items()
               if k.lower() not in ("no_proxy", "http_proxy", "https_proxy", "all_proxy", "cdpath")}
        for k in ("TICKET_HEADER", "E2E_STRICT_LOG", "MOCKS_DIR", "DEVICE", "PORT"):
            env.pop(k, None)  # 이 셸에 export 된 값이 결과를 바꾸지 않게
        env.update(PLATFORM="macos", FLUTTER=self.flutter, PYTHON=sys.executable, STUB_PYTHON=sys.executable,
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


if __name__ == "__main__":
    unittest.main()
