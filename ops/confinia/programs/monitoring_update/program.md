+++
program_kind = "monitoring_update"
title = "Monitoring Update"
objective = "Review whether current monitoring theses materially changed without re-running a full decision committee."

[execution]
force_review_only = true
max_cases_per_run = 1
max_case_budget = 1
max_review_cases_per_run = 1
max_rounds = 1
max_follow_up_roles = 1
max_parallel_roles = 1
editor_mode = "never"
skeptic_mode = "conditional"
memory_curator = true
desk_chief = true

[routes]
market_regime = ["regime_scout", "flow_scout"]
options_surface = ["options_scout"]
macro_regime = ["macro_scout"]
portfolio_interaction = ["portfolio_scout"]
hypothesis_followup = ["regime_scout", "options_scout"]
review_queue = ["regime_scout"]
cross_context_research = ["regime_scout", "macro_scout"]
packet_freshness = ["flow_scout"]

[review_routes]
market_regime = ["regime_scout"]
options_surface = ["options_scout"]
macro_regime = ["macro_scout"]
portfolio_interaction = ["portfolio_scout"]
hypothesis_followup = ["regime_scout"]
review_queue = ["regime_scout"]
cross_context_research = ["macro_scout"]
packet_freshness = ["flow_scout"]

[success]
require_decision = true
require_invalidation = false
require_monitoring_plan = true
allow_abstention = true
+++

This mandate is for bounded review, not a full fresh exploration cycle.

Do the minimum work needed to answer:
- did the monitored thesis materially change?
- should sleeve emphasis, hedge stance, or deployment shaping materially change?
- should the case stay open, escalate, or go back to sleep?
