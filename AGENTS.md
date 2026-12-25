# Code-only changes

- Never modify the user's review or catalog data. This includes drafts, active review state, decisions, history, PDFs, extraction caches, and exported records. Do not restore, migrate, reopen, or roll back reviews.
- Fix import problems in the importer, AI instructions, or review code. Leave existing records and the decision to reimport to the user.
- Run tests that write data only in isolated temporary workspaces with test fixtures. Treat the user's data as read-only.
