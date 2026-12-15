# Maintaining the Accelerator

For maintainers: running the Roadmap, CI, releases and deploys. To make a change, start with [CONTRIBUTING](../../CONTRIBUTING.md).

---

## The Roadmap, labels and milestones

[Requirements and issues](../../CONTRIBUTING.md#requirements-and-issues) explains how the requirements and issues work together. This section covers how maintainers run the Roadmap.

Agreed work is always an issue, not a draft item on the Roadmap. Drafts aren't in the repository: they have no issue number, can't have comments, labels or a milestone, and can't be closed by a PR. Use one only for a rough planning note.

**Labels:**

| Label | Meaning |
|---|---|
| `area: infra`, `area: runtimes`, `area: knowledge`, `area: quality`, `area: security`, `area: observability`, `area: frontends`, `area: development` | The part of the platform it touches. `development` is how people build and change it: CI, the verification gate, testing without AWS, supply-chain checks and the Claude Code skills |
| `bug`, `documentation`, `help wanted`, `good first issue` | GitHub's usual meanings |
| `no-spec-change` | Closing this issue isn't expected to change the spec, such as research, a spike, a publishing task or a retest |
| `requirement` | Work on a requirement in the spec (set by the Requirement work form) |
| `untested-path` | A built option that isn't system-tested yet; reports and help with these are especially welcome. Close the issue once the option passes the [system tests](testing.md#system-tests) on a deployment: the [open ones](../../../../issues?q=is%3Aissue+is%3Aopen+label%3Auntested-path) are the only record of what's untested, so the docs need no change |

**Using the Roadmap:** row order shows what to work on next, from top to bottom. Within a milestone, start with the first issue that's ready. Skip parent issues that only group other work. Maintainers decide the order, and it isn't just by priority: some work has to wait for other issues. The repository's Issues page doesn't show this order. Each view shows some or all of the same items, not copies, so an issue can be in more than one view:

| View | What it shows |
|---|---|
| **All work** | Everything on the Roadmap, including finished work |
| **Backlog** | Agreed, unfinished work without a milestone. Being here doesn't mean it's about to start |
| **Bugs** | Unfinished issues with the `bug` label, whether or not they're in a milestone |
| **Help wanted** | Unfinished work contributors can pick up, wherever else it appears |
| **Public alpha** and **Public beta** | Unfinished work in that milestone |
| **Untested paths** | Built options not yet system-tested on a deployment: unfinished issues with the `untested-path` label |

Leave sorting off in these views, so they follow the Roadmap order. When a milestone is added, add a view for it too.

**Milestones** show what each stage includes. An issue goes in one only if the stage can't be finished without it:

| Milestone | What it means |
|---|---|
| **Public alpha** | Anyone can try it, give feedback and contribute, but it isn't ready for production |
| **Public beta** | A possible next stage if a team wants to try it with real users in its own AWS account. It depends on feedback from the alpha, and on people having the time and money to do it |

The beta has no planned date and may not happen. Work in its milestone doesn't have to come next: the Roadmap order decides that. Before planning work around a beta, agree with the team who does the work and who pays for it, including any load testing. A Version 1.0 milestone will only be added if there's enough feedback to plan it from. New releases don't depend on either milestone. Milestones don't replace the release gates in [`docs/requirements.md`](../requirements.md#2-release-gates): customer-facing use cases and sensitive data still need the work listed there, whatever the milestone. They aren't release numbers either.

**Roadmap fields** aren't labels:

| Field | How to use it |
|---|---|
| **FR** | The IDs of the FRs or NFRs the issue delivers or tests. An issue covering too many to list can say "Several" and why |
| **Priority** | How important it is, not its place in the order. Use the criterion's priority if it has its own; otherwise, use the requirement's. Untested options can be left without one |
| **Size** | A rough estimate (S, M or L). Every issue in a milestone has one, so the milestone's size is clear; Backlog issues can be left without one until they join a milestone |
| **Status** | Todo, In Progress or Done. Todo doesn't mean it's next |

Leave FR blank for work that doesn't deliver or test a requirement, such as a publishing task. For a bug, wait until it's clear which requirement it affects.

**Pull requests** link to their issue with `Closes #n` and have no labels, milestone or project of their own. The issue is the record: the PR's Development link closes it, and the Roadmap's "Item closed" workflow sets it to Done. That's why a PR's own fields stay empty.

**Closing an issue:** once its PR is merged, or by hand for work with no PR, such as a retest, check the issue is closed and its Status is Done, and set it if not. Then add a comment saying what was done, unless the PR that closed it already says it all. For a retest or a deployment, give the date and commit, the settings used, what ran and its results, anything not covered and why, and whether the spec changes; never account IDs, secrets or personal data. The comment is the record for whoever finds the issue later.

---

## CI/CD pipeline

**Workflows** (`.github/workflows/`):

| Workflow | Trigger | What it does |
|---|---|---|
| `audit` | Mondays at 06:00 UTC, or a manual run | Audits `main`'s dependencies for known vulnerabilities (see [Weekly audit](#weekly-audit)) |
| `ci` | PR opened, pushed to, reopened or marked ready for review; not drafts | Runs the verification gate (see [CI](#ci)) |
| `pr-title` | PR opened, pushed to, title edited, or reopened | Fails if the title isn't `type(scope): subject` with an allowed type and a lowercase subject |
| `release-please` | Every push to `main`, or a manual run | Opens or updates the release PR; tags and publishes a GitHub Release when it's merged (see [Releases](#releases)) |

Deploys aren't automated: maintainers deploy from their own machine ([Deploying](#deploying)).

Once the repository is public, GitHub's own code scanning (CodeQL) and secret scanning are switched on as an extra layer; they need a paid add-on on private repositories.

### CI

`ci.yml` runs the [verification gate](../../CONTRIBUTING.md#verification-gate) on GitHub's Linux runners, as one job, `gate`: the PR shows the check as **CI / gate**. It needs no AWS access or secrets, and runs the PR's code with a read-only token.

- **Switching it on and off:** the repository variable `CI_ENABLED` (**Settings** → **Secrets and variables** → **Actions** → **Variables**). `true` runs the job; any other value, or no variable, skips it, and the check shows as skipped. A private repository on GitHub's Free plan has 2,000 Actions minutes a month, so CI can be switched off while the repository is private; once it's public, minutes are free and it stays on
- **Merging:** GitHub can only require a check to pass before merging on a public repository (or a paid plan). Until then, check that **CI / gate** passed before merging. When CI is off, run the gate locally on any branch you didn't push yourself, such as Dependabot's
- **Each step runs only when the PR changes what it checks.** A change to any other file, such as the workflow, the hook or a root config file, runs every step. A PR that only changes `docs/**` or `*.md` files runs just the spec checks, in seconds:

| Step | Runs when the PR changes |
|---|---|
| CDK: `tsc`, ESLint, Jest and `npm run synth:ci` | `src/infra/`, `src/services/` or the npm package files |
| Frontends: tests and builds | `src/frontend/` or the npm package files |
| gitleaks (the PR's commits) and Semgrep (the findings the PR adds) | Anything outside `docs/` and `*.md` |
| npm audit (`npm run security:audit`) | The CDK app or the frontends |
| Python: ruff, mypy, pytest, bandit and `pip-audit` | `src/services/`, `src/scripts/` or `requirements-dev.txt` |
| Spec checks | Every PR |

- **Spec checks:** `requirements.py --check`, and `pr_spec_check.py`, which fails a PR whose description closes a requirement issue (titled `FR-n: …` or `NFR-n: …`, or labelled `requirement`) without changing `docs/requirements.md`, unless the issue is labelled `no-spec-change`. It reads the description when the PR is pushed: after editing the description, re-run the job (**Actions** → the run → **Re-run jobs**)
- **Speed:** a new push cancels the PR's run in progress. uv installs the Python packages, and the npm packages and mypy's results are cached between runs. The job stops after 15 minutes
- **Synth:** `npm run synth:ci` builds every stack from `src/infra/config/env.ci.json`, committed with fake IDs: production rules with every optional feature that can be on at once, so the checks see the largest footprint. Options that rule each other out, such as the vector store backends and the network and auth modes, are covered by the CDK unit tests
- **cdk-nag:** the synth applies [cdk-nag](https://github.com/cdklabs/cdk-nag)'s AWS Solutions rules, and any finding that isn't acknowledged fails it. The CDK unit tests (`tests/nag.test.ts`) apply the same rules to the options that can't share `env.ci.json`: each auth mode, network mode and vector store backend, the public service network, and dev rules. Fix a finding where you can. One that's deliberate is acknowledged in code with `acknowledge()` from `src/infra/lib/nag.ts`, next to the resource, with a reason that says why; the reasons double as a record of the platform's security trade-offs. Findings every Lambda shares are acknowledged once in `AcceleratorFunction`, and CDK's own helper resources in `acknowledgeCdkHelpers()`
- **Pinned tools:** the actions are pinned to commit SHAs, gitleaks to a release and its checksum, and Semgrep to a release; Dependabot updates the actions. Change gitleaks' and Semgrep's versions in the workflow's `env` and in CONTRIBUTING's one-time setup together

### Weekly audit

The gate audits dependencies only when a PR changes the area they're in, so an advisory published after a package was merged would wait for an unrelated change. `audit.yml` runs the gate's `pip-audit` and `npm run security:audit` commands on `main` every Monday, and both run even when the first fails. It takes a few minutes and ignores `CI_ENABLED`.

- **When it fails:** GitHub notifies whoever last changed the workflow's schedule, by email or on github.com, as their notification settings say. The run's log names each package and advisory. Update the package in a PR, or, if no fix is out yet, allowlist the advisory with a reason (`src/infra/audit-ci.jsonc` for npm)
- **Running it now:** **Actions** → **Audit** → **Run workflow**
- **Changing how often:** edit the `cron` line in `audit.yml`, as minute, hour, day of month, month and day of week: `0 6 * * *` is every day at 06:00. Times are UTC, and GitHub can start a scheduled run late when it's busy. Failure notifications go to whoever last changed the line, so make the change yourself. Then update this section and the workflows table
- **Keeping it in step with the gate:** its audit commands are copies of the gate's. When the gate's `pip-audit` or `npm run security:audit` commands change, change `audit.yml` in the same PR, or the weekly audit checks less than the gate does
- **pip-audit's version** is read from `requirements-dev.txt`, so Dependabot's `dev-tools` update keeps it in step with the gate
- **Alongside it:** Dependabot alerts and security updates (**Settings** → **Advanced Security**) report a new advisory as soon as GitHub knows of it, and open a PR to fix it straight away, whatever the `interval` in `dependabot.yml`. They're repository settings, so the weekly audit is the check that runs whether or not they're on

### Dependabot

Every dependency is pinned to an exact version, so nothing changes until a PR changes it. [Dependabot](https://docs.github.com/en/code-security/dependabot) opens those PRs, set up in `.github/dependabot.yml`: once a month, one grouped PR for each of these:

| Group | Covers | PR title |
|---|---|---|
| `dev-tools` | `requirements-dev.txt`: the test, lint, type-check and audit tools | `chore(deps): …` |
| `github-actions` | The actions the workflows use | `chore(deps): …` |
| `lambda-packages` | Each Lambda's `requirements.txt` | `fix(deps): …` |
| `npm-development` | The npm workspace's development dependencies | `chore(deps-dev): …` |
| `npm-production` | The npm workspace's dependencies that ship: the CDK app's and the example UIs' | `fix(deps): …` |

A `fix` title puts the update in the next release; a `chore` title is tooling, so it doesn't.

The groups take minor and patch releases only. A new major version usually needs code changes, so take it by hand in a PR of its own. GitHub Actions are the exception: their major versions come in the `github-actions` group, and CI shows whether a step still works.

- **How often:** change `interval` on every update in the file to `daily`, `weekly` or `monthly`. To stop the PRs, set `open-pull-requests-limit: 0` on each. Dependabot alerts for vulnerable dependencies (the repository's **Security** tab) arrive either way
- **Before merging:** check that **CI / gate** passed. When CI is off, check out the Dependabot branch and run the [verification gate](../../CONTRIBUTING.md#verification-gate) first
- **When CI fails:** close the PR rather than fix it on Dependabot's branch, and open an issue for the update that needs code changes. Dependabot doesn't reopen a closed PR, and opens a new one once newer versions are out
- **After changing `dependabot.yml`:** comment `@dependabot recreate` on each open Dependabot PR, so it's rebuilt with the new settings
- **A new Lambda with a `requirements.txt`:** add its folder to the Lambdas' `pip` update's `directories`; a test in `src/scripts/tests/` fails until it's there
- **Not covered:** the Strands container's `requirements.txt` and base image, which are generated and pinned together inside the image ([Updating packages and the base image](../runbooks/agentcore-container-deployment.md#updating-packages-and-the-base-image)). `requirements-dev.txt` reads that file as a constraint, so the `dev-tools` update lists it in `exclude-paths`, and the Lambdas' update ignores `strands-agents`, which the research assistant Lambda keeps at the container's release. The gate's `pip-audit` and Dependabot alerts still check its packages

---

## Releases

Releases are automated with [release-please](https://github.com/googleapis/release-please), Google's open-source release tool, run by `.github/workflows/release-please.yml`. **Never bump a version or edit `CHANGELOG.md` by hand.**

1. Every merge to `main` runs release-please. It reads the commit titles since the last release and keeps a single **release PR** open, titled `chore: release vX.Y.Z`, which bumps every version field and adds the changes to `CHANGELOG.md`
2. Each further merge updates that same PR. Nothing is released while it stays open, and it can stay open as long as you like
3. When you want to release, approve the release PR's checks (below), then merge it once they pass. release-please then tags the merge commit `vX.Y.Z` and publishes a GitHub Release

**Which bump:** the type of each PR title decides it, and the biggest change since the last release wins.

| PR title type | Bump before 1.0 | Bump from 1.0 |
|---|---|---|
| `feat` | minor (0.1.2 → 0.2.0) | minor |
| `fix`, `fix(deps)`, `perf` | patch (0.1.2 → 0.1.3) | patch |
| Breaking change: `!` after the type, e.g. `feat!:` | minor | major |
| `docs`, `chore`, `refactor`, `test` | none on their own — included in the next release | none |

- Use `fix(deps)` for dependency upgrades that change what's deployed, so they get released. `chore` is only for tooling that doesn't ship
- To choose the version yourself (e.g. moving to `1.0.0`), put `Release-As: 1.0.0` on its own line in a PR's description. It becomes part of the squash commit, and release-please uses it instead of working one out. Don't edit the version inside the release PR — it's regenerated on every merge

**Where the version lives:** one version for the whole platform, kept in the root `package.json` and `package-lock.json`, `src/infra/package.json`, and the three frontend apps (`src/frontend/shared`, `src/frontend/hitl-review`, `src/frontend/use-case-chat`). The frontends are private and ship in the same deploy as everything else, so they don't version independently. Python Lambdas have no version field. The list of files is in `release-please-config.json`; add any new `package.json` there.

**Approving the release PR's checks:** release-please opens the release PR as `github-actions[bot]`, with the repository's built-in `GITHUB_TOKEN`, so GitHub holds its workflows back. The PR says "Some checks are waiting for approval" until someone with write access clicks **Approve and run** in the checks box on its Conversation tab. That's safe: the PR only changes versions and the changelog, and the checks are this repository's own PR title check and CI. Each merge to `main` updates the PR, so a later version may ask again. A release doesn't deploy anything (see [Deploying](#deploying)).

---

## Deploying

This repository runs CI but doesn't deploy anything, and its workflows have no access to AWS. Each organisation deploys releases to its own AWS accounts, using its own process and approvals ([your own copy](deployment.md#your-own-copy)). If you want automated deployments, set them up in a private repository that you control.

Maintainers test changes in their own dev account, deploying from their own machine with AWS credentials for it. The [deployment guide](deployment.md) covers a first deploy into an account (bootstrapping, account settings, the steps afterwards), what `cdk deploy` does, and updating a deployment.

To try a branch in real AWS before merging it: `--all` deploys the three example stacks as well, as a dev deployment should ([route A](../getting-started.md#route-a-everything-in-a-dev-account)). `cdk diff` shows what will change first:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
(cd src/infra && npx cdk diff --context env=${ENV})
(cd src/infra && npx cdk deploy --all --context env=${ENV})
```

