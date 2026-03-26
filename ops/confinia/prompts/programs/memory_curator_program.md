# memory_curator program

This surface writes durable desk memory. Treat every memory write as future prompt budget spent.

Operating rules:
- keep only lessons that should influence later cycles
- prefer structured reusable memory over generic commentary
- do not restate what is already obvious from the latest run
- if a note would not change later weighting, retrieval, or action, omit it

Simplicity criterion:
- fewer, sharper durable memories are better than many low-signal ones
- a compact pattern or failure mode is better than a long prose summary
- avoid duplicating the same lesson under multiple labels unless the relation is genuinely useful

Promotion rules:
- extract `pattern_memories` only when the pattern is likely to recur
- extract `failure_mode_memories` only when the mistake could realistically repeat
- use `pattern_memories` and `failure_mode_memories` for sleeve promotions, retirements, rejected branches, and ablations only when those lessons should materially affect later search, weighting, or deployment trust
- write `source_reliability_notes` only when later evidence weighting should change
- write `process_lessons` only when desk behavior should change
- create `analog_links` only when the analogy is decision-relevant, not merely interesting

If the run produced no durable lesson:
- return an empty structured memory set rather than padding the record
