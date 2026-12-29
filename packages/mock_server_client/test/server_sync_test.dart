// 서버 규칙을 Dart 에 옮겨 적은 값들이 server.py 와 같은지 본다.
// server.py 가 바뀌어 여기가 깨지면 check.dart 와 mock_server_client.dart 도 같이 고친다.
import 'dart:convert';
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

  /// `NAME = (...)` 튜플의 문자열들. 줄 끝 주석은 뺀다.
  List<String> names(String name) => RegExp(r'"([a-z]+)"')
      .allMatches(constant(name).split('#').first)
      .map((m) => m[1]!)
      .toList();

  test('PH_ANY, PH_ROOTS, FILTERS (플레이스홀더 필터 검사)', () {
    expect(serverPlaceholderPattern.pattern, pattern('PH_ANY'));
    expect(serverPlaceholderRoots, names('PH_ROOTS'));
    expect(serverFilters, names('FILTERS'));
  });

  test('MAX_JSON_DEPTH', () {
    expect(constant('MAX_JSON_DEPTH').split('#').first.trim(),
        '$serverMaxJsonDepth');
  });

  // 폴더 자리 규칙, JSON 검사, 플레이스홀더 필터는 server.py --check 와 같은 판정이어야 한다.
  // 그 밖의 응답 파일 내용은 서버만 보므로 여기 목은 필터 말고는 내용이 올바르다.
  test('폴더 자리 규칙과 JSON 검사, 필터 검사가 server.py --check 와 같다', () {
    final root = Directory.systemTemp.createTempSync('check_parity');
    addTearDown(() => root.deleteSync(recursive: true));
    final mocks = '${root.path}/mocks';
    void write(String rel, List<int> bytes) => File('$mocks/$rel')
      ..createSync(recursive: true)
      ..writeAsBytesSync(bytes);
    void text(String rel, String s) => write(rel, utf8.encode(s));
    Directory('${root.path}/tests').createSync();
    text('common/a.GET.json', '{}');
    text('common/_envelope.json', '{"data": "{{body}}"}');
    text('common/_scenarios/x/y.GET.json', '{}');
    text('ATT-1/_scenarios/stray.GET.json', '{}');
    text('ATT-1/_scenarios/ok/_envelope.json', '{"e": "{{body}}"}');
    text('ATT-1/_scenarios/bad.name/z.GET.json', '{}');
    text('ATT-1/sub/_envelope.json', '{"e": "{{body}}"}');
    text('ATT-1/data.json', '{}');
    text('ATT-1/a.OPTIONS.json', '{}');
    text('ATT-1/x.HEAD.JSON', '{}');
    write('ATT-1/bom.GET.json', [0xEF, 0xBB, 0xBF, ...utf8.encode('{}')]);
    text('ATT-1/broken.GET.json', '{"a": 1,}');
    write('ATT-1/latin1.GET.json', [0x22, 0xE9, 0x22]);
    text('att-2/x.GET.json', '{}');
    text('fixtures/x.GET.json', '{}');
    text('stray.GET.json', '{}');
    text('.hidden/h.GET.json', '{');
    // 플레이스홀더 필터: 서버가 읽는 자리(응답 파일, 스코프 바로 아래 껍데기)만 본다
    text('common/f.GET.json',
        '{"a": "{{query.a|default:1|int}}", "b": "{{user.name|upper}}"}');
    text('ATT-1/filter.GET.json', '{"x": ["{{params.id|integer}}"]}');
    text('ATT-1/hdr.GET.json',
        '{"_mock": {"headers": {"x": "{{query.a|int:1}}"}}, "body": 1}');
    text('ATT-3/_envelope.json',
        '{"e": "{{body}}", "c": "{{status.code|default}}"}');
    text('ATT-1/_scenarios/stray2.GET.json', '"{{query.a|nope}}"');
    text('ATT-1/data2.json', '"{{query.a|nope}}"');
    // 대소문자만 다른 껍데기 이름, JSON 표준이 아닌 NaN·Infinity
    text('ATT-1/_Envelope.json', '{"e": "{{body}}"}');
    text('ATT-1/nan.GET.json', '{"a": NaN}');
    text('ATT-1/_scenarios/ok/inf.GET.json', '[Infinity]');
    // double 범위 밖의 실수는 오류, 아주 큰 정수는 된다(Dart 는 둘 다 Infinity 로 읽는다)
    text('ATT-1/big.GET.json', '{"a": 1e999}');
    text('ATT-1/huge.GET.json', '[1${'0' * 400}]');

    // 짝 없는 서로게이트(값, 키)와 너무 깊은 중첩은 오류, 짝이 맞는 것과 상한까지의 중첩은 된다
    String nested(int n) => '${'[' * n}${']' * n}';
    text('ATT-1/sur.GET.json', r'{"a": "\ud800"}');
    text('ATT-1/surkey.GET.json', r'{"\udc00\ud800": 1}');
    text('ATT-1/pair.GET.json', r'{"a": "\ud83d\ude00 \\ud800"}');
    text('ATT-1/deep.GET.json', nested(serverMaxJsonDepth));
    text('ATT-1/over.GET.json', nested(serverMaxJsonDepth + 1));
    text('ATT-1/huge_depth.GET.json', nested(200000));

    // 같은 키가 두 번이면 앞의 값은 버린다. 긴 문자열도 읽는다. BOM 은 하나만 된다
    text(
        'ATT-1/dup.GET.json',
        r'{"a": "\ud800", "a": 1, "b": '
            '${nested(serverMaxJsonDepth + 1)}, "b": 1}');
    text('ATT-1/long.GET.json', '{"a": "${'x' * 5000000}"}');
    write('ATT-1/bom2.GET.json',
        [0xEF, 0xBB, 0xBF, 0xEF, 0xBB, 0xBF, ...utf8.encode('{}')]);
    text('ATT-1/esc.GET.json', r'{"a": "\\", "b": "\" 1e999", "c": -1e999}');

    // "오류: <경로>: …" 의 (오류/경고, mocks 기준 경로)
    Set<String> keys(Iterable<String> lines, String prefix) => {
          for (final l in lines)
            if (RegExp(r'^(오류|경고): (.+?)(?:: | \()').firstMatch(l)
                case final m?)
              '${m[1]} ${m[2]!.replaceFirst(prefix, '')}'
        };
    final r = checkE2eMocks(testsDir: '${root.path}/tests', mocksDir: mocks);
    final dart = keys([
      ...r.errors.map((e) => '오류: $e'),
      ...r.warnings.map((w) => '경고: $w'),
    ], '$mocks/');
    final py = Process.runSync(Platform.environment['PYTHON'] ?? 'python3',
        [src.path, '--check', mocks],
        stdoutEncoding: utf8);
    expect(py.exitCode, 1, reason: '${py.stdout}${py.stderr}');
    final server = keys(const LineSplitter().convert(py.stdout as String), '');
    expect(server, dart);
    expect(dart, hasLength(27));
  });
}
