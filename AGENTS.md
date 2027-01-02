# AGENTS.md

## Agent skills

### Issue tracker

Issues live as markdown files under `.scratch/<feature-slug>/` in this repo. See `docs/agents/issue-tracker.md`.

### Domain docs

Single-context layout: one `GLOSSARY.md` at the repo root plus `docs/adr/`. See `docs/agents/domain.md`.

## Git workflow for tickets

The agent handles Git and GitHub for each `/implement` request, including when the user starts on `main`. Never commit directly to `main`.

### Preserve Git history

- Address review findings and CI failures with new commits on the existing ticket branch. Push normally to update the same PR.
- Get explicit user approval for the specific operation and target before force-pushing (including `--force-with-lease`), rewriting published history (including amend or rebase), or running destructive Git operations that discard work or delete branches.
- Tool auto-approval and permission to merge a PR do not authorize those operations. If a normal push is rejected, fetch and inspect the divergence before proceeding. Preserve both local and remote work.

### Before editing

1. Read the requested ticket, state its number and title, and check its dependencies. If it is blocked, report the blockers and wait.
2. Inspect `git status -sb` and fetch `origin`. Preserve uncommitted work. If switching would carry unrelated changes into the ticket or overwrite work, use a separate worktree or pause and explain the conflict.
3. Use `ticket/NN-<slug>` with the zero-padded number and slug from the issue filename. Check local and remote branches for existing work on this ticket. Resume the matching open branch, tracking it locally if needed. If multiple branches could be the right one, ask before choosing.
4. For a new ticket branch, switch to `main`, fast-forward it to `origin/main`, then create and switch to the ticket branch. If local `main` cannot be synchronized safely, stop and report why. Verify the active branch before editing.

### Implement and open a PR

1. Implement only the assigned ticket. Run the relevant tests during development, then run the full suite and type checking. Review with `git diff main...HEAD` and inspect staged and unstaged changes as well. Address findings and repeat affected checks.
2. Before staging, committing or pushing, verify the expected ticket branch is still active. If another terminal switched branches, stop and report the mismatch. Preserve all work. Stage only ticket files and commit only on the ticket branch.
3. Push the ticket branch to `origin`. Use GitHub CLI to create or update one PR from that branch into `main`. Wait for required checks on the latest PR commit. Fix failures within scope and recheck. Report any blocked or unverified checks.
4. Share the PR link, changes, test results, review findings and CI status. Wait for explicit user approval to merge. If GitHub access is unavailable, report the blocker. Never bypass the PR or CI on your own.

### After merge approval

1. Confirm the reviewed PR head is unchanged and CI is green. Merge through the PR using a merge commit. A direct merge requires explicit user instruction, completed review and green CI.
2. Return to `main`, fetch and fast-forward to `origin/main`. Verify post-merge CI, confirm both refs match and check the working tree. Report the merge commit and any outstanding changes or failures.
3. Leave `chore/architecture-guide-and-tracker` separate. Never start the next ticket without a new user request.
