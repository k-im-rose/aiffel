# AI 뉴스레터 에이전트 — 수집부터 발행까지

하루치 AI 소식을 모아 중요한 다섯 건을 골라 한국어 브리핑으로 쓰고, 받은 요약과 대조해 검수한 뒤 Discord로 보냅니다. LangGraph로 다섯 노드를 하나의 그래프로 이었습니다.

```
collect → select → (report × 고른 기사 수) → verify → publish
```

| 노드 | 하는 일 |
|---|---|
| `collect` | OpenAI·Google AI·TechCrunch·The Verge·AI타임스 RSS와 Hugging Face Daily Papers API에서 최근 `hours`시간의 글을 모으고, 주소가 같은 글은 하나만 남깁니다. 응답이 없는 소스는 건너뛰고 이름을 로그에 남깁니다. |
| `select` | 점수를 따로 매기지 않고 서로 비교해 고릅니다. 40건씩 예선을 치러 묶음마다 8건을 남기고, 통과한 기사로 본선을 치러 5건을 고릅니다. |
| `report` | 고른 기사마다 `Send`로 하나씩 동시에 실행합니다. 제목과 받은 요약만 근거로 헤드라인·요약·왜 중요한지를 씁니다. 요약이 `MIN_SUMMARY`(60자)보다 짧은 기사는 제외합니다. |
| `verify` | 브리핑이 받은 요약에서 뒷받침되는지 언어 모델로 대조합니다. 통과한 기사만 발행합니다. |
| `publish` | Discord 카드(`embed`)를 만들어 보냅니다. `DRY_RUN`이 `0`일 때만 실제로 보내고, 그 외에는 내용만 출력합니다. |

## 파일

```
aiffel/
├── newsletter-agent/
│   ├── newsletter.py               # 노트북의 완성 코드
│   ├── requirements.txt            # 설치할 라이브러리 목록
│   └── README.md                   # 이 문서
└── .github/workflows/newsletter-daily.yml   # 언제, 무엇을 실행할지 적은 파일
```

워크플로 파일은 GitHub Actions가 저장소 최상위의 `.github/workflows/`에서만 찾기 때문에 저장소 루트에 두고, 실행은 `newsletter-agent/` 폴더에서 합니다.

## 필요한 Secrets 2개

이 저장소의 **Settings → Secrets and variables → Actions**에서 등록합니다. 키와 웹훅 주소는 코드에 적지 않습니다.

| 이름 | 설명 |
|---|---|
| `OPENAI_API_KEY` | 선별·작성·검수에 쓰는 OpenAI API 키 |
| `DISCORD_WEBHOOK_URL` | 발행할 Discord 채널의 웹훅 주소 |

`DISCORD_WEBHOOK_URL`은 아는 사람이면 누구나 채널에 글을 쓸 수 있는 주소입니다. 대화창이나 코드에 붙여 두지 말고, 새어 나갔다면 Discord에서 지우고 새로 만드세요.

## 실행 방법

### 1. 버튼으로 시험 실행

1. **Actions** 탭에서 `AI 뉴스레터 발행`을 고르고 **Run workflow**를 누릅니다.
2. 처음에는 `dry_run`을 켠 채로 실행합니다. 실제로 보내지 않고 만들어질 카드 내용만 로그에 남습니다.
3. 실행 기록에서 `① 수집` … `⑤ 발행` 다섯 줄이 나왔는지 확인합니다.
4. 문제가 없으면 `dry_run`을 끄고 다시 실행해 Discord에 브리핑이 오는지 봅니다.

### 2. 예약 실행

`.github/workflows/newsletter-daily.yml`의 `cron: "0 23 20 12 *"`은 세계 표준시 12월 20일 23:00, 한국 시간 12월 21일(월) 08:00에 한 번 실행됩니다. 예약 실행에서는 `dry_run` 입력이 없으므로 `DRY_RUN`이 `0`이 되어 실제로 발행합니다.

GitHub Actions는 세계 표준시 기준이라 한국 시간에서 아홉 시간을 빼서 적습니다. 저장소에 60일 동안 활동이 없으면 예약 실행이 꺼질 수 있으니, 그때는 Actions 탭에서 다시 켜 주세요.

### 3. 내 컴퓨터에서 실행

```bash
cd newsletter-agent
pip install -r requirements.txt
export OPENAI_API_KEY="..."          # 본인 키
export DISCORD_WEBHOOK_URL="..."     # 본인 웹훅 주소
export DRY_RUN=0                     # 생략하면 보내지 않고 내용만 출력
python newsletter.py
```

## 환경 변수

| 이름 | 기본값 | 설명 |
|---|---|---|
| `OPENAI_API_KEY` | (없음) | OpenAI API 키. 선별·작성·검수에 필요합니다. |
| `DISCORD_WEBHOOK_URL` | (없음) | 없으면 보내지 않고 내용만 출력합니다. |
| `NEWSLETTER_HOURS` | `168` | 최근 몇 시간의 기사를 모을지. 기본값은 최근 일주일치입니다. |
| `DRY_RUN` | `1` | `0`일 때만 실제로 보냅니다. |
| `NEWSLETTER_TEST` | (없음) | `1`이면 머리말에 `[테스트]`를 붙여 시험 발송과 정식 발송을 구분합니다. |

## 한계

원문 페이지를 읽지 않고 RSS·API가 준 요약만으로 쓰므로, 요약이 짧은 매체의 기사는 브리핑도 짧아집니다. 받은 요약 자체가 틀렸다면 검수도 그 잘못은 잡지 못합니다.
