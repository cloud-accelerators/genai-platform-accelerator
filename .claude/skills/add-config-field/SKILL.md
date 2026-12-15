---
name: add-config-field
description: Add, change, rename or remove a deployment config field (AcceleratorConfig in env.<env>.json), keeping config.ts, its checks and tests, the stacks and Lambdas, env.example.json, env.ci.json, docs/configuration.md and Getting started in step. Use when a setting is added to or changed in src/infra/lib/config.ts.
---

Add or change a field of `AcceleratorConfig`, the deployment's infrastructure config in `src/infra/config/env.<env>.json`, and keep every place that describes it in step. Use cases' own settings live in the registry, not here: a field that only a use case sets is registry work, not a config field (see "A use case can override it" below for one that's both).

## What to ask

1. **The change:** a new field, or a change to an existing one (its default, range, type or meaning), a rename, or a removal
2. **Name**, in camelCase, following its neighbours: `enable<Thing>` for an on/off switch, a unit at the end of a number (`…Seconds`, `…Hours`, `…Days`, `…Usd`), `…ModelId` for a model
3. **Type** (boolean, whole number, number, string, list, object, or a fixed set of values) and, for a number, its **range**
4. **Default**, or none. A field every deployer must fill in, like `alarmEmailAddress`, has no default and is required
5. **What it does**, in one or two sentences a deployer can act on, and which stack and Lambdas or container use it
6. **Scope:** `Global`, `Global only (infra)`, `Global → per-use-case` or `Global switch → per-use-case off` (the legend at the top of `docs/configuration.md`)
7. **Changeable without a deploy?** Only if it belongs in AppConfig's `circuit-breakers` profile with the model and feature switches

Pick the section of `docs/configuration.md` it belongs in (Alerting, Auth mode, Capacity, Cost controls, Models, …) from what it does; ask only if two fit.

## What to change

Work through the list in order and say which items don't apply, rather than skipping them silently.

1. **`src/infra/lib/config.ts`.** Add the field to `AcceleratorConfig` next to the fields of its section, optional (`?`) unless it's required, with a `/** */` comment worded like its row in `docs/configuration.md`: what it does, its range and `Default x.`. A fixed set of values is a union type, such as `"ragas" | "disabled"`
2. **Its default and check, in `config.ts`.** Fill in the default in one exported function that every reader calls, never with `??` in each stack, so the default lives in one place: `strandsMaxTurns(config)` and `managedAgentSettings(config)` are the pattern. A whole number in a range uses `wholeNumber(name, value, default, min, max)`; a fixed set of values throws on anything else, as `checkEvaluationMode` does; a rule between fields (needed only with another, refused with another, required in production via `isProduction(config)`) throws with a message saying what to change. Call the function in `loadConfig`, so a bad value stops synth before any stack is built. A boolean needs no check: `checkNoQuotedBooleans` already refuses `"true"`
3. **Tests in `src/infra/tests/config.test.ts`:** the default, a value at each end of the range, and each value refused with its message. Add the function to the import at the top
4. **The stacks.** Read the value through the function from step 2 and pass it to each Lambda that needs it as an environment variable named in UPPER_SNAKE_CASE, such as `STRANDS_MAX_TURNS: String(strandsMaxTurns(config))`. Put it in the stack's `sharedEnv` only if most of its Lambdas read it; otherwise in the function's own `environment`. The Strands AgentCore Runtime's variables are in `orchestration.ts`, and `tests/orchestration.test.ts` lists the names it may have, so add the new one there. A field that changes resources (a switch that adds a resource, a limit on a construct) goes on the construct itself, gated on the function's value
5. **A stack test** in the stack's `src/infra/tests/<stack>.test.ts` showing the value reaching the template, as `orchestration.test.ts` does for `strandsMaxTurns` (`build({ strandsMaxTurns: 7 })`), and for a switch, the resource missing when it's off
6. **The Lambdas.** Read the variable at module level, for example `MAX_TURNS = int(os.environ["STRANDS_MAX_TURNS"])`. Where existing code gives a fallback, it must be the same as the default in `config.ts`. A variable read in `src/services/shared/src/utils.py` must reach every Lambda that calls that code, in every stack. Without a fallback, every test file that imports the handler needs the variable, so set it in the Lambda's `tests/conftest.py` (`os.environ.setdefault(...)` at the top), not only in `test_handler.py`: a full run can pass by luck of import order while one file run on its own fails. Then test the behaviour it changes, and run each test file of the Lambda on its own
7. **AppConfig**, only for a setting changeable without a deploy: add it to the `circuit-breakers` profile's `content` in `orchestration.ts`, give it a value in `_default_flags()` in `src/services/circuit-breaker/src/handler.py` (used when AppConfig can't be read), read it from the flags where it's used, and add its row to the table under "Changing settings without a deploy (AppConfig)" in `docs/configuration.md`
8. **`src/infra/config/env.example.json`**, in its section (the `"_== Section ==": "docs/configuration.md#…"` markers):
   - with a default: the field at its default, with a `"_<field>_comment"` line before it when the value alone doesn't explain it
   - optional with no default: a commented-out `"_<field>"` key whose value says what it's for and gives an example, such as `"_routerReservedConcurrency": "(optional — … such as 100 …)"`. The stacks ignore keys starting with `_`
   - required: the field with a placeholder value, which also goes in Getting started (step 11)
   - booleans without quotes
9. **`src/infra/config/env.ci.json`**, the config CI synthesises and cdk-nag checks with production rules and every optional feature that can be on at once. Add the field set to a value that turns on whatever it adds, with placeholder IDs only (zeros), so the checks see the resources it creates. Leave it out if it only changes a value a Lambda reads
10. **`docs/configuration.md`.** A row in its section's table, which is sorted by the first column: the field in backticks, its type, the default in backticks (or `—` with why, such as `— (none reserved)`), the scope and the description, in the table's own columns (some have Required instead of Default, Infrastructure has no Scope). The description gives the range, what changes and the trade-off, and says which stacks to deploy if that isn't obvious from the section. A new option of `authMode`, `networkMode`, `serviceNetwork` or `vectorStoreBackend` also goes in the comparison tables of its guide (`docs/guides/sign-in-and-access.md`, `choosing-a-network.md` or `choosing-a-vector-store.md`) and in the section's summary line. Keep `configuration.md` to the fields and short notes: how to choose between options, set one up or switch belongs in a guide
11. **`docs/getting-started.md`**, only for a field every deployer must fill in, or one route A asks dev to change: a row in the table under "2. Configure your environment", sorted by field. The README's short Getting started list names only the two email addresses, `deploymentType` and the model prefix, so it changes only if one of those does
12. **`CLAUDE.md`**, only if the field joins the "Key values" table under "Environment config" because it's one most changes touch

## Changing, renaming or removing a field

- **A new default or range:** change it in the function from step 2 and its tests, in the `/** */` comment, in `env.example.json` and `env.ci.json`, in the `configuration.md` row, and in any handler fallback (`grep -rn "<ENV_VAR>" src/services`). A change that alters what an existing deployment does when it redeploys is a breaking change: the commit type takes `!`, such as `feat!:`, and the commit body says what a deployer must do
- **A rename:** rename it everywhere above, and add the old name to `REMOVED_SETTINGS` in `config.ts` with what to write instead (a dot reaches into a section, such as `"guardrail.enableGrounding"`), with a test in `config.test.ts`, so synth stops with that message rather than ignoring a setting someone still has. Breaking (`!`)
- **A removal:** remove it everywhere above and add it to `REMOVED_SETTINGS` with why it went and what replaces it, if anything. Breaking (`!`)
- After a rename or removal, `grep -rn "<oldName>" src docs README.md CLAUDE.md --exclude-dir=node_modules --exclude-dir='cdk.out*'` finds nothing but the `REMOVED_SETTINGS` entry and its test. Remind the user to change their own `env.<env>.json` files, which aren't committed

## A use case can override it

A `Global → per-use-case` field is a config field and a registry field. The config side is the list above. The registry side is wider and follows the existing overrides, such as `ragTopK`:

- the use case registry Lambda (`src/services/use-case-registry/src/handler.py`): its validation, the record it saves, and `MAXIMUMS` if the setting has one (`SETTING_MAXIMUMS` in `config.ts` must match, and a test checks)
- where the deployment's value is the fallback for the use case's, in `src/services/shared/src/utils.py`
- the admin console's use case form (`src/frontend/hitl-review/src/useCaseFields.ts`) and its tests
- the use case fields table in `docs/use-case-fields.md`, and the "Changing answer settings" notes in `docs/configuration.md` where they apply

## Checks

Run the checks the change touches, then the gate before pushing:

- `cd src/infra && npx tsc --noEmit && npm run lint && npm test && npm run synth:ci`
- the tests of each Lambda that reads the field, together and each file on its own: `cd src/services && pytest <lambda>/tests/`, then `for f in <lambda>/tests/test_*.py; do pytest -q "$f"; done`
- `ruff check` and `python src/scripts/type_check.py` when Python changed
- `grep -n "<field>" src/infra/lib/config.ts src/infra/config/env.example.json docs/configuration.md` shows the field in all three

A config change reaches a deployment only when its stack is deployed. Say which stacks to deploy, and whether a system test should check it on dev (`docs/guides/testing.md`).
