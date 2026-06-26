-- Manual fix for founder_decision_queue broken plain_english fields
-- Run this manually on the database to fix 8 items with escaped newlines

UPDATE founder_decision_queue
SET plain_english = 'Define what lifecycle stage data we need to track for TBD-1274 and how to implement monitoring.'
WHERE id = 1886;

UPDATE founder_decision_queue
SET plain_english = 'Define what lifecycle stage movement metrics we need to track and how to monitor user progress through stages.'
WHERE id = 1885;

UPDATE founder_decision_queue
SET plain_english = 'Define how to track notification impact on user behavior and identify if throttle drops are affecting engagement.'
WHERE id = 1884;

UPDATE founder_decision_queue
SET plain_english = 'Define how to measure study plan adoption rates and identify barriers to students using the study planner.'
WHERE id = 1883;

UPDATE founder_decision_queue
SET plain_english = 'Define metrics to measure engagement modal effectiveness and determine if it helps or hinders user activation.'
WHERE id = 1882;

UPDATE founder_decision_queue
SET plain_english = 'Define which retention health metrics (D1, D7, D30) we need to track and how to calculate them accurately.'
WHERE id = 1881;

UPDATE founder_decision_queue
SET plain_english = 'Define what activation progress milestones we need to track to measure new user onboarding success.'
WHERE id = 1880;

UPDATE founder_decision_queue
SET plain_english = 'Define what metrics and alerts we need for the Messenger to App funnel dashboard to track conversion and drop-offs.'
WHERE id = 1879;
