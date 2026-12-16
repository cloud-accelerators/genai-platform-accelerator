---
name: update-model
description: Change the models a deployment may call. Replaces one of its default models (answer, fallback, judge or judge fallback) or its rerank model, adds, removes or replaces a model in allowedModelIds, or replaces a prompt router's retiring models, keeping the environment configs, env.example.json, env.ci.json, the handler and construct fallbacks, the use cases in the registry, the tests and the docs in step. Use when Bedrock marks a model Legacy, a model has retired, a newer model should become a default, or use cases need a model added to or taken off the allowed list.
---

Change the models a deployment may call, following the model lifecycle checklist in `docs/runbooks/bedrock-model-access.md` ("When a model is retiring"). Read that section first. The platform calls every model through the Converse API with the same request, so a model change is config, fallbacks, the registry and docs. Code changes only when the new model's ID has a geography prefix the platform doesn't know yet (step 9 of [Change a default model](#change-a-default-model)).

## Which change

Ask which of these it is, and follow its section:

| Change | When | Section |
|---|---|---|
| A default model | `bedrockModelId`, `fallbackModelId`, `judgeModelId`, `judgeFallbackModelId` or `knowledgeBaseParsingModelId` is going, or a newer model should replace it | [Change a default model](#change-a-default-model) |
| A prompt router's model | A router's `fallbackModelId` is going, or one of its pair is retiring | [A prompt router's models](#a-prompt-routers-models) |
| The rerank model | `rerankModelId`, or a model in `allowedRerankModelIds`, is going or isn't offered in `rerankRegion` | [The rerank model](#the-rerank-model) |
| Add an allowed model | Use cases need a model that isn't on `allowedModelIds` | [Add an allowed model](#add-an-allowed-model) |
| Remove an allowed model | A model no default uses should no longer be chosen, or is retiring | [Remove an allowed model](#remove-an-allowed-model) |
| Replace an allowed model | The use cases on one model should move to another | [Replace an allowed model](#replace-an-allowed-model) |

For the allowed-model changes, list the `src/infra/config/env.<env>.json` files that exist (they aren't committed) and which of them set `allowedModelIds`. One that doesn't allows any model: there's nothing to add, and removing a model from it means writing the whole list first, which is a bigger decision; say so and ask. `env.example.json` and `env.ci.json` list only the default models, so adding or removing any other model changes only the uncommitted environment files, and there's nothing to commit unless a doc names the model.

The embedding model (`embeddingModelId`) is different: changing it invalidates every stored vector. Stop and follow the runbook's "Embedding model" section instead. Creating a router, removing one, or pointing to an existing router by `arn` follow `docs/guides/intelligent-prompt-routing.md` instead.

## Check a model before it's used

Check every model before it becomes a default, joins `allowedModelIds` or goes into a router. These need AWS credentials for the deployment's account (read-only is enough) and the variables from `eval "$(python src/scripts/accelerator_config.py <env> --shell)"`. Give them with the IDs filled in, one block per command, and read the results the user pastes back. `MODEL` is the profile ID the config will use, `BASE` the model ID without its geography prefix:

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

The model is ready when:

- its lifecycle status is `ACTIVE`, with no `legacyTime` or `endOfLifeTime`
- it streams (`responseStreamingSupported` is true): answers and Strands agents stream
- its profile is `ACTIVE`, and every Region in `models` is in the geography the deployment keeps data in. Use the same prefix as the deployment's other models (`eu.` by default, ADR-017). A `global.` profile gives up data residency: only with the user's say-so, and for a default model it changes ADR-017's decision (step 11 of [Change a default model](#change-a-default-model))
- availability shows `AVAILABLE` and `AUTHORIZED`. If not, an administrator enables it once ("First-time model access" in the runbook) before the deploy, because the Lambda roles can't subscribe to a model
- its model card says it supports the Converse API and guardrails. No API says this; ask the user to confirm from the card when the model is a new family

## Change a default model

### What to ask

1. **The model that's going**, by ID or by setting. One ID can fill several settings: the default Haiku is both `judgeModelId` and `fallbackModelId`, and the default Sonnet is `bedrockModelId` and the judge's fallback. Change every setting that names it unless the user says otherwise
2. **The replacement**, or help picking one: the same family's newer version, from [Models at a glance](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html). For the judge, a small, cheap model; for answers, the one whose quality matters. [Check it](#check-a-model-before-its-used) before changing anything
3. **Why:** a planned change (a newer model, or one Bedrock has marked Legacy) or an emergency (the model has already retired and requests are failing). In an emergency, first give the runbook's "If a model has already retired" steps, which switch the live deployment in AppConfig in seconds; this skill makes the lasting change after
4. **Which environments.** List the `env.<env>.json` files that exist and change each that names the model, after saying so

### What to change

Work through the list in order and say which items don't apply, rather than skipping them silently. `grep -rn "<old ID>" src docs README.md CLAUDE.md .claude --exclude-dir=node_modules --exclude-dir='cdk.out*'` finds every place the old model is named; the list says what to do with each kind. Edit each place on its own rather than with one find-and-replace across the repository, which also changes examples that only need some model ID (such as the `modelOverrides` row in `docs/configuration.md`) and test sample values.

1. **`src/infra/config/env.example.json`:** each setting that names the old model, and its entry in `allowedModelIds`. Synth fails when one of the deployment's own models isn't on the list
2. **`src/infra/config/env.ci.json`:** the same changes, so CI synthesises and checks what new deployments get
3. **Each `env.<env>.json`** the user chose: the same changes. The new model may already be on its `allowedModelIds` as a spare: then don't add it again, only decide about the old one. Keep the old model on its `allowedModelIds` only while a use case still names it (step 5) or as a spare the user wants to keep; the runbook's "Keep a tested spare on the list" says why a spare is worth having
4. **`promptRouters`:** a router whose `fallbackModelId` is the old model gets the new one, in the example, CI and environment configs
5. **Use cases with their own model.** A use case's `modelId` or `fallbackModelId` in the registry isn't in the repository: [find and move them](#find-the-use-cases-on-a-model). Do these before the deploy that takes the old model off `allowedModelIds`: from then on the router answers those use cases with the default models and logs a warning
6. **Hard-coded fallbacks,** used only when an environment variable is missing, so they must match the new defaults: `JUDGE_MODEL_ID` in `src/services/llm-judge/src/handler.py`, `BEDROCK_MODEL` in `src/services/use-cases/research-assistant/src/handler.py`, and the `modelId` default in `src/infra/lib/constructs/accelerator-prompt.ts`. Change only the ones whose old value is the model going
7. **Tests.** Unit and CDK tests use model IDs as sample values and don't need changing because a default moved. Change one only if it checks the example config's defaults, or if the old ID now reads as wrong next to the code it tests. Leave the model-lifecycle and failover tests' sample IDs alone
8. **Docs.** In `docs/runbooks/bedrock-model-access.md`: the Default models table, the "checked against the Bedrock model lifecycle on" date (today, `dd MMM yyyy`) and any command that names the old model. In `docs/configuration.md`: the Default column of each changed setting's row. In `docs/running-costs.md` and `docs/design-envelope.md`: the model names and per-answer prices, worked out from [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) with the same token counts, and the README's summary of running costs if it changes. In `CLAUDE.md`'s "Key values" table: a default named there, such as the judge's. Elsewhere in `docs/` and `.claude/skills/`, change an example that shows the default models (the circuit-breaker runbook, the golden-dataset skill) and leave an example that only needs some model ID
9. **A new geography prefix only.** The prefixes the platform recognises are listed three times: `GEO_PREFIX` in `src/infra/lib/config.ts`, `PROFILE_PREFIX` in `src/infra/lib/bedrock-iam.ts` and the profile prefixes in `src/services/model-lifecycle/src/handler.py`. A new one goes in all three, with a test in `bedrock-iam.test.ts` showing the IAM it grants, and in `PROFILE_GEOGRAPHIES` in `config.ts` against the Regions that can call it, or synth won't check it. With a known prefix, IAM follows `allowedModelIds` and needs no change
10. **ADRs and dated docs stay as they were written.** An ADR's own history, a "checked on" date in another guide, and a dated note such as "On 18 Nov 2026, …" record what was true then. Don't rewrite them to the new model
11. **ADR-017**, which records the default models: add an "Updated `dd MMM yyyy`" note saying which model replaced which and why, update its table of defaults, and update its row's summary in `docs/architecture/adr/README.md`. If the change goes against ADR-017's decision (a `global.` profile, or a newer model chosen over data residency), it needs a new ADR that supersedes it instead; ask first

### Checks

- `grep -rn "<old ID>" src docs README.md CLAUDE.md .claude --exclude-dir=node_modules --exclude-dir='cdk.out*'` finds only what step 7 and step 10 leave on purpose, and the environments' `allowedModelIds` where a use case or a spare still needs it
- `cd src/infra && npx tsc --noEmit && npm run lint && npm test && npm run synth:ci`. Synth checks every model setting is on `allowedModelIds`
- the judge's tests when its fallback changed: `cd src/services && pytest llm-judge/tests/` (the research assistant example has none)
- each environment's config changed in step 3, synthesised the way `synth:ci` does it, without AWS calls or Docker. It prints nothing when the config loads, and stops with the problem when it doesn't, such as a model missing from `allowedModelIds`. From the repository root with the virtual environment active:

  ```bash
  cd src/infra && CDK_DEFAULT_REGION=$(python ../scripts/accelerator_config.py dev) CDK_OUTDIR=$(mktemp -d) CDK_CONTEXT_JSON='{"env":"dev","aws:cdk:bundling-stacks":[]}' npx ts-node --prefer-ts-exts bin/app.ts; cd ../..
  ```

  with each environment's name in place of `dev`, in both places
- the gate before pushing ([verification gate](../../../CONTRIBUTING.md#verification-gate))

### Deploying and after

A model setting reaches a deployment only when its stacks deploy: Knowledge, Orchestration, Observability and UseCases read the models and grant them in IAM, and Orchestration also writes them to AppConfig. A changed `promptRouters` fallback needs Foundation first. So does a changed `knowledgeBaseParsingModelId`, which only Foundation and Observability read: it replaces the Knowledge Base's data source, which reads every document again with the new model at its price per page ([running costs](../../../docs/running-costs.md#knowledge-base-parsing)), so say so before the deploy. Hand the user the `/deploy` skill for the order and commands, and say that a change to `allowedModelIds` changes the Lambdas' IAM policies, so `cdk diff` shows IAM changes to review.

After the deploy:

1. Ask one question through a `simple-rag` use case and check `/debug-request` shows the new model answering and the judge scoring it
2. Run the golden-dataset evaluation for a use case that has one (`/golden-dataset` says how) and compare the scores with the last run before the change. A new judge can shift the scores when the answers haven't changed, so after a judge change look for a drop in one metric rather than only at the average
3. Check the daily model lifecycle check reports nothing on the new models (the runbook's "To see what the check finds now" command)
4. Say whether a system test should run on dev: `src/tests/system/runtimes/` and `src/tests/system/knowledge/` exercise the answer and judge models (`docs/guides/testing.md` gives the commands)

## Find the use cases on a model

Use cases choose their own `modelId` and `fallbackModelId` in the registry, which isn't in the repository. With an administrator's `API` and `TOKEN` (step 6 of `docs/getting-started.md`), and `MODEL` set to the model's ID, or to `prompt-router:<name>` for a router:

```bash
curl -s "${API}/registry" -H "Authorization: Bearer ${TOKEN}" | jq --arg m "${MODEL}" '.useCases[] | select(.modelId == $m or .fallbackModelId == $m) | {useCaseId, runtime, modelId, fallbackModelId}'
```

Move each one in the admin console's Use cases tab, or with `PUT /registry/{useCaseId}` and only the field that changes, such as `{"modelId": "eu.amazon.nova-pro-v1:0"}`; `null` puts the use case back on the default models. A Strands agent Lambda can also name a model in its own code: `grep -rn "<ID>" src/services/use-cases` finds the examples, and an agent in another repository is the user's to check.

## Add an allowed model

1. **Is it already allowed?** A model on `allowedModelIds`, or behind a router in `promptRouters` (each router's models and `fallbackModelId` are added for you), needs nothing. Say so and stop
2. **[Check it](#check-a-model-before-its-used).** A use case's model must stream like a default. A new geography prefix also needs step 9 of [Change a default model](#change-a-default-model)
3. **Add it to `allowedModelIds`** in each environment the user chose. Not in `env.example.json` or `env.ci.json`, which list only the defaults
4. **[Check](#checks) each changed environment's config** with the synth command there, then hand the user `/deploy`: Knowledge, Orchestration, Observability and UseCases, as for a default. IAM grants the model only after the deploy, and the registry refuses it until then
5. **After the deploy:** the admin console's Model list offers it. Choose it for a test use case, ask one question and check `/debug-request` shows it answering

## Remove an allowed model

Stop and say why when any of these is true:

- **A default model names it** in that environment (`bedrockModelId`, `fallbackModelId`, `judgeModelId`, `judgeFallbackModelId`): synth would fail. Change the default first ([Change a default model](#change-a-default-model))
- **A router in `promptRouters` uses it**, as `defaultModelId`, `alternateModelId` or `fallbackModelId`: the router adds it back to the list, so taking it off does nothing. Change the router first ([A prompt router's models](#a-prompt-routers-models)). For a router brought by `arn`, whose models are listed by hand, taking one off makes every call through the router fail with `AccessDeniedException`: remove the router first, as the prompt routing guide's "Removing a router" says
- **AppConfig names it as a default.** In an incident someone may have switched to a spare there. Read the `circuit-breakers` profile with the first CLI block of "Immediate relief" in `docs/runbooks/cost-budget-exhaustion.md`, then `jq '{activeModel, fallbackModel, judgeModel, judgeFallbackModel, allowedModelIds}' ${WORK}/flags.json`. Reading it needs the deployer's credentials: view-only access can list the profile but not read it. The deploy that removes the model writes `env.<env>.json`'s defaults back to AppConfig, so if a spare is standing in for a failing default, that default needs changing first

Then:

1. **Has it already retired?** Then its use cases are failing now. First give the runbook's "If a model has already retired" step: take it off `allowedModelIds` in AppConfig, which moves them to the default models within about 15 seconds
2. **Move its use cases** ([Find the use cases on a model](#find-the-use-cases-on-a-model)), agreeing with the user where each goes. Do this before the deploy: from then on the router answers a use case left on it with the default models, logs a warning and raises the `use-case-model-not-allowed` alarm
3. **Take it off `allowedModelIds`** in each environment the user chose
4. **`grep -rn "<ID>" src docs README.md CLAUDE.md .claude --exclude-dir=node_modules --exclude-dir='cdk.out*'`**: a doc that names it as a spare or a recommendation changes; an example that only needs some model ID, a test sample value and a dated note stay ([Change a default model](#change-a-default-model), steps 7 and 10)
5. **[Check](#checks) each changed environment's config**, then hand the user `/deploy` for the same stacks as adding one. `cdk diff` shows the IAM grant going
6. **After the deploy,** check nothing still names it:

   ```bash
   aws lambda invoke --function-name ${APP}-model-lifecycle \
     --payload '{"notify": false}' --cli-binary-format raw-in-base64-out lifecycle.json
   jq '[.checked[].configuredId, .notAllowed[]]' lifecycle.json
   ```

   The model shouldn't be in the list, and nor should any use case

## Replace an allowed model

Add the new model, move the use cases, then remove the old one, with a deploy for each end: the registry refuses the new model until it's deployed, and the old one is still needed until its use cases have moved.

1. [Add an allowed model](#add-an-allowed-model) for the new one, and deploy
2. Move the use cases on the old model to it ([Find the use cases on a model](#find-the-use-cases-on-a-model)), and ask one question through one of them
3. [Remove an allowed model](#remove-an-allowed-model) for the old one, and deploy

One deploy for both is possible when a short spell on the default models is acceptable: the use cases answer with them, with the alarm, from the deploy until they're moved. Ask before choosing it. If the old model has already retired, take it off AppConfig's `allowedModelIds` first, as in the remove steps.

## The rerank model

`rerankModelId` is a model ID with no inference profile, called in `rerankRegion`, which can differ from the deployment's Region. It isn't in `allowedModelIds` or the handler fallbacks, and the code has no default model. Use cases can choose their own `rerankModelId` from `allowedRerankModelIds` (or, with none set, from `KNOWN_RERANK_MODELS`), and the Knowledge stack grants those in IAM on their own.

Before changing anything, find the use cases that chose the old model as their own: [Find the use cases on a model](#find-the-use-cases-on-a-model), with `select(.rerankModelId == $m)` as the filter. Move them to the new model, or clear theirs so they follow the deployment, in the admin console's **Rerank model** or with `PUT /registry/{useCaseId}` (`null` clears it).

1. Pick a replacement offered in `rerankRegion` from [Supported Regions and models for reranking](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank-supported.html). Check it with the commands in [Check a model before it's used](#check-a-model-before-its-used), with `--region` set to `rerankRegion`, skipping the inference profile and streaming checks
2. Set `rerankModelId` in each `src/infra/config/env.<env>.json` that sets it, the commented-out `_rerankModelId` example in `env.example.json`, and `env.ci.json`. Where `allowedRerankModelIds` is set (`env.ci.json` sets it), add the new model and take the old one off once no use case names it. If the new model isn't in `KNOWN_RERANK_MODELS` in `src/infra/lib/config.ts`, synth warns: add it there and to `KNOWN_RERANK_MODELS` in `src/services/shared/src/utils.py` (a test checks they match), with a test in `config.test.ts`
3. Update the docs that name the model: `grep -rn "<old model ID>" docs README.md src --exclude-dir=node_modules --exclude-dir='cdk.out*'`. ADR-027 records the decision, so leave it as it is unless the user is changing the decision
4. Deploy Knowledge (IAM and `inbound-rag`), Orchestration (the console's defaults) and Observability (the daily lifecycle check). Then ask a question through a use case that reranks, and check the `<appName>-inbound-rag` log for `rerank_complete`, not `rerank_failed`

## A prompt router's models

Read `docs/guides/intelligent-prompt-routing.md`, "Check model and Region support first" and "Retirement", first.

**A router's `fallbackModelId`** is a model for failover, not for routing: give it the new model in each config that has the router (the example, CI and environment configs), after [checking it](#check-a-model-before-its-used). Changing it doesn't replace the router. Deploy Foundation first, since it writes the routers the Lambdas read, then the stacks for an allowed model.

**A router's `defaultModelId` or `alternateModelId` that's retiring:**

1. **Is there a newer pair that can route in the deployment's Region?** Check the [supported models table](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-routing.html#prompt-routing-support) with the user, and [check both models](#check-a-model-before-its-used). Both must come from the same provider
2. **If there is,** swap the pair in `promptRouters` in each config that has the router, keeping the router's name, so its use cases follow with no change to them. The new models are added to `allowedModelIds` for you; take the old ones off where they were also listed by hand, unless a use case names them ([Find the use cases on a model](#find-the-use-cases-on-a-model)). Changing the pair replaces the router: Foundation creates the new one before deleting the old. Deploy Foundation first, then Knowledge, Orchestration, Observability and UseCases
3. **If there isn't,** move the router's use cases to a plain model first (`MODEL=prompt-router:<name>` in [Find the use cases on a model](#find-the-use-cases-on-a-model)), then remove the router as the guide's "Removing a router" says. Say that its use cases lose routing until a pair is offered
4. **After the deploy,** ask one question through a use case on the router and check `/debug-request` shows the router answering, then run the lifecycle check above: the old models shouldn't appear

A router brought by `arn` isn't changed here: its pair is whatever the router in the account has. Point `arn` at another router, or remove it, as the guide says.
