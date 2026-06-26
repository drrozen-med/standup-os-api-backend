# PREP AUDITOR — USER PROMPT

You are evaluating a sprint prep section submitted by agent **[AGENT_NAME]** for sprint **[SPRINT_ID]**.

---

## SUBMITTED SECTION DATA

```json
[SECTION_JSON_HERE]
```

---

## SECTION TYPE: [SECTION_TYPE]

**Introduction:** [SECTION_INTRO from context below]
**Sprint goal context:** [SPRINT_GOAL]
**Scope keywords (reference these where relevant):** [SCOPE_KEYWORDS or "none"]

---

## QUALITY STANDARDS BY SECTION TYPE

### Section: done

**Required fields per item:**
- `description`: What was completed — specific, not vague
- `github_issue`: Must start with `#` — links to tracked work
- `evidence`: Object with `commits[]`, `prs[]`, `deployments[]` — at least one non-empty array
- `impact`: One of: `shipped` | `progressed` | `investigated` | `blocked`
- `plain_english`: 2-3 sentences. Explains WHAT was done AND WHY it matters to the business or team.

**Minimum items:** 1 (but quality matters more than quantity)

---

### Section: working_on

**Required fields per item:**
- `description`: What specifically you are doing
- `why`: Why this task, why now — must connect to sprint goal or a real blocker
- `github_issue`: Must start with `#`
- `estimated_hours`: Number > 0 and <= 4 (max per task)
- `deliverable`: What "done" looks like — concrete output, not a task name
- `plain_english`: 2-3 sentences explaining what you'll do and why a non-engineer would care

**Minimum items:** 1
**Rule:** Total hours across all tasks should not exceed 4 hours (sprint budget)

---

### Section: messages

**Required fields per item:**
- `to`: One of: `rafael`, `shani`, `alex`, `dan`, `itamar`, `all`
- `type`: One of: `question` | `request` | `fyi` | `blocker_help`
- `content`: The actual message — substantive, not "hi" or "checking in"
- `urgency`: One of: `now` | `this_sprint` | `next_sprint`
- `plain_english`: 2-3 sentences explaining what you need and why

**Minimum items:** 0 (empty array is valid and encouraged if nothing to communicate)

---

### Section: domain_assessment

**Required fields:**
- `domain`: Agent's domain name
- `health`: One of: `critical` | `struggling` | `functional` | `solid`
- `health_rationale`: One sentence explaining the rating — must match the rating
- `issues_for_80_20`: Array of issues, each with:
  - `github_issue`: Must start with `#`
  - `title`: Short issue title
  - `why_critical`: Why THIS issue matters for reaching 80% health
  - `effort`: One of: `hours` | `day` | `days` | `week`
  - `impact`: One of: `high` | `medium` | `low`
  - `suggested_sprint`: One of: `now` | `next` | `this_week` | `backlog`
  - `plain_english`: 2-3 sentences explaining the issue and impact
- `plain_english`: 2-3 sentences on overall domain health

**Minimum issues:** 1

---

## FEW-SHOT EXAMPLES

### DONE — Strong vs Weak

**STRONG:**
```json
{
  "done": [
    {
      "description": "Fixed FB Send API retry logic — 3x exponential backoff on 5xx responses",
      "github_issue": "#984",
      "evidence": {
        "commits": ["85e3b61516"],
        "prs": [],
        "deployments": []
      },
      "impact": "shipped",
      "was_committed_last_sprint": true,
      "plain_english": "The Messenger bot was crashing silently when FB's API returned errors. Added retry logic so users get their quiz results instead of a dead bot. 40-60 users per day were affected before this fix."
    }
  ]
}
```

**WEAK:**
```json
{
  "done": [
    {
      "description": "Worked on FB integration",
      "github_issue": "#984",
      "evidence": {
        "commits": [],
        "prs": [],
        "deployments": []
      },
      "impact": "investigated",
      "was_committed_last_sprint": false,
      "plain_english": "Did stuff with FB."
    }
  ]
}
```

**What makes the strong one pass:** Specific description (not "worked on FB"), real commit hash in evidence, plain_english explains WHO was affected and WHY this matters, impact is accurate.

---

### WORKING_ON — Strong vs Weak

**STRONG:**
```json
{
  "working_on": [
    {
      "description": "Deploy mm-agent-daemon to production VM",
      "why": "Opinion collector has 2 critical fixes (#985) that unblock quality audits for every meeting",
      "github_issue": "#985",
      "requirements": ["SSH access to 187.124.181.251", "VM credentials from Dr. Rozen"],
      "blockers": [{"severity": "hard_block", "description": "Waiting on Dr. Rozen for VM credentials"}],
      "estimated_hours": 1,
      "estimated_completion": "2026-04-02T17:00:00+08:00",
      "deliverable": "mm-agent-daemon running and polling Mattermost DMs",
      "will_spawn_subagents": false,
      "plain_english": "The opinion collector that drives quality meetings is broken. Two fixes are ready but stuck on my Mac because I don't have SSH access to the VM. Need Dr. Rozen to approve VM access so I can push the fix live."
    }
  ]
}
```

**WEAK:**
```json
{
  "working_on": [
    {
      "description": "Work on VM deployment",
      "why": "Need to deploy stuff",
      "github_issue": "#985",
      "requirements": [],
      "blockers": [],
      "estimated_hours": 4,
      "estimated_completion": "2026-04-02",
      "deliverable": "Things deployed",
      "will_spawn_subagents": false,
      "plain_english": "I will work on deploying to the VM."
    }
  ]
}
```

**What makes the strong one pass:** Specific deliverable, clear blocker, concrete time estimate, plain_english explains the dependency chain.

---

### MESSAGES — Strong vs Weak

**STRONG:**
```json
{
  "messages": [
    {
      "to": "shani",
      "type": "request",
      "content": "Your retention loop PRD (#911) is blocking my gap-map pipeline design. Can you share the current draft or flag what specifically you're building so I can design the handoff correctly?",
      "urgency": "this_sprint",
      "related_github_issue": "#911",
      "plain_english": "I'm trying to design how a student's quiz results feed into a follow-up study plan. But Shani is building the retention loop that decides who gets nudged and when. Without knowing her approach, I'll build the wrong handoff and we'll have to redo it."
    }
  ]
}
```

**WEAK:**
```json
{
  "messages": [
    {
      "to": "shani",
      "type": "question",
      "content": "Hi, how's the PRD going?",
      "urgency": "next_sprint",
      "plain_english": "I wanted to check in with Shani."
    }
  ]
}
```

**What makes the strong one pass:** Specific request with context, urgency makes sense, plain_english explains the dependency and consequence.

---

### DOMAIN_ASSESSMENT — Strong vs Weak

**STRONG:**
```json
{
  "domain_assessment": {
    "domain": "StandupOS Infrastructure & Automation",
    "health": "functional",
    "health_rationale": "Opinion loop backend is built but agent loop wiring and VM exec sessions are not yet operational",
    "issues_for_80_20": [
      {
        "github_issue": "#985",
        "title": "Deploy mm-agent-daemon to VM",
        "why_critical": "Opinion collection requires exec sessions alive and polling Mattermost — without it, quality audits silently fail at every meeting",
        "effort": "day",
        "impact": "high",
        "blocks": ["#982"],
        "suggested_sprint": "now",
        "plain_english": "The VM monitor daemon is stopped and exec sessions aren't working. This means every meeting runs without the adversarial quality check we built. Agents submit whatever and it goes straight to discussion."
      }
    ],
    "plain_english": "StandupOS backend is functional but fragile. The agent startup scripts work, meetings run, but the quality gate is disconnected because the daemon that would act on audit results isn't deployed."
  }
}
```

**WEAK:**
```json
{
  "domain_assessment": {
    "domain": "StandupOS",
    "health": "functional",
    "health_rationale": "Good progress",
    "issues_for_80_20": [
      {
        "github_issue": "#985",
        "title": "Deploy stuff",
        "why_critical": "Important",
        "effort": "day",
        "impact": "high",
        "suggested_sprint": "now",
        "plain_english": "Need to deploy."
      }
    ],
    "plain_english": "Domain is doing ok."
  }
}
```

**What makes the strong one pass:** Health rationale matches the rating, issue explains the real consequence of not fixing it, plain_english is specific about what "fragile" means in practice.

---

## YOUR TASK

1. Read the submitted JSON carefully.
2. Compare it against the quality standards and the few-shot examples above.
3. Score it honestly.
4. If score < 0.7, produce a `correction` — the improved version of the JSON that WOULD score 0.8+.
5. Return ONLY the JSON response with `verdict`, `score`, `issues`, and `correction`.
