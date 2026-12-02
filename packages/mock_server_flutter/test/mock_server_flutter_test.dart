import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mock_server_flutter/mock_server_flutter.dart';

/// 실제 네트워크 대신 정해 둔 상태 코드와 x-mock-file 로 답하는 어댑터.
/// 받은 요청은 [requests] 에 남는다.
class FakeAdapter implements HttpClientAdapter {
  FakeAdapter(this.status, {this.mockFile, this.scenario});

  final int status;
  final String? mockFile;
  final String? scenario;
  final List<RequestOptions> requests = [];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    return ResponseBody.fromString('{}', status, headers: {
      Headers.contentTypeHeader: [Headers.jsonContentType],
      if (mockFile != null) 'x-mock-file': [mockFile!],
      if (scenario != null) 'x-mock-scenario': [scenario!],
    });
  }

  @override
  void close({bool force = false}) {}
}

Dio dioWith(FakeAdapter adapter) =>
    Dio(BaseOptions(baseUrl: 'http://mock.test'))
      ..httpClientAdapter = adapter
      ..interceptors.add(mockInterceptor());

void main() {
  // mock 은 모든 테스트가 같이 쓴다. 테스트마다 티켓을 다시 정해 기록을 비운다.
  // 여기서는 reset·scenario·routes 처럼 실제 HTTP 를 쓰는 호출은 하지 않는다.
  setUp(() {
    mock.useTicket('att-104');
    mockRequests.clear();
  });

  group('mockInterceptor', () {
    test('요청에 티켓 헤더를 붙인다', () async {
      final adapter = FakeAdapter(200, mockFile: 'ATT-104/a.GET.json');
      await dioWith(adapter).get<Object>('/a');
      expect(adapter.requests.single.headers['X-Jira-Ticket'], 'ATT-104');
    });

    test('보낸 요청을 mockRequests 에 남긴다', () async {
      final adapter = FakeAdapter(200, mockFile: 'ATT-104/b.POST.json');
      final dio = dioWith(adapter);
      await dio.get<Object>('/a', queryParameters: {'q': '1'});
      await dio.post<Object>('/b', data: {'reason': '퇴근'});
      expect(mockRequests.map((r) => '${r.method} ${r.path}'),
          ['GET /a', 'POST /b']);
      expect(mockRequests.first.queryParameters, {'q': '1'});
      expect(mockRequests.last.data, {'reason': '퇴근'});
      expect(mockRequests.last.headers['X-Jira-Ticket'], 'ATT-104');
    });

    test('목 파일이 있으면 빠진 목으로 기록하지 않는다', () async {
      await dioWith(FakeAdapter(200, mockFile: 'common/a.GET.json'))
          .get<Object>('/a');
      expect(mock.missing, isEmpty);
      mock.verifyNoMissingMocks();
    });

    test('x-mock-file: none 인 성공 응답을 기록한다 (onResponse)', () async {
      await dioWith(FakeAdapter(200, mockFile: 'none', scenario: 'clocked-out'))
          .get<Object>('/users/7');
      final missing = mock.missing.single;
      expect(missing.route, 'GET /users/7');
      expect(missing.ticket, 'ATT-104');
      expect(missing.scenario, 'clocked-out');
      expect(() => mock.verifyNoMissingMocks(),
          throwsA(isA<MockServerException>()));
    });

    test('x-mock-file: none 인 오류 응답도 기록한다 (onError)', () async {
      final dio = dioWith(FakeAdapter(404, mockFile: 'none'));
      await expectLater(
        dio.post<Object>('/attendance/clock-out'),
        throwsA(isA<DioException>()
            .having((e) => e.type, 'type', DioExceptionType.badResponse)),
      );
      expect(mock.missing.single.route, 'POST /attendance/clock-out');
      expect(mock.missing.single.status, 404);
      expect(
          () => mock.verifyNoMissingMocks(),
          throwsA(isA<MockServerException>().having((e) => e.message, 'message',
              startsWith('목 파일이 없어 404 오류를 받은 요청 1건'))));
    });

    test('응답이 없는 오류는 기록하지 않는다', () async {
      final dio = Dio(BaseOptions(baseUrl: 'http://mock.test'))
        ..httpClientAdapter = _ThrowingAdapter()
        ..interceptors.add(mockInterceptor());
      await expectLater(dio.get<Object>('/a'), throwsA(isA<DioException>()));
      expect(mock.missing, isEmpty);
      expect(mockRequests, hasLength(1));
    });

    test('allowMissing 에 넣은 route 는 통과한다', () async {
      await dioWith(FakeAdapter(200, mockFile: 'none')).get<Object>('/logo');
      mock.verifyNoMissingMocks(allow: ['GET /logo']);
    });
  });

  group('mockBaseUrl', () {
    tearDown(() => debugDefaultTargetPlatformOverride = null);

    test('MOCK_BASE_URL 이 없으면 Android 는 10.0.2.2:3000', () {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      expect(mockBaseUrl, Uri.parse('http://10.0.2.2:3000'));
    });

    test('MOCK_BASE_URL 이 없으면 iOS·macOS 는 127.0.0.1:3000', () {
      for (final p in [TargetPlatform.iOS, TargetPlatform.macOS]) {
        debugDefaultTargetPlatformOverride = p;
        expect(mockBaseUrl, Uri.parse('http://127.0.0.1:3000'), reason: '$p');
      }
    });

    test('공유 mock 은 기본 티켓 헤더 X-Jira-Ticket 을 쓴다', () {
      expect(mock.ticketHeader, 'X-Jira-Ticket');
      expect(mock.headers, {'X-Jira-Ticket': 'ATT-104'});
    });
  });
}

/// 연결 실패처럼 응답 없이 실패하는 어댑터.
class _ThrowingAdapter implements HttpClientAdapter {
  @override
  Future<ResponseBody> fetch(RequestOptions options,
      Stream<Uint8List>? requestStream, Future<void>? cancelFuture) {
    throw DioException.connectionError(
        requestOptions: options, reason: '연결 안 됨');
  }

  @override
  void close({bool force = false}) {}
}
