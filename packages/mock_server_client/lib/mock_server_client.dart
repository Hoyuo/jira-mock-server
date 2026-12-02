/// jira-mock-server 관리 API 를 부르는 작은 클라이언트.
///
/// Flutter 에 의존하지 않는다(package:http 만). dart:io 도 쓰지 않으므로 웹에서도 돈다.
/// integration_test·Patrol 처럼 실제 HTTP 가 나가는 곳에서만 동작한다.
/// 일반 `flutter test`(test/)는 바인딩이 HttpOverrides 로 실제 HTTP 를 막는다.
library;

import 'dart:convert';

import 'package:http/http.dart' as http;

/// 서버 `TICKET_RE` 와 같은 티켓 형식.
final RegExp ticketPattern = RegExp(r'^[A-Za-z][A-Za-z0-9]*-[0-9]+$');

/// 목 서버 호출이나 검증이 실패했을 때 던진다. [message] 에 원인과 고칠 곳을 적는다.
class MockServerException implements Exception {
  MockServerException(this.message);
  final String message;
  @override
  String toString() => 'MockServerException: $message';
}

/// 앱 요청이 목 파일 없이 응답을 받은 기록 (x-mock-file: none).
/// 서버는 200 `{}` 를 주고, STRICT=1 로 띄웠으면 404 오류를 준다.
class MissingMock {
  MissingMock(this.method, this.path, this.ticket, this.scenario,
      [this.status]);
  final String method;
  final String path;
  final String? ticket;
  final String? scenario;

  /// 받은 응답의 상태 코드. [MockServer.recordResponse] 에 주지 않았으면 null.
  final int? status;

  /// `/_mock/routes` 와 같은 "METHOD /path" 꼴.
  String get route => '$method $path';

  @override
  String toString() => _describe(withStatus: false);

  String _describe({required bool withStatus}) =>
      '$route (ticket=${ticket ?? '-'}, scenario=${scenario ?? '기본'}'
      '${withStatus ? ', ${status ?? 200}' : ''})';
}

/// 목 서버 하나와 지금 테스트의 티켓을 들고 있는 클라이언트.
///
/// 티켓은 [useTicket] 으로 테스트마다 바꾼다. 관리 호출([reset], [scenario] 등)은
/// 모두 그 티켓에만 적용된다.
class MockServer {
  MockServer({
    required this.baseUrl,
    this.ticketHeader = 'X-Jira-Ticket',
    http.Client? client,
  }) : _client = client;

  final Uri baseUrl;

  /// 서버의 TICKET_HEADER 와 같아야 한다. HTTP 헤더라 대소문자는 상관없다.
  final String ticketHeader;

  /// null 이면 관리 호출마다 새 연결을 쓰고 닫는다. 앱의 연결과 섞이지 않는다.
  final http.Client? _client;

  String? _ticket;
  final List<MissingMock> _missing = [];

  /// 지금 테스트의 티켓(대문자). 앱 인터셉터가 요청마다 읽는다.
  String? get ticket => _ticket;

  /// 앱 요청에 붙일 헤더. 티켓이 없으면 비어 있다(=common 만 봄).
  Map<String, String> get headers =>
      _ticket == null ? const {} : {ticketHeader: _ticket!};

  /// [recordResponse] 가 모은, 목 파일 없이 응답받은 요청들. 읽기 전용.
  List<MissingMock> get missing => List.unmodifiable(_missing);

  /// 앞뒤 공백을 떼고 대문자로 바꾼다. 형식이 틀리면 [MockServerException].
  static String normalizeTicket(String ticket) {
    final t = ticket.trim().toUpperCase();
    if (!ticketPattern.hasMatch(t)) {
      throw MockServerException('티켓 형식이 아님: "$ticket" (예: ATT-104)');
    }
    return t;
  }

  /// 테스트가 쓸 티켓을 바꾼다. 앱을 다시 빌드할 필요 없다. [missing] 도 비운다.
  void useTicket(String ticket) {
    _ticket = normalizeTicket(ticket);
    _missing.clear();
  }

  String get _requireTicket {
    final t = _ticket;
    if (t == null) {
      // 헤더 없는 reset 은 서버의 모든 티켓을 지운다. 클라이언트에서는 막는다.
      throw MockServerException('useTicket() 을 먼저 불러야 한다');
    }
    return t;
  }

  Uri _uri(String path, [Map<String, String>? query]) {
    final prefix = baseUrl.path.replaceAll(RegExp(r'/+$'), '');
    return baseUrl.replace(path: '$prefix$path', queryParameters: query);
  }

  /// 관리 호출. 관리 endpoint 는 본문을 읽지 않으므로 본문은 보내지 않는다.
  Future<http.Response> _send(
    String method,
    String path, {
    Map<String, String>? query,
    bool withTicket = true,
  }) async {
    final client = _client ?? http.Client();
    try {
      final req = http.Request(method, _uri(path, query));
      if (withTicket) req.headers.addAll(headers);
      return await http.Response.fromStream(await client.send(req));
    } catch (e) {
      // 첫 줄은 OS별 문서가 그대로 인용하므로 바꾸지 않는다. 짐작 가는 원인은 다음 줄에 붙인다.
      final hint = _connectionHint('$e');
      throw MockServerException(
          '목 서버에 닿지 않음: $baseUrl ($e)${hint == null ? '' : '\n힌트: $hint'}');
    } finally {
      if (_client == null) client.close();
    }
  }

  static final RegExp _errno1 = RegExp(r'errno = 1\b');
  static const Set<String> _loopback = {'127.0.0.1', 'localhost', '::1'};

  /// 연결 오류 문자열과 [baseUrl] 로 짐작 가는 원인과 고칠 곳을 고른다. 모르면 null.
  /// 웹에서도 돌아야 하므로 dart:io 의 예외 타입이 아니라 오류 문자열을 본다.
  String? _connectionHint(String error) {
    final host = baseUrl.host;
    final port = baseUrl.port;
    if (error.contains('Operation not permitted') || _errno1.hasMatch(error)) {
      return 'macOS 라면 앱 샌드박스가 연결을 막은 것이다. '
          'macos/Runner/DebugProfile.entitlements 에 '
          'com.apple.security.network.client 를 true 로 넣는다 '
          '(테스트는 Debug 빌드라 Release.entitlements 에만 넣으면 안 된다)';
    }
    final noServer = error.contains('Connection refused') ||
        error.contains('Connection closed before full header') ||
        error.contains('Connection reset by peer');
    if (host == '10.0.2.2') {
      return '10.0.2.2 는 Android 에뮬레이터 안에서만 PC 를 가리키는 주소다. '
          '${noServer ? '에뮬레이터라면 PC 의 $port 번 포트에 서버가 없다. ' : ''}'
          'USB 실기기·iOS·데스크톱·웹에는 이 주소가 없다. 실기기는 '
          'adb reverse tcp:$port tcp:$port 를 걸고 '
          '--dart-define=MOCK_BASE_URL=http://127.0.0.1:$port 로 넘긴다. '
          'scripts/flutter-e2e.sh 로 돌리면 둘 다 해 준다';
    }
    if (_loopback.contains(host) && noServer) {
      return '$host:$port 에 서버가 없다. 서버를 띄우지 않았거나 '
          'MOCK_BASE_URL 의 포트가 서버 포트와 다르다. Android 라면 기기의 '
          '127.0.0.1 은 기기 자신이므로 그 포트의 adb reverse '
          '(adb reverse tcp:$port tcp:$port)가 없어도 이렇다. '
          'scripts/flutter-e2e.sh 로 돌리면 서버, 포트, adb reverse 를 맞춰 준다';
    }
    return null;
  }

  /// 응답 본문을 JSON 객체로 읽는다. jira-mock-server 가 아니면 여기서 걸린다.
  Map<String, dynamic> _json(http.Response r, String what) {
    try {
      final v = jsonDecode(utf8.decode(r.bodyBytes));
      if (v is Map<String, dynamic>) return v;
    } on FormatException {
      // 아래에서 알린다
    }
    throw MockServerException(
        '$what: $baseUrl 이 jira-mock-server 가 아님 (${r.statusCode} ${_short(r)})');
  }

  static String _short(http.Response r) {
    final s = utf8.decode(r.bodyBytes, allowMalformed: true);
    return s.length > 200 ? '${s.substring(0, 200)}…' : s;
  }

  /// 이 티켓의 _sequence 카운터와 시나리오만 처음으로. 다른 티켓은 그대로.
  Future<void> reset() async {
    final t = _requireTicket;
    final r = await _send('POST', '/_mock/reset');
    if (r.statusCode != 200 || _json(r, 'reset')['ticket'] != t) {
      throw MockServerException('reset 실패: ${r.statusCode} ${_short(r)}');
    }
    _missing.clear();
  }

  /// 시나리오를 고른다. 폴더가 없으면 고를 수 있는 이름과 함께 실패한다.
  Future<void> scenario(String name) async {
    final t = _requireTicket;
    final r =
        await _send('POST', '/_mock/scenario/${Uri.encodeComponent(name)}');
    if (r.statusCode == 404) {
      final listed = _json(r, 'scenario')['scenarios'];
      final names = listed is List ? listed.join(', ') : '';
      throw MockServerException('시나리오 폴더가 없음: $t/_scenarios/$name '
          '(있는 것: ${names.isEmpty ? '없음' : names})');
    }
    if (r.statusCode != 200) {
      throw MockServerException('시나리오 선택 실패: ${r.statusCode} ${_short(r)}');
    }
  }

  /// 시나리오를 풀고 기본 응답으로.
  Future<void> clearScenario() async {
    _requireTicket;
    final r = await _send('DELETE', '/_mock/scenario');
    if (r.statusCode != 200) {
      throw MockServerException('시나리오 해제 실패: ${r.statusCode} ${_short(r)}');
    }
  }

  /// 지금 고른 시나리오(없으면 null). `_mock.scenario` 로 응답이 바꾼 것도 보인다.
  Future<String?> currentScenario() async {
    _requireTicket;
    final r = await _send('GET', '/_mock/scenario');
    if (r.statusCode != 200) {
      throw MockServerException('시나리오 조회 실패: ${r.statusCode} ${_short(r)}');
    }
    return _json(r, 'currentScenario')['scenario'] as String?;
  }

  /// 이 서버가 jira-mock-server 이고 이 티켓 폴더가 있는지 확인하고,
  /// 스코프별 "METHOD /path" 목록을 돌려준다. 키는 common, 티켓, 티켓/_scenarios/이름.
  /// 오타 난 티켓도 서버는 common 으로 응답하고 x-mock-warning 헤더와 로그로만 알리므로 여기서 잡는다.
  Future<Map<String, List<String>>> routes() async {
    final t = _requireTicket;
    final r = await _send('GET', '/_mock/routes', query: {'ticket': t});
    final body = _json(r, 'routes');
    if (r.statusCode != 200 || body['common'] is! List) {
      throw MockServerException(
          '$baseUrl 이 jira-mock-server 가 아님 (routes 에 common 없음)');
    }
    if (!body.containsKey(t)) {
      throw MockServerException('mocks/$t 폴더가 없음. MOCKS_DIR 이나 티켓 철자를 확인 '
          '(있는 티켓: ${await _tickets()})');
    }
    return body.map((k, v) => MapEntry(k, (v as List).cast<String>()));
  }

  /// 서버의 티켓 폴더 이름들. 오류 메시지에만 쓴다.
  Future<String> _tickets() async {
    try {
      final r = await _send('GET', '/_mock/routes', withTicket: false);
      final names = _json(r, 'routes')
          .keys
          .where((k) => k != 'common' && !k.contains('/'))
          .toList();
      return names.isEmpty ? '없음' : names.join(', ');
    } on MockServerException {
      return '알 수 없음';
    }
  }

  /// 테스트가 기대는 endpoint 가 목 파일로 있는지 기기에서 앱을 띄우기 전에 확인한다.
  /// [expected] 는 `/_mock/routes` 와 같은 꼴: 'GET /attendance/today', 'GET /users/{id}'.
  /// 시나리오 → 티켓 → common 중 하나에 있으면 된다(서버의 찾는 순서와 같다).
  Future<void> expectRoutes(List<String> expected, {String? scenario}) async {
    final all = await routes();
    final t = _ticket!;
    final scopes = [
      if (scenario != null) '$t/_scenarios/$scenario',
      t,
      'common',
    ];
    if (scenario != null && !all.containsKey(scopes.first)) {
      throw MockServerException('시나리오 폴더가 없음: ${scopes.first}');
    }
    final absent = expected
        .where((route) => !scopes.any((s) => all[s]!.contains(route)))
        .toList();
    if (absent.isNotEmpty) {
      throw MockServerException(
          '목 파일이 없는 endpoint (${scopes.join(' → ')}): ${absent.join(', ')}');
    }
  }

  /// 앱 HTTP 클라이언트의 응답 훅에서 부른다. x-mock-file: none 이면 기록한다.
  /// 목이 없으면 서버는 200 {} 를 준다(서버를 STRICT=1 로 띄웠으면 404 오류).
  /// 둘 다 x-mock-file: none 이므로 성공 응답과 오류 응답의 훅에서 모두 부른다.
  /// [path] 에 쿼리가 붙어 있으면 떼고 기록한다. [status] 는 받은 상태 코드다.
  /// [verifyNoMissingMocks] 의 메시지가 이것으로 200 {} 와 404 오류를 가린다(빼면 200 으로 본다).
  void recordResponse({
    required String method,
    required String path,
    required String? mockFile,
    String? scenario,
    int? status,
  }) {
    if (mockFile == 'none') {
      final q = path.indexOf('?');
      _missing.add(MissingMock(method.toUpperCase(),
          q < 0 ? path : path.substring(0, q), _ticket, scenario, status));
    }
  }

  /// 빠진 목이 있으면 [MockServerException] 으로 실패시키고 기록을 비운다.
  /// [allow] 는 일부러 비워 둔 "METHOD /path".
  void verifyNoMissingMocks({Iterable<String> allow = const []}) {
    final allowed = allow.toSet();
    final bad = _missing.where((m) => !allowed.contains(m.route)).toList();
    _missing.clear();
    if (bad.isNotEmpty) {
      // 첫 줄은 받은 응답에 맞춘다. 200 {} 만 받았을 때의 문구는 웹 문서가 인용한다.
      final statuses = bad.map((m) => m.status ?? 200).toSet();
      final mixed = statuses.length > 1;
      final String head;
      if (mixed) {
        head = '목 파일이 없는 요청 ${bad.length}건 (200 {} 또는 STRICT=1 의 404 오류)';
      } else if (statuses.single == 200) {
        head = '목 파일 없이 200 {} 를 받은 요청 ${bad.length}건';
      } else if (statuses.single == 404) {
        head = '목 파일이 없어 404 오류를 받은 요청 ${bad.length}건 (서버가 STRICT=1)';
      } else {
        head = '목 파일이 없어 ${statuses.single} 을 받은 요청 ${bad.length}건';
      }
      // 이 클라이언트는 서버의 목 폴더 경로를 모른다(flutter-e2e.sh 는 e2e/mocks, 서버 저장소는 mocks).
      throw MockServerException('$head:\n'
          '  ${bad.map((m) => m._describe(withStatus: mixed)).join('\n  ')}\n'
          '목 폴더(서버의 MOCKS_DIR)의 ${_ticket ?? '<티켓>'}/ 나 common/ 에 '
          '<endpoint>.<METHOD>.json 을 추가하거나 e2eTest 의 allowMissing'
          '(verifyNoMissingMocks 는 allow)에 넣는다');
    }
  }
}
