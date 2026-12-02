// 서버 규칙을 Dart 에 옮겨 적은 값들이 server.py 와 같은지 본다.
// server.py 가 바뀌어 여기가 깨지면 check.dart 와 mock_server_client.dart 도 같이 고친다.
import 'dart:io';

import 'package:mock_server_client/mock_server_client.dart';
import 'package:mock_server_client/src/check.dart';
import 'package:test/test.dart';

void main() {
  final src = File('${Directory.current.path}/../../server.py');

  String constant(String name) {
    final m = RegExp('^$name\\s*=\\s*(.+)\$', multiLine: true)
        .firstMatch(src.readAsStringSync());
    if (m == null) fail('server.py 에 $name 이 없음');
    return m[1]!.trim();
  }

  /// `re.compile(r"...")` 의 패턴 문자열.
  String pattern(String name) {
    final m = RegExp(r'^re\.compile\(r"(.*?)"').firstMatch(constant(name));
    if (m == null) fail('$name 이 re.compile(r"...") 꼴이 아님');
    return m[1]!;
  }

  test('server.py 가 있다', () {
    expect(src.existsSync(), isTrue, reason: src.path);
  });

  test('METHODS', () {
    final methods = RegExp(r'"([A-Z]+)"')
        .allMatches(constant('METHODS'))
        .map((m) => m[1])
        .toList();
    expect(methods, serverMethods);
  });

  test('TICKET_RE', () {
    expect(serverTicketPattern.pattern, pattern('TICKET_RE'));
    expect(ticketPattern.pattern, pattern('TICKET_RE'));
  });

  test('SCENARIO_RE', () {
    expect(serverScenarioPattern.pattern, pattern('SCENARIO_RE'));
  });

  test('ROUTE_FILE_RE 와 대소문자 무시', () {
    expect(serverRouteFilePattern.pattern, pattern('ROUTE_FILE_RE'));
    expect(constant('ROUTE_FILE_RE'), contains('re.IGNORECASE'));
    expect(serverRouteFilePattern.isCaseSensitive, isFalse);
  });
}
