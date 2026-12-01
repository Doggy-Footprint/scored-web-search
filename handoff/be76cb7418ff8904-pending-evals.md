# Handoff: 대기 중인 평가 모음

변경은 반영했지만 아직 평가하지 않은 항목을 한곳에 모은다. skill 동작 문제와 배포에 남은 일은 `handoff/599a859dd32c2d8b-skill-followups.md`에 있다. 비싼 실행(arms, blind judge, union labeller)은 한 번에 묶어 돌린다.
항목을 끝내면 결과를 `policy-eval/METHODOLOGY.md` Run log에 남기고 여기서 지운다. 관련 이슈에도 결과를 남긴다.

2026-12-01 실행 묶음(blind judge·arms·union labeller, 33문항)으로 E2-E6, E9를 측정했다. 결과는 METHODOLOGY Run log에 있고, 거기서 드러난 skill 문제는 skill-followups로 옮겼다. 지금 대기 중인 평가 항목은 없다.

## 실행 환경 (확인됨)
eval은 skill이 의도대로 동작할 때의 효과를 잰다. repo 루트 plugin은 skill만 담는다. eval 안에서 각 단계가 할 수 있는 일은 2026-10-26 probe(`policy-eval/probe/`, METHODOLOGY "Environment probes")와 arms 실행으로 확인했다.
- **네트워크:** eval의 Bash는 `WebFetch(domain:…)`으로 이름을 준 host에만 닿는다. arms는 scorer host(`fetchers.LOOKUP_HOSTS`) 다섯을 항상 허용한다(명령은 METHODOLOGY Runs 2). eval proxy는 응답을 가끔 중간에 끊고, scorer는 끊긴 응답을 한 번 다시 받는다.
- **파일:** Bash는 skill 폴더만 읽는다(`policy-eval/`은 막힘). `/tmp`는 막히고 `$TMPDIR`과 작업 폴더는 된다.
- **측정:** `arms.py`는 skill 각 단계의 출력(점수표, URL 파일, subagent 답)과 보고서 끝의 `Degraded:`·`Keywords:` 줄, scorer의 host별 조회 실패 줄을 파싱한다. `Degraded:` 줄은 trace에서 센 값과 대조한다. judge의 UNJUDGED는 `page:`와 `fetch-error:`로 나눠 센다.
- **WebFetch rate limit:** `-j 2`면 judge의 `fetch-error`가 거의 없다.
- **WebSearch 한도 (2026-12-01):** 한 세션의 WebSearch는 200회이고, 그 세션의 workflow agent가 모두 나눠 쓴다. blind judge 수집 33문항은 한 세션에 들어가지 않는다. 남는 문항은 별도 headless 세션(`claude -p --model haiku`)에서 수집한다. 그 세션에는 파일 쓰기 권한(`Edit(...)` 규칙)이 없으면 쓰기가 거부되므로, 레코드를 출력하게 하고 파일은 호출한 쪽에서 쓴다.
- **GitHub 조회 한도:** 비인증 `api.github.com`은 시간당 60회다. arms, `contrast.py`, `arms.py analyze`를 연달아 돌리면 na/co 풀에서 바닥나 scorer가 exit 4로 멈추거나 star 신호 없이 점수를 매긴다. 성공한 조회는 `~/.cache/srcscore`에 남으므로, 한도가 풀린 뒤 다시 돌린다.
- **모델(2026-10-27 결정):** Opus는 고성능이 꼭 필요할 때만 쓴다. arms main은 Sonnet, blind judge와 union labeller는 Sonnet이다. Haiku는 skill의 judge·WebFetch 요약기와 오류가 겹치므로 라벨링에 쓰지 않는다.
- **임시 폴더:** scratchpad는 재부팅 때 지워진다. 실행 로그와 중간 파일은 `policy-eval/runs/`(추적 안 됨)에 둔다.
