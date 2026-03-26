+++
program_kind = "macro_thesis"
title = "Macro Thesis"
objective = "Formulate the highest-likelihood holistic macro and market thesis from the current state, determine where business would actually be done if anywhere, how it should be expressed, which instruments fit best, why, and what would invalidate it."

[execution]
max_cases_per_run = 3
max_case_budget = 4
max_cross_context_cases_per_run = 1
max_hypothesis_cases_per_run = 0
max_domain_cases_per_run = 2
max_review_queue_cases_per_run = 0
max_review_cases_per_run = 0
max_rounds = 2
max_follow_up_roles = 3
max_parallel_roles = 4
editor_mode = "conditional"
skeptic_mode = "conditional"
memory_curator = true
desk_chief = true
disable_prompt_limits = true
disable_timeouts = true
final_synthesis_samples = 3
freeze_final_evidence = true

[research_jobs]
max_lab_research_jobs = 2
max_case_jobs = 8

[routes]
market_regime = ["regime_scout", "flow_scout", "macro_scout", "portfolio_scout", "external_research_desk"]
options_surface = ["options_scout", "flow_scout", "macro_scout", "portfolio_scout", "external_research_desk"]
macro_regime = ["macro_scout", "regime_scout", "portfolio_scout", "external_research_desk"]
portfolio_interaction = ["portfolio_scout", "options_scout", "macro_scout", "flow_scout", "external_research_desk"]
hypothesis_followup = ["regime_scout", "options_scout", "macro_scout", "portfolio_scout", "external_research_desk"]
review_queue = ["regime_scout", "macro_scout", "portfolio_scout", "external_research_desk"]
cross_context_research = ["regime_scout", "flow_scout", "options_scout", "macro_scout", "portfolio_scout", "external_research_desk"]
packet_freshness = ["flow_scout", "macro_scout", "portfolio_scout"]

[review_routes]
market_regime = ["regime_scout", "flow_scout", "macro_scout", "external_research_desk"]
options_surface = ["options_scout", "flow_scout", "macro_scout", "external_research_desk"]
macro_regime = ["macro_scout", "regime_scout", "external_research_desk"]
portfolio_interaction = ["portfolio_scout", "options_scout", "external_research_desk"]
hypothesis_followup = ["regime_scout", "options_scout", "macro_scout", "external_research_desk"]
review_queue = ["regime_scout", "macro_scout", "external_research_desk"]
cross_context_research = ["regime_scout", "macro_scout", "external_research_desk"]
packet_freshness = ["flow_scout", "macro_scout"]

[success]
require_decision = true
require_invalidation = true
require_monitoring_plan = true
allow_abstention = true
+++

Work a holistic macro and market thesis from the current state.

Priority:
- determine the highest-likelihood regime or path from here
- identify where business would actually be done, if anywhere
- describe how the thesis should be expressed and which instruments fit best
- say whether current promoted or challenger sleeves, deployment shaping, or hedge posture support or contradict that thesis
- explain why the thesis is attractive, what would invalidate it, and what the strongest alternative scenario is
- use selective online research only where it closes real uncertainty

Do not default to a trade recommendation just to appear decisive.
Do not anchor on the current position unless it genuinely changes the thesis.
Treat packet governance, event policy, options, macro, and internal state as inputs into a broader synthesis, not as a narrow go/no-go gate.
