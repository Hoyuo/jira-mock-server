/// 기기 없이 도는 E2E 목 폴더 검사기. `bin/check_e2e_mocks.dart` 가 부른다.
///
/// dart:io 를 쓰므로 lib/mock_server_client.dart 에서 export 하지 않는다
/// (그 라이브러리는 웹에서도 돌아야 한다).
library;

import 'dart:convert';
import 'dart:io';

/// 서버 `METHODS` 와 같은 목록. 응답 파일 이름의 METHOD 자리에 올 수 있는 값.
const List<String> serverMethods = [
  'GET',
  'POST',
  'PUT',
  'PATCH',
  'DELETE',
  'HEAD',
];

/// 서버 `TICKET_RE` 와 같다.
final RegExp serverTicketPattern = RegExp(r'^[A-Za-z][A-Za-z0-9]*-[0-9]+$');

/// 서버 `SCENARIO_RE` 와 같다. 이 규칙에 맞지 않는 시나리오 폴더는 서버가 보지 않는다.
final RegExp serverScenarioPattern = RegExp(r'^[A-Za-z0-9][A-Za-z0-9_-]*$');

/// 서버 `ROUTE_FILE_RE` 와 같다. 서버처럼 METHOD 의 대소문자는 가리지 않는다.
final RegExp serverRouteFilePattern =
    RegExp(r'^(.+)\.([A-Za-z]+)\.json$', caseSensitive: false);

/// 서버 `PH_ANY` 와 같다. 플레이스홀더 `{{뿌리.경로|필터|…}}`.
/// 1: 뿌리, 2: 점 경로, 3: `|` 로 시작하는 필터들(없으면 빈 문자열).
final RegExp serverPlaceholderPattern =
    RegExp(r'\{\{\s*([a-z]+)\.([^}|\s]+)\s*((?:\|[^|}]*)*)\}\}');

/// 서버 `PH_ROOTS` 와 같다. 다른 뿌리의 `{{…}}` 는 서버가 치환하지 않으므로 보지 않는다.
const List<String> serverPlaceholderRoots = [
  'params',
  'query',
  'headers',
  'body',
  'status',
];

/// 서버 `FILTERS` 와 같다. `default` 만 `default:<값>` 꼴로 값을 붙인다.
const List<String> serverFilters = [
  'int',
  'number',
  'bool',
  'string',
  'default',
];

/// 서버 `MAX_JSON_DEPTH` 와 같다. 배열과 객체를 이보다 깊게 겹친 파일은 오류다.
const int serverMaxJsonDepth = 200;

/// 티켓 하나의 테스트 폴더 이름: att_104 → ATT-104.
final RegExp testDirPattern = RegExp(r'^([a-z][a-z0-9]*)_([0-9]+)$');

/// 줄 맨 앞(들여쓰기 허용)의 선언만 센다. `// const ticket = ...` 처럼 주석 처리한 줄은 세지 않는다.
final RegExp _ticketDecl = RegExp(
    r'''^[ \t]*const\s+(?:String\s+)?ticket\s*=\s*(['"])(.*?)\1''',
    multiLine: true);
final RegExp _scenarioArg = RegExp(r'''\bscenario\s*:\s*(['"])(.*?)\1''');
final RegExp _scenarioCall =
    RegExp(r'''\.scenario\s*\(\s*(['"])(.*?)\1\s*\)''');

const String _envelopeFile = '_envelope.json';
const String _scenariosDir = '_scenarios';
const String _common = 'common';

const String usage = '''
E2E 테스트 폴더와 목 폴더가 서로 맞는지 기기 없이 검사한다.

사용: dart run mock_server_client:check_e2e_mocks [--tests <폴더>] [--mocks <폴더>]

  --tests <폴더>  티켓별 테스트 폴더(att_104/ 등)가 있는 곳. 기본 integration_test
  --mocks <폴더>  서버의 MOCKS_DIR 로 쓰는 목 폴더. 기본 e2e/mocks
  -h, --help      이 도움말

검사:
  - <tests>/att_104/ 마다 <mocks>/ATT-104/ 가 있다
    (<tests> 바로 아래 파일과 support/ 처럼 티켓 꼴이 아닌 폴더는 보지 않는다)
  - 그 안의 *_test.dart 마다 줄 맨 앞에 const ticket = 'ATT-104' 가 있다
  - 테스트의 scenario: '이름' 과 .scenario('이름') 마다 <mocks>/ATT-104/_scenarios/이름/ 이 있다
  - <mocks> 아래 모든 *.json 이 UTF-8 JSON 이다(맨 앞의 BOM 은 된다. NaN, Infinity, 1e999 처럼 double 범위 밖의 실수,
    짝이 없는 서로게이트(\\ud800), 200겹을 넘는 중첩은 안 된다)
  - 응답 파일 이름이 <endpoint>.<METHOD>.json 이다 (METHOD: GET POST PUT PATCH DELETE HEAD)
    아니면 경고만 한다(_mock.file 로 보내는 파일일 수 있다)
  - 서버가 읽지 않는 자리(_scenarios 바로 아래 파일, common/_scenarios/)의 파일은 경고
  - 껍데기 이름은 대소문자까지 _envelope.json 이다(_Envelope.json 은 오류)
  - <mocks> 바로 아래 폴더는 common 이나 대문자 티켓(ATT-104)이다
  - 응답 파일과 껍데기의 문자열 값에 든 플레이스홀더의 필터({{query.page|default:1|int}})가
    int, number, bool, string, default:<값> 가운데 하나다(서버와 같은 규칙)

오류가 없으면 ok 를 찍고 0, 있으면 stderr 에 오류를 찍고 1 로 끝난다.

그 밖의 응답 파일 내용(_mock 값, _cases·_sequence 형식, when 의 키, 껍데기의 본문 자리)은
보지 않는다. 그것은 서버의 검사로 본다: python3 <이 저장소>/server.py --check <mocks>
''';

/// 검사 결과. 오류는 실패, 경고는 알림만.
class CheckResult {
  final List<String> errors = [];
  final List<String> warnings = [];
  bool get ok => errors.isEmpty;
}

/// 명령줄 진입점. 종료 코드를 돌려준다: 0 통과, 1 검사 실패, 64 인자 오류.
int runCheck(List<String> args, {StringSink? out, StringSink? err}) {
  final o = out ?? stdout;
  final e = err ?? stderr;
  var tests = 'integration_test';
  var mocks = 'e2e/mocks';
  for (var i = 0; i < args.length; i++) {
    final a = args[i];
    if (a == '-h' || a == '--help') {
      o.write(usage);
      return 0;
    }
    String? value;
    String? flag;
    for (final f in const ['--tests', '--mocks']) {
      if (a == f) {
        flag = f;
        if (i + 1 >= args.length) {
          e.writeln('$f 다음에 폴더가 필요함\n');
          e.write(usage);
          return 64;
        }
        value = args[++i];
      } else if (a.startsWith('$f=')) {
        flag = f;
        value = a.substring(f.length + 1);
      }
    }
    if (flag == null || value == null || value.isEmpty) {
      e.writeln('알 수 없는 인자: $a\n');
      e.write(usage);
      return 64;
    }
    if (flag == '--tests') {
      tests = value;
    } else {
      mocks = value;
    }
  }

  final result = checkE2eMocks(testsDir: tests, mocksDir: mocks);
  for (final w in result.warnings) {
    o.writeln('경고: $w');
  }
  if (result.ok) {
    o.writeln('ok');
    return 0;
  }
  for (final x in result.errors) {
    e.writeln('오류: $x');
  }
  e.writeln('오류 ${result.errors.length}건');
  return 1;
}

/// [testsDir] 와 [mocksDir] 를 검사한다. 메시지는 모두 문제의 파일이나 폴더 경로로 시작한다.
CheckResult checkE2eMocks({
  required String testsDir,
  required String mocksDir,
}) {
  final r = CheckResult();
  final mocksOk = Directory(mocksDir).existsSync();
  if (!mocksOk) {
    r.errors.add('$mocksDir: 목 폴더가 없음 (--mocks 로 지정)');
  }
  if (!Directory(testsDir).existsSync()) {
    r.errors.add('$testsDir: 테스트 폴더가 없음 (--tests 로 지정)');
  } else {
    _checkTests(r, testsDir, mocksDir, mocksOk);
  }
  if (mocksOk) _checkMocks(r, mocksDir);
  return r;
}

String _name(FileSystemEntity e) =>
    e.uri.pathSegments.lastWhere((s) => s.isNotEmpty);

String _join(String dir, String name) =>
    dir.endsWith('/') || dir.endsWith(Platform.pathSeparator)
        ? '$dir$name'
        : '$dir/$name';

/// [dir] 바로 아래의 폴더 이름들. 대소문자까지 정확히 비교하려고 실제 이름을 읽는다.
Set<String> _dirNames(String dir) {
  final d = Directory(dir);
  if (!d.existsSync()) return {};
  return d.listSync().whereType<Directory>().map(_name).toSet();
}

List<T> _sorted<T extends FileSystemEntity>(Iterable<T> items) =>
    items.toList()..sort((a, b) => a.path.compareTo(b.path));

void _checkTests(
    CheckResult r, String testsDir, String mocksDir, bool mocksOk) {
  final tickets = mocksOk ? _dirNames(mocksDir) : <String>{};
  for (final dir
      in _sorted(Directory(testsDir).listSync().whereType<Directory>())) {
    final m = testDirPattern.firstMatch(_name(dir));
    if (m == null) continue; // support/ 등
    final ticket = '${m[1]!.toUpperCase()}-${m[2]}';
    final ticketDir = _join(mocksDir, ticket);
    final hasMocks = tickets.contains(ticket);
    if (mocksOk && !hasMocks) {
      final other = tickets.where((t) => t.toUpperCase() == ticket);
      r.errors.add(other.isEmpty
          ? '${dir.path}: 목 폴더 $ticketDir 가 없음'
          : '${dir.path}: 목 폴더 이름의 대소문자가 다름: '
              '${_join(mocksDir, other.first)} → $ticket');
    }
    final scenarios = hasMocks
        ? _dirNames(_join(ticketDir, _scenariosDir))
        : const <String>{};

    final files = _sorted(dir
        .listSync(recursive: true)
        .whereType<File>()
        .where((f) => _name(f).endsWith('_test.dart')));
    for (final f in files) {
      final String src;
      try {
        src = f.readAsStringSync();
      } on FileSystemException catch (e) {
        r.errors.add('${f.path}: 읽을 수 없음 (${e.message})');
        continue;
      } on FormatException {
        r.errors.add('${f.path}: UTF-8 이 아님');
        continue;
      }
      final declared = _ticketDecl.allMatches(src).map((m) => m[2]!).toList();
      if (declared.isEmpty) {
        r.errors.add("${f.path}: const ticket = '$ticket' 선언이 없음");
      }
      for (final d in declared.toSet()) {
        if (d.toUpperCase() != ticket) {
          r.errors.add("${f.path}: const ticket = '$d' 가 폴더 ${_name(dir)} 와 "
              "맞지 않음 ('$ticket' 이어야 함)");
        }
      }
      if (!hasMocks) continue; // 폴더가 없다는 오류를 이미 냈다
      final names = {
        ..._scenarioArg.allMatches(src).map((m) => m[2]!),
        ..._scenarioCall.allMatches(src).map((m) => m[2]!),
      }.where((s) => !s.contains(r'$')).toList()
        ..sort();
      for (final s in names) {
        if (!scenarios.contains(s)) {
          r.errors.add('${f.path}: 시나리오 폴더 '
              '${_join(_join(ticketDir, _scenariosDir), s)} 가 없음'
              '${scenarios.isEmpty ? '' : ' (있는 것: ${(scenarios.toList()..sort()).join(', ')})'}');
        } else if (!serverScenarioPattern.hasMatch(s)) {
          r.errors.add('${f.path}: 시나리오 이름 "$s" 는 영문·숫자·-·_ 만 쓸 수 있음 '
              '(서버가 이 폴더를 보지 않음)');
        }
      }
    }
  }
}

void _checkMocks(CheckResult r, String mocksDir) {
  final root = Directory(mocksDir);
  for (final d in _sorted(root.listSync().whereType<Directory>())) {
    final name = _name(d);
    if (name == _common || name.startsWith('.')) continue;
    if (!serverTicketPattern.hasMatch(name)) {
      r.errors.add('${d.path}: 티켓 폴더 이름이 아님 (예: ATT-104, 공통은 common)');
    } else if (name != name.toUpperCase()) {
      r.errors.add('${d.path}: 티켓 폴더는 대문자여야 함 → ${name.toUpperCase()} '
          '(서버는 티켓을 대문자로 바꿔 찾는다)');
    }
    final scenarios = Directory(_join(d.path, _scenariosDir));
    if (!scenarios.existsSync()) continue;
    for (final s in _sorted(scenarios.listSync().whereType<Directory>())) {
      if (!serverScenarioPattern.hasMatch(_name(s))) {
        r.warnings.add('${s.path}: 시나리오 이름은 영문·숫자·-·_ 만 쓸 수 있음 '
            '(서버가 이 폴더를 보지 않음)');
      }
    }
  }

  for (final f in _sorted(root
      .listSync(recursive: true)
      .whereType<File>()
      .where((f) => _name(f).toLowerCase().endsWith('.json')))) {
    final (parsed, value) = _checkJson(r, f);
    // mocks 기준 상대 경로: [티켓, 파일], [티켓, _scenarios, 이름, ..., 파일] 등.
    // listSync 가 돌려주는 경로는 root.path 로 시작한다.
    final rel = f.path
        .substring(root.path.length)
        .split(RegExp(r'[/\\]'))
        .where((s) => s.isNotEmpty)
        .toList();
    final dirs = rel.sublist(0, rel.length - 1);
    final name = rel.last;
    if (dirs.isEmpty) {
      r.warnings.add('${f.path}: 티켓 폴더 밖이라 서버가 읽지 않음 '
          '(mocks/<티켓>/ 이나 mocks/common/ 에 둔다)');
      continue;
    }
    // 서버는 스코프 바로 아래의 _scenarios 를 경로로 보지 않고, common 에는 시나리오가 없다.
    if (dirs.length >= 2 && dirs[1] == _scenariosDir) {
      if (dirs[0] == _common) {
        r.warnings.add('${f.path}: common 에는 시나리오가 없어 서버가 읽지 않음 '
            '(시나리오는 mocks/<티켓>/_scenarios/<이름>/ 에 둔다)');
        continue;
      }
      if (dirs.length == 2) {
        r.warnings.add('${f.path}: _scenarios 바로 아래 파일은 서버가 읽지 않음 '
            '(_scenarios/<이름>/ 안에 둔다)');
        continue;
      }
    }
    // 서버는 껍데기 이름을 대소문자까지 비교한다. _Envelope.json 은 어느 OS 에서도 읽지 않는다.
    if (name != _envelopeFile && name.toLowerCase() == _envelopeFile) {
      r.errors.add('${f.path}: 껍데기 파일 이름은 $_envelopeFile 이다(대소문자까지). '
          '서버가 이 파일을 읽지 않음');
      continue;
    }
    if (name == _envelopeFile) {
      final scopeRoot = dirs.length == 1 ||
          (dirs.length == 3 && dirs[0] != _common && dirs[1] == _scenariosDir);
      if (!scopeRoot) {
        r.warnings.add('${f.path}: _envelope.json 은 티켓·common·시나리오 폴더 '
            '바로 아래에서만 읽는다');
      } else if (parsed) {
        _checkPlaceholders(r, f.path, value, '');
      }
      continue;
    }
    final m = serverRouteFilePattern.firstMatch(name);
    if (m == null || !serverMethods.contains(m[2]!.toUpperCase())) {
      r.warnings.add('${f.path}: 응답 파일 이름이 아님 '
          '(<endpoint>.<METHOD>.json, METHOD: ${serverMethods.join(' ')}). '
          '_mock.file 로 보내는 파일이면 괜찮다');
    } else if (parsed) {
      _checkPlaceholders(r, f.path, value, '');
    }
  }
}

/// 서버 `_show` 와 같다: JSON 표기로, 60자가 넘으면 57자 뒤에 … 를 붙인다.
String _show(Object? v) {
  final text = jsonEncode(v);
  return text.length <= 60 ? text : '${text.substring(0, 57)}…';
}

/// 서버 `validate_placeholders` 와 같은 규칙. [value] 안의 모든 문자열 값(키는 빼고)에서
/// [serverPlaceholderRoots] 뿌리의 플레이스홀더를 찾아 필터를 본다. [where] 는 서버와 같은 자리 표기
/// (`_cases[0].body.a`).
void _checkPlaceholders(
    CheckResult r, String path, Object? value, String where) {
  if (value is String) {
    for (final m in serverPlaceholderPattern.allMatches(value)) {
      if (!serverPlaceholderRoots.contains(m[1])) continue;
      for (final f in m[3]!.split('|').skip(1).map((s) => s.trim())) {
        final colon = f.indexOf(':');
        final name = colon < 0 ? f : f.substring(0, colon);
        final String problem;
        if (!serverFilters.contains(name)) {
          problem = '모르는 필터 ${_show(f)} '
              '(쓸 수 있는 필터: int, number, bool, string, default:<값>)';
        } else if (name == 'default' && colon < 0) {
          problem = 'default 는 "default:<값>" 꼴로 쓴다';
        } else if (name != 'default' && colon >= 0) {
          problem = '$name 필터에는 값을 붙이지 않는다: ${_show(f)}';
        } else {
          continue;
        }
        r.errors.add('$path: ${where.isEmpty ? '' : '$where: '}'
            '플레이스홀더 ${_show(m[0])}: $problem');
      }
    }
  } else if (value is List) {
    for (var i = 0; i < value.length; i++) {
      _checkPlaceholders(r, path, value[i], '$where[$i]');
    }
  } else if (value is Map) {
    for (final e in value.entries) {
      _checkPlaceholders(
          r, path, e.value, where.isEmpty ? '${e.key}' : '$where.${e.key}');
    }
  }
}

/// JSON 으로 읽히면 (true, 값), 아니면 오류를 더하고 (false, null).
(bool, Object?) _checkJson(CheckResult r, File f) {
  final List<int> bytes;
  try {
    bytes = f.readAsBytesSync();
  } on FileSystemException catch (e) {
    r.errors.add('${f.path}: 읽을 수 없음 (${e.message})');
    return (false, null);
  }
  // 맨 앞의 UTF-8 BOM 은 서버도 읽는다(read_json 의 utf-8-sig). utf8.decode 가 하나를 떼므로 따로 떼지 않는다.
  final String text;
  try {
    text = utf8.decode(bytes);
  } on FormatException {
    r.errors.add('${f.path}: UTF-8 이 아님');
    return (false, null);
  }
  final Object? value;
  try {
    value = jsonDecode(text);
  } on FormatException catch (e) {
    r.errors.add('${f.path}: JSON 이 아님 (${e.message}'
        '${e.offset == null ? '' : ', 위치 ${e.offset}'})');
    return (false, null);
  }
  final problem = _outOfRange(text) ?? _valueProblem(value);
  if (problem != null) {
    r.errors.add('${f.path}: JSON 이 아님 ($problem)');
    return (false, null);
  }
  return (true, value);
}

/// 서버(read_json 의 _finite_float)는 double 범위 밖의 실수(1e999)를 JSON 이 아니라고 본다. 소수점이나 지수가 없는
/// 아주 큰 정수는 된다. jsonDecode 는 둘 다 Infinity 로 읽으므로 값이 아니라 글의 수 토큰으로 가른다.
/// 문자열은 손으로 건너뛴다. 정규식으로 읽으면 수백만 자인 문자열에서 Stack Overflow 가 난다.
/// [text] 는 이미 jsonDecode 가 받은 글이어야 한다.
String? _outOfRange(String text) {
  const quote = 0x22, backslash = 0x5C, minus = 0x2D, zero = 0x30, nine = 0x39;
  var i = 0;
  while (i < text.length) {
    final c = text.codeUnitAt(i);
    if (c == quote) {
      i++;
      while (text.codeUnitAt(i) != quote) {
        i += text.codeUnitAt(i) == backslash ? 2 : 1;
      }
      i++;
    } else if (c == minus || (c >= zero && c <= nine)) {
      final t = _jsonNumber.matchAsPrefix(text, i)![0]!;
      i += t.length;
      if (t.contains(_fraction) && !double.parse(t).isFinite) {
        final shown = t.length > 40 ? t.substring(0, 40) : t;
        return '범위 밖의 수 $shown. double 로 나타낼 수 없다. 문자열로 쓴다';
      }
    } else {
      i++;
    }
  }
  return null;
}

/// 중첩의 깊이(서버 _parse_json)와 짝 없는 서로게이트(서버 read_json). 서버처럼 읽은 값을 본다.
/// 글을 보면 같은 키가 두 번일 때 버려지는 앞의 값까지 보게 된다.
String? _valueProblem(Object? value) {
  var lone = false;
  var depth = 0;
  var level = [value];
  while (level.isNotEmpty) {
    final next = <Object?>[];
    var nested = false;
    for (final v in level) {
      if (v is String) {
        lone = lone || _loneSurrogate.hasMatch(v);
      } else if (v is List) {
        nested = true;
        next.addAll(v);
      } else if (v is Map) {
        nested = true;
        next
          ..addAll(v.keys)
          ..addAll(v.values);
      }
    }
    if (nested && ++depth > serverMaxJsonDepth) {
      return '중첩이 너무 깊음. 배열과 객체를 $serverMaxJsonDepth겹까지 쓸 수 있다';
    }
    level = next;
  }
  return lone ? '짝이 없는 서로게이트가 있음. UTF-8 로 쓸 수 없다. 이모지는 글자 그대로 쓴다' : null;
}

/// 짝이 없는 서로게이트. unicode 정규식은 짝이 맞는 것을 한 글자로 보므로 걸리지 않는다.
final RegExp _loneSurrogate = RegExp(r'[\uD800-\uDFFF]', unicode: true);

final RegExp _jsonNumber = RegExp(r'-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?');
final RegExp _fraction = RegExp('[.eE]');
