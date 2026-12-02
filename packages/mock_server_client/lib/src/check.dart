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
  - <mocks> 아래 모든 *.json 이 BOM 없는 UTF-8 JSON 이다
  - 응답 파일 이름이 <endpoint>.<METHOD>.json 이다 (METHOD: GET POST PUT PATCH DELETE HEAD)
    아니면 경고만 한다(_mock.file 로 보내는 파일일 수 있다)
  - 서버가 읽지 않는 자리(_scenarios 바로 아래 파일, common/_scenarios/)의 파일은 경고
  - <mocks> 바로 아래 폴더는 common 이나 대문자 티켓(ATT-104)이다

오류가 없으면 ok 를 찍고 0, 있으면 stderr 에 오류를 찍고 1 로 끝난다.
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
    _checkJson(r, f);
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
    if (name == _envelopeFile) {
      final scopeRoot = dirs.length == 1 ||
          (dirs.length == 3 && dirs[0] != _common && dirs[1] == _scenariosDir);
      if (!scopeRoot) {
        r.warnings.add('${f.path}: _envelope.json 은 티켓·common·시나리오 폴더 '
            '바로 아래에서만 읽는다');
      }
      continue;
    }
    final m = serverRouteFilePattern.firstMatch(name);
    if (m == null || !serverMethods.contains(m[2]!.toUpperCase())) {
      r.warnings.add('${f.path}: 응답 파일 이름이 아님 '
          '(<endpoint>.<METHOD>.json, METHOD: ${serverMethods.join(' ')}). '
          '_mock.file 로 보내는 파일이면 괜찮다');
    }
  }
}

void _checkJson(CheckResult r, File f) {
  final List<int> bytes;
  try {
    bytes = f.readAsBytesSync();
  } on FileSystemException catch (e) {
    r.errors.add('${f.path}: 읽을 수 없음 (${e.message})');
    return;
  }
  if (bytes.length >= 3 &&
      bytes[0] == 0xEF &&
      bytes[1] == 0xBB &&
      bytes[2] == 0xBF) {
    r.errors.add('${f.path}: 맨 앞에 UTF-8 BOM 이 있음 (서버가 JSON 으로 읽지 못함). '
        'BOM 없는 UTF-8 로 저장');
    return;
  }
  final String text;
  try {
    text = utf8.decode(bytes);
  } on FormatException {
    r.errors.add('${f.path}: UTF-8 이 아님');
    return;
  }
  try {
    jsonDecode(text);
  } on FormatException catch (e) {
    r.errors.add('${f.path}: JSON 이 아님 (${e.message}'
        '${e.offset == null ? '' : ', 위치 ${e.offset}'})');
  }
}
