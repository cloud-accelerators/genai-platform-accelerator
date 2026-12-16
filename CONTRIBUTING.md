# Contributing to GenAI Platform Accelerator

Thank you for your interest in contributing. This guide follows the order you'll work in:

1. **Before you start:** [agree the change](#before-you-start), and see [how work is tracked](#requirements-and-issues)
2. **Set up:** [install everything once](#one-time-setup), then [create a branch](#branching-strategy)
3. **Make the change:** follow the rules for [comments](#comments-and-docstrings) and [docs](#documentation-sync-rules), and check [what not to do](#what-not-to-do)
4. **Check and send it:** [commit](#conventional-commits), run the [verification gate](#verification-gate), which the [pre-push hook](#pre-push-hook) also runs, [test it in AWS](#testing-in-aws) if it changes what's deployed, then [open a pull request](#pull-request-process)

Releases, deploys, CI and running the Roadmap are in the [maintainer guide](docs/guides/maintaining.md).

---

## Before you start

For a bug, a documentation problem or a small fix, open an [issue](../../issues/new/choose) or go straight to a pull request. For anything larger, such as a new runtime, a new setting or a change to how a stack works, start a [discussion](../../discussions) or an issue first, so the approach can be agreed before you build it. Report security vulnerabilities privately, as [SECURITY.md](SECURITY.md) explains, never in an issue or pull request.

---

## Requirements and issues

**One rule:** [`docs/requirements.md`](docs/requirements.md) says *what* the platform must do and *how far* each requirement is built. GitHub Issues and the organisation's [Roadmap project](https://github.com/orgs/cloud-accelerators/projects/3) say *who* is doing *what next*, and hold the discussion. An issue links to its requirement by ID and never restates its wording, so the two can't drift apart. It starts with a short summary in plain English: what happens now, why it matters and what the work will change. That's the reason for the work, not the requirement, so someone new can follow the issue without reading the spec first. The order of work lives only in the Project. The spec doesn't record it.

**How work moves:**

| Step | Where |
|---|---|
| An idea or a feature request | A [discussion](../../discussions) in Ideas |
| Agreed, and not in the spec yet | A maintainer's PR adds its entry to `docs/requirements.md`, with the next free ID and its acceptance criteria, and writes the summary again (`python src/scripts/requirements.py --write`) |
| Agreed, and in the spec | A maintainer opens a **Requirement work** issue titled `FR-n: …` or `NFR-n: …` and adds it to the Roadmap. An issue can cover closely related criteria if one PR can deliver them. It can be short until work is about to start, but one marked `help wanted` needs enough detail for someone to begin |
| Needed for a milestone | The issue is added to that milestone. Without one, it stays in the Backlog |
| Work is about to start | Its approach is planned. Work too big for one PR is split into sub-issues, with the criteria divided between them |
| Work starts | Its status on the Roadmap changes to In Progress |
| The work is delivered | The PR says `Closes #n` *and* ticks the criteria and updates the status in `docs/requirements.md`, in the same PR |
| Dropped | Its entry moves to *Explicitly Out of Scope* in the spec, and the issue is closed as *not planned* |
| A bug is found | A bug issue is opened. If it shows that a ticked criterion isn't met, the criterion is also unticked and the requirement's status goes back to Partial |

A PR that changes no requirement, such as a typo fix, a test or a dependency bump, needs no issue. Its description starts with `No issue:` and why. Work that needs planning or tracking, such as a publishing task or a retest, can still have an issue.

**Keeping issues and the spec in step:** every unticked criterion is covered by an open issue, or by work on another requirement that its entry names. The exception is work that depends on a trial: the trial gets an issue first, and the rest get theirs if it goes ahead. An ID in an issue's title or in the FR field doesn't show which criteria it covers, so check its *Acceptance criteria covered* section. When a PR adds an unticked criterion, a maintainer opens an issue for it or adds it to an existing one. When a requirement's priority changes, a maintainer checks its issues' Roadmap fields too.

**Finding something to work on:** look for issues labelled `help wanted` or `good first issue`. Help is most wanted with the options that haven't been deployed and system-tested yet (issues labelled [untested-path](../../issues?q=is%3Aissue+is%3Aopen+label%3Auntested-path)): trying one in your own dev account and reporting how it went, or adding the system tests it needs, are valuable contributions. The Roadmap's order shows what maintainers plan to do next, not only what's most important. The [maintainer guide](docs/guides/maintaining.md#the-roadmap-labels-and-milestones) explains the labels, views, milestones and fields.

**Who changes the spec:** only maintainers edit `docs/requirements.md`. [`.github/CODEOWNERS`](.github/CODEOWNERS) asks them to review any PR that touches it. A contributor who thinks a requirement is wrong or missing says so in a discussion or on the issue.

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

Install [gitleaks](https://github.com/gitleaks/gitleaks), which finds secrets committed by mistake, and [Semgrep](https://semgrep.dev), which finds security problems in the Python and TypeScript. On macOS:

```bash
brew install gitleaks semgrep
```

Elsewhere, see each tool's install page. CI uses gitleaks 8.30.1 and Semgrep 1.187.0.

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
- Releases are version tags on `main`, created automatically (see [Releases](docs/guides/maintaining.md#releases)), not a separate branch

```bash
git switch main && git pull
git switch -c feat/hitl-slack-notifications
```

`git switch -c` creates the branch, like `git checkout -b`. Commit your work, run the verification gate, then push and open a PR into `main`:

```bash
git push -u origin feat/hitl-slack-notifications
```

**Contributing from a fork:** if you don't have write access, fork the repository on GitHub, clone your fork, and add this repository as `upstream` (`git remote add upstream <this repository's URL>`). Branch off `upstream/main` using the naming below, then open a PR from your fork's branch into `main` here. The PR title check runs on fork PRs like any other. This repository doesn't deploy anything, so code from a fork never reaches AWS on its own: you test it in your own account ([testing in AWS](#testing-in-aws)).

**Branch naming:** `<type>/<kebab-summary>`

| Type | When to use |
|---|---|
| `chore` | Tooling that doesn't ship (`.claude/`, `.github/`, lint config). Dependency upgrades that change what's deployed use `fix(deps)` |
| `docs` | ADRs, README, architecture diagrams only |
| `feat` | New Lambda, new runtime, new use case, new CDK construct |
| `fix` | Bug fix in a Lambda handler, CDK config, or stack output |
| `perf` | Performance improvement (caching, concurrency, memory) |
| `refactor` | Code change with no external behaviour change |
| `test` | Adding or fixing tests with no production code change |

Examples: `feat/hitl-slack-notifications`, `fix/cache-ttl-write-path`, `docs/adr-012-websocket-push`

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
| A bug found on a deployment fixed | A test that would have caught it |
| A requirement added, removed or reprioritised | The requirement's entry in `docs/requirements.md`, with its acceptance criteria, then `python src/scripts/requirements.py --write` for the summary |
| A requirement delivered, or partly delivered | Its acceptance criteria ticked and its status updated in `docs/requirements.md`, and `Closes #n` for its issue in the PR description |
| Config field added or changed | Its table in `docs/configuration.md` and `env.example.json`, where an optional field with no default goes in as a commented-out `_<field>` key (plus step 2 of [Getting started](docs/getting-started.md#2-configure-your-environment) if every deployer must set it) |
| New ADR | Its row in the [ADR index](docs/architecture/adr/README.md), and the ADR range in `docs/project-structure.md` and in `CLAUDE.md` |
| New API endpoint | `docs/api-reference.md` endpoint tables |
| New CDK stack or stack renamed | The deploy steps in [Getting started](docs/getting-started.md), and the README's short list |
| New Lambda, script or top-level document | `docs/project-structure.md` (the README's short tree only for a new top-level folder) |
| What a deployment does changed | A system test in `src/tests/system/` added or updated ([testing guide](docs/guides/testing.md#what-a-change-needs)) |
| Workflow or convention changed | `CONTRIBUTING.md`, or the [maintainer guide](docs/guides/maintaining.md) for releases, CI, deploys and the Roadmap |

**Dates.** Write dates in the documentation as `dd MMM yyyy`, with a two-digit day and the month's three-letter name (for example 07 Nov 2026), so no reader can mix up the day and the month. Leave dates in code, in config and API examples, and in the generated `CHANGELOG.md` as they are. In a table column that mustn't wrap, such as the ADR and Date columns of the [ADR index](docs/architecture/adr/README.md), write the spaces as `&nbsp;` (for example `07&nbsp;Nov&nbsp;2026`).

**Tables.** Sort a table's rows alphabetically by its first column, so a reader can find a row without reading them all. Keep the order only where it means something: steps, layers, a lifecycle, a scale such as priority, deploy or reading order, or IDs. A row that sums up the others, such as a total, goes last. Each row stands on its own, never "as above", because a later sort can move what it points to.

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

---

## Conventional commits

**Format:** `type(scope): subject`

- Subject: imperative mood, lowercase, ≤72 characters — "add" not "added", "fix" not "fixes"
- Body (optional): explain *why*, not *what* — the diff shows what
- Co-authored lines go in the trailer
- The PR title becomes the squash commit on `main`, and its type decides the next release (see [Releases](docs/guides/maintaining.md#releases)). The `pr-title` check fails any PR whose title doesn't follow this format

**Scopes for this project:**

| Scope | What it covers |
|---|---|
| `auth` | Cognito / OIDC authorizer |
| `cache` | Semantic embedding cache |
| `deps` | Dependency updates |
| `evaluation` | RAGAS nightly scoring |
| `foundation` | S3, DynamoDB tables, IAM roles |
| `hitl` | Human-in-the-loop workflow + notifier |
| `inbound-rag` | Retrieval from the use case's vector store (S3 Vectors, OpenSearch Serverless or Bedrock Knowledge Base) |
| `ingestion` | S3-triggered chunking + indexing pipeline |
| `knowledge` | RAG pipeline, ingestion, LLM-judge, HITL |
| `observability` | Dashboards, alarms, nightly eval |
| `orchestration` | Runtime router, runtimes, registry, SFN |
| `pipeline` | Pipeline executor runtime |
| `runtime-router` | Master request controller Lambda |
| `security` | WAF, Cognito, API Gateway, Guardrails |
| `simple-rag` | RAG + streaming runtime |
| `strands` | Strands agent runtime |

**Examples:**
```
feat(strands): keep each user's preferences in AgentCore Memory
fix(cache): write TTL field on every cache put to prevent unbounded growth
docs(adr): add ADR-012 for WebSocket connectionId UX approach
refactor(inbound-rag): extract chunk scorer into separate helper function
test(simple-rag): add streaming response unit tests
fix(deps): upgrade aws-cdk to 2.170.0
```

---

## Verification gate

Run before every push. The pre-push hook runs it for you, and [CI](docs/guides/maintaining.md#cicd-pipeline) runs the same checks on every pull request when it's switched on.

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

7. CDK synth of every stack from `src/infra/config/env.ci.json`, production rules with every optional feature that can be on at once and fake IDs, checked by [cdk-nag](docs/guides/maintaining.md#ci). It needs no AWS account, and skips building the Lambda packages, so it takes seconds:

```bash
(cd src/infra && npm run synth:ci)
```

8. The requirements spec: its statuses agree with their criteria, its summary matches the entries, every FR or NFR ID it or an ADR mentions has an entry, and its next free number isn't taken ([requirements and issues](#requirements-and-issues)):

```bash
python src/scripts/requirements.py --check
```

9. Security checks:

```bash
bandit -r src/services/ -ll --quiet
pip-audit -r requirements-dev.txt --skip-editable
pip-audit -r src/services/runtimes/strands/requirements.txt --no-deps --disable-pip
pip-audit $(printf -- '-r %s ' src/services/*/requirements.txt src/services/use-cases/*/requirements.txt)
(cd src/infra && npm run security:audit)
gitleaks git --no-banner --redact --log-opts="origin/main..HEAD" .
semgrep scan --metrics=off --error --quiet --config p/python --config p/typescript --config p/react
```

`npm run security:audit` runs [audit-ci](https://github.com/IBM/audit-ci) and fails on high or critical advisories in production dependencies. Advisories that can't be fixed yet are allowlisted in `src/infra/audit-ci.jsonc`; each entry needs a comment saying why it's safe and when to remove it.

Every Python requirements file pins exact versions (`==`), so each build installs what was reviewed; a test in `src/scripts/tests/` fails on a range. The last `pip-audit` line checks the packages each Lambda bundles and everything they install. [Dependabot](docs/guides/maintaining.md#dependabot) opens PRs to update the pins.

gitleaks checks the commits on your branch, with the settings in `.gitleaks.toml`. A placeholder that looks like a secret goes in its allowlist with a description; a finding in history that can't change goes in `.gitleaksignore` by fingerprint, with a comment. Semgrep downloads its community rules for Python, TypeScript and React, so it needs a network connection. In CI it reports only the findings a PR adds; locally it checks every file.

The gate runs unit tests only. System tests need AWS and a deployment, so they run separately after a deploy ([testing guide](docs/guides/testing.md)).

All nine gates must pass. Do not use `--no-verify` unless you understand exactly why the gate fails and have a plan to fix it in the next commit.

---

## Pre-push hook

Install once per clone (see one-time setup above). The hook runs the verification gate before any push is allowed, except when every file the push changes is under `docs/` or ends in `.md` — then it skips the gate, as CI does, and only checks the requirements spec (step 8) if the push changes it or an ADR. The hook is [`src/scripts/hooks/pre-push`](src/scripts/hooks/pre-push). When you change a check, update the hook, the [verification gate](#verification-gate) and CI's `.github/workflows/ci.yml` together. A change to the `pip-audit` or `npm run security:audit` commands also goes in `.github/workflows/audit.yml`, the [weekly audit](docs/guides/maintaining.md#weekly-audit), which runs the same commands on `main`.

The installed hook is a copy: `.git/hooks/` isn't tracked, so it doesn't update when `src/scripts/hooks/pre-push` changes. After pulling a change to that file, run the `cp` command from one-time setup again. The hook checks this itself: when your installed copy differs from the file in the working tree, every push starts with a warning and the command to update it. On a branch that changes the hook, the warning is expected until you install the new version.

---

## Testing in AWS

The verification gate needs no AWS account. A change to what's deployed, or to how it behaves in AWS, also needs testing on a real deployment:

| Change | Test in AWS? |
|---|---|
| A Lambda, a stack, an IAM grant, a setting or anything else that changes what's deployed or how it behaves | Yes |
| Docs, unit tests, developer scripts, and refactoring that leaves what's deployed the same | No: the verification gate is enough |

- **Use a separate test account, and pay for it yourself.** Never test in an account with real users or data. Deploy your branch as [route A](docs/getting-started.md#route-a-everything-in-a-dev-account) does, and [remove the deployment](docs/guides/deployment.md#removing-a-deployment) when you're done, so it stops costing money.
- **Run the system tests your change needs** ([what a change needs](docs/guides/testing.md#what-a-change-needs)), adding or updating one where it changes what a deployment does.
- **Include the results** in the PR's `## Validation`: the commit you tested, the settings that matter (such as `networkMode`, `serviceNetwork` and `authMode`), and which tests passed, failed or were skipped. Leave out account IDs, secrets and personal data.

Your results help, but they don't replace the maintainer's review. A maintainer tests riskier changes, such as IAM, network or data deletion, on their own dev deployment before merging.

## Pull request process

1. **Open a PR** from your branch (or your fork's branch) into `main`. If it changes what's deployed, test it in your own AWS account first ([testing in AWS](#testing-in-aws))
2. **PR title** must match the commit subject format: `type(scope): subject`. It becomes the squash commit and decides the next release (see [Releases](docs/guides/maintaining.md#releases)); the `pr-title` check enforces the format. If it fails, edit the title on the PR page and the check re-runs by itself, with no new commit needed. While the repository is private, a failed check doesn't disable the merge button, so don't merge until it passes
3. **PR description** starts from the [template](.github/pull_request_template.md) GitHub fills in. Its first line says which issue the PR closes (`Closes #n`, or `No issue:` and the reason), so a reader sees it before anything else, and it ticks the box once `docs/requirements.md` is up to date (see [Requirements and issues](#requirements-and-issues)). It must include:
   - `## What changed` — narrative of what was built and why, including any real gotchas or design decisions found along the way (not just a list of touched files)
   - `## Why` — motivation, tied to an ADR or architecture decision where applicable
   - `## Validation` — exact commands run and their actual results (e.g. test counts, pass/fail), not just "tests pass". For a change in what a deployment does, include the [system tests](docs/guides/testing.md#system-tests) you ran in AWS and their results ([testing in AWS](#testing-in-aws))
   - `## Risks / manual checks` — new dependencies, anything deliberately not wired up yet, manual verification steps
4. **Self-review** the diff before requesting merge — check for hardcoded values, missing env vars, incomplete TODOs
5. No force-push to `main`
6. **Merge** with **Squash and merge**, so each PR lands on `main` as a single commit titled after the PR. GitHub deletes the branch automatically
7. **Tidy up locally** — `git switch main && git pull`, then `git branch -D <branch>`. Use `-D`: after a squash merge git doesn't recognise the branch as merged
