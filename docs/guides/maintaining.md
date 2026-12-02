# Maintaining the Accelerator

For maintainers: running the Roadmap, CI, releases and deploys. To make a change, start with [CONTRIBUTING](../../CONTRIBUTING.md).

---

## The Roadmap, labels and milestones

[Requirements and issues](../../CONTRIBUTING.md#requirements-and-issues) explains how the requirements and issues work together. This section covers how maintainers run the Roadmap.

Agreed work is always an issue, not a draft item on the Roadmap. Drafts aren't in the repository: they have no issue number, can't have comments, labels or a milestone, and can't be closed by a PR. Use one only for a rough planning note.

**Labels:**

| Label | Meaning |
|---|---|
| `requirement` | Work on a requirement in the spec (set by the Requirement work form) |
| `no-spec-change` | Closing this issue isn't expected to change the spec, such as research, a spike, a publishing task or a retest |
| `untested-path` | A built option that isn't system-tested yet; reports and help with these are especially welcome |
| `area: infra`, `area: runtimes`, `area: knowledge`, `area: quality`, `area: security`, `area: observability`, `area: frontends`, `area: ci` | The part of the platform it touches |
| `bug`, `documentation`, `help wanted`, `good first issue` | GitHub's usual meanings |

**Using the Roadmap:** row order shows what to work on next, from top to bottom. Within a milestone, start with the first issue that's ready. Skip parent issues that only group other work. Maintainers decide the order, and it isn't just by priority: some work has to wait for other issues. The repository's Issues page doesn't show this order. Each view shows some or all of the same items, not copies, so an issue can be in more than one view:

| View | What it shows |
|---|---|
| **All work** | Everything on the Roadmap, including finished work |
| **Public alpha** and **Public beta** | Unfinished work in that milestone |
| **Backlog** | Agreed, unfinished work without a milestone. Being here doesn't mean it's about to start |
| **Help wanted** | Unfinished work contributors can pick up, wherever else it appears |
| **Bugs** | Unfinished issues with the `bug` label, whether or not they're in a milestone |

Leave sorting off in these views, so they follow the Roadmap order. When a milestone is added, add a view for it too.

**Milestones** show what each stage includes. An issue goes in one only if the stage can't be finished without it:

| Milestone | What it means |
|---|---|
| **Public alpha** | Anyone can try it, give feedback and contribute, but it isn't ready for production |
| **Public beta** | A possible next stage if a team wants to try it with real users in its own AWS account. It depends on feedback from the alpha, and on people having the time and money to do it |

The beta has no planned date and may not happen. Work in its milestone doesn't have to come next: the Roadmap order decides that. Before planning work around a beta, agree with the team who does the work and who pays for it, including any load testing. A Version 1.0 milestone will only be added if there's enough feedback to plan it from. New releases don't depend on either milestone. Milestones don't replace the release gates in [`docs/requirements.md`](../requirements.md#2-phasing--priorities): customer-facing use cases and sensitive data still need the work listed there, whatever the milestone. They aren't release numbers either.

**Roadmap fields** aren't labels:

| Field | How to use it |
|---|---|
| **Status** | Todo, In Progress or Done. Todo doesn't mean it's next |
| **Priority** | How important it is, not its place in the order. Use the criterion's priority if it has its own; otherwise, use the requirement's. Untested options can be left without one |
| **Size** | A rough estimate (S, M or L), filled in when the work is planned |
| **FR** | The IDs of the FRs or NFRs the issue delivers or tests. An issue covering too many to list can say "Several" and why |
| **Phase** | The spec phase of its main requirement, not its place in the order. NFRs don't have a phase |

Leave FR and Phase blank for work that doesn't deliver or test a requirement, such as a publishing task. For a bug, wait until it's clear which requirement it affects.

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
| `test` | `pytest src/services/` and `pytest src/scripts/tests/` + `npm test` (CDK Jest) + frontend `npm test` and `npm run build` |
| `security` | `bandit -r src/services/ -ll` + `pip-audit` + `npm run security:audit`, plus [Semgrep](https://semgrep.dev) (static analysis of the TypeScript and Python) and [gitleaks](https://github.com/gitleaks/gitleaks) (secrets committed by mistake) |
| `synth` | `cdk synth --context env=ci` against the example config, with [cdk-nag](https://github.com/cdklabs/cdk-nag) `AwsSolutionsChecks` applied — any unsuppressed finding fails the job |

- **Docs-only changes:** a PR that only touches `docs/**` or `*.md` files skips these jobs, but the workflow still reports a passing result, so the check never sits waiting
- **cdk-nag suppressions:** a finding that's intentional is suppressed in code with `NagSuppressions`, next to the resource, with a written reason. The suppressions double as a record of the platform's deliberate security trade-offs
- **Local and CI stay identical:** when `ci-cd.yml` lands, the verification gate and pre-push hook gain the same Semgrep, gitleaks and cdk-nag checks

**Planned: Dependabot** (`.github/dependabot.yml`) checks the npm, pip and GitHub Actions dependencies and opens upgrade PRs. Upgrades to dependencies that ship are titled `fix(deps): …`, so release-please includes them in the next release; GitHub Actions upgrades are tooling and use `chore(deps): …`.

Once the repository is public, GitHub's own code scanning (CodeQL) and secret scanning are switched on as an extra layer; they need a paid add-on on private repositories.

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

release-please uses the repository's built-in `GITHUB_TOKEN`, and GitHub doesn't let anything created with that token start other workflows. So CI doesn't run on the release PR, which only changes versions and the changelog. A release doesn't deploy anything — production deploys are manual (see [Deploying](#deploying)).

---

## Deploying

Deploys are manual: a maintainer runs them from their own machine, with AWS credentials for the target account. There are no deploy jobs in CI. Each environment has its own AWS account, so `env.dev.json` and `env.prod.json` point at different accounts, and you switch credentials (`AWS_PROFILE`) along with `--context env=` ([One account per environment](../configuration.md#one-account-per-environment)). Each file's `deploymentType`, not its name, decides whether it gets dev's rules or production's. The [deployment guide](deployment.md) covers a first deploy into an account (bootstrapping, account settings, the steps afterwards), what `cdk deploy` does, and updating a deployment.

**Dev** — to try a branch in real AWS before merging it. `--all` deploys the three example stacks as well, as a dev deployment should ([route A](../../README.md#route-a-everything-in-a-dev-account)). `cdk diff` shows what will change first:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
(cd src/infra && npx cdk diff --all --context env=${ENV})
(cd src/infra && npx cdk deploy --all --context env=${ENV})
```

**Production** — deploy only released versions, from the release tag, so production always matches a tagged release. Name the five platform stacks: `--all` would also deploy the example stacks, which never go in production. Switch to the release's tag first (here `v0.8.0`), then back to `main` afterwards:

```bash
git switch --detach v0.8.0
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py prod --shell)"
(cd src/infra && npx cdk diff ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV})
(cd src/infra && npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Security-${ENV} ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} --context env=${ENV})
git switch main
```

If deploys are automated later, the production deploy has to run as a job inside `release-please.yml`: release tags are created with the built-in `GITHUB_TOKEN`, and GitHub doesn't let those start a separate workflow.
