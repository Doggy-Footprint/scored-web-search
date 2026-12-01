# Handoff: skill 후속 작업과 배포

skill 동작과 배포에서 아직 정하거나 처리할 일이다. 평가 항목은 `handoff/be76cb7418ff8904-pending-evals.md`에 있다. 아래 수치는 2026-12-01 실행(METHODOLOGY Run log)에서 나왔다.

## skill 동작
- **GitHub 토큰 지원:** 조회 실패 135건 중 87건이 `api.github.com http-403`(비인증 시간당 60회 한도)이었다. `api.semanticscholar.org http-429`는 17건뿐이라 S2 키는 필요 없다고 봤다. GitHub repo가 많은 non-academic 질문에서는 star 신호가 빠진다(na4: 60건 중 44건 실패). `GITHUB_TOKEN` 같은 환경 변수로 인증할지 정한다.
- **academic Verify 미실행:** 필수로 바꾼 뒤에도 academic 4문항 중 3문항(ac1·ac2·ac3)이 Step 5 Verify를 돌리지 않았고 `trace` 라운드는 0이었다. 보고서에는 `verify-skipped`로 정직하게 적었다. SKILL.md 지시만으로는 실행되지 않는다.
- **judge 누락:** SUPPORT 143개 중 13개가 판정 없이 남았다(na5 6, na9 4, co10 3). na9는 judge를 건너뛰었고, na5는 judge가 실패했다며 SUPPORT 5개를 그냥 읽었다. 2026-10-27(165개 중 7개)보다 나빠졌다.
- **`Degraded:` 줄 불일치:** 33문항 중 6문항이 trace와 달랐다. 대부분 unjudged 개수와 lookups-failed 합계를 틀렸다(재실행 라운드를 합치지 않음).
- **non-academic·community-opinion recall:** out-of-sample 12문항에서도 useful 중 WEAK 이하로 떨어진 비율이 0.92(na), 0.82(co)였다. 도메인 등록으로는 줄지 않는다. 후보는 na/co에서 미등록 tier 5 일부를 Step 2.5 judge로 내용 판정하는 방안이다(별도 이슈).
- **official-docs의 tier 2 업계 단체:** 경로 감점을 없앤 뒤(2026-12-01) `iapp.org/news/...` 같은 tier 2 단체의 뉴스가 74 SUPPORT로 통과한다. Step 2.5 judge가 거른다. 테스트에는 reopened gap으로 표시했다.

## 배포
- **issue #4·#5:** 2026-12-01 결과를 남겼다. 완료 조건은 측정으로 채웠고, 닫을지는 사용자와 정한다.
