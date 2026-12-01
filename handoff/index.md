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
Summary: 2026-12-01 eval과 2026-12-02 persona QA에서 남은 skill 문제(마지막 라운드 judge 누락, Degraded 오기, GitHub 한도, Reddit 미수집, 날짜·PMC 신호, policy tier 기록; na/co recall은 issue #16)
Related Files: skills/scored-web-search/scripts/srcscore_core/fetchers.py, skills/scored-web-search/SKILL.md, skills/scored-web-search/scripts/modes/official_docs.json, policy-eval/arms.py, README.md, skills/scored-web-search/scripts/srcscore_core/identifiers.py, skills/scored-web-search/scripts/srcscore_core/io_format.py, skills/scored-web-search/scripts/srcscore_core/scoring.py, skills/scored-web-search/references/judge-rubric.md
Related Symbols: srcscore_core.fetchers.FAILURES, srcscore_core.fetchers.LOOKUP_HOSTS, arms.degraded_traced, srcscore_core.io_format.render_compact, srcscore_core.scoring._recency_date, srcscore_core.identifiers.GITHUB_RE
