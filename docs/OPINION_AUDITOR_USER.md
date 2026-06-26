# Opinion Auditor — User Prompt

Evaluate the submitted opinion against the agenda item and score it.

---

## Agenda Item Being Discussed

**Title:** {agenda_item_title}
**Description:** {agenda_item_plain_english}
**Proposed by:** {agent_name}

---

## Submitted Opinion

**Position:** {position}
**Reasoning:** {reasoning}
**Evidence:** {evidence_list}
**Conditions:** {conditions_if_conditional}
**Suggestions:** {suggestions_list}
**New Ideas:** {new_ideas_list}

---

## The Empty/Skeletal Submission — Score 0.0

This is the worst possible submission. Flag it immediately:

> **Position:** accept
> **Reasoning:** Seems like a good idea.
> **Evidence:** []
> **Conditions:** N/A
> **Suggestions:** []
> **New Ideas:** []

> **Position:** reject
> **Reasoning:** I don't think this is a good idea. The risk is too high.
> **Evidence:** []
> **Conditions:** N/A
> **Suggestions:** []
> **New Ideas:** []

> **Position:** conditional
> **Reasoning:** I might support this if the team agrees it's the right approach.
> **Evidence:** []
> **Conditions:** [If everyone agrees]
> **Suggestions:** []
> **New Ideas:** []

**Why 0.0:** No substantive content. The reasoning is identical whether the position is accept, reject, or conditional — "sounds good / sounds bad / maybe." The evidence arrays are empty. No named tradeoffs, no evidence, no specific constraints. This is a placeholder submission, not a reasoned position.

---

## Strong Example — ACCEPT

> **Position:** accept
> **Reasoning:** The proposed approach of migrating the user session store to Redis is sound. The 3am incident last week (INC-2024-0892) showed that the current in-memory sessions reset on every deploy, causing 40-60 users to lose their quiz progress mid-question. Redis gives us persistence across deploys. The tradeoff — added infrastructure complexity and a new dependency — is manageable because the NurseBridge team has Redis operational experience from the caching layer we added in January. I would proceed with this sprint.
> **Evidence:** [INC-2024-0892], [Redis operational runbook — internal link]
> **Conditions:** N/A
> **Suggestions:** [Add Redis connection pool monitoring to the existing dashboard before merging]
> **New Ideas:** [Consider a Redis Sentinel setup for HA if we see connection churn in prod]

**Why it scores high:** Names the specific incident (with ID), quantifies the impact (40-60 users), explains why Redis specifically solves it, acknowledges the tradeoff honestly, cites relevant operational experience, and surfaces a monitoring suggestion that makes the approach safer.

---

## Strong Example — REJECT

> **Position:** reject
> **Reasoning:** I disagree with migrating to Redis for session storage. The operational risk of adding a new stateful service is not trivial — the Q3 migration had 3 incidents related to Redis failover configuration (INC-2024-0441, INC-2024-0447, INC-2024-0455). Before we add Redis as a session store, we need a clear failover strategy and a runbook for Redis-only data recovery. The in-memory session reset on deploy is real, but the proposed fix introduces a different class of failure mode. I would not proceed without those operational prerequisites.
> **Evidence:** [INC-2024-0441], [INC-2024-0447], [INC-2024-0455]
> **Conditions:** N/A
> **Suggestions:** [Investigate stateless session management patterns first — JWT or similar]
> **New Ideas:** [Could the "reset on deploy" behavior be fixed by warming the session cache after deploy rather than migrating state?]

**Why it scores high:** Provides a clear counter-position backed by specific incident history. Does not reject the problem — rejects the proposed solution and offers a concrete alternative. Surfaces a genuinely different angle (warming cache vs. migrating state).

---

## Strong Example — CONDITIONAL

> **Position:** conditional
> **Reasoning:** I conditionally support migrating to Redis if we include a connection pool monitoring alert (p95 latency > 50ms triggers PagerDuty) and a session recovery runbook before we merge to production. Without those two operational safeguards, a Redis failure would silently corrupt user session state — which is worse than the current in-memory reset behavior we're trying to fix.
> **Evidence:** [Redis failure modes analysis — internal doc]
> **Conditions:** [Monitoring alert deployed AND session recovery runbook reviewed by on-call before merge]
> **Suggestions:** [Add Redis to the existing health check dashboard]
> **New Ideas:** [Consider Redis Cluster mode if we see connection pool saturation in the first week]

**Why it scores high:** Names specific, checkable conditions. Explains WHY each condition matters in terms of failure mode analysis. The core position is "yes, but with operational rigor" — which is exactly what a conditional should be.

---

## Scoring Guide

| Score | Description | Criteria |
|-------|-------------|----------|
| 0.0 | Empty / Skeletal | No substantive content. Reasoning is generic. Evidence is empty. |
| 0.1-0.3 | Non-engaging | Has a position but no specific reasoning. No evidence. Placeholder language. |
| 0.4-0.6 | Partially specific | Has reasoning but misses key tradeoffs or evidence. |
| 0.7-0.85 | Ready to discuss | Specific reasoning, evidence present, acknowledges tradeoffs. Minor gaps. |
| 0.85-1.0 | Excellent | Fully specific, evidence-backed, tradeoffs named, surfaces new ideas. |

---

## Instructions

Read the submitted opinion against the agenda item. Score it honestly. Return:

```json
{
  "verdict": "ready_to_discuss | needs_revision",
  "score": 0.0-1.0,
  "issues": ["specific issue 1", "specific issue 2"],
  "correction": { ... }  // only if needs_revision
}
```

If `needs_revision`: provide a `correction` with the improved opinion that preserves the agent's core stance but sharpens the reasoning and evidence. The correction should be a fully filled-in opinion JSON — not a request to "add more detail."
