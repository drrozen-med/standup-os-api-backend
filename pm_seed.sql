-- Shani 24/7 PM — Comprehensive Seed Data
-- Q2 2026 Stickiness Sprint (Apr 6 → Jul 6)
-- Run against: pnle_philippines (StandupOS Postgres)
--
-- Sources:
--   - Issue #1088: Q2 2026 Roadmap — Stickiness Sprint
--   - Issue #1116: Student Cohort Retention Dashboard (DAU fix, retention metrics)
--   - seed_pm_data.py: existing seed (3 goals, 3 objectives)
--
-- TBD = estimated from incomplete data, to be updated when PostHog data available
-- All numeric values are decimals/fraction (e.g. 0.36 = 36%)

-- Clear existing seed (reset for fresh run)
DELETE FROM pm_sprint_objectives WHERE sprint_name = 'stickiness-sprint-2026-q2';
DELETE FROM pm_goals WHERE owner = 'shani';

-- ─────────────────────────────────────────────────────────────────
-- PM_GOALS — 7 north stars for NurseBridge stickiness
-- ─────────────────────────────────────────────────────────────────

INSERT INTO pm_goals (type, title, metric, target_value, current_value, owner, status) VALUES
  -- Retention
  ('retention',    'D7 Retention ≥ 36%',                           'd7_retention_rate',    0.36, 0.31, 'shani', 'active'),
  ('retention',    'D30 Retention ≥ 15%',                         'd30_retention_rate',    0.15, 0.08, 'shani', 'active'),  -- TBD estimate
  -- DAU
  ('stickiness',   'DAU ≥ 400 by Jul 6',                          'dau',                 400.0, 18.0, 'shani', 'active'),  -- 18 from roadmap baseline, target from Phase 4 gate
  -- Engagement
  ('engagement',   'Session Completion Rate ≥ 60%',                'session_completion_pct', 0.60, 0.42, 'shani', 'active'),
  ('engagement',   'WAU/MAU Stickiness ≥ 10% by Jul 6',           'wau_mau_ratio',        0.10, 0.004, 'shani', 'active'),  -- 0.4% from roadmap
  -- Funnel
  ('stickiness',   'Shoulder Tap Conversion ≥ 40%',               'shoulder_tap_conv_pct',  0.40, 0.28, 'shani', 'active'),  -- TBD estimate
  ('stickiness',   'Wake-up Nudge Conversion ≥ 30%',              'wake_up_conv_pct',       0.30, 0.22, 'shani', 'active');  -- TBD estimate

-- ─────────────────────────────────────────────────────────────────
-- PM_SPRINT_OBJECTIVES — Q2 2026 Stickiness Sprint
-- Phase 1 gate PASSED (Apr 6–20) — mark as achieved
-- Phase 2 ACTIVE (Apr 20–May 4)
-- Phase 3 planned (May 4–Jun 1)
-- Phase 4 planned (Jun 1–Jun 29)
-- ─────────────────────────────────────────────────────────────────

INSERT INTO pm_sprint_objectives (sprint_name, phase, title, metric, target, current_value, deadline, status) VALUES

  -- PHASE 1: COMPLETE (gate passed Apr 6)
  ('stickiness-sprint-2026-q2', 'phase1',
   'Wire PostHog feature flags via /decide (A/B unblocker)',
   'Feature flag delivery latency', 1.0, 1.0,
   '2026-04-20', 'achieved'),

  ('stickiness-sprint-2026-q2', 'phase1',
   'Personalized Wrong-Answer Mastery Loop — spaced repetition of missed MCQs',
   'Wrong-answer re-attempt rate', 0.65, 0.65,
   '2026-04-20', 'achieved'),

  ('stickiness-sprint-2026-q2', 'phase1',
   'Throttle + identity wiring for push notifications',
   'Throttle wiring complete', 1.0, 1.0,
   '2026-04-20', 'achieved'),

  ('stickiness-sprint-2026-q2', 'phase1',
   'Micro-card decks (flashcard SCL primitive)',
   'Micro-cards deployed', 1.0, 1.0,
   '2026-04-20', 'achieved'),

  -- PHASE 2: ACTIVE (Apr 20–May 4) — Gate: DAU ≥ 50, stickiness ≥ 1.2%
  ('stickiness-sprint-2026-q2', 'phase2',
   'Streak push live in production (≥100 users behind throttle)',
   'Streak push users', 100.0, 0.0,
   '2026-05-04', 'active'),

  ('stickiness-sprint-2026-q2', 'phase2',
   'Daily 5-min "Today''s Deck" home screen push at 19:00 PHT',
   'Daily deck push active', 1.0, 0.0,
   '2026-05-04', 'active'),

  ('stickiness-sprint-2026-q2', 'phase2',
   'Streak nudge copy 3-way A/B test (Variant B fix)',
   'A/B test variant win rate', 0.50, 0.0,
   '2026-05-04', 'active'),

  ('stickiness-sprint-2026-q2', 'phase2',
   'Med-Surg Ch 1–7 → flashcard decks',
   'Decks deployed', 7.0, 0.0,
   '2026-05-04', 'active'),

  ('stickiness-sprint-2026-q2', 'phase2',
   'WTP signals — 100 sessions captured via feedback modal',
   'WTP survey responses', 100.0, 0.0,
   '2026-05-04', 'active'),

  -- PHASE 3: Personalization (May 4–Jun 1) — Gate: DAU ≥ 150, stickiness ≥ 3.6%
  ('stickiness-sprint-2026-q2', 'phase3',
   'Lifecycle stages implementation (#1081)',
   'Lifecycle stages active', 1.0, 0.0,
   '2026-06-01', 'active'),

  ('stickiness-sprint-2026-q2', 'phase3',
   'Credit Economy integration (#1079/#1080)',
   'Credit economy live', 1.0, 0.0,
   '2026-06-01', 'active'),

  ('stickiness-sprint-2026-q2', 'phase3',
   'A/B framework fully activated',
   'A/B experiments running', 3.0, 0.0,
   '2026-06-01', 'active'),

  -- PHASE 4: Quality + Moat (Jun 1–Jun 29) — Gate: DAU ≥ 400, stickiness ≥ 10%, ≥ 5 paying customers
  ('stickiness-sprint-2026-q2', 'phase4',
   'Content quality pipeline (#1085)',
   'Content quality score', 1.0, 0.0,
   '2026-06-29', 'active'),

  ('stickiness-sprint-2026-q2', 'phase4',
   'Social proof finished (#1084)',
   'Social proof active', 1.0, 0.0,
   '2026-06-29', 'active'),

  ('stickiness-sprint-2026-q2', 'phase4',
   'Premium soft launch (≥5 paying customers)',
   'Paying customers', 5.0, 0.0,
   '2026-06-29', 'active');