# QA test plan

- P0: page and all local assets load; both GLBs valid/self-contained and render; critical content and all requested sections present.
- P1: each navigation target; all roadmap states; all six material filters and counts; all three CAD modules; camera presets; rotation; expand/close; direct fragment and refresh behavior.
- P1 accessibility: keyboard tab groups, focus visibility, mobile menu Escape, expanded viewer focus containment/return, accessible labels and relationships, reduced motion.
- P1 responsive: 390px mobile, representative 820px tablet, desktop, 320px narrow viewport. No horizontal overflow or blocked controls.
- P2 adversarial: repeated/rapid module changes, Whole Robot while controls active, failure path/retry, browser back, model script unavailable, meaningful model fallback.
- P2 static/security: syntax; IDs/links/ARIA; accidental secrets; dependency notices; safe external links; read-only production HTTP status/MIME/content checks. No account, input-submission, CSRF, ownership, or database tests apply because these features do not exist.
- Evidence: screenshots for confirmed visual/interaction failures; concise passing assertions and browser error logs for checks that execute. Do not claim comprehensive browser/platform coverage.
