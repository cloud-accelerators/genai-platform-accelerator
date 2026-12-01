# Contributing to GenAI Platform Accelerator

Thank you for your interest in contributing. This document covers branching, commit format, the verification gate, and the PR process.

**Before you start:** for a bug, a documentation problem or a small fix, open an [issue](../../issues/new/choose) or go straight to a pull request. For anything larger, such as a new runtime, a new setting or a change to how a stack works, start a [discussion](../../discussions) or an issue first, so the approach can be agreed before you build it. Report security vulnerabilities privately, as [SECURITY.md](SECURITY.md) explains, never in an issue or pull request.

---

## One-time setup

Install the CDK app's and both example UIs' dependencies — one npm workspace, so always from the repository root (npm ci in a sub-folder removes the others):

```bash
npm ci
```

Install Python dev dependencies (pytest, ruff, mypy, bandit, pip-audit):

```bash
pip install -r requirements-dev.txt
```

Install the pre-push hook (once per clone):

```bash
cp src/scripts/hooks/pre-push .git/hooks/pre-push
chmod +x .git/hooks/pre-push
```

---

## Branching strategy

- `main` is the only long-lived branch. It always passes the verification gate and is always deployable
- **Never commit directly to `main`** — work happens on a short-lived branch off `main` and merges back through a PR
- Keep branches small and merge them within days, not weeks. Delete each branch once it's merged
- Releases are version tags on `main`, created automatically (see [Releases](#releases)), not a separate branch

```bash
git switch main && git pull
git switch -c feat/hitl-slack-notifications
```

`git switch -c` creates the branch, like `git checkout -b`. Commit your work, run the verification gate, then push and open a PR into `main`:

```bash
git push -u origin feat/hitl-slack-notifications
```

**Contributing from a fork:** if you don't have write access, fork the repository on GitHub, clone your fork, and add this repository as `upstream` (`git remote add upstream <this repository's URL>`). Branch off `upstream/main` using the naming below, then open a PR from your fork's branch into `main` here. The PR title check runs on fork PRs like any other. Deploys are manual and done by maintainers (see [Deploying](#deploying)), so code from a fork never reaches AWS on its own.

**Branch naming:** `<type>/<kebab-summary>`

| Type | When to use |
|---|---|
| `feat` | New Lambda, new runtime, new use case, new CDK construct |
| `fix` | Bug fix in a Lambda handler, CDK config, or stack output |
| `docs` | ADRs, README, architecture diagrams only |
| `refactor` | Code change with no external behaviour change |
| `test` | Adding or fixing tests with no production code change |
| `chore` | Tooling that doesn't ship (`.claude/`, `.github/`, lint config). Dependency upgrades that change what's deployed use `fix(deps)` |
| `perf` | Performance improvement (caching, concurrency, memory) |

Examples: `feat/hitl-slack-notifications`, `fix/cache-ttl-write-path`, `docs/adr-012-websocket-push`

---

## Conventional commits

**Format:** `type(scope): subject`

- Subject: imperative mood, lowercase, ≤72 characters — "add" not "added", "fix" not "fixes"
- Body (optional): explain *why*, not *what* — the diff shows what
- Co-authored lines go in the trailer
- The PR title becomes the squash commit on `main`, and its type decides the next release (see [Releases](#releases)). The `pr-title` check fails any PR whose title doesn't follow this format

**Scopes for this project:**

| Scope | What it covers |
|---|---|
| `foundation` | S3, DynamoDB tables, IAM roles |
| `security` | WAF, Cognito, API Gateway, Guardrails |
| `knowledge` | RAG pipeline, ingestion, LLM-judge, HITL |
| `orchestration` | Runtime router, runtimes, registry, SFN |
| `observability` | Dashboards, alarms, nightly eval |
| `runtime-router` | Master request controller Lambda |
| `simple-rag` | RAG + streaming runtime |
| `strands` | Strands agent runtime |
| `pipeline` | Pipeline executor runtime |
| `inbound-rag` | Retrieval from the use case's vector store (S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Base) |
| `ingestion` | S3-triggered chunking + indexing pipeline |
| `evaluation` | RAGAS nightly scoring |
| `hitl` | Human-in-the-loop workflow + notifier |
| `cache` | Semantic embedding cache |
| `auth` | Cognito / OIDC authorizer |
| `deps` | Dependency updates |

**Examples:**
```
feat(strands): add persistent memory store to research-assistant use case
fix(cache): write TTL field on every cache put to prevent unbounded growth
docs(adr): add ADR-012 for WebSocket connectionId UX approach
refactor(inbound-rag): extract chunk scorer into separate helper function
test(simple-rag): add streaming response unit tests
fix(deps): upgrade aws-cdk to 2.170.0
```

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

## Verification gate

Run before every push. It's the only check on the code until the planned CI pipeline exists ([CI/CD pipeline](#cicd-pipeline)), which will run the same checks.

1. TypeScript type-check (CDK stacks):

```bash
(cd src/infra && npx tsc --noEmit)
```

2. TypeScript lint (ESLint):

```bash
(cd src/infra && npm run lint)
```

3. Python lint and type check (mypy, settings in mypy.ini):

```bash
ruff check src/
python src/scripts/type_check.py
```

4. Python unit tests (Lambdas, then the scripts):

```bash
(cd src/services && pytest . -v --tb=short)
pytest src/scripts/tests -v --tb=short
```

5. CDK unit tests:

```bash
(cd src/infra && npm test)
```

6. Frontend tests and build (the build type-checks each app with tsc -b):

```bash
(cd src/frontend/hitl-review && npm test && npm run build)
(cd src/frontend/use-case-chat && npm test && npm run build)
```

7. CDK synth (validates stacks compile without deploying): CI only, not the pre-push hook:

```bash
cp src/infra/config/env.example.json src/infra/config/env.ci.json
(cd src/infra && npx cdk synth --context env=ci)
```

8. Security checks:

```bash
bandit -r src/services/ -ll --quiet
pip-audit -r requirements-dev.txt --skip-editable
pip-audit -r src/services/runtimes/strands/requirements.txt --no-deps --disable-pip
(cd src/infra && npm run security:audit)
```

`npm run security:audit` runs [audit-ci](https://github.com/IBM/audit-ci) and fails on high or critical advisories in production dependencies. Advisories that can't be fixed yet are allowlisted in `src/infra/audit-ci.jsonc`; each entry needs a comment saying why it's safe and when to remove it.

The gate runs unit tests only. System tests need AWS and a deployment, so they run separately after a deploy ([testing guide](docs/guides/testing.md)).

**Step 7 is for CI.** The pre-push hook runs every step except the CDK synth, which the planned CI pipeline's `synth` job will run with cdk-nag ([CI/CD pipeline](#cicd-pipeline)). Until then, the CDK unit tests (step 5) are what build every stack on each push, from the test config rather than `env.example.json`.

All eight gates must pass, step 7 once CI runs it. Do not use `--no-verify` unless you understand exactly why the gate fails and have a plan to fix it in the next commit.

---

## Pre-push hook

Install once per clone (see one-time setup above). The hook runs the verification gate, except the CDK synth (step 7), before any push is allowed, except when every file the push changes is under `docs/` or ends in `.md` — then it skips the gate, like the docs-only rule planned for CI. Contents of `src/scripts/hooks/pre-push`:

```bash
#!/bin/bash
set -e

# The installed hook in .git/hooks is a copy, so it doesn't change when this
# file does. Warn when they differ, so an out-of-date gate doesn't go unnoticed.
repo_hook="src/scripts/hooks/pre-push"
if [ -f "$repo_hook" ] && ! cmp -s "$0" "$repo_hook"; then
  echo "⚠ The installed pre-push hook differs from $repo_hook, so it may not run the current gate." >&2
  echo "  Update it: cp $repo_hook .git/hooks/pre-push && chmod +x .git/hooks/pre-push" >&2
fi

# Skip the gate when every file this push changes is documentation
# (docs/** or *.md), matching the docs-only rule for CI in CONTRIBUTING.md.
# Git passes one line per ref: <local ref> <local sha> <remote ref> <remote sha>.
# Anything that can't be worked out runs the full gate.
changed=""
unknown=0
while read -r _local_ref local_sha _remote_ref remote_sha; do
  [[ "$local_sha" =~ ^0+$ ]] && continue            # deleting a remote ref
  if [[ "$remote_sha" =~ ^0+$ ]]; then              # new branch or tag
    base=$(git merge-base origin/main "$local_sha" 2>/dev/null) || { unknown=1; break; }
  else
    base=$remote_sha
  fi
  files=$(git diff --name-only "$base" "$local_sha" 2>/dev/null) || { unknown=1; break; }
  changed+="$files"$'\n'
done
if [ "$unknown" -eq 0 ] && ! printf '%s' "$changed" | grep -v -E '^$|^docs/|\.md$' >/dev/null; then
  echo "▶ No code changes in this push — skipping the verification gate."
  exit 0
fi

echo "▶ Running pre-push verification gate..."

# Use the project virtualenv if one exists (avoids PEP 668 "externally
# managed environment" pip errors on Homebrew/system Python).
if [ -f ".venv/bin/activate" ]; then
  source .venv/bin/activate
fi

(cd src/infra && npx tsc --noEmit)
(cd src/infra && npm run lint --silent)
ruff check src/
pip install -q -r requirements-dev.txt
python src/scripts/type_check.py
(cd src/services && pytest . -q --tb=short)
pytest src/scripts/tests -q --tb=short -p no:cacheprovider
(cd src/infra && npm test --silent)
(cd src/frontend/hitl-review && npm test --silent && npm run build --silent)
(cd src/frontend/use-case-chat && npm test --silent && npm run build --silent)
bandit -r src/services/ -ll --quiet
pip-audit -r requirements-dev.txt --skip-editable
pip-audit -r src/services/runtimes/strands/requirements.txt --no-deps --disable-pip
(cd src/infra && npm run security:audit)

echo "✓ All gates passed."
```

The installed hook is a copy: `.git/hooks/` isn't tracked, so it doesn't update when `src/scripts/hooks/pre-push` changes. After pulling a change to that file, run the `cp` command from one-time setup again. The hook checks this itself: when your installed copy differs from the file in the working tree, every push starts with a warning and the command to update it. On a branch that changes the hook, the warning is expected until you install the new version.

---

## Pull request process

1. **Open a PR** from your branch (or your fork's branch) into `main`. To test against AWS first, deploy your branch to the dev account (see [Deploying](#deploying))
2. **PR title** must match the commit subject format: `type(scope): subject`. It becomes the squash commit and decides the next release (see [Releases](#releases)); the `pr-title` check enforces the format. If it fails, edit the title on the PR page and the check re-runs by itself, with no new commit needed. While the repository is private, a failed check doesn't disable the merge button, so don't merge until it passes
3. **PR description** starts from the template GitHub fills in (`.github/pull_request_template.md`). It says which issue the PR closes (`Closes #n`, or `No issue:` and the reason), and ticks the box once `docs/requirements.md` is up to date (see [Requirements and issues](#requirements-and-issues)). It must include:
   - `## What changed` — narrative of what was built and why, including any real gotchas or design decisions found along the way (not just a list of touched files)
   - `## Why` — motivation, tied to an ADR or architecture decision where applicable
   - `## Validation` — exact commands run and their actual results (e.g. test counts, pass/fail), not just "tests pass". For a change in what a deployment does, include the [system tests](docs/guides/testing.md#system-tests) run on dev and their result
   - `## Risks / manual checks` — new dependencies, anything deliberately not wired up yet, manual verification steps
4. **Self-review** the diff before requesting merge — check for hardcoded values, missing env vars, incomplete TODOs
5. No force-push to `main`
6. **Merge** with **Squash and merge**, so each PR lands on `main` as a single commit titled after the PR. GitHub deletes the branch automatically
7. **Tidy up locally** — `git switch main && git pull`, then `git branch -D <branch>`. Use `-D`: after a squash merge git doesn't recognise the branch as merged

**PR description template:**
```
## What changed
<Narrative — design decisions, real gotchas found, not just a list of files touched>

## Why
<Motivation — ties to an ADR / architecture decision / broader piece of work, where applicable>

## Validation
<Exact commands run and their actual results, e.g. "npm test — 24 passed, 24 total">

## Risks / manual checks
<New dependencies, anything deliberately not wired up yet, manual verification steps>
```

---

## Requirements and issues

**One rule:** [`docs/requirements.md`](docs/requirements.md) says *what* the platform must do and *how far* each requirement is built. GitHub Issues and the organisation's [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3) say *who* is doing *what next*, and hold the discussion. An issue links to its requirement by ID and never restates its wording, so the two can't drift apart. It starts with a short summary in plain English: what happens now, why it matters and what the work will change. That's the reason for the work, not the requirement, so someone new can follow the issue without reading the spec first. The order of work lives only in the Project. The spec doesn't record it.

**How work moves:**

| Step | Where |
|---|---|
| An idea or a feature request | A [discussion](../../discussions) in Ideas |
| Agreed, and not in the spec yet | A maintainer's PR adds its row to `docs/requirements.md`, with the next free ID and its acceptance criteria |
| Agreed, and in the spec | A maintainer opens a **Requirement work** issue titled `FR-n: …` or `NFR-n: …` and adds it to the Roadmap. An issue can cover closely related criteria if one PR can deliver them. It can be short until work is about to start, but one marked `help wanted` needs enough detail for someone to begin |
| Needed for a milestone | The issue is added to that milestone. Without one, it stays in the Backlog |
| Work is about to start | Its approach is planned. Work too big for one PR is split into sub-issues, with the criteria divided between them |
| Work starts | Its status on the Roadmap changes to In Progress |
| The work is delivered | The PR says `Closes #n` *and* ticks the criteria and updates the status in `docs/requirements.md`, in the same PR |
| Dropped | Its row moves to *Explicitly Out of Scope* in the spec, and the issue is closed as *not planned* |
| A bug is found | A bug issue is opened. If it shows that a ticked criterion isn't met, the criterion is also unticked and the requirement's status goes back to Partial |

Agreed work is always an issue, not a draft item on the Roadmap. Drafts aren't in the repository: they have no issue number, can't have comments, labels or a milestone, and can't be closed by a PR. Use one only for a rough planning note.

A PR that changes no requirement, such as a typo fix, a test or a dependency bump, needs no issue. It says `No issue:` and why. Work that needs planning or tracking, such as a publishing task or a retest, can still have an issue.

**Keeping issues and the spec in step:** every unticked criterion is covered by an open issue, or by work on another requirement that its row names. The exception is work that depends on a trial: the trial gets an issue first, and the rest get theirs if it goes ahead. An ID in an issue's title or in the FR field doesn't show which criteria it covers, so check its *Acceptance criteria covered* section. When a PR adds an unticked criterion, a maintainer opens an issue for it or adds it to an existing one. When a requirement's priority or phase changes, a maintainer checks its issues' Roadmap fields too.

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

The beta has no planned date and may not happen. Work in its milestone doesn't have to come next: the Roadmap order decides that. Before planning work around a beta, agree with the team who does the work and who pays for it, including any load testing. A Version 1.0 milestone will only be added if there's enough feedback to plan it from. New releases don't depend on either milestone. Milestones don't replace the release gates in [`docs/requirements.md`](docs/requirements.md#2-phasing--priorities): customer-facing use cases and sensitive data still need the work listed there, whatever the milestone. They aren't release numbers either.

**Roadmap fields** aren't labels:

| Field | How to use it |
|---|---|
| **Status** | Todo, In Progress or Done. Todo doesn't mean it's next |
| **Priority** | How important it is, not its place in the order. Use the criterion's priority if it has its own; otherwise, use the requirement's. Untested options can be left without one |
| **Size** | A rough estimate (S, M or L), filled in when the work is planned |
| **FR** | The IDs of the FRs or NFRs the issue delivers or tests. An issue covering too many to list can say "Several" and why |
| **Phase** | The spec phase of its main requirement, not its place in the order. NFRs don't have a phase |

Leave FR and Phase blank for work that doesn't deliver or test a requirement, such as a publishing task. For a bug, wait until it's clear which requirement it affects.

**Who changes the spec:** only maintainers edit `docs/requirements.md`. [`.github/CODEOWNERS`](.github/CODEOWNERS) asks them to review any PR that touches it. A contributor who thinks a requirement is wrong or missing says so in a discussion or on the issue.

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

## Deploying

Deploys are manual: a maintainer runs them from their own machine, with AWS credentials for the target account. There are no deploy jobs in CI. Each environment has its own AWS account, so `env.dev.json` and `env.prod.json` point at different accounts, and you switch credentials (`AWS_PROFILE`) along with `--context env=` ([One account per environment](docs/configuration.md#one-account-per-environment)). Each file's `deploymentType`, not its name, decides whether it gets dev's rules or production's. The [deployment guide](docs/guides/deployment.md) covers a first deploy into an account (bootstrapping, account settings, the steps afterwards), what `cdk deploy` does, and updating a deployment.

**Dev** — to try a branch in real AWS before merging it. `--all` deploys the three example stacks as well, as a dev deployment should ([route A](README.md#route-a-everything-in-a-dev-account)). `cdk diff` shows what will change first:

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

---

## Comments and docstrings

Keep it light. Names and type hints document most of the code, so comments only add what they can't say. The formats below are the ones pdoc, Sphinx (napoleon), mkdocstrings and TypeDoc read, so reference docs can be generated without changing any code.

**Python: PEP 257 docstrings, Google style**

- Every module starts with a docstring. For a Lambda, the first line is `<Name> Lambda — <one-line role>.`, then a short paragraph on what triggers it and why it exists. This covers the `handler` entry point, which needs no docstring of its own.
- Every class gets at least a one-line docstring.
- Functions get a docstring only when the name and type hints don't say enough. Add `Args:`, `Returns:` or `Raises:` sections only for what the types can't express, such as units, valid ranges or exceptions the caller must handle.
- Type-hint every parameter and return value. The hints are the parameter documentation.

```python
"""
Semantic Cache Lambda — embedding-based lookup and store against DynamoDB.

Called by the runtime router before and after each simple-rag request.
"""


def lookup(query: str, namespace: str = "default",
           similarity_threshold: float | None = None) -> dict:
    """Find the closest cached answer to `query` in `namespace`.

    Returns:
        `{"hit": True, "answer": ...}` on a match, otherwise `{"hit": False}`.
    """
```

**TypeScript: TSDoc (`/** … */`)**

- Every exported class, function, constant, type and interface gets a `/** … */` comment, one line where that's enough.
- Interface fields get one when the name and type don't say enough. Fields of `AcceleratorConfig` always get one: they're what deployers see in IDE hovers, and they mirror `docs/configuration.md`.
- No file headers. The exported items' comments are enough.
- Use `//` only for inline implementation notes, never to describe an API. Tools and hovers ignore `//`.

```typescript
export interface AcceleratorConfig {
  /** Cosine similarity needed for a semantic cache hit, 0–1. */
  similarityThreshold: number;
}
```

**Comments in both languages**

- Explain why, not what: a constraint, a workaround or a non-obvious decision. Link the ADR when there is one.
- No version history or "v2 adds…" notes in code. That belongs in commit messages.
- No commented-out code. Delete it.

`ruff check` enforces the Python docstring rules (module and class docstrings required, Google-style format checked) through the `D` rules in `ruff.toml`. ESLint enforces the TypeScript rules in `src/infra` through `jsdoc/require-jsdoc` in `.eslintrc.json`: exported items and `AcceleratorConfig` fields need a `/** */`. Test files are exempt.

---

## Documentation sync rules

These must happen in the **same commit** as the code change, never after:

| What changed | What to update |
|---|---|
| New Lambda added | README directory map |
| New API endpoint | `docs/api-reference.md` endpoint tables |
| Config field added or changed | Its table in `docs/configuration.md` and `env.example.json`, where an optional field with no default goes in as a commented-out `_<field>` key (plus README Getting Started step 2 if every deployer must set it) |
| New ADR | Its row in the [ADR index](docs/architecture/adr/README.md), and the ADR range in the README's project structure and in `CLAUDE.md` |
| New CDK stack or stack renamed | README Getting Started deploy steps |
| Workflow or convention changed | `CONTRIBUTING.md` |
| A requirement delivered, or partly delivered | Its acceptance criteria ticked and its status updated in `docs/requirements.md`, and `Closes #n` for its issue in the PR description |
| What a deployment does changed | A system test in `src/tests/system/` added or updated ([testing guide](docs/guides/testing.md#what-a-change-needs)) |
| A bug found on a deployment fixed | A test that would have caught it |
| A requirement added, removed or reprioritised, or a new ADR | The requirement's row in `docs/requirements.md`, with its acceptance criteria |

**Dates.** Write dates in the documentation in UK format, `dd-mm-yyyy` (for example 07-11-2026). Leave dates in code, in config and API examples, and in the generated `CHANGELOG.md` as they are. In a table column that mustn't wrap, such as the ADR and Date columns of the [ADR index](docs/architecture/adr/README.md), write the hyphens as `&#8209;` (a non-breaking hyphen).

**Names.** Stack and resource names start with the deployment's `appName`, and stack names end with its environment, so the documentation never writes the default names as if they were everyone's. Commands use the shell variables `eval "$(python src/scripts/accelerator_config.py dev --shell)"` sets from the config: `${STACK}Orchestration-${ENV}` for a stack, `${APP}-metrics` for a resource, and `${REGION}` and `${ACCOUNT}`. Put that setup before the first command of each doc, and of each section people read on its own. In the text, write the stack's short name ("the Orchestration stack") and `<appName>-metrics` for a resource; in Mermaid diagrams, `{appName}-metrics`. Code samples that only mock a name, such as a test's function name, can keep the literal default.

---

## What not to do

- Commit secrets, model IDs, account IDs, or ARNs to any file tracked by git
- Commit `src/infra/config/env.*.json` (already in `.gitignore`)
- Add `print()` statements to Lambda handlers — use `logger.info/warning/error`
- Leave `# TODO` comments without a matching requirement (FR-n) in `docs/requirements.md`
- Push without running the verification gate
- Merge a PR that has failing CI jobs
- Bump a `version` field or edit `CHANGELOG.md` by hand — merge the release PR instead
