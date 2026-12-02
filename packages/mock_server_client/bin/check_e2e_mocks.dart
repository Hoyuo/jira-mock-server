// 앱 루트에서: dart run mock_server_client:check_e2e_mocks [--tests <폴더>] [--mocks <폴더>]
// 검사 내용과 종료 코드는 runCheck 와 usage 를 본다.
import 'dart:io';

import 'package:mock_server_client/src/check.dart';

void main(List<String> args) {
  exitCode = runCheck(args);
}
