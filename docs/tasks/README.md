<!-- Changed by client QA (Nov 20) #1-#7: added the pointer to docs/decisions.md; the briefs below carry the details. -->

# Task briefs

One brief per person. Each `### [Must]` / `### [Stretch]` heading is one GitHub issue
(`python scripts/create_issues.py --apply` creates them all).

| Person | Slice | Brief |
| --- | --- | --- |
| Dat | Auth, accounts, email + notifications | [dat.md](dat.md) |
| Son | Organizations, roles, provider settings, platform admin | [son.md](son.md) |
| Lull | Catalog, search, availability, reservation creation | [lull.md](lull.md) |
| Minh | Loan lifecycle: review, pickup, return, inspection, jobs, history | [minh.md](minh.md) |
| Kamran | Misc: repo, CI, reviews, integration, demo | (manages the board) |

Client QA answers (Nov 20) are already folded into the briefs; the full list is in
[../decisions.md](../decisions.md).

## How to read a brief

- **Must** = needed for the Dec 7 demo. **Stretch** = only after all your Musts are merged.
- **Due** = merged into `develop`, not "started".
- **API sketch** = a suggestion. You may change names/shapes, but then update the issue so
  whoever calls your code knows. Anything marked *contract* is something another person is
  coding against right now: change it only after telling them.
- **Done when** = what the reviewer checks. SRS IDs (e.g. `BR-RES-06`) point to the exact rule.
- **Your call** = genuinely yours. Pick the library, the UI, the table layout, the tests.

## Rules nobody gets to skip

These come from the SRS security/privacy chapters and are easy to get wrong:

1. Every endpoint checks the user and role **on the server** with `CurrentUser` /
   `require_org_role` / `require_provider_role`. Hiding a button is not a check (AUTH-PERM-08).
2. Something the user may not see -> **404**, not 403, so its existence isn't leaked (AUTH-PERM-12).
3. Never return password hashes, TOTP secrets, tokens, or other people's emails/student IDs.
4. Times: store UTC `timestamptz`, compute business days/hours in KST, use `app.core.time.utcnow()`.
5. A failure must never look like success (INT-COMM-05): no `try/except: pass`, no optimistic
   "Done!" toasts before the API says 2xx.
6. Multi-step state changes happen in **one transaction**: either everything commits or nothing.
7. Retrying the same request must not create duplicates (NFR-QUALITY-01).