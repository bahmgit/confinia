+++
program_kind = "decision_review"
title = "Decision Review"
objective = "Answer the current decision problem with the smallest committee that can do it well."

[execution]
max_cases_per_run = 2
max_case_budget = 4
max_cross_context_cases_per_run = 1
max_hypothesis_cases_per_run = 1
max_domain_cases_per_run = 1
max_review_queue_cases_per_run = 1
max_review_cases_per_run = 2
max_rounds = 1
max_follow_up_roles = 1
max_parallel_roles = 2
editor_mode = "conditional"
skeptic_mode = "conditional"
memory_curator = true
desk_chief = true

[routes]
market_regime = ["regime_scout", "flow_scout", "macro_scout", "portfolio_scout"]
options_surface = ["options_scout", "flow_scout", "portfolio_scout"]
macro_regime = ["macro_scout", "regime_scout", "portfolio_scout"]
portfolio_interaction = ["portfolio_scout", "flow_scout", "options_scout"]
hypothesis_followup = ["regime_scout", "options_scout", "portfolio_scout"]
review_queue = ["regime_scout", "macro_scout"]
cross_context_research = ["regime_scout", "macro_scout", "flow_scout"]
packet_freshness = ["flow_scout", "macro_scout"]

[review_routes]
market_regime = ["regime_scout", "flow_scout"]
options_surface = ["options_scout", "flow_scout"]
macro_regime = ["macro_scout", "regime_scout"]
portfolio_interaction = ["portfolio_scout"]
hypothesis_followup = ["regime_scout", "options_scout"]
review_queue = ["regime_scout"]
cross_context_research = ["regime_scout", "macro_scout"]
packet_freshness = ["flow_scout"]

[success]
require_decision = true
require_invalidation = true
require_monitoring_plan = true
allow_abstention = true
+++

Work the current decision problem as a bounded mandate.

Priority:
- answer the live question clearly
- decide whether promoted or challenger sleeves, deployment weights, or hedge posture should materially change
- preserve the strongest dissent
- surface only scarce action, monitoring, or deployment changes
- avoid ornamental committee expansion

If the first round already resolves the issue clearly, do not ask for more dialogue just to appear thorough.
