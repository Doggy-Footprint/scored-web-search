포트폴리오: https://blog-steel-ten-13.vercel.app/posts/scored-web-search

# Scored Web Search

웹 검색 결과를 main agent가 읽기 전에 heuristic 점수로 걸러내는 skill입니다. **Precision over Recall**: 유용한 자료를 일부 놓치더라도 저품질 자료가 main context에 들어오지 않게 합니다.

> **현재는 `academic` mode 사용을 권합니다.** 다른 mode는 개선이 필요합니다([평가](#평가)).

# 동작 원리

```
1. Search  경량 subagent가 URL/title/date만 수집 (요약·snippet 없음)
2. Score   srcscore.py가 0-100점 + verdict 부여
2.5 Judge  경량 subagent가 SUPPORT만 열어보고 USE / SKIP / UNJUDGED 판정
3. Read    main agent는 PRIMARY + USE 판정 SUPPORT만 읽음
4. 재검색 (최대 2라운드)
5. 주장-근거 대조 → 6. 출처·점수 태그를 단 보고서, 끝에 단계별 실패를 적는 `Degraded:` 줄
```

- **점수** = 도메인 tier 기본점(88 / 74 / 60 / 46 / 32 / 14, 미등록은 32) ± 인용수, 게재 여부, GitHub star·HN 점수, 최신성, URL 경로 감점(SEO 경로, 구버전 문서 등).
- **verdict**: PRIMARY 78+ · SUPPORT 62-77 · SKIM 46-61 · WEAK 30-45 · DROP <30 · BLOCKED 0. main agent가 보는 건 PRIMARY와 SUPPORT 행, 그리고 verdict별 개수뿐입니다.
- **mode**: `academic`(기본), `non-academic`, `community-opinion`, `news`, `official-docs`. mode마다 도메인 tier와 신호 가중치가 다릅니다.
- 규칙 전체는 [`SKILL.md`](skills/scored-web-search/SKILL.md), 점수 정책은 [`policy.json`](skills/scored-web-search/scripts/policy.json)과 [`modes/`](skills/scored-web-search/scripts/modes/)에 있습니다.

# 사용법

어느 방법이든 같은 skill 폴더가 설치됩니다.

```bash
# Claude Code: plugin으로 설치
claude plugin marketplace add Doggy-Footprint/claude-plugins
claude plugin install scored-web-search@doggy-footprint

# Claude Code / Codex: clone 후 skill 폴더를 symlink
git clone https://github.com/Doggy-Footprint/scored-web-search
mkdir -p ~/.claude/skills
ln -s "$(realpath scored-web-search)/skills/scored-web-search" ~/.claude/skills/scored-web-search   # Codex: ~/.codex/skills/
```

- **claude.ai / mobile**: [scored-web-search.zip](https://github.com/Doggy-Footprint/scored-web-search/releases/latest/download/scored-web-search.zip)을 Settings > Customize > Skills에 업로드합니다. cloud 환경처럼 network가 제한된 곳에서는 scorer가 조회하는 `api.openalex.org`, `api.semanticscholar.org`, `api.github.com`, `hn.algolia.com`, `doi.org`를 허용해야 합니다. 막혀 있으면 skill은 점수를 매기지 않고 멈춥니다.
- **GitHub 조회 한도**: 비인증 `api.github.com`은 시간당 60회라 GitHub repo가 많은 검색에서는 star 신호가 빠질 수 있습니다. 환경 변수 `GITHUB_TOKEN`을 설정하면 scorer가 GitHub 조회에만 그 토큰을 붙입니다(시간당 5000회). 권한 없는 토큰으로 충분합니다.
- **호출**: "scored web search로 ~ 조사해줘"처럼 요청하고, 필요하면 mode를 함께 적습니다. 보고서의 각 주장에는 `(Nature 2025, PRIMARY 91)` 형식의 태그가 붙습니다.
- **커스터마이징**: `policy.json`과 `modes/*.json`을 고친 뒤 `python3 scripts/check_policy.py`로 검증합니다. 한 mode의 질문에만 의미가 있는 도메인은 그 mode의 overlay(`modes/*.json`)에 등록합니다.

# 평가

자세한 방법론은 [`policy-eval/METHODOLOGY.md`](policy-eval/METHODOLOGY.md)에 있습니다. 2026-12-01에 33문항(mode당 4문항씩 20문항, od9, non-academic·community-opinion의 out-of-sample 12문항)을 main Sonnet으로 돌렸습니다.

- **방법**: policy를 모르는 blind judge가 직접 검색한 URL마다 페이지 본문을 읽고 `useful` / `marginal` / `junk` 라벨을 붙입니다. 이 라벨을 policy의 verdict와 비교합니다. plugin을 켠 실행과 끈 실행도 같은 질문으로 비교하고, 두 실행에서 main context에 들어간 URL에도 같은 방식으로 라벨을 붙입니다. 보고서 자체의 정확도는 측정하지 않았습니다.
- **Policy (2026-12-01, Sonnet 라벨, 라벨 1425건)**: baseline은 필터를 거치기 전, blind judge가 라벨을 붙인 전체 풀의 비율입니다. 2026-10-24 표와는 라벨 방식이 달라(그때는 40%를 검색 요약만 보고 판정) 직접 비교할 수 없습니다.

  | Mode | useful: baseline → 통과분 (precision) | junk: baseline → 통과분 | useful 중 통과 (recall) | 판단 |
  |---|---|---|---|---|
  | `academic` | 67% → 73% | 3% → 4% (3개) | 68% | 권장 |
  | `official-docs` | 38% → 63% | 3% → 1% (1개) | 56% | 작동하지만 academic보다 약함 |
  | `news` | 49% → 62% | 2% → 2% (1개) | 39% | 작동하지만 academic보다 약함 |
  | `community-opinion` | 37% → 87% | 8% → 0% | 16% | 개선 필요: 통과분은 정확하지만 useful 대부분을 버림 |
  | `non-academic` | 40% → 41% | 5% → 7% (2개) | 7% | 개선 필요 |

  non-academic·community-opinion은 out-of-sample 12문항에서도 recall이 그대로 낮았습니다(useful 중 WEAK 이하로 떨어진 비율 0.92, 0.82). 2026-10-25의 도메인 등록으로는 이 손실이 줄지 않았습니다. 유용한 자료 대부분이 도메인당 한 건씩인 미등록 도메인에 있습니다.

- **plugin 켬 vs 끔 (2026-12-01, main Sonnet, 33문항)**: 아래는 문항당 평균입니다(peak context는 중앙값).

  | | plugin 켬 | plugin 끔 |
  |---|---|---|
  | 비용 (list price) | $0.32 | $0.20 |
  | 턴 수 | 8.5 | 4.7 |
  | main이 원문을 읽은 페이지 | 4.0 | 0.3 |
  | main peak context (토큰) | 35.1k | 22.6k |

  - plugin을 끄면 main은 거의 페이지를 열지 않고 검색 결과 요약으로 답했습니다. 그 검색 결과로 main context에 들어온 URL은 useful 262, marginal 245, junk 27이었습니다.
  - plugin을 켜면 skill이 33문항 모두에서 실행됐습니다. main이 읽은 132페이지는 useful 91, marginal 31, junk 0이었고(라벨 없음 10), 123페이지가 PRIMARY 또는 judge가 USE로 판정한 SUPPORT였습니다.
  - judge는 SUPPORT를 USE 63, SKIP 43, 판정 불가 24로 갈랐습니다. USE의 useful 비율은 40/61, SKIP은 8/41입니다.
  - 점수 표와 subagent 답이 main context에 넣은 글자는 문항당 3.2k자입니다.
  - 지키지 않은 단계도 있습니다. 3문항에서 SUPPORT 13개가 judge 판정 없이 남았고 그중 6개를 main이 읽었습니다. academic 4문항 중 3문항은 Step 5 Verify를 돌리지 않았습니다(보고서에는 `verify-skipped`로 적었습니다).
- **한계**: 질문당 judge 1명, 실행 1회라 benchmark가 아니라 case study입니다. 라벨러는 PDF 본문을 읽지 못해 arXiv PDF 49건을 판정하지 못했습니다.
