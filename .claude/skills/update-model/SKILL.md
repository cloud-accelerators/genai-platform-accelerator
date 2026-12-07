---
name: update-model
description: Change one of the deployment's default models (answer, fallback, judge or judge fallback) or replace a retired or retiring one, keeping env.example.json, env.ci.json, allowedModelIds, the handler and construct fallbacks, the tests and the docs in step. Use when Bedrock marks a model Legacy, a model has retired, or a newer model should become a default.
---

Change a default model, following the model lifecycle checklist in `docs/runbooks/bedrock-model-access.md` ("When a model is retiring"). Read that section first. The platform calls every model through the Converse API with the same request, so a model change is config, fallbacks and docs. Code changes only when the new model's ID has a geography prefix the platform doesn't know yet (step 9).

## What to ask

1. **The model that's going**, by ID or by setting. One ID can fill several settings: the default Haiku is both `judgeModelId` and `fallbackModelId`, and the default Sonnet is `bedrockModelId` and the judge's fallback. Change every setting that names it unless the user says otherwise
2. **The replacement**, or help picking one: the same family's newer version, from [Models at a glance](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html). For the judge, a small, cheap model; for answers, the one whose quality matters
3. **Why:** a planned change (a newer model, or one Bedrock has marked Legacy) or an emergency (the model has already retired and requests are failing). In an emergency, first give the runbook's "If a model has already retired" steps, which switch the live deployment in AppConfig in seconds; this skill makes the lasting change after
4. **Which environments.** `src/infra/config/env.<env>.json` files aren't committed; list the ones that exist and change each that names the model, after saying so

The embedding model (`embeddingModelId`) is different: changing it invalidates every stored vector. Stop and follow the runbook's "Embedding model" section instead. A prompt router's own models (`promptRouters`) are replaced as `docs/guides/intelligent-prompt-routing.md` ("Retirement") says; this skill only covers a router's `fallbackModelId` when it names the model.

## Check the replacement first

These need AWS credentials for the deployment's account (read-only is enough) and the variables from `eval "$(python src/scripts/accelerator_config.py <env> --shell)"`. Give them with the IDs filled in, one block per command, and read the results the user pastes back. `MODEL` is the profile ID the config will use, `BASE` the model ID without its geography prefix:

```bash
export AWS_PAGER=""
MODEL=eu.anthropic.claude-haiku-5-5
BASE=anthropic.claude-haiku-5-5
```

```bash
aws bedrock get-foundation-model --region ${REGION} --model-identifier ${BASE} \
  --query 'modelDetails.{lifecycle: modelLifecycle, streaming: responseStreamingSupported, inference: inferenceTypesSupported, output: outputModalities}'
```

```bash
aws bedrock get-inference-profile --region ${REGION} --inference-profile-identifier ${MODEL} \
  --query '{status: status, models: models[].modelArn}'
```

```bash
aws bedrock get-foundation-model-availability --region ${REGION} --model-id ${BASE}
```

The replacement is ready when:

- its lifecycle status is `ACTIVE`, with no `legacyTime` or `endOfLifeTime`
- it streams (`responseStreamingSupported` is true): answers and Strands agents stream
- its profile is `ACTIVE`, and every Region in `models` is in the geography the deployment keeps data in. Use the same prefix as the model it replaces (`eu.` by default, ADR-017). Moving to a `global.` profile gives up data residency: only with the user's say-so, and it changes ADR-017's decision (step 11)
- availability shows `AVAILABLE` and `AUTHORIZED`. If not, an administrator enables it once ("First-time model access" in the runbook) before the deploy, because the Lambda roles can't subscribe to a model
- its model card says it supports the Converse API and guardrails. No API says this; ask the user to confirm from the card when the model is a new family

## What to change

Work through the list in order and say which items don't apply, rather than skipping them silently. `grep -rn "<old ID>" src docs README.md CLAUDE.md .claude --exclude-dir=node_modules --exclude-dir='cdk.out*'` finds every place the old model is named; the list says what to do with each kind. Edit each place on its own rather than with one find-and-replace across the repository, which also changes examples that only need some model ID (such as the `modelOverrides` row in `docs/configuration.md`) and test sample values.

1. **`src/infra/config/env.example.json`:** each setting that names the old model, and its entry in `allowedModelIds`. Synth fails when one of the deployment's own models isn't on the list
2. **`src/infra/config/env.ci.json`:** the same changes, so CI synthesises and checks what new deployments get
3. **Each `env.<env>.json`** the user chose: the same changes. The new model may already be on its `allowedModelIds` as a spare: then don't add it again, only decide about the old one. Keep the old model on its `allowedModelIds` only while a use case still names it (step 5) or as a spare the user wants to keep; the runbook's "Keep a tested spare on the list" says why a spare is worth having
4. **`promptRouters`:** a router whose `fallbackModelId` is the old model gets the new one, in the example, CI and environment configs
5. **Use cases with their own model.** A use case's `modelId` or `fallbackModelId` in the registry isn't in the repository. Find them with an administrator's `API` and `TOKEN` (README step 6), which list every field:

   ```bash
   curl -s "${API}/registry" -H "Authorization: Bearer ${TOKEN}" | jq '.useCases[] | select(.modelId or .fallbackModelId) | {useCaseId, modelId, fallbackModelId}'
   ```

   then give the change in the admin console's Use cases tab (or `PUT /registry/{useCaseId}`). Do these before the deploy that takes the old model off `allowedModelIds`: from then on the router answers those use cases with the default models and logs a warning
6. **Hard-coded fallbacks,** used only when an environment variable is missing, so they must match the new defaults: `JUDGE_MODEL_ID` in `src/services/llm-judge/src/handler.py`, `BEDROCK_MODEL` in `src/services/use-cases/research-assistant/src/handler.py`, and the `modelId` default in `src/infra/lib/constructs/accelerator-prompt.ts`. Change only the ones whose old value is the model going
7. **Tests.** Unit and CDK tests use model IDs as sample values and don't need changing because a default moved. Change one only if it checks the example config's defaults, or if the old ID now reads as wrong next to the code it tests. Leave the model-lifecycle and failover tests' sample IDs alone
8. **Docs.** In `docs/runbooks/bedrock-model-access.md`: the Default models table, the "checked against the Bedrock model lifecycle on" date (today, `dd-mm-yyyy`) and any command that names the old model. In `docs/configuration.md`: the Default column of each changed setting's row. In `docs/running-costs.md` and `docs/design-envelope.md`: the model names and per-answer prices, worked out from [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) with the same token counts, and the README's summary of running costs if it changes. In `CLAUDE.md`'s "Key values" table: a default named there, such as the judge's. Elsewhere in `docs/` and `.claude/skills/`, change an example that shows the default models (the circuit-breaker runbook, the golden-dataset skill) and leave an example that only needs some model ID
9. **A new geography prefix only.** The prefixes the platform recognises are listed three times: `GEO_PREFIX` in `src/infra/lib/config.ts`, `PROFILE_PREFIX` in `src/infra/lib/bedrock-iam.ts` and the profile prefixes in `src/services/model-lifecycle/src/handler.py`. A new one goes in all three, with a test in `bedrock-iam.test.ts` showing the IAM it grants. With a known prefix, IAM follows `allowedModelIds` and needs no change
10. **ADRs and dated docs stay as they were written.** An ADR's own history, a "checked on" date in another guide, and a dated note such as "On 18-11-2026, …" record what was true then. Don't rewrite them to the new model
11. **ADR-017**, which records the default models: add an "Updated `dd-mm-yyyy`" note saying which model replaced which and why, update its table of defaults, and update its row's summary in `docs/architecture/adr/README.md`. If the change goes against ADR-017's decision (a `global.` profile, or a newer model chosen over data residency), it needs a new ADR that supersedes it instead; ask first

## Checks

- `grep -rn "<old ID>" src docs README.md CLAUDE.md .claude --exclude-dir=node_modules --exclude-dir='cdk.out*'` finds only what step 7 and step 10 leave on purpose, and the environments' `allowedModelIds` where a use case or a spare still needs it
- `cd src/infra && npx tsc --noEmit && npm run lint && npm test && npm run synth:ci`. Synth checks every model setting is on `allowedModelIds`
- the judge's tests when its fallback changed: `cd src/services && pytest llm-judge/tests/` (the research assistant example has none)
- each environment's config changed in step 3, synthesised the way `synth:ci` does it, without AWS calls or Docker. It prints nothing when the config loads, and stops with the problem when it doesn't, such as a model missing from `allowedModelIds`. From the repository root with the virtual environment active:

  ```bash
  cd src/infra && CDK_DEFAULT_REGION=$(python ../scripts/accelerator_config.py dev) CDK_OUTDIR=$(mktemp -d) CDK_CONTEXT_JSON='{"env":"dev","aws:cdk:bundling-stacks":[]}' npx ts-node --prefer-ts-exts bin/app.ts; cd ../..
  ```

  with each environment's name in place of `dev`, in both places
- the gate before pushing ([verification gate](../../../CONTRIBUTING.md#verification-gate))

## Deploying and after

A model setting reaches a deployment only when its stacks deploy: Knowledge, Orchestration, Observability and UseCases read the models and grant them in IAM, and Orchestration also writes them to AppConfig. A changed `promptRouters` fallback needs Foundation first. Hand the user the `/deploy` skill for the order and commands, and say that a change to `allowedModelIds` changes the Lambdas' IAM policies, so `cdk diff` shows IAM changes to review.

After the deploy:

1. Ask one question through a `simple-rag` use case and check `/debug-request` shows the new model answering and the judge scoring it
2. Run the golden-dataset evaluation for a use case that has one (`/golden-dataset` says how) and compare the scores with the last run before the change. A new judge can shift the scores when the answers haven't changed, so after a judge change look for a drop in one metric rather than only at the average
3. Check the daily model lifecycle check reports nothing on the new models (the runbook's "To see what the check finds now" command)
4. Say whether a system test should run on dev: `src/tests/system/runtimes/` and `src/tests/system/knowledge/` exercise the answer and judge models (`docs/guides/testing.md` gives the commands)
