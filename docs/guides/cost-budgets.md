# Cost budgets

This guide covers limiting how many tokens the deployment, each user and each use case can use in a day. The budgets' settings are listed in the [configuration reference](../configuration.md#cost-controls).

The `CostEnforcer` checks three budget tiers on every request before any model is called. A budget that can't be checked refuses the request with HTTP 503 ([if a budget can't be checked](#if-a-budget-cant-be-checked)). When any budget is exhausted the request is rejected with HTTP 429 — no tokens are consumed and no Bedrock call is attempted.

| Budget | Config key | Scope | Default |
|---|---|---|---|
| Global | `globalDailyTokenBudget` | All users, all use cases combined | 5,000,000 |
| Per-use-case | `dailyTokenBudget` (registry field) | All users for one use case | None |
| Per-user | `perUserDailyTokenBudget` | One user across all use cases | 100,000 |

All three budgets reset at midnight UTC, which isn't midnight local time in every Region or season.

## What counts

The tokens the answering model and the judge report, including those from failed agent and pipeline runs, and from an agent's first try before its fallback model. Every token counts the same, whichever model used it. An agent Lambda's failed run only counts if the Lambda returns its token counts. A run that crashes or times out before it reports its tokens isn't counted. Embeddings, guardrail checks, the nightly evaluation and AgentCore Memory's own model use aren't counted.

## What a refusal covers

Each budget refuses only its own scope with a `429`: a user who reaches theirs is refused until midnight UTC while everyone else carries on; a use case's budget refuses that use case for everyone; the global budget refuses every request. A request is checked before any model call and counted after it, so the request that crosses a budget still completes, and requests running at the same time can each take it a little further over. Nothing warns before a budget runs out yet. So budgets limit spending, but aren't a hard cap.

## Who counts as a user

The per-user budget follows the caller's identity, which depends on `authMode` ([what each mode supports](sign-in-and-access.md#what-each-mode-supports)): with `cognito` or `oidc` each person who signs in has their own budget, with `iam` each IAM role or user, and with `api-key` everyone holding a key shares one. So when an application's backend calls the API for many people with one key or role, they all share one per-user budget: raise `perUserDailyTokenBudget` to suit it, and rely on the per-use-case and global budgets. Budgets for each customer organisation, and per-person budgets behind one backend, aren't built yet ([requirements](../requirements.md)).

## If a budget can't be checked

If DynamoDB returns an error, so a budget can't be checked, the question is refused with a `503`, not a `429`. Operators can allow these questions during an incident with `allowUncheckedBudgets` ([incident switches](../configuration.md#incident-switches)). If tokens can't be recorded after an answer, the answer is still returned, but the counters are too low. The `<appName>-budget-table-errors` alarm covers both.

## Setting global and per-user budgets

Set them in `src/infra/config/env.<env>.json` before deploying:

```json
{
  "globalDailyTokenBudget": 5000000,
  "perUserDailyTokenBudget": 100000
}
```

Changes require a redeploy of the Orchestration stack (`npx cdk deploy ${STACK}Orchestration-${ENV} --context env=${ENV}` from `src/infra`, with the variables [set up](deployment.md#set-up-the-variables)). For an emergency increase without a redeploy, deploy a new version of the circuit-breaker flags in AppConfig with a higher `globalDailyTokenBudget` or `perUserDailyTokenBudget`; it takes effect within about 15 seconds. See [Cost Budget Exhaustion](../runbooks/cost-budget-exhaustion.md#immediate-relief--emergency-budget-increase).

## Setting a per-use-case budget

A per-use-case budget limits one use case's daily tokens across all its users. Set it when registering the use case, on its CDK construct, in the admin console, or later through the registry API, with no redeploy. With an administrator's token (sign in as in [step 6 of Getting started](../getting-started.md#6-register-your-first-use-case), which sets `API` and `TOKEN`), and your use case's ID in place of `my-use-case`:

```bash
curl -X PUT "${API}/registry/my-use-case" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"dailyTokenBudget": 500000}'
```

Set `dailyTokenBudget` to `null` or `0` to remove the cap.

## Sizing budgets

What a question costs depends mostly on how much text it sends the model: the retrieved chunks (`ragTopK` × `chunkSize`), the conversation history and the answer. With the defaults, answering a simple-rag question over real documents takes roughly 3,000–5,000 tokens. The judge reads its own instructions, the passages, the question and the answer, so with it on, allow for 2 to 2.5 times that: roughly 6,000–12,500 tokens. This is a rough guide: in one test question with short passages, the answer used 872 tokens and the judge 1,208, about 2.4 times the answer alone. The default 100,000 per user is then about 8–16 questions a day with the judge on, or 20–30 with it off; each pipeline step and each agent tool call adds about as much again, and a cached answer costs nothing. Set `globalDailyTokenBudget` to the questions you expect across everyone in a day times that cost, with headroom, then adjust from real usage in the audit records (`inputTokens` and `outputTokens` for the answer, `judgeInputTokens` and `judgeOutputTokens` for the judge) and the budget counters ([monitoring usage](#monitoring-usage)).

## Monitoring usage

Budget counters live in the `<appName>-cost-budgets` DynamoDB table, keyed by scope and UTC date:

| Budget key | Scope |
|---|---|
| `global:{date}` | Platform-wide daily total |
| `usecase:{useCaseId}:{date}` | Per-use-case daily total |
| `user:{userId}:{date}` | Per-user daily total |

See the [Cost Budget Exhaustion runbook](../runbooks/cost-budget-exhaustion.md) for investigation and remediation steps when users hit 429 errors.

---

**Next:** for answers that arrive as soon as they're ready, without polling, [Real-time results](real-time-results.md).
