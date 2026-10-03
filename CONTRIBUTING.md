# Contributing to AWS GenAI Accelerator

Thank you for your interest in contributing. This document covers branching, commit format, the verification gate, and the PR process.

---

## One-time setup

```bash
# Install infra dependencies (TypeScript + ESLint + Jest)
cd src/infra && npm ci

# Install Python dev dependencies (pytest, ruff, bandit, pip-audit)
pip install -r requirements-dev.txt

# Install the pre-push hook (once per clone)
cp src/scripts/hooks/pre-push .git/hooks/pre-push
chmod +x .git/hooks/pre-push
```

---

## Branching strategy

- `main` is the only long-lived branch. It always passes the verification gate and is always deployable
- **Never commit directly to `main`** — work happens on a short-lived branch off `main` and merges back through a PR
- Keep branches small and merge them within days, not weeks. Delete each branch once it's merged
- Releases are version tags on `main` (see [Version bumping](#version-bumping)), not a separate branch

```bash
git switch main && git pull
git switch -c feat/hitl-slack-notifications
# ...commit, run the verification gate...
git push -u origin feat/hitl-slack-notifications   # then open a PR into main
```

**Contributing from a fork:** if you don't have write access, fork the repository on GitHub, clone your fork, and add this repository as `upstream` (`git remote add upstream <this repository's URL>`). Branch off `upstream/main` using the naming below, then open a PR from your fork's branch into `main` here. CI runs on fork PRs without access to deploy secrets, so nothing from a fork is deployed until a maintainer merges it.

**Branch naming:** `<type>/<kebab-summary>`

| Type | When to use |
|---|---|
| `feat` | New Lambda, new runtime, new use case, new CDK construct |
| `fix` | Bug fix in a Lambda handler, CDK config, or stack output |
| `docs` | ADRs, README, architecture diagrams only |
| `refactor` | Code change with no external behaviour change |
| `test` | Adding or fixing tests with no production code change |
| `chore` | Dependency updates, version bumps, tooling changes |
| `perf` | Performance improvement (caching, concurrency, memory) |

Examples: `feat/hitl-slack-notifications`, `fix/cache-ttl-write-path`, `docs/adr-012-websocket-push`

---

## Conventional commits

**Format:** `type(scope): subject`

- Subject: imperative mood, lowercase, ≤72 characters — "add" not "added", "fix" not "fixes"
- Body (optional): explain *why*, not *what* — the diff shows what
- Co-authored lines go in the trailer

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
| `bedrock-agent` | Bedrock Agent delegation runtime |
| `inbound-rag` | OpenSearch kNN retrieval Lambda |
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
chore(deps): upgrade aws-cdk to 2.170.0
```

---

## Version bumping

`src/infra/package.json` is the platform release version. Bump it with every commit that ships to production:

```bash
cd src/infra && npm version patch   # bug fixes, docs, chores
cd src/infra && npm version minor   # new features, new Lambdas, new runtimes
cd src/infra && npm version major   # breaking config changes, stack renames, API removals
```

Include the version bump in the same commit as the change, not as a separate commit.

To release, tag the merged commit on `main` with the new version and push the tag. Production deploys run from version tags, so merging to `main` on its own never deploys to production:

```bash
git switch main && git pull
git tag v1.4.0            # the version now in src/infra/package.json
git push origin v1.4.0
```

Python Lambdas have no version field of their own, and the frontend apps
(`src/frontend/shared`, `src/frontend/hitl-review`, `src/frontend/cfo-dashboard`) don't
bump independently — they're private, never published, and ship in the same deploy as
everything else. `src/infra/package.json`'s `postversion` script
(`src/scripts/sync-frontend-versions.js`) stamps its new version onto all three
automatically. Don't hand-edit their `version` fields.

---

## Verification gate

Run before every push. **This matches exactly what CI runs** — a failure locally means CI will fail.

```bash
# 1. TypeScript type-check (CDK stacks)
cd src/infra && npx tsc --noEmit

# 2. TypeScript lint (ESLint)
cd src/infra && npm run lint

# 3. Python lint
ruff check src/

# 4. Python unit tests
cd src/services && pytest . -v --tb=short

# 5. CDK unit tests
cd src/infra && npm test

# 6. Frontend tests and build (the build type-checks each app with tsc -b)
cd src/frontend/hitl-review && npm test && npm run build
cd src/frontend/cfo-dashboard && npm test && npm run build

# 7. CDK synth (validates stacks compile without deploying)
cp src/infra/config/env.example.json src/infra/config/env.ci.json
cd src/infra && npx cdk synth --context env=ci

# 8. Security checks
bandit -r src/services/ -ll --quiet
pip-audit -r requirements-dev.txt --skip-editable
cd src/infra && npm run security:audit
```

`npm run security:audit` runs [audit-ci](https://github.com/IBM/audit-ci) and fails on high or critical advisories in production dependencies. Advisories that can't be fixed yet are allowlisted in `src/infra/audit-ci.jsonc`; each entry needs a comment saying why it's safe and when to remove it.

All eight gates must pass. Do not use `--no-verify` unless you understand exactly why the gate fails and have a plan to fix it in the next commit.

---

## Pre-push hook

Install once per clone (see one-time setup above). The hook runs the full verification gate before any push is allowed. Contents of `src/scripts/hooks/pre-push`:

```bash
#!/bin/bash
set -e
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
(cd src/services && pytest . -q --tb=short)
(cd src/infra && npm test --silent)
(cd src/frontend/hitl-review && npm test --silent && npm run build --silent)
(cd src/frontend/cfo-dashboard && npm test --silent && npm run build --silent)
bandit -r src/services/ -ll --quiet
pip-audit -r requirements-dev.txt --skip-editable
(cd src/infra && npm run security:audit)

echo "✓ All gates passed."
```

The installed hook is a copy: `.git/hooks/` isn't tracked, so it doesn't update when `src/scripts/hooks/pre-push` changes. After pulling a change to that file, run the `cp` command from one-time setup again.

---

## Pull request process

1. **Open a PR** from your branch (or your fork's branch) into `main`. To test against AWS first, run the `deploy-dev` job on your branch
2. **PR title** must match the commit subject format: `type(scope): subject`
3. **PR description** must include:
   - `## What changed` — narrative of what was built and why, including any real gotchas or design decisions found along the way (not just a list of touched files)
   - `## Why` — motivation, tied to an ADR or architecture decision where applicable
   - `## Validation` — exact commands run and their actual results (e.g. test counts, pass/fail), not just "tests pass"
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

## CI/CD pipeline

Planned for `.github/workflows/ci-cd.yml`, which isn't in the repository yet — until it is, the verification gate and pre-push hook are the only checks. Jobs run in this order:

| Job | Trigger | What it does |
|---|---|---|
| `lint` | All PRs + pushes to `main` | `tsc --noEmit` + `npm run lint` (ESLint) + `ruff check src/` |
| `test` | After `lint` passes | `pytest src/services/` + `npm test` (CDK Jest) + frontend `npm test` and `npm run build` |
| `security` | After `test` passes | `bandit -r src/services/ -ll` + `pip-audit` + `npm run security:audit` |
| `synth` | After `security` passes | `cdk synth --context env=ci` against example config |
| `deploy-dev` | Manual run (`workflow_dispatch`) on any branch | `cdk deploy --all --context env=dev` (AWS dev account) — test a branch before merging |
| `deploy-prod` | Push of a `v*` tag on `main` | `cdk deploy --all --context env=prod` — requires GitHub environment approval |

**Secrets required** (set in GitHub repository settings):
- `AWS_DEPLOY_ROLE_ARN_DEV` — IAM role ARN in the dev account (assumed via OIDC)
- `AWS_DEPLOY_ROLE_ARN_PROD` — IAM role ARN in the prod account

GitHub doesn't pass these secrets to workflows triggered by fork PRs, so only maintainers can run the deploy jobs.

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
| New API endpoint | README API reference table |
| Config field added or changed | README Configuration reference table |
| New ADR | README ADR table + `docs/architecture/adr/` file list |
| New CDK stack or stack renamed | README Getting Started deploy steps |
| Workflow or convention changed | `CONTRIBUTING.md` |

---

## What not to do

- Commit secrets, model IDs, account IDs, or ARNs to any file tracked by git
- Commit `src/infra/config/env.*.json` (already in `.gitignore`)
- Add `print()` statements to Lambda handlers — use `logger.info/warning/error`
- Leave `# TODO` comments without a matching roadmap item in `README.md`
- Push without running the verification gate
- Merge a PR that has failing CI jobs
