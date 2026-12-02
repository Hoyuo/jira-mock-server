// 저장소의 server.py 를 PORT=0 과 임시 MOCKS_DIR 로 띄우고 MockServer 를 실제로 부른다.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:mock_server_client/mock_server_client.dart';
import 'package:test/test.dart';

late Process server;
late Uri base;
late Directory mocksDir;
final serverLog = <String>[];

/// 테스트가 기대는 목 파일만 만든다.
const fixture = <String, String>{
  'common/auth/login.POST.json': '{"accessToken": "t"}',
  'common/users/{id}.GET.json': '{"id": "{{params.id}}"}',
  'ATT-104/attendance/today.GET.json': '{"status": "WORKING"}',
  'ATT-104/attendance/clock-out.POST.json':
      '{"_mock": {"scenario": "clocked-out"}, "body": {"ok": true}}',
  'ATT-104/search.GET.json':
      '{"_cases": [{"when": {"query": {"q": "hit"}}, "body": [1]}]}',
  'ATT-104/users/me.GET.json':
      '{"_mock": {"status": 404}, "body": {"code": "NOT_FOUND"}}',
  'ATT-104/_scenarios/clocked-out/attendance/today.GET.json':
      '{"status": "OFF"}',
  'ATT-104/_scenarios/server-error/attendance/today.GET.json':
      '{"_mock": {"status": 500}, "body": {"code": "INTERNAL_ERROR"}}',
  'ATT-105/_scenarios/empty/attendance/today.GET.json': '{"status": "NONE"}',
};

/// `dart test` 는 패키지 루트에서 돈다. server.py 는 저장소 루트에 있다.
File serverScript() {
  final f = File('${Directory.current.path}/../../server.py');
  if (!f.existsSync()) {
    throw StateError('server.py 가 없음: ${f.absolute.path} '
        '(packages/mock_server_client 에서 dart test 를 돌린다)');
  }
  return f;
}

Future<void> startServer() async {
  mocksDir = Directory.systemTemp.createTempSync('mock_server_client_test');
  fixture.forEach((path, json) {
    File('${mocksDir.path}/$path')
      ..createSync(recursive: true)
      ..writeAsStringSync(json);
  });
  server = await Process.start(
    Platform.environment['PYTHON'] ?? 'python3',
    [serverScript().path],
    // 셸이 export 한 설정이 끼지 않게 서버 설정을 모두 직접 준다. 빈 값은 기본값이다.
    environment: {
      'PORT': '0',
      'MOCK_HOST': '127.0.0.1',
      'MOCKS_DIR': mocksDir.path,
      'TICKET_HEADER': '',
      'SOCKET_TIMEOUT': '',
      'MAX_BODY_BYTES': '',
      'ADMIN_ORIGINS': '',
      'STRICT': '',
      'DEFAULT_TICKET': '',
      'PYTHONUNBUFFERED': '1',
    },
  );
  // stdout·stderr 를 끝까지 읽는다. 파이프가 차면 서버의 로그 print 가 막힌다.
  final banner = Completer<String>();
  final errors = <String>[];
  server.stderr
      .transform(utf8.decoder)
      .transform(const LineSplitter())
      .listen(errors.add);
  server.stdout
      .transform(utf8.decoder)
      .transform(const LineSplitter())
      .listen((line) {
    if (!banner.isCompleted) {
      banner.complete(line);
    } else {
      serverLog.add(line);
    }
  });
  final first = await banner.future.timeout(
    const Duration(seconds: 10),
    onTimeout: () => throw StateError('서버가 뜨지 않음: ${errors.join('\n')}'),
  );
  // 서버 main() 의 첫 줄: "mock-server: http://localhost:N"
  final port =
      RegExp(r'^mock-server: http://localhost:(\d+)').firstMatch(first)?[1];
  if (port == null) throw StateError('첫 줄에서 포트를 못 읽음: $first');
  base = Uri.parse('http://127.0.0.1:$port');
}

void main() {
  setUpAll(startServer);
  tearDownAll(() async {
    server.kill();
    await server.exitCode;
    mocksDir.deleteSync(recursive: true);
  });

  group('서버 없이', () {
    test('normalizeTicket: 공백 제거, 대문자화, 형식 검사', () {
      expect(MockServer.normalizeTicket(' att-104 '), 'ATT-104');
      expect(ticketPattern.hasMatch('ATT-104'), isTrue);
      for (final bad in ['ATT-104-IOS', 'ATT_104', '104', 'ATT-', '']) {
        expect(() => MockServer.normalizeTicket(bad),
            throwsA(isA<MockServerException>()),
            reason: bad);
      }
    });

    test('useTicket 전에는 ticket 이 null 이고 headers 가 비어 있다', () {
      final m = MockServer(baseUrl: Uri.parse('http://x'));
      expect(m.ticket, isNull);
      expect(m.headers, isEmpty);
      m.useTicket('att-104');
      expect(m.ticket, 'ATT-104');
      expect(m.headers, {'X-Jira-Ticket': 'ATT-104'});
      expect(() => m.useTicket('ATT-104-IOS'),
          throwsA(isA<MockServerException>()));
      expect(m.ticket, 'ATT-104', reason: '틀린 티켓은 바꾸지 않는다');
    });

    test('ticketHeader 를 바꾸면 headers 의 키도 바뀐다', () {
      final m = MockServer(baseUrl: Uri.parse('http://x'), ticketHeader: 'X-T')
        ..useTicket('ATT-1');
      expect(m.headers, {'X-T': 'ATT-1'});
    });

    test('티켓 없이 관리 호출은 클라이언트에서 막는다', () async {
      final m = MockServer(baseUrl: Uri.parse('http://127.0.0.1:9'));
      final needTicket = throwsA(isA<MockServerException>()
          .having((e) => e.message, 'message', contains('useTicket')));
      await expectLater(m.reset(), needTicket);
      await expectLater(m.scenario('x'), needTicket);
      await expectLater(m.clearScenario(), needTicket);
      await expectLater(m.currentScenario(), needTicket);
      await expectLater(m.routes(), needTicket);
      await expectLater(m.expectRoutes(['GET /a']), needTicket);
    });

    test('서버가 없으면 알아보기 쉬운 오류', () async {
      final m = MockServer(baseUrl: Uri.parse('http://127.0.0.1:9'))
        ..useTicket('ATT-104');
      await expectLater(
          m.reset(),
          throwsA(isA<MockServerException>()
              .having((e) => e.message, 'message', contains('닿지 않음'))
              .having(
                  (e) => e.message, 'message', contains('Connection refused'))
              .having((e) => e.message, 'message',
                  contains('\n힌트: 127.0.0.1:9 에 서버가 없다'))
              .having((e) => e.message, 'message',
                  contains('adb reverse tcp:9 tcp:9'))
              .having((e) => e.message, 'message',
                  contains('scripts/flutter-e2e.sh'))));
    });

    test('연결은 됐는데 헤더 전에 닫히면(adb reverse 만 있고 서버 없음) 같은 힌트', () async {
      // adb reverse 는 걸렸는데 PC 쪽 포트에 서버가 없을 때 기기에서 보이는 모양을 만든다.
      // 요청 헤더를 다 읽고 응답 없이 정상 종료한다. 읽기 전에 destroy 하면 Connection reset by peer 가 된다
      final dead = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
      dead.listen((s) {
        final got = <int>[];
        s.listen((data) {
          got.addAll(data);
          if (latin1.decode(got).contains('\r\n\r\n')) s.close();
        });
      });
      addTearDown(dead.close);
      final m = MockServer(baseUrl: Uri.parse('http://127.0.0.1:${dead.port}'))
        ..useTicket('ATT-104');
      await expectLater(
          m.reset(),
          throwsA(isA<MockServerException>().having(
              (e) => e.message,
              'message',
              allOf(
                  contains('Connection closed before full header'),
                  contains('\n힌트: 127.0.0.1:${dead.port} 에 서버가 없다'),
                  contains('adb reverse tcp:${dead.port} tcp:${dead.port}')))));
    });

    /// [error] 를 던지는 클라이언트로 reset 을 불러 예외 메시지를 돌려준다.
    Future<String> failWith(String url, String error) async {
      final m = MockServer(
          baseUrl: Uri.parse(url),
          client: MockClient(
              (req) async => throw http.ClientException(error, req.url)))
        ..useTicket('ATT-104');
      try {
        await m.reset();
      } on MockServerException catch (e) {
        return e.message;
      }
      fail('예외가 나야 함');
    }

    test('errno 1(Operation not permitted)이면 macOS entitlements 힌트', () async {
      // docs/flutter/macos.md 의 실제 오류 문구
      final msg = await failWith(
          'http://127.0.0.1:55290',
          'SocketException: Connection failed (OS Error: Operation not '
              'permitted, errno = 1), address = 127.0.0.1, port = 55290');
      expect(msg, startsWith('목 서버에 닿지 않음: http://127.0.0.1:55290 ('));
      expect(msg, contains('\n힌트: macOS 라면 앱 샌드박스가'));
      expect(msg, contains('DebugProfile.entitlements'));
      expect(msg, contains('com.apple.security.network.client'));
    });

    test('10.0.2.2 면 오류와 상관없이 에뮬레이터 전용 주소라는 힌트', () async {
      // 값: 연결 거부처럼 서버가 없다는 뜻인 오류인가
      final cases = {
        'SocketException: Connection timed out, host: 10.0.2.2, port: 3000':
            false,
        'Insecure HTTP is not allowed by platform: http://10.0.2.2:3000/_mock/reset':
            false,
        'SocketException: Connection refused (OS Error: Connection refused, '
            'errno = 111), address = 10.0.2.2, port = 41234': true,
      };
      for (final MapEntry(key: error, value: noServer) in cases.entries) {
        final msg = await failWith('http://10.0.2.2:3000', error);
        expect(msg, contains('\n힌트: 10.0.2.2 는 Android 에뮬레이터 안에서만'));
        expect(msg, contains('adb reverse tcp:3000 tcp:3000'));
        expect(msg, contains('MOCK_BASE_URL=http://127.0.0.1:3000'));
        expect(msg.contains('3000 번 포트에 서버가 없다'), noServer, reason: error);
      }
    });

    test('짐작할 수 없는 오류에는 힌트를 붙이지 않는다', () async {
      final cases = {
        // 웹의 실패. 원인(서버 없음, CORS)을 브라우저가 숨긴다
        'http://127.0.0.1:59675': 'Failed to fetch',
        // 루프백이 아닌 주소의 connection refused. errno = 111 은 errno 1 이 아니다
        'http://192.168.0.10:3000':
            'SocketException: Connection refused (OS Error: Connection '
                'refused, errno = 111), address = 192.168.0.10, port = 3000',
      };
      for (final MapEntry(key: url, value: error) in cases.entries) {
        final msg = await failWith(url, error);
        expect(
            msg,
            '목 서버에 닿지 않음: $url (ClientException: $error, '
            'uri=$url/_mock/reset)');
      }
    });

    test('recordResponse: none 만 기록, 메서드 대문자, 쿼리 제거', () {
      final m = MockServer(baseUrl: Uri.parse('http://x'))..useTicket('ATT-1');
      m.recordResponse(method: 'get', path: '/a?x=1', mockFile: 'none');
      m.recordResponse(
          method: 'POST', path: '/b', mockFile: 'none', scenario: 's');
      m.recordResponse(method: 'GET', path: '/c', mockFile: 'ATT-1/c.GET.json');
      m.recordResponse(method: 'GET', path: '/d', mockFile: null);
      expect(m.missing.map((e) => e.route), ['GET /a', 'POST /b']);
      expect(m.missing.first.toString(), 'GET /a (ticket=ATT-1, scenario=기본)');
      expect(m.missing.last.toString(), 'POST /b (ticket=ATT-1, scenario=s)');
      expect(() => m.missing.clear(), throwsUnsupportedError);
      m.useTicket('ATT-2');
      expect(m.missing, isEmpty, reason: 'useTicket 은 기록을 비운다');
    });

    test('verifyNoMissingMocks: allow 는 통과, 나머지는 실패, 기록은 비운다', () {
      final m = MockServer(baseUrl: Uri.parse('http://x'))..useTicket('ATT-1');
      m.verifyNoMissingMocks();
      m.recordResponse(method: 'GET', path: '/a', mockFile: 'none');
      m.verifyNoMissingMocks(allow: ['GET /a']);
      expect(m.missing, isEmpty);
      m.recordResponse(method: 'GET', path: '/a', mockFile: 'none');
      m.recordResponse(method: 'GET', path: '/b', mockFile: 'none');
      expect(
          () => m.verifyNoMissingMocks(allow: ['GET /a']),
          throwsA(isA<MockServerException>().having(
              (e) => e.message,
              'message',
              allOf(contains('1건'), contains('GET /b'),
                  isNot(contains('GET /a'))))));
      expect(m.missing, isEmpty);
    });
  });

  group('빠진 목 메시지', () {
    Matcher fails(Matcher message) => throwsA(isA<MockServerException>()
        .having((e) => e.message, 'message', message));
    const hint = '목 폴더(서버의 MOCKS_DIR)의 ATT-1/ 나 common/ 에 '
        '<endpoint>.<METHOD>.json 을 추가하거나 e2eTest 의 allowMissing'
        '(verifyNoMissingMocks 는 allow)에 넣는다';

    test('받은 상태에 맞는 첫 줄과 목 폴더를 짐작하지 않는 힌트', () {
      final m = MockServer(baseUrl: Uri.parse('http://x'))..useTicket('ATT-1');
      m.recordResponse(method: 'GET', path: '/a', mockFile: 'none');
      expect(
          m.verifyNoMissingMocks,
          fails(equals('목 파일 없이 200 {} 를 받은 요청 1건:\n'
              '  GET /a (ticket=ATT-1, scenario=기본)\n$hint')));
      m.recordResponse(
          method: 'GET', path: '/b', mockFile: 'none', status: 404);
      expect(
          m.verifyNoMissingMocks,
          fails(equals('목 파일이 없어 404 오류를 받은 요청 1건 (서버가 STRICT=1):\n'
              '  GET /b (ticket=ATT-1, scenario=기본)\n$hint')));
      m.recordResponse(
          method: 'GET', path: '/a', mockFile: 'none', status: 200);
      m.recordResponse(
          method: 'GET', path: '/b', mockFile: 'none', status: 404);
      expect(
          m.verifyNoMissingMocks,
          fails(startsWith('목 파일이 없는 요청 2건 (200 {} 또는 STRICT=1 의 404 오류):\n'
              '  GET /a (ticket=ATT-1, scenario=기본, 200)\n'
              '  GET /b (ticket=ATT-1, scenario=기본, 404)\n')));
    });
  });

  group('서버와', () {
    test('reset 은 그 티켓만 되돌린다', () async {
      final a = MockServer(baseUrl: base)..useTicket('ATT-104');
      final b = MockServer(baseUrl: base)..useTicket('ATT-105');
      await a.scenario('clocked-out');
      await b.scenario('empty');
      await a.reset();
      expect(await a.currentScenario(), isNull);
      expect(await b.currentScenario(), 'empty');
      await b.reset();
      expect(await b.currentScenario(), isNull);
    });

    test('reset 은 missing 도 비운다', () async {
      final m = MockServer(baseUrl: base)..useTicket('ATT-104');
      m.recordResponse(method: 'GET', path: '/x', mockFile: 'none');
      await m.reset();
      expect(m.missing, isEmpty);
    });

    test('같은 연결로 관리 호출 다음 일반 요청도 정상', () async {
      final shared = http.Client();
      addTearDown(shared.close);
      final m = MockServer(baseUrl: base, client: shared)..useTicket('ATT-104');
      await m.reset();
      await m.scenario('clocked-out');
      final r = await shared.get(base.replace(path: '/attendance/today'),
          headers: m.headers);
      expect(r.statusCode, 200);
      expect(r.headers['x-mock-file'],
          'ATT-104/_scenarios/clocked-out/attendance/today.GET.json');
      expect(await m.currentScenario(), 'clocked-out');
      await m.clearScenario();
      expect(await m.currentScenario(), isNull);
      await m.reset();
    });

    test('응답의 _mock.scenario 가 바꾼 시나리오가 보이고 reset 이 되돌린다', () async {
      final m = MockServer(baseUrl: base)..useTicket('ATT-104');
      await m.reset();
      await http.post(base.replace(path: '/attendance/clock-out'),
          headers: m.headers);
      expect(await m.currentScenario(), 'clocked-out');
      await m.reset();
      expect(await m.currentScenario(), isNull);
    });

    test('없는 시나리오는 있는 이름 목록과 함께 실패', () async {
      final m = MockServer(baseUrl: base)..useTicket('ATT-104');
      await expectLater(
          m.scenario('nope'),
          throwsA(isA<MockServerException>().having(
              (e) => e.message,
              'message',
              allOf(contains('ATT-104/_scenarios/nope'),
                  contains('clocked-out'), contains('server-error')))));
      final none = MockServer(baseUrl: base)..useTicket('ATT-999');
      await expectLater(
          none.scenario('x'),
          throwsA(isA<MockServerException>()
              .having((e) => e.message, 'message', contains('있는 것: 없음'))));
    });

    test('routes: 스코프별 목록', () async {
      final m = MockServer(baseUrl: base)..useTicket('att-104');
      final all = await m.routes();
      expect(all.keys,
          containsAll(['common', 'ATT-104', 'ATT-104/_scenarios/clocked-out']));
      expect(all.keys, isNot(contains('ATT-105')), reason: '이 티켓만 받는다');
      expect(
          all['common'], containsAll(['POST /auth/login', 'GET /users/{id}']));
      expect(all['ATT-104'], contains('GET /attendance/today'));
    });

    test('오타 티켓은 routes 에서 있는 티켓 목록과 함께 잡는다', () async {
      final m = MockServer(baseUrl: base)..useTicket('ATT-1040');
      await expectLater(
          m.routes(),
          throwsA(isA<MockServerException>().having(
              (e) => e.message,
              'message',
              allOf(contains('mocks/ATT-1040'), contains('ATT-104'),
                  contains('ATT-105')))));
    });

    test('expectRoutes: 시나리오 → 티켓 → common 순서, 없는 것은 실패', () async {
      final m = MockServer(baseUrl: base)..useTicket('ATT-104');
      await m.expectRoutes(
          ['GET /attendance/today', 'POST /auth/login', 'GET /users/{id}'],
          scenario: 'server-error');
      await m.expectRoutes([]);
      await expectLater(
          m.expectRoutes(['GET /attendance/history']),
          throwsA(isA<MockServerException>().having((e) => e.message, 'message',
              contains('GET /attendance/history'))));
      await expectLater(
          m.expectRoutes(['GET /attendance/today'], scenario: 'nope'),
          throwsA(isA<MockServerException>().having((e) => e.message, 'message',
              contains('ATT-104/_scenarios/nope'))));
    });

    test('jira-mock-server 가 아닌 곳은 알아본다', () async {
      final other = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => other.close(force: true));
      other.listen((req) {
        req.response
          ..write('<html>not here</html>')
          ..close();
      });
      final m = MockServer(baseUrl: Uri.parse('http://127.0.0.1:${other.port}'))
        ..useTicket('ATT-104');
      final notMock = throwsA(isA<MockServerException>().having(
          (e) => e.message, 'message', contains('jira-mock-server 가 아님')));
      await expectLater(m.routes(), notMock);
      await expectLater(m.reset(), notMock);
      await expectLater(m.currentScenario(), notMock);
    });

    test('baseUrl 끝에 / 가 있어도 된다', () async {
      final m = MockServer(baseUrl: Uri.parse('$base/'))..useTicket('ATT-104');
      await m.reset();
      expect(await m.currentScenario(), isNull);
    });

    test('빠진 목만 기록: 없는 경로·맞는 _cases 없음은 none, 설계한 404 는 아님', () async {
      final m = MockServer(baseUrl: base)..useTicket('ATT-104');
      await m.reset();
      Future<void> hit(String path, [Map<String, String>? q]) async {
        final r = await http.get(base.replace(path: path, queryParameters: q),
            headers: m.headers);
        m.recordResponse(
            method: 'GET',
            path: path,
            mockFile: r.headers['x-mock-file'],
            scenario: r.headers['x-mock-scenario']);
      }

      await hit('/no/such'); // 파일 없음 → 200 {} none
      await hit('/search', {'q': 'x'}); // _cases 안 맞음 → none
      await hit('/search', {'q': 'hit'});
      await hit('/users/me'); // 설계한 404 → 파일 있음
      expect(m.missing.map((e) => e.route), ['GET /no/such', 'GET /search']);
      expect(
          () => m.verifyNoMissingMocks(allow: ['GET /search']),
          throwsA(isA<MockServerException>()
              .having((e) => e.message, 'message', contains('GET /no/such'))));
      expect(m.missing, isEmpty);
      expect(serverLog.where((l) => l.contains('/no/such')), isNotEmpty,
          reason: '서버 로그에도 남는다');
    });
  });
}
