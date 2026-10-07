# jasoseol-agent

자소설닷컴 채용 공고 링크 하나로 **직무 목록 → JD/조건 분석 → 적합 직무 선정 → 자기소개서 작성**까지 수행하는 에이전트.

```
입력   https://jasoseol.com/recruit?ec=105780  (또는 ec 번호)
중간   직무 목록, JD(이미지+텍스트), 자기소개서 문항·글자 수 규칙, 공고 조건(어학/학력/전형), 지원 기간
출력   out/<ec>_<회사>/
         posting.md / posting.json        공고·직무·문항·조건 정리
         analysis.md / analysis.json      조건 + 추천 직무별 JD 분석(적합도, 근거, 보완점, 키워드)
         cover_letter_01_<직무>.md/.json  문항별 자기소개서 (글자 수 제한 95~100% 충족)
         summary.md                       인덱스
```

## 준비

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...     # LLM 단계(analyze/write/run)에만 필요 (Windows cmd: set ANTHROPIC_API_KEY=...)
cp profile.example.md profile.md        # 지원자 프로필 작성
```

> **개인 데이터는 커밋되지 않습니다.** `profile.md`, `references/`(이전 자소서), `out/`, `runs/` 는 `.gitignore` 에 포함되어 있습니다.

Python 3.11+ 권장. Windows 에서 HTTPS 요청이 멈추거나 TLS 오류가 나는 경우는 아래 [네트워크 참고](#네트워크-참고)를 보세요.

## 사용

```bash
# 전체: 수집 → 분석(top 3) → 자소서 작성
python -m jasoseol_agent run "https://jasoseol.com/recruit?ec=105780" --profile profile.md --top 3

# 수집만 (API 키 불필요) — JD 이미지도 저장
python -m jasoseol_agent collect "https://jasoseol.com/recruit?ec=105780" --download-images

# 분석만 / 작성만 (posting.json 재사용)
python -m jasoseol_agent analyze out/105780_LG전자/posting.json --top 3
python -m jasoseol_agent write   out/105780_LG전자/posting.json --jobs 426831,426870

# 글자 수 검증 (자소설닷컴과 동일 규칙)
python -m jasoseol_agent count answer.txt --mode 1
```

옵션: `--top N`(추천/작성 직무 수), `--jobs id,id`(직무 직접 지정), `--fill 0.95`(글자 수 하한 비율),
`--unlimited-chars 1000`(제한 없음 문항 분량), `--rounds 3`(분량·문체 재작성 횟수), `--effort high|xhigh|max`, `--model`,
`--references 경로,경로`(참고 문서, 기본 `references/`), `--no-references`, `--no-style-check`.

### 참고 문서 (`references/`)
이전에 쓴 자기소개서·경험기술서 등을 `references/` 에 `*.md` / `*.txt` 로 두면 작성 시 프롬프트에 함께 들어간다.
- 사실 관계(기간·수치·역할)를 참고 문서와 일치시키고, 문체·구조 예시로 쓴다.
- 이미 쓴 문장·각도는 반복하지 않고, 상세히 쓴 경험은 다른 각도로, 미사용 경험을 우선 쓴다.
- 특정 회사용 마무리 문장은 이번 지원 직무 맥락으로 바꿔 쓴다.

### 문체 규칙 자동 검사 (`style.py`)
LLM 출력의 문체 규칙 위반을 코드로 검사해 재작성 피드백에 넣는다: 작은따옴표 강조, 원문자(①②③), 마크다운 문법,
"X가 아니라 Y" 2회 이상, 거창한 수식(집약체·비로소·진정한 등), 명사형+지시어 문장, 가운뎃점, 영어 직번역투 어휘 → 위반 시 재작성.
한 문단 내 같은 단어 3회 이상은 주제어 오탐이 많아 **참고 항목**으로만 산출물에 표시한다(재작성 강제 없음).

## 단계형 파이프라인 (기간 크롤링 → 사람 검토 → 다건 자소서)

링크 없이 기간 전체 공고를 긁어 기업·직무를 걸러 여러 자소서를 쓰는 모드. 매 단계 에이전트가 1차 처리하고 **사람이 검토 파일(체크박스)을 고친 뒤** 다음 단계를 실행한다.

```bash
# 0. 실행 생성 — 기간, 관심 직군(중분류 id 면 하위 소분류 포함), 채용구분(기본 신입 계열)
python -m jasoseol_agent duty-groups 데이터          # 직군 id 조회
python -m jasoseol_agent init sep-data --start 2026-09-07 --end 2026-09-30 --duty-groups 163,167

# 1. 후보 크롤링 → runs/sep-data/10_candidates.md (기간 중 접수 중인 공고 전체)
python -m jasoseol_agent crawl sep-data

# 2. 기업 필터링 → 20_companies.md   ← 사람: 체크박스/메모 수정
python -m jasoseol_agent companies sep-data

# 3. 직무 필터링 (선택 기업의 직무·문항 수집) → 30_jobs.md   ← 사람: 체크박스/메모 수정
python -m jasoseol_agent jobs sep-data

# 4. 상세 수집 (JD 이미지, 기업 채용 홈페이지 하위 페이지) + JD 분석 → 40_details/<ec>/analysis.md, brief.md   ← 사람: brief.md 에 작성 지침
python -m jasoseol_agent details sep-data

# 5. 자기소개서 (선택 직무 전부, 직무별 파일) → 50_letters/
python -m jasoseol_agent letters sep-data

# 보조
python -m jasoseol_agent status sep-data
python -m jasoseol_agent select   sep-data companies 105780,105771 --reason "관심 기업"
python -m jasoseol_agent deselect sep-data jobs 426830
```

| 단계 | 에이전트(1차) | 사람(2차) | 산출물 |
|---|---|---|---|
| 1 크롤링 | 캘린더 API로 기간 공고 전체 수집, 관심 직군 매칭 수 표시 | 훑어보기 | `10_candidates.md/json` |
| 2 기업 필터링 | 규칙(직군·채용구분 매칭, 규모, 제외 키워드, 마감) + LLM 관련도 점수 | 체크 토글, `메모:` | `20_companies.md/json` |
| 3 직무 필터링 | 선택 기업의 직무명·문항 수집, 규칙 + LLM 적합도 점수 | 체크 토글, `메모:` (5단계 프롬프트에 반영) | `30_jobs.md/json`, `cache/` |
| 4 상세 수집 | JD 이미지 다운로드, 기업 채용 사이트 하위 페이지 크롤링, JD 분석 | `analysis.md` 검토, `brief.md` 지침 작성 | `40_details/<ec>_<회사>/` |
| 5 작성 | 선택 직무마다 문항별 자소서, 글자 수·문체 검증 루프 | 최종 검토 | `50_letters/<ec>_<회사>/cover_letter_NN_<직무>.md` |

- 검토 파일 규칙: `- [x] <id> | … | 메모: 의견`. 체크 상태와 메모는 다음 단계가 시작할 때 json 에 반영된다. 단계를 다시 실행해도 기존 체크·메모는 보존된다.
- API 키가 없으면 2~4단계의 LLM 채점·분석은 건너뛰고 규칙 통과 항목을 전부 선택한 채 검토 파일만 만든다. 이때 판단은 Claude Code 등에서 `select/deselect --reason` 으로 수행할 수 있다. 5단계는 LLM 필수.
- 캘린더 API 는 시작일·마감일이 조회 범위에 있는 공고만 주므로, `open` 모드는 앞뒤 75일을 넉넉히 조회한 뒤 로컬에서 "기간과 접수 기간이 겹침"으로 정확히 거른다. `opened` 모드는 기간에 시작한 공고만.
- 범용 검색 API(`/api/v1/employment_companies`)의 직군 필터는 서버가 무시하므로 쓰지 않는다. 직군 필터는 캘린더 결과를 로컬에서 거르는 방식이다.
- 기업 채용 홈페이지 수집(4단계)은 세 겹으로 시도한다. ① requests(브라우저 Accept) → ② 파이썬 TLS 가 끊기는 호스트(applyin.co.kr, recruiter.co.kr 등)는 curl 폴백 → ③ HTML 본문이 거의 없는 JS 앱이면 `Accept: application/json` 으로 재요청해 ATS 가 주는 공고 JSON 의 문자열을 텍스트로 쓴다. 그래도 비어 있으면(SPA) `career_site.md` 에 "브라우저로 직접 확인" 안내만 남는다.

### API 키 없이 Claude Code 로 실행
`collect` 로 공고를 수집한 뒤 Claude Code 에서 `posting.md` 와 `profile.md` 를 바탕으로 분석·작성을 맡기고,
`count` 로 글자 수를 검증하는 방식으로도 쓸 수 있다.

## 동작 방식

### 수집 (`jasoseol.py`) — 로그인 불필요
| 데이터 | 엔드포인트 |
|---|---|
| 공고 메타·직무 목록·JD(content HTML) | `GET /api/v1/employment_companies/{ec}?skip_read_log=true` |
| 직무별 자소서 문항·글자 수 규칙 | `POST /employment/employment_question.json` (form `employment_id`) |
| 직군 id → 이름 | `GET /api/v1/duty-groups` |
| 문항 경향 분석(참고) | `GET /api/v1/company_groups/{cg}/employment_companies/insights/question-analysis` |
| 기업 채용 페이지 텍스트 | `employment_page_url` 을 best-effort 로 fetch (JS 렌더링이면 비어 있을 수 있음) |

- JD 는 대부분 **이미지 한 장**(`content` 의 `<img>`)이라 Claude 비전으로 읽는다.
- 채용 구분 코드: 1 신입 · 2 경력 · 3 인턴 · 4 계약직 · 7 교육. `recruit_type` 0 공채 · 1 수시.
- 조건 필드(`english_score_requirement` 등)는 대부분 null → JD 이미지에서 추출한다.
- 파이썬 기본 UA 는 403 → 브라우저 UA 사용.

### 글자 수 (`charcount.py`)
사이트 번들의 카운터를 그대로 재현했다. `count_mode` 1=자, 2=byte(한글 2), 3=byte(한글 3); `include_space` 에 따라 공백·개행 처리가 다르고 `\r\n` 은 1 로 센다.

### LLM (`llm.py`)
- `claude-opus-5`, adaptive thinking, `output_config.effort`
- 구조화 출력 `client.beta.messages.parse(output_format=<pydantic>)`
- 서버측 refusal fallback(`fallbacks="default"`) 기본 활성 — `--no-fallback` 으로 해제
- 시스템 프롬프트 cache_control 로 반복 호출 비용 절감

### 작성 루프 (`writer.py`)
1. 문항 전체 초안 (STAR 구조, [소제목] 첫 줄, JD 키워드 반영, 프로필 밖 사실 금지 → ⟦보완 필요⟧ 표시)
2. 사이트 규칙으로 글자 수 계산 → 목표 범위(기본 95~100%) 벗어난 문항만 재작성 요청, 최대 3회
3. 재작성이 더 나빠지면 이전 버전 유지, 최종 미충족은 ⚠️ 로 표시

### 네트워크 참고
- 일부 Windows 파이썬(anaconda 등)에서 `SSLContext.load_verify_locations(cafile=…)` 가 멈추는 문제가 있어, CA 번들을 파이썬으로 읽어 `cadata` 로 넘기도록 패치한다. 끄려면 `JASOSEOL_NO_SSL_PATCH=1`.
- 시스템 프록시를 읽어 TLS 가 끊기는 경우가 있어 기본으로 환경 프록시를 무시한다. 프록시가 필요하면 `JASOSEOL_TRUST_ENV=1`.

## 테스트
```bash
python -m pytest tests -q
```
