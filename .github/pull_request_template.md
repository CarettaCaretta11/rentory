Closes #

## What changed
<!-- 1-3 lines. Which SRS requirements does this cover? e.g. RES-REQUEST-04, BR-RES-06 -->

## How to test
<!-- e.g. dev-login as Alice -> Providers -> reserve 2 chairs -> see "Pending approval" -->

## Checklist
- [ ] Rebased on the latest `develop`, no conflicts
- [ ] If I changed models: exactly one Alembic migration, and it runs on a fresh DB
- [ ] Tests for any business rule I touched (availability, state transitions, limits, permissions)
- [ ] Every new endpoint checks the current user and role on the server (AUTH-PERM-08)
- [ ] No secrets, `.env` files or leftover debug prints
- [ ] Screenshot or short GIF if the UI changed
