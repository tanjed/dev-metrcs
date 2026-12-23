# Expected output on fixtures (hand-derived from n8n/fixtures/seed.sql) — verified 2026-12-23 against the own-schema SQL.
# PR keys below are the old short numbers 101-112 (now 9000101-9000112). Oversized = 30+ files (PR 102 = 40 files, was 1100 LOC); stale-business-day count depends on today's weekday.
# metrics_tickets: Alice done3 bugs1 doing1 points8 cycle3.5 doneNoPR1; Bob done1 notStarted2 points13 cycle4; Carol done2 bugs1 doing1 points3 cycle2 doneNoPR1 openWithMergedPR1; Dan doing1.
Aliases (by name): DEV_01 Alice, DEV_02 Bob, DEV_03 Carol, DEV_04 Dan, DEV_05 Eve.
metrics_devs: Alice feat1 aband1 repeat1 pickupP50 40 reviews 3/3; Bob feat1 oversized1 repeat1 pickup 165 reviews 3/4;
Carol feat1 hotfix1 explicit_rb1 pickup 20 reviews 3/3; Dan feat1 stale1 open1 pickup 500 reviews 1/1; Eve feat1 draft1 reviews 1/1.
Total review comments in window = 12 (shares 25/33.3/25/8.3/8.3).
metrics_rework: PR107 same_branch_repeat root 102 gap 1.0; PR108 explicit_post_rollback; PR112 same_branch_repeat root 111 gap 16.0.
metrics_flagged: oversized PR102 (1100 LOC); stale PR104 (7 business days).
