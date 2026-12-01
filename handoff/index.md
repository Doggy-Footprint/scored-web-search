File: f8f67e437a0cc59f-mobile-skill-zip-cicd.md
Summary: 모바일용 skill zip을 master push 시 GitHub Action으로 배포하는 작업 인계
Related Files: skills/scored-web-search/SKILL.md, README.md, .claude-plugin/plugin.json, .github/workflows/skill-zip.yml, scripts/publish_release.sh
Related Symbols: srcscore_core.fetchers
---
File: be76cb7418ff8904-pending-evals.md
Summary: 확인된 eval 실행 환경(WebSearch·GitHub 한도 포함). 2026-12-01 실행으로 대기 항목 없음
Related Files: policy-eval/METHODOLOGY.md, policy-eval/probe, policy-eval/contrast.py, policy-eval/arms.py, policy-eval/fidelity/pagetext.py, skills/scored-web-search/SKILL.md, skills/scored-web-search/scripts/modes/non_academic.json, skills/scored-web-search/scripts/modes/community_opinion.json, skills/scored-web-search/scripts/modes/official_docs.json
Related Symbols: srcscore_core.scoring.official_claim, srcscore_core.scoring.merge_same_paper, srcscore_core.cli.main, srcscore_core.fetchers.LOOKUP_HOSTS, arms.extract, arms.degraded_traced, arms.degraded_check, srcscore_core.policy.validate_policy, srcscore_core.identifiers.fetch_url, srcscore_core.io_format.render_compact
---
File: 599a859dd32c2d8b-skill-followups.md
Summary: 2026-12-01 eval에서 드러난 skill 문제(GitHub 토큰, Verify 미실행, judge 누락, Degraded 불일치, na/co recall)와 issue #4·#5 정리
Related Files: skills/scored-web-search/scripts/srcscore_core/fetchers.py, skills/scored-web-search/SKILL.md, skills/scored-web-search/scripts/modes/official_docs.json, policy-eval/arms.py, README.md
Related Symbols: srcscore_core.fetchers.FAILURES, srcscore_core.fetchers.LOOKUP_HOSTS, arms.degraded_traced
