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

- **Never commit directly to `main`** — all work goes through branches and PRs
- `main` is always deployable to production
- `develop` is the integration branch — deploys automatically to dev environment via CI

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

---

## Pull request process

1. **Open a PR** from your branch into `develop` (for dev testing) or `main` (for direct release)
2. **PR title** must match the commit subject format: `type(scope): subject`
3. **PR description** must include:
   - `## What changed` — narrative of what was built and why, including any real gotchas or design decisions found along the way (not just a list of touched files)
   - `## Why` — motivation, tied to an ADR or architecture decision where applicable
   - `## Validation` — exact commands run and their actual results (e.g. test counts, pass/fail), not just "tests pass"
   - `## Risks / manual checks` — new dependencies, anything deliberately not wired up yet, manual verification steps
4. **Self-review** the diff before requesting merge — check for hardcoded values, missing env vars, incomplete TODOs
5. No force-push to `main` or `develop`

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

Defined in `.github/workflows/ci-cd.yml`. Jobs run in this order:

| Job | Trigger | What it does |
|---|---|---|
| `lint` | All PRs + pushes to `main`/`develop` | `tsc --noEmit` + `npm run lint` (ESLint) + `ruff check src/` |
| `test` | After `lint` passes | `pytest src/services/` + `npm test` (CDK Jest) + frontend `npm test` and `npm run build` |
| `security` | After `test` passes | `bandit -r src/services/ -ll` + `pip-audit` + `npm run security:audit` |
| `synth` | After `security` passes | `cdk synth --context env=ci` against example config |
| `deploy-dev` | Push to `develop` only | `cdk deploy --all --context env=dev` (AWS dev account) |
| `deploy-prod` | Push to `main` only | `cdk deploy --all --context env=prod` — requires GitHub environment approval |

**Secrets required** (set in GitHub repository settings):
- `AWS_DEPLOY_ROLE_ARN_DEV` — IAM role ARN in the dev account (assumed via OIDC)
- `AWS_DEPLOY_ROLE_ARN_PROD` — IAM role ARN in the prod account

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
