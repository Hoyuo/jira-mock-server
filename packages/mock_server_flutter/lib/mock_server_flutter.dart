/// jira-mock-server 를 Flutter integration_test 에서 쓰는 접착 코드.
///
/// 앱 저장소는 이 패키지를 고치지 않고 dev_dependencies 에 path 로 넣는다.
/// 앱마다 다른 것은 앱을 띄우는 함수(pumpApp) 하나뿐이고, 그것은 앱 쪽 테스트 코드에 둔다.
///
/// ```dart
/// // integration_test/support/app.dart (앱 저장소)
/// import 'package:flutter_test/flutter_test.dart';
/// import 'package:mock_server_flutter/mock_server_flutter.dart';
/// import 'package:my_app/api_client.dart';
/// import 'package:my_app/main.dart';
///
/// Future<void> pumpApp(WidgetTester tester) => tester.pumpWidget(App(
///       dio: buildApiClient(
///         baseUrl: mockBaseUrl.toString(),
///         interceptors: [mockInterceptor()],
///       ),
///     ));
/// ```
///
/// ```dart
/// // integration_test/att_104/clock_out_test.dart (앱 저장소)
/// // 검사기(check_e2e_mocks)가 이 줄로 폴더와 티켓이 맞는지 본다. 리터럴 대신 이 상수를 넘긴다.
/// const ticket = 'ATT-104';
///
/// void main() {
///   IntegrationTestWidgetsFlutterBinding.ensureInitialized();
///
///   e2eTest('근무 중에 퇴근을 누르면 퇴근함으로 바뀐다', ticket: ticket,
///       routes: ['GET /attendance/today'], (tester) async {
///     await pumpApp(tester);
///     await waitFor(tester, find.text('근무 중'));
///   });
/// }
/// ```
///
/// `IntegrationTestWidgetsFlutterBinding.ensureInitialized()` 는 꼭 부른다.
/// 일반 `flutter test` 바인딩은 HttpOverrides 로 실제 HTTP 를 막아서
/// [MockServer.reset] 같은 관리 호출이 엉뚱한 400 으로 실패한다.
///
/// Dio 대신 package:http 를 쓰는 앱은 [mockInterceptor] 대신 앱의 http.Client 를
/// 감싸서 같은 일을 직접 한다. 요청마다 [MockServer.headers] 를 붙이고,
/// 응답마다 [MockServer.recordResponse] 를 부른다.
///
/// ```dart
/// class MockHttpClient extends http.BaseClient {
///   MockHttpClient(this._inner);
///   final http.Client _inner;
///
///   @override
///   Future<http.StreamedResponse> send(http.BaseRequest request) async {
///     request.headers.addAll(mock.headers);
///     final response = await _inner.send(request);
///     mock.recordResponse(
///       method: request.method,
///       path: request.url.path,
///       mockFile: response.headers['x-mock-file'],
///       scenario: response.headers['x-mock-scenario'],
///       status: response.statusCode,
///     );
///     return response;
///   }
/// }
/// ```
library;

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mock_server_client/mock_server_client.dart';

export 'package:mock_server_client/mock_server_client.dart';

/// `--dart-define=MOCK_BASE_URL=...` 로 받는다. String.fromEnvironment 는 const 로 읽어야 값이 들어온다.
/// scripts/flutter-e2e.sh 는 항상 넘긴다.
const String _baseUrlDefine = String.fromEnvironment('MOCK_BASE_URL');

/// 서버를 TICKET_HEADER 로 띄웠을 때만 `--dart-define=MOCK_TICKET_HEADER=...` 로 맞춘다.
const String _ticketHeaderDefine =
    String.fromEnvironment('MOCK_TICKET_HEADER', defaultValue: 'X-Jira-Ticket');

/// 목 서버 주소. MOCK_BASE_URL 이 없으면 기본 포트 3000 을 본다.
/// Android 에뮬레이터에서 호스트는 10.0.2.2 이고, 나머지(iOS 시뮬레이터, 데스크톱)는 127.0.0.1 이다.
Uri get mockBaseUrl {
  if (_baseUrlDefine.isNotEmpty) return Uri.parse(_baseUrlDefine);
  final android = !kIsWeb && defaultTargetPlatform == TargetPlatform.android;
  return Uri.parse(android ? 'http://10.0.2.2:3000' : 'http://127.0.0.1:3000');
}

/// 테스트 전체가 같이 쓰는 클라이언트. 티켓은 [e2eTest] 가 테스트마다 바꾼다.
final MockServer mock = MockServer(
  baseUrl: mockBaseUrl,
  ticketHeader: _ticketHeaderDefine,
);

/// [mockInterceptor] 를 거친 앱 요청. [e2eTest] 가 테스트를 시작할 때 비운다.
/// 서버에는 요청 기록 API 가 없으므로, 앱이 무엇을 보냈는지는 여기서 확인한다.
///
/// ```dart
/// final sent = mockRequests.singleWhere((r) => r.path == '/attendance/clock-out');
/// expect(sent.data, {'reason': '퇴근'});
/// ```
final List<RequestOptions> mockRequests = [];

/// 앱 Dio 에 끼우는 인터셉터.
///
/// - 요청: 지금 티켓 헤더([MockServer.headers])를 붙이고 [mockRequests] 에 남긴다.
/// - 응답: `x-mock-file: none`(목 파일 없이 200 `{}` 나 STRICT=1 의 404 를 받음)이면 [MockServer.recordResponse] 로 기록한다.
///   4xx·5xx 처럼 Dio 가 오류로 넘기는 응답도 응답이 있으면 똑같이 기록한다.
Interceptor mockInterceptor() => InterceptorsWrapper(
      onRequest: (options, handler) {
        options.headers.addAll(mock.headers);
        mockRequests.add(options);
        handler.next(options);
      },
      onResponse: (response, handler) {
        _record(response);
        handler.next(response);
      },
      onError: (err, handler) {
        final response = err.response;
        if (response != null) _record(response);
        handler.next(err);
      },
    );

void _record(Response<dynamic> response) {
  mock.recordResponse(
    method: response.requestOptions.method,
    path: response.requestOptions.uri.path,
    mockFile: response.headers.value('x-mock-file'),
    scenario: response.headers.value('x-mock-scenario'),
    status: response.statusCode,
  );
}

/// [finder] 가 나타날 때까지 펌프한다.
/// 실제 네트워크 응답은 프레임이 아니라서 pumpAndSettle 이 응답보다 먼저 끝날 수 있다.
Future<void> waitFor(
  WidgetTester tester,
  Finder finder, {
  Duration timeout = const Duration(seconds: 10),
}) async {
  final end = DateTime.now().add(timeout);
  while (finder.evaluate().isEmpty) {
    if (DateTime.now().isAfter(end)) {
      throw TestFailure('$timeout 안에 나타나지 않음: $finder');
    }
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// 테스트 하나 = 티켓 하나 + 시나리오 하나(없으면 기본).
///
/// 테스트 이름은 `<TICKET>[ [scenario]] description` 이다.
/// 시작할 때 이 티켓만 reset 하고, [scenario] 를 고르고, [routes] 의 목 파일이 있는지 확인한다.
/// [routes] 가 비어도 티켓 폴더가 있는지는 확인한다(오타 난 티켓은 서버에서 조용히 common 으로 떨어진다).
/// 끝날 때 목 파일 없이 응답을 받은 요청(200 `{}`, 서버가 STRICT=1 이면 404)이 있으면 실패한다.
/// 일부러 비워 둔 것은 [allowMissing] 에
/// `'METHOD /path'` 꼴로 넣는다.
void e2eTest(
  String description,
  Future<void> Function(WidgetTester tester) body, {
  required String ticket,
  String? scenario,
  List<String> routes = const [],
  List<String> allowMissing = const [],
  bool skip = false,
  Timeout? timeout,
}) {
  final name = '${MockServer.normalizeTicket(ticket)}'
      '${scenario == null ? '' : ' [$scenario]'} $description';
  testWidgets(name, skip: skip, timeout: timeout, (tester) async {
    mock.useTicket(ticket);
    mockRequests.clear();
    await mock.reset();
    if (scenario != null) await mock.scenario(scenario);
    await mock.expectRoutes(routes, scenario: scenario);
    addTearDown(() {
      if (mock.missing.isNotEmpty) {
        debugPrint('빠진 목: ${mock.missing.join(', ')}');
      }
    });
    await body(tester);
    mock.verifyNoMissingMocks(allow: allowMissing);
  });
}
