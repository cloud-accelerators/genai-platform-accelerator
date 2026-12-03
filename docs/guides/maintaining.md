# Maintaining the Accelerator

For maintainers: running the Roadmap, CI, releases and deploys. To make a change, start with [CONTRIBUTING](../../CONTRIBUTING.md).

---

## The Roadmap, labels and milestones

[Requirements and issues](../../CONTRIBUTING.md#requirements-and-issues) explains how the requirements and issues work together. This section covers how maintainers run the Roadmap.

Agreed work is always an issue, not a draft item on the Roadmap. Drafts aren't in the repository: they have no issue number, can't have comments, labels or a milestone, and can't be closed by a PR. Use one only for a rough planning note.

**Labels:**

| Label | Meaning |
|---|---|
| `area: infra`, `area: runtimes`, `area: knowledge`, `area: quality`, `area: security`, `area: observability`, `area: frontends`, `area: ci` | The part of the platform it touches |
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

---

## CI/CD pipeline

**In place now** (`.github/workflows/`):

| Workflow | Trigger | What it does |
|---|---|---|
| `pr-title` | PR opened, title edited, or reopened | Fails if the title isn't `type(scope): subject` with an allowed type and a lowercase subject |
| `release-please` | Every push to `main`, or a manual run | Opens or updates the release PR; tags and publishes a GitHub Release when it's merged (see [Releases](#releases)) |

**Planned: `.github/workflows/ci-cd.yml`**, which isn't in the repository yet — until it is, the verification gate and pre-push hook are the only code checks. It runs on every PR and every push to `main`, on GitHub's Linux runners, and needs no AWS access or secrets. Jobs run in this order:

| Job | What it does |
|---|---|
| `lint` | `tsc --noEmit` + `npm run lint` (ESLint) + `ruff check src/` + `python src/scripts/type_check.py` (mypy) |
| `security` | `bandit -r src/services/ -ll` + `pip-audit` + `npm run security:audit`, plus [Semgrep](https://semgrep.dev) (static analysis of the TypeScript and Python) and [gitleaks](https://github.com/gitleaks/gitleaks) (secrets committed by mistake) |
| `synth` | `cdk synth --context env=ci` against the example config, with [cdk-nag](https://github.com/cdklabs/cdk-nag) `AwsSolutionsChecks` applied — any unsuppressed finding fails the job |
| `test` | `pytest src/services/` and `pytest src/scripts/tests/` + `npm test` (CDK Jest) + frontend `npm test` and `npm run build` |

- **Docs-only changes:** a PR that only touches `docs/**` or `*.md` files skips these jobs, but the workflow still reports a passing result, so the check never sits waiting
- **cdk-nag suppressions:** a finding that's intentional is suppressed in code with `NagSuppressions`, next to the resource, with a written reason. The suppressions double as a record of the platform's deliberate security trade-offs
- **Local and CI stay identical:** when `ci-cd.yml` lands, the verification gate and pre-push hook gain the same Semgrep, gitleaks and cdk-nag checks

Once the repository is public, GitHub's own code scanning (CodeQL) and secret scanning are switched on as an extra layer; they need a paid add-on on private repositories.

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

- **How often:** change `interval` on every update in the file to `daily`, `weekly` or `monthly`. To stop the PRs, set `open-pull-requests-limit: 0` on each. Dependabot alerts for vulnerable dependencies (the repository's **Security** tab) arrive either way
- **Before merging:** until CI runs on pull requests, check out the Dependabot branch and run the [verification gate](../../CONTRIBUTING.md#verification-gate) before merging it
- **A new Lambda with a `requirements.txt`:** add its folder to the Lambdas' `pip` update's `directories`; a test in `src/scripts/tests/` fails until it's there
- **Not covered:** the Strands container's `requirements.txt` and base image, which are generated and pinned together inside the image ([Updating packages and the base image](../runbooks/agentcore-container-deployment.md#updating-packages-and-the-base-image)). The gate's `pip-audit` and Dependabot alerts still check its packages

---

## Releases

Releases are automated with [release-please](https://github.com/googleapis/release-please), Google's open-source release tool, run by `.github/workflows/release-please.yml`. **Never bump a version or edit `CHANGELOG.md` by hand.**

1. Every merge to `main` runs release-please. It reads the commit titles since the last release and keeps a single **release PR** open, titled `chore: release vX.Y.Z`, which bumps every version field and adds the changes to `CHANGELOG.md`
2. Each further merge updates that same PR. Nothing is released while it stays open, and it can stay open as long as you like
3. Merge the release PR when you want to release. release-please then tags the merge commit `vX.Y.Z` and publishes a GitHub Release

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

release-please uses the repository's built-in `GITHUB_TOKEN`, and GitHub doesn't let anything created with that token start other workflows. So CI doesn't run on the release PR, which only changes versions and the changelog. A release doesn't deploy anything (see [Deploying](#deploying)).

---

## Deploying

This repository runs CI but doesn't deploy anything, and its workflows have no access to AWS. Each organisation deploys releases to its own AWS accounts, using its own process and approvals ([your own copy](deployment.md#your-own-copy)). If you want automated deployments, set them up in a private repository that you control.

Maintainers test changes in their own dev account, deploying from their own machine with AWS credentials for it. The [deployment guide](deployment.md) covers a first deploy into an account (bootstrapping, account settings, the steps afterwards), what `cdk deploy` does, and updating a deployment.

To try a branch in real AWS before merging it: `--all` deploys the three example stacks as well, as a dev deployment should ([route A](../../README.md#route-a-everything-in-a-dev-account)). `cdk diff` shows what will change first:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
(cd src/infra && npx cdk diff --all --context env=${ENV})
(cd src/infra && npx cdk deploy --all --context env=${ENV})
```

