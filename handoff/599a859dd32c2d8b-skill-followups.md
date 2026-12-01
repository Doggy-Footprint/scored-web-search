# Handoff: skill 후속 작업

skill 동작에서 아직 정하거나 처리할 일이다. 평가 항목은 `handoff/be76cb7418ff8904-pending-evals.md`에 있다. `skill 동작`의 수치는 2026-12-01 실행(METHODOLOGY Run log)에서, `2026-12-02 persona QA` 절의 수치는 그날 QA(`.wt/qa-2026-12/log.md`, 저장소 밖)에서 나왔다.

## skill 동작
- **academic Verify 미실행 (2026-12-02 해소):** Step 5 문구를 고친 뒤 academic 6회 모두 Verify를 돌렸다. 이전 기록: 필수로 바꾼 뒤에도 academic 4문항 중 3문항(ac1·ac2·ac3)이 Step 5 Verify를 돌리지 않았고 `trace` 라운드는 0이었다. 보고서에는 `verify-skipped`로 정직하게 적었다. SKILL.md 지시만으로는 실행되지 않는다.
- **judge 누락:** SUPPORT 143개 중 13개가 판정 없이 남았다(na5 6, na9 4, co10 3). na9는 judge를 건너뛰었고, na5는 judge가 실패했다며 SUPPORT 5개를 그냥 읽었다. 2026-10-27(165개 중 7개)보다 나빠졌다.
- **`Degraded:` 줄 불일치:** 33문항 중 6문항이 trace와 달랐다. 대부분 unjudged 개수와 lookups-failed 합계를 틀렸다(재실행 라운드를 합치지 않음).
- **non-academic·community-opinion recall:** out-of-sample 12문항에서도 useful 중 WEAK 이하로 떨어진 비율이 0.92(na), 0.82(co)였다. 도메인 등록으로는 줄지 않는다. 후보는 na/co에서 미등록 tier 5 일부를 Step 2.5 judge로 내용 판정하는 방안이다(issue #16).
- **official-docs의 tier 2 업계 단체:** 경로 감점을 없앤 뒤(2026-12-01) `iapp.org/news/...` 같은 tier 2 단체의 뉴스가 74 SUPPORT로 통과한다. Step 2.5 judge가 거른다. 테스트에는 reopened gap으로 표시했다.

## 2026-12-02 persona QA에서 남은 것
persona 10명(모드마다 2명)의 요청을 고정 case로 돌렸다. 고친 SKILL.md(batch 1·2)와 scorer 버그 수정은 커밋 dbdb71b, 93966c0이다.
- **마지막 라운드 judge 누락:** 재검색 마지막 라운드의 새 SUPPORT를 judge 없이 남기는 실행이 batch 2 뒤에도 10회 중 2회(co-p2, nw-p2) 있었다. 둘 다 `judge-skipped`로 정직하게 적었다. 문구로는 더 줄지 않았으니, 다음 후보는 judge 호출을 scorer 출력에 묶는 구조다.
- **Verify가 원문을 인용하지 않음:** Verify 지시는 근거의 `location`만 요구한다. ac-p2의 batch 2 실행은 "22개 수치 모두 확인"이라 적었지만, 다른 실행이 고친 GPT-3 표 수치가 틀린 채 남아 있었다(persona 점수 2). 근거 문장이나 표 칸을 그대로 인용하게 하는 것이 다음 후보다. 아직 A/B로 검증하지 않았다.
- **na-p2의 문서 근거:** 기준 skill은 Pants 사이트 사례를 별도 official-docs 실행으로 점수를 매겨 14~17쪽을 읽었고(persona 점수 4, 4), batch 2는 9쪽을 읽었다(3). 따로 official-docs 실행을 하라는 문장은 있지만 따르지 않았다.
- **`Degraded:`의 거짓 항목:** co-p1이 judge를 두 번 돌리고도 `judge-skipped · verify-skipped`를 적었다(1회).
- **GitHub 한도:** 비인증 api.github.com은 IP당 시간당 60회다. 병렬 eval이 한도를 나눠 쓰면 모든 조회가 403이 되고, non-academic의 PRIMARY가 0이 된다(iteration 3 na-p1·na-p2). eval은 토큰 없이 돌렸다(사용자 결정). non-academic 수치는 GitHub 조회 성공률과 함께 읽어야 한다.
- **WebSearch가 `site:reddit.com`을 무시:** community-opinion 4회 모두 Reddit URL이 scorer에 하나도 오지 않았다. SKILL.md는 이제 "통과한 행이 없다"고만 쓰게 한다. 수집 경로는 그대로다.
- **점수표에 날짜 열 없음:** compact 출력에 날짜가 없어 스레드 날짜를 추정해 적는 실행이 있었다. SKILL.md는 추정을 막았다. scorer가 날짜를 내보내면 근본 해결이다.
- **URL 경로 날짜 미사용:** news 모드 행 대부분이 `date-unknown`이다. `/2026/11/17/` 같은 경로 날짜와 SEC accession 연도를 읽지 않아 recency가 적용되지 않았다.
- **PMC 행:** `pmc.ncbi.nlm.nih.gov/articles/PMC…`에서 PMCID를 뽑지 않아 모두 88 · `date-unknown`으로 남고, 같은 논문의 PubMed·DOI 행과 합쳐지지 않는다.
- **policy tier(기록만, 변경하지 않음):** news의 보안 업계지 tier 4 SKIM과 vendor 연구 tier 5 WEAK. GitHub issue 페이지와 개인 fork가 저장소 star를 물려받아 PRIMARY. HN은 주제와 무관한 스레드도 100으로 포화. official-docs에서 enterprise-server·언어별·옛 경로 사본과 제3자 튜토리얼이 PRIMARY 88. bis.gov WEAK, CNBC SKIM. doc-version 고정이 `/current/`, `/devel/`을 무시. ADS mirror가 합쳐지지 않음. 목록·저자·페이지네이션 페이지가 SUPPORT.
- **환경:** PubMed, PMC, Cochrane, Springer, Nature는 WebFetch에서 쿠키·로그인 페이지를 돌려줘 읽을 수 없었다.
