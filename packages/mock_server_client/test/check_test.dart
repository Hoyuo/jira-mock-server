// 검사기를 임시 폴더로 돌린다. 앱 루트 모양(integration_test/, e2e/mocks/)을 흉내 낸다.
import 'dart:io';

import 'package:mock_server_client/src/check.dart';
import 'package:test/test.dart';

late Directory root;
String get tests => '${root.path}/integration_test';
String get mocks => '${root.path}/e2e/mocks';

void write(String path, Object content) {
  final f = File('${root.path}/$path')..createSync(recursive: true);
  if (content is List<int>) {
    f.writeAsBytesSync(content);
  } else {
    f.writeAsStringSync('$content');
  }
}

/// 문제없는 앱 하나.
void goodApp() {
  write('integration_test/support/mock_e2e.dart', '// 공용 코드');
  write('integration_test/att_104/clock_out_test.dart', '''
const ticket = 'ATT-104';
void main() {
  e2eTest('a', ticket: ticket, scenario: 'clocked-out', (t) async {});
  e2eTest('b', ticket: ticket, scenario: "server-error", (t) async {});
  e2eTest('c', ticket: ticket, (t) async { await mock.scenario('clocked-out'); });
}
''');
  write('integration_test/att_104/nested/more_test.dart',
      'const String ticket = "ATT-104";');
  write('integration_test/att_104/helper.dart', "const ticket = 'NOPE-1';");
  write('e2e/mocks/common/_envelope.json', '{"data": "{{body}}"}');
  write('e2e/mocks/common/auth/login.POST.json', '{}');
  write('e2e/mocks/common/users/{id}.GET.json', '{"id": "{{params.id}}"}');
  write('e2e/mocks/ATT-104/attendance/today.GET.json', '{"a": 1}');
  write('e2e/mocks/ATT-104/attendance/clock-out.post.json', '[]');
  write('e2e/mocks/ATT-104/_scenarios/clocked-out/attendance/today.GET.json',
      '{}');
  write('e2e/mocks/ATT-104/_scenarios/server-error/_envelope.json',
      '{"error": "{{body}}"}');
  write('e2e/mocks/ATT-104/_scenarios/server-error/attendance/today.GET.json',
      '{"_mock": {"status": 500}}');
  write('e2e/mocks/ATT-200/files/report.pdf', 'not json');
}

CheckResult check() => checkE2eMocks(testsDir: tests, mocksDir: mocks);

/// [root] 기준 [path] 로 시작하고 [text] 를 품은 메시지가 목록에 있다.
Matcher message(String path, String text) =>
    contains(allOf(startsWith('${root.path}/$path'), contains(text)));

void main() {
  setUp(() {
    root = Directory.systemTemp.createTempSync('check_e2e_mocks_test');
  });
  tearDown(() => root.deleteSync(recursive: true));

  test('문제없는 앱은 오류도 경고도 없다', () {
    goodApp();
    final r = check();
    expect(r.errors, isEmpty);
    expect(r.warnings, isEmpty);
    expect(r.ok, isTrue);
  });

  test('a) 테스트 폴더에 맞는 목 폴더가 없다', () {
    goodApp();
    write('integration_test/att_105/x_test.dart', "const ticket = 'ATT-105';");
    write('integration_test/Not_A_Ticket/x_test.dart', '');
    write('integration_test/att104/x_test.dart', '');
    final r = check();
    expect(r.errors, hasLength(1));
    expect(r.errors, message('integration_test/att_105', 'ATT-105 가 없음'));
  });

  test('a) 목 폴더의 대소문자가 다르면 따로 알린다', () {
    goodApp();
    write('integration_test/att_7/x_test.dart', "const ticket = 'ATT-7';");
    write('e2e/mocks/att-7/a.GET.json', '{}');
    final r = check();
    expect(r.errors, message('integration_test/att_7', '대소문자가 다름'));
    expect(r.errors, message('e2e/mocks/att-7', '대문자여야 함'));
  });

  test('b) ticket 상수가 없거나 폴더와 다르다', () {
    goodApp();
    write('integration_test/att_104/none_test.dart', 'void main() {}');
    write('integration_test/att_104/wrong_test.dart',
        "const ticket = 'ATT-105';");
    write('integration_test/att_104/lower_test.dart',
        "const ticket = 'att-104';");
    final r = check();
    expect(r.errors, hasLength(2));
    expect(
        r.errors, message('integration_test/att_104/none_test.dart', '선언이 없음'));
    expect(r.errors,
        message('integration_test/att_104/wrong_test.dart', "'ATT-105'"));
  });

  test('b) 주석 처리한 ticket 선언은 세지 않는다', () {
    goodApp();
    write('integration_test/att_104/commented_test.dart', '''
// const ticket = 'ATT-104';
/* const ticket = 'ATT-104'; */
void main() {}
''');
    write('integration_test/att_104/indented_test.dart', '''
void main() {
    const ticket = 'ATT-104';
}
''');
    final r = check();
    expect(r.errors, hasLength(1));
    expect(r.errors,
        message('integration_test/att_104/commented_test.dart', '선언이 없음'));
  });

  test('c) 테스트가 쓰는 시나리오 폴더가 없다', () {
    goodApp();
    write('integration_test/att_104/s_test.dart', '''
const ticket = 'ATT-104';
f() => e2eTest('x', scenario : 'nope', ticket: ticket);
g() => mock.scenario("gone");
h(String v) => mock.scenario('\$v');
''');
    final r = check();
    expect(r.errors, hasLength(2));
    expect(
        r.errors,
        message('integration_test/att_104/s_test.dart',
            'ATT-104/_scenarios/nope 가 없음 (있는 것: clocked-out, server-error)'));
    expect(r.errors,
        message('integration_test/att_104/s_test.dart', '_scenarios/gone'));
  });

  test('c) 규칙에 맞지 않는 시나리오 이름', () {
    goodApp();
    write('integration_test/att_104/s_test.dart',
        "const ticket = 'ATT-104'; f() => x(scenario: 'bad.name');");
    write('e2e/mocks/ATT-104/_scenarios/bad.name/a.GET.json', '{}');
    final r = check();
    expect(
        r.errors, message('integration_test/att_104/s_test.dart', '영문·숫자·-·_'));
    expect(r.warnings,
        message('e2e/mocks/ATT-104/_scenarios/bad.name', '영문·숫자·-·_'));
  });

  test('d) JSON 이 아니거나 UTF-8 이 아닌 파일. 맨 앞의 BOM 은 된다', () {
    goodApp();
    write('e2e/mocks/common/broken.GET.json', '{"a": 1,}');
    write('e2e/mocks/common/empty.GET.json', '');
    write('e2e/mocks/ATT-104/bom.GET.json',
        [0xEF, 0xBB, 0xBF, ...'{}'.codeUnits]);
    write('e2e/mocks/ATT-104/latin1.GET.json', [0x22, 0xE9, 0x22]);
    write('e2e/mocks/ATT-104/_scenarios/clocked-out/x/deep.GET.json', '{');
    final r = check();
    expect(r.errors, hasLength(4));
    expect(r.errors, message('e2e/mocks/common/broken.GET.json', 'JSON 이 아님'));
    expect(r.errors, message('e2e/mocks/common/empty.GET.json', 'JSON 이 아님'));
    expect(r.errors.where((e) => e.contains('bom.GET.json')), isEmpty);
    expect(
        r.errors, message('e2e/mocks/ATT-104/latin1.GET.json', 'UTF-8 이 아님'));
    expect(
        r.errors,
        message('e2e/mocks/ATT-104/_scenarios/clocked-out/x/deep.GET.json',
            'JSON 이 아님'));
  });

  test('e) 응답 파일 이름이 아닌 .json 과 엉뚱한 자리의 파일은 경고만', () {
    goodApp();
    write('e2e/mocks/ATT-104/data.json', '{}');
    write('e2e/mocks/ATT-104/a.OPTIONS.json', '{}');
    write('e2e/mocks/ATT-104/attendance/_envelope.json', '{}');
    write('e2e/mocks/stray.GET.json', '{}');
    write('e2e/mocks/ATT-104/notes.txt', 'ignored');
    final r = check();
    expect(r.errors, isEmpty);
    expect(r.warnings, hasLength(4));
    expect(r.warnings, message('e2e/mocks/ATT-104/data.json', '응답 파일 이름이 아님'));
    expect(
        r.warnings,
        message('e2e/mocks/ATT-104/a.OPTIONS.json',
            'GET POST PUT PATCH DELETE HEAD'));
    expect(r.warnings,
        message('e2e/mocks/ATT-104/attendance/_envelope.json', '바로 아래'));
    expect(r.warnings, message('e2e/mocks/stray.GET.json', '티켓 폴더 밖'));
  });

  test('e) 서버가 읽지 않는 _scenarios 자리의 파일은 경고', () {
    goodApp();
    write('e2e/mocks/ATT-104/_scenarios/stray.GET.json', '{}');
    write('e2e/mocks/common/_scenarios/x/y.GET.json', '{}');
    write('e2e/mocks/common/_scenarios/x/_envelope.json', '{}');
    final r = check();
    expect(r.errors, isEmpty);
    expect(r.warnings, hasLength(3));
    expect(
        r.warnings,
        message('e2e/mocks/ATT-104/_scenarios/stray.GET.json',
            '_scenarios 바로 아래 파일은 서버가 읽지 않음'));
    expect(
        r.warnings,
        message(
            'e2e/mocks/common/_scenarios/x/y.GET.json', 'common 에는 시나리오가 없어'));
    expect(
        r.warnings,
        message('e2e/mocks/common/_scenarios/x/_envelope.json',
            'common 에는 시나리오가 없어'));
  });

  test('e) 대소문자만 다른 껍데기 이름은 오류(서버가 읽지 않는다)', () {
    goodApp();
    write('e2e/mocks/ATT-104/_Envelope.json', '{"e": "{{body}}"}');
    final r = check();
    expect(r.errors, hasLength(1));
    expect(
        r.errors,
        message('e2e/mocks/ATT-104/_Envelope.json',
            '껍데기 파일 이름은 _envelope.json 이다(대소문자까지). 서버가 이 파일을 읽지 않음'));
  });

  test('d) NaN, Infinity 는 JSON 이 아니다(서버와 같은 판정)', () {
    goodApp();
    write('e2e/mocks/ATT-104/nan.GET.json', '{"a": NaN}');
    write('e2e/mocks/ATT-104/inf.GET.json', '[-Infinity]');
    final r = check();
    expect(r.errors, hasLength(2));
    expect(r.errors, message('e2e/mocks/ATT-104/nan.GET.json', 'JSON 이 아님'));
    expect(r.errors, message('e2e/mocks/ATT-104/inf.GET.json', 'JSON 이 아님'));
  });

  test('d) double 범위 밖의 실수(1e999)는 JSON 이 아니다. 아주 큰 정수는 된다(서버와 같은 판정)', () {
    goodApp();
    write('e2e/mocks/ATT-104/big.GET.json', '{"a": 1e999, "s": "1e999"}');
    write('e2e/mocks/ATT-104/neg.GET.json', '[-1.5e400]');
    write('e2e/mocks/ATT-104/int.GET.json', '[1${'0' * 400}]');
    final r = check();
    expect(
        r.errors, message('e2e/mocks/ATT-104/big.GET.json', '범위 밖의 수 1e999'));
    expect(r.errors,
        message('e2e/mocks/ATT-104/neg.GET.json', '범위 밖의 수 -1.5e400'));
    expect(r.errors.where((e) => e.contains('int.GET.json')), isEmpty);
  });

  test('d) 짝 없는 서로게이트와 너무 깊은 중첩은 JSON 이 아니다(서버와 같은 판정)', () {
    goodApp();
    write('e2e/mocks/ATT-104/sur.GET.json', r'{"a": "\ud800"}');
    write(
        'e2e/mocks/ATT-104/pair.GET.json', r'{"a": "\ud83d\ude00", "b": "[{"}');
    write('e2e/mocks/ATT-104/deep.GET.json', '${'[' * 201}${']' * 201}');
    final r = check();
    expect(r.errors, hasLength(2));
    expect(r.errors, message('e2e/mocks/ATT-104/sur.GET.json', '짝이 없는 서로게이트'));
    expect(r.errors, message('e2e/mocks/ATT-104/deep.GET.json', '중첩이 너무 깊음'));
  });

  test('e) 경고가 있는 파일도 JSON 검사는 한다', () {
    goodApp();
    write('e2e/mocks/ATT-104/data.json', 'nope');
    final r = check();
    expect(r.errors, message('e2e/mocks/ATT-104/data.json', 'JSON 이 아님'));
  });

  test('f) mocks 바로 아래 폴더는 common 이나 대문자 티켓', () {
    goodApp();
    Directory('$mocks/shared').createSync();
    Directory('$mocks/Att-9').createSync();
    Directory('$mocks/.git').createSync();
    final r = check();
    expect(r.errors, hasLength(2));
    expect(r.errors, message('e2e/mocks/shared', '티켓 폴더 이름이 아님'));
    expect(r.errors, message('e2e/mocks/Att-9', 'ATT-9'));
  });

  test('폴더가 없으면 오류: 경로 오타가 ok 로 끝나지 않게', () {
    final r = check();
    expect(r.errors, message('e2e/mocks', '목 폴더가 없음'));
    expect(r.errors, message('integration_test', '테스트 폴더가 없음'));
  });

  group('runCheck', () {
    int run(List<String> args, StringBuffer out, StringBuffer err) =>
        runCheck(args, out: out, err: err);

    test('통과하면 ok 와 경고를 stdout 에, 종료 코드 0', () {
      goodApp();
      write('e2e/mocks/ATT-104/data.json', '{}');
      final out = StringBuffer(), err = StringBuffer();
      expect(run(['--tests', tests, '--mocks=$mocks'], out, err), 0);
      expect(out.toString(), contains('경고: $mocks/ATT-104/data.json'));
      expect(out.toString().trim().split('\n').last, 'ok');
      expect(err.toString(), isEmpty);
    });

    test('실패하면 오류를 stderr 에, 종료 코드 1', () {
      goodApp();
      write('e2e/mocks/common/broken.GET.json', '{');
      final out = StringBuffer(), err = StringBuffer();
      expect(run(['--tests=$tests', '--mocks', mocks], out, err), 1);
      expect(err.toString(), contains('오류: $mocks/common/broken.GET.json'));
      expect(err.toString(), contains('오류 1건'));
      expect(out.toString(), isNot(contains('ok')));
    });

    // Directory.current 는 프로세스 전체에 걸리므로 바꾸지 않고 bin 을 따로 띄운다.
    test('bin: 기본 폴더는 현재 폴더 기준 integration_test 와 e2e/mocks', () async {
      final pkg = Directory.current.path;
      Future<ProcessResult> bin() => Process.run(
            Platform.resolvedExecutable,
            [
              '--packages=$pkg/.dart_tool/package_config.json',
              '$pkg/bin/check_e2e_mocks.dart',
            ],
            workingDirectory: root.path,
          );
      var r = await bin();
      expect(r.exitCode, 1);
      expect(r.stderr, contains('오류: e2e/mocks: 목 폴더가 없음'));
      expect(r.stderr, contains('오류: integration_test: 테스트 폴더가 없음'));

      goodApp();
      r = await bin();
      expect(r.exitCode, 0, reason: '${r.stderr}');
      expect('${r.stdout}'.trim(), 'ok');
    });

    test('--help 는 사용법과 0', () {
      for (final h in ['--help', '-h']) {
        final out = StringBuffer(), err = StringBuffer();
        expect(run([h], out, err), 0);
        expect(out.toString(), contains('check_e2e_mocks'));
        expect(out.toString(), contains('--mocks'));
      }
    });

    test('모르는 인자나 값 없는 플래그는 64', () {
      for (final args in [
        ['--nope'],
        ['extra'],
        ['--tests'],
        ['--mocks='],
      ]) {
        final out = StringBuffer(), err = StringBuffer();
        expect(run(args, out, err), 64, reason: '$args');
        expect(err.toString(), contains('사용:'), reason: '$args');
      }
    });
  });
}
