---
name: ship-roadmap-item
description: Ship an EmploymentMaxxing phase-2 roadmap item once it is built and gated. Covers updating DECISIONS, CHANGELOG, README, ROADMAP and PROGRESS, committing as the owner with the attribution trailer, pushing, opening the pull request in the built-in browser pane (the GitHub CLI isn't installed), reading CI on the checks page, merging, and syncing main. Use it whenever the owner says "commit", "push", "open the PR", "merge", "ship it" or "move to the next item" about a roadmap branch, even if they name only one of those steps. It doesn't run the quality gate itself; milestone-gate does.
---

# Ship a roadmap item

Phase 2 (`docs/ROADMAP.md`) works one item per branch and pull request. Shipping one involves a fixed
set of steps with a few traps that cost time. This skill covers the steps from "the gate passed" to
"main has it and the ROADMAP says so".

**The owner decides when anything leaves the computer.** CLAUDE.md and the ROADMAP say not to push,
open a PR or merge without the owner's go-ahead. In December 2026 the owner gave a standing one:
commit, push, open the PR and merge each item once the full gate passes and CI is green, without
asking each time. Still ask first before spending the owner's money (board finder runs), for
decisions the docs mark as the owner's, and for new scope.

## 1. Docs, before the commit

The gate report and the docs travel in the same PR as the code, so reviewers see the whole change.

- `docs/DECISIONS.md`: a new `D-<next number>` entry above the newest one (the file is newest first):
  context, decision, consequence, tagged `phase 2 <item>`.
- `CHANGELOG.md`: a bullet under `## [Unreleased]` in an `### Added (phase 2)` or
  `### Changed (phase 2)` section, written for the people who use the app, not for developers.
- `README.md`: only where a user would notice (a new page, setting or button).
- `docs/ROADMAP.md`: tick the item (`- [x]`) and add `(Branch \`phase2/<name>\`, D-<n>.)`. Also
  replace the previous item's branch note with its PR number (`(PR #<n>, D-<n>.)`), now that it's known.
- `PROGRESS.md`: rewrite "Where to pick up" (what merged, what is on which branch, what's next) and
  add a gate report at the top of "Gate reports": the gate result line, what changed, and anything
  checked by eye.

**Working on two branches at once** (building the next item while CI runs on this one): start the
next branch from `main` and commit its code, but write its docs only after rebasing it onto the
updated `main`. All five doc files change in every item, so docs written early always conflict.

**Line endings:** `core.autocrlf=true`, so some working-tree files are CRLF and others LF. When
editing with a script, normalize to `\n`, make the edit, and write CRLF back only if the file had
it (`read_bytes`/`write_bytes`; Python's `write_text` on Windows turns every `\n` into CRLF).

## 2. Commit

- Commit as the git identity already configured: that is the owner. Don't change `user.name` or
  `user.email`.
- End the message with the attribution trailer the session gives you (a `Co-Authored-By:` line).
- Stage files by name and check the result: `git add <paths>` then `git status --short`. Note that
  `git add <paths> -u` stages only files git already tracks, so new files are silently left out.
- Message: a short title naming the item (`Add the Today page (phase 2 item 6)`), then a paragraph
  on what changed for the user.
- Docs-only follow-up commits can carry `[skip ci]` to save time; CI is free (public repository,
  D-104). The commit that CI needs to check must not.

## 3. Push and open the pull request

```bash
git push -u origin phase2/<name>
```

The GitHub CLI isn't installed. Open the PR in the built-in browser pane, which is signed in to
GitHub as the repository owner:

`https://github.com/1Elliot1/employmentMaxxing/compare/main...phase2/<name>?expand=1`

- **Title:** the item, e.g. `Rename a company (phase 2 C1)`.
- **Body:** what changed for the user, the decision number, the tests added, and the gate result.
  End with the pull-request attribution line the session gives you (e.g.
  `🤖 Generated with [Claude Code](https://claude.com/claude-code)`).
- **The body box is a React-controlled textarea:** `form_input` can show text that GitHub then drops.
  Click into the box, select all (`ctrl+a`), press Delete, then type the body. Before pressing
  "Create pull request", read the box's value with a short JavaScript check to make sure the text
  is really there.

## 4. CI

The workflow runs `run_gate.py --ci` on Linux, Windows and macOS for pull requests (about 5, 10 and
7 minutes). The repository is public, so this is free (D-104). macOS sometimes never gets a machine
("The job was not acquired by Runner of type hosted"): that's GitHub's capacity, not the code;
re-run the failed job from the run page's menu.

- Check `https://github.com/1Elliot1/employmentMaxxing/pull/<n>/checks` now and then, between other
  work (exploring or building the next item). Don't set up polling loops. The app's PR-watching
  tools don't recognize this repository, so these manual checks are the way.
- On failure, read the job's "Show gate report" step, or the report artifact, in the page.
- **When jobs never start for billing** ("recent account payments have failed or your spending
  limit needs to be increased"), the repository has probably gone private again. Run the Linux gate
  in WSL instead (milestone-gate skill, "On Linux") and put its result in the PR's gate notes.
  Don't raise the spending limit or ask to: that's the owner's money, and they've said no (D-102).

## 5. Merge and sync

Only once the full gate has passed on the owner's machine (Q11 on mains power; on battery it can
run slow) and CI is green on Linux and Windows, and on macOS unless GitHub had no machine for it
after a re-run (say so in PROGRESS). The checks aren't required by branch protection, so GitHub will
let you merge a red PR. Check before clicking.

1. On the PR page, scroll to "Merge pull request" and click it. The repository uses merge commits
   (`Merge pull request #<n> from 1Elliot1/<branch>`).
2. Click "Confirm merge".
3. Confirm from the terminal rather than the page:
   ```bash
   git fetch origin && git log --oneline -3 origin/main
   git switch main && git pull --ff-only
   ```
4. Rebase any branch started from the old `main` (`git switch <branch> && git rebase main`), then
   write its docs (step 1).

## 6. Hand-off

Tell the owner: the PR link, what CI showed on each system (and whether macOS ran), the merge commit, and what's
next on the ROADMAP. The next item's push and PR need their own go-ahead.
