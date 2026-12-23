# 코드 오류 카드
<!-- 카드마다: 제목 / 신호(검색용) / 용어(함께 보여 줄 용어 사전 id, 없어도 됨) / 원인 / 확인 / 해결. 답변은 이 카드에 적힌 내용만 근거로 쓴다. -->

## 모듈을 찾을 수 없음 (ModuleNotFoundError)
신호: ModuleNotFoundError, No module named, import 에러, 임포트 안 됨, 라이브러리 설치했는데 없다고 나옴
용어: venv
원인: 라이브러리가 설치되지 않았거나, 설치한 파이썬과 실행하는 파이썬이 서로 달라요.
확인: 터미널에서 `python -m pip show 라이브러리이름`을 실행해 지금 쓰는 파이썬에 설치돼 있는지 보세요.
해결: 가상환경을 켠 뒤 `python -m pip install 라이브러리이름`으로 설치하세요. 코랩이라면 설치 셀을 실행하고 세션을 다시 시작하세요.

## 인증 실패 (401 Unauthorized, API 키 오류)
신호: 401, Unauthorized, invalid api key, Incorrect API key, AuthenticationError, 키 넣었는데 인증 안 됨
용어: api-key
원인: API 키가 비어 있거나 잘못됐거나, 환경 변수로 전달되지 않았어요.
확인: 키 값 자체는 화면에 출력하지 말고, 환경 변수가 비어 있지 않은지만 확인하세요.
해결: `.env`나 환경 변수에 키를 다시 넣고 프로그램을 다시 시작하세요. 키가 공개된 적이 있으면 폐기하고 새로 발급받으세요.

## 요청이 너무 많음 (429 Rate limit)
신호: 429, Too Many Requests, rate limit, RateLimitError, quota, 한도 초과, 요청 너무 많다
용어: rate-limit
원인: 짧은 시간에 요청을 너무 많이 보냈거나, 사용 한도나 크레딧이 남아 있지 않아요.
확인: 오류 문장에 quota나 billing이 있는지 보세요. 있으면 한도 문제이고, 없으면 속도 문제예요.
해결: 속도 문제면 잠시 기다렸다가 간격을 늘려 다시 보내세요. 한도 문제면 서비스의 사용량 화면에서 남은 한도를 확인하세요.

## 포트가 이미 사용 중 (Address already in use)
신호: Address already in use, EADDRINUSE, port 3000, 포트 사용 중, 서버가 안 켜짐
용어: localhost
원인: 전에 켜 둔 서버가 같은 포트를 아직 쓰고 있어요.
확인: `lsof -i :포트번호`로 그 포트를 쓰는 프로그램을 보세요.
해결: 먼저 켠 서버를 Ctrl+C로 끄거나, 새 서버를 다른 포트로 실행하세요.

## 푸시가 거절됨 (git push rejected)
신호: rejected, non-fast-forward, failed to push, fetch first, 푸시 안 됨, 푸시 거절
용어: git-push
원인: 원격 저장소에 내 컴퓨터에는 없는 커밋이 있어요.
확인: `git status`와 `git fetch`로 원격이 앞서 있는지 보세요.
해결: `git pull`로 원격 내용을 먼저 받아 합친 뒤 다시 푸시하세요. 강제 푸시는 다른 사람의 커밋을 지울 수 있으니 쓰지 마세요.

## 병합 충돌 (merge conflict)
신호: CONFLICT, merge conflict, <<<<<<<, 충돌, 화살표 표시가 생김
용어: git-merge
원인: 같은 파일의 같은 줄을 서로 다르게 고쳤어요.
확인: `git status`에서 충돌한 파일을 찾고, 파일 안의 `<<<<<<<`와 `>>>>>>>` 사이를 읽으세요.
해결: 남길 내용을 골라 표시 줄을 지우고 저장한 뒤 `git add`와 `git commit`을 하세요.

## 브라우저가 요청을 막음 (CORS)
신호: CORS, Access-Control-Allow-Origin, blocked by CORS policy, 브라우저에서만 막힘
용어: cors
원인: 화면과 서버의 주소가 다른데, 서버가 그 화면의 주소를 허용하지 않았어요.
확인: 브라우저 개발자 도구의 콘솔에서 막힌 주소를 보세요.
해결: 서버의 허용 출처 목록에 화면 주소를 넣으세요. 서버를 직접 고칠 수 없으면 내 서버를 거쳐 요청하세요.

## 없는 이름을 꺼냄 (KeyError)
신호: KeyError, 딕셔너리, 키 없음, 데이터프레임 열 이름 오류, df 열이 있는데 에러
원인: 딕셔너리나 표에 없는 이름으로 값을 꺼내려 했어요.
확인: `print(데이터.keys())`나 `print(df.columns)`로 실제 이름을 보세요.
해결: 이름의 띄어쓰기와 대소문자를 맞추세요. 없을 수도 있는 값이면 `.get("이름")`으로 꺼내세요.

## 값이 비어 있음 (NoneType, undefined)
신호: NoneType, has no attribute, undefined, Cannot read properties of undefined, null
원인: 값이 들어 있을 줄 알았던 변수가 비어 있어요. 함수가 return을 하지 않았거나 요청 결과가 없을 때 자주 생겨요.
확인: 오류가 난 줄 바로 앞에서 그 변수를 출력하세요.
해결: 값을 만드는 함수가 return을 하는지 보고, 비어 있을 때의 처리를 따로 적으세요.

## 들여쓰기 오류 (IndentationError)
신호: IndentationError, unexpected indent, expected an indented block, TabError, 들여쓰기
원인: 파이썬에서 줄 앞의 빈칸 수가 서로 맞지 않거나 탭과 공백이 섞였어요.
확인: 오류에 나온 줄과 바로 윗줄의 빈칸 수를 비교하세요.
해결: 공백 4칸으로 통일하세요. `if`, `for`, `def` 다음 줄은 한 단계 더 들여 쓰세요.

## 페이지를 찾을 수 없음 (404 Not Found)
신호: 404, Not Found, 배포했는데 페이지 안 나옴, 깃허브 페이지 안 열림
원인: 주소가 틀렸거나, 배포가 끝나지 않았거나, index.html이 배포 폴더에 없어요.
확인: 주소의 대소문자와 폴더 이름을 보고, GitHub라면 Actions 탭에서 배포가 끝났는지 보세요.
해결: index.html의 위치를 배포 설정과 맞추고, 배포가 끝난 뒤 새로고침하세요.

## 그래픽 메모리 부족 (CUDA out of memory)
신호: CUDA out of memory, OutOfMemoryError, OOM, GPU 메모리 부족, 코랩 세션 죽음
원인: 모델이나 한 번에 넣는 데이터가 GPU 메모리보다 커요.
확인: `nvidia-smi`로 메모리 사용량을 보고, 앞에서 올린 모델이 남아 있는지 확인하세요.
해결: 런타임을 다시 시작해 메모리를 비우고, 배치 크기나 이미지 크기를 줄이거나 더 작은 모델을 쓰세요.
