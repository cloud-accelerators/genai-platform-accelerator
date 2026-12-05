---
name: debug-request
description: Trace a failed or unexpected Accelerator request by requestId — CloudWatch Insights queries, X-Ray link, audit-table and async-result lookups. Use when a query returned an error, a wrong answer or never finished.
---

Debug a failed or unexpected Accelerator request using requestId.

## What to do

1. Ask for the requestId (format: UUID v4)
2. Ask which environment (dev / prod), and have the user set `export REQUEST_ID=<the id>` along with the variables below, so the commands paste unchanged
3. Generate the CloudWatch Insights queries to run — provide these as copy-pasteable blocks
4. Interpret the results when the user pastes them back

## CloudWatch Insights queries to generate

### Request trace
```
fields @timestamp, @message, @logStream
| filter @message like /"{REQUEST_ID}"/
| sort @timestamp asc
| limit 100
```
Run against the `/aws/lambda/<appName>-` log groups (in Logs Insights, select log groups by that prefix). Replace `{REQUEST_ID}` in the queries with the request's ID. Every log line carries `xray_trace_id`, for the trace below.

It finds only the lines that carry `request_id`. The router, llm-judge, the simple-rag runtime, agent-dispatcher and async-postprocessor add it, but on success most of them log little or nothing: a successful simple-rag request often shows just the router's `conversation_loaded` and the judge's `judge_start` / `judge_verdict`, and a successful agent request just the router's lines. Warnings and errors do carry it. pre-validation, inbound-rag, semantic-cache and quality-exception never log the request ID, and nor do the agents' own logs, which are in `/aws/bedrock-agentcore/runtimes/` (the shared Strands container and the managed-agent harness), not `/aws/lambda/`. Find those lines by the request's time in their own log groups, or follow the X-Ray trace, which covers every Lambda call.

### Find the judge score
```
fields @timestamp, @message
| filter @message like /"{REQUEST_ID}"/
| filter @message like /judge/
| sort @timestamp asc
```

### Find HITL escalation
```
fields @timestamp, @message
| filter @message like /"{REQUEST_ID}"/
| filter @message like /hitl/
```
Escalations start the `<appName>-hitl-workflow` Step Functions state machine — check its executions in the console for the review state.

### Tokens used
The audit record below has the request's token counts. Recording them only logs when it fails, as `cost_enforcer_record_error`:
```
fields @timestamp, @message
| filter @message like /cost_enforcer_record_error/
| sort @timestamp desc
```

## X-Ray trace

Take `xray_trace_id` from any of the request's log lines and open it in the CloudWatch console's trace view (Application Signals → Traces, or X-Ray traces), searching by trace ID. Traces aren't annotated with the request ID; the router annotates `UseCaseId` and `Runtime`, so a trace query such as `annotation.UseCaseId = "policy-assistant"` around the request's time also finds it.

## DynamoDB audit lookup

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

```bash
aws dynamodb query --table-name ${APP}-metrics --key-condition-expression "pk = :pk" --expression-attribute-values "{\":pk\":{\"S\":\"REQUEST#${REQUEST_ID}\"}}" --region ${REGION}
```

## Async runtimes (strands / managed-agent / pipeline)

These return 202 and run in the `<appName>-agent-execution` state machine. Check the result record:
```bash
aws dynamodb get-item --table-name ${APP}-async-results --key "{\"requestId\":{\"S\":\"${REQUEST_ID}\"}}" --region ${REGION}
```
If its status is stuck at `RUNNING`, find the SFN execution for the requestId and check which task failed (agent-dispatcher or async-postprocessor). Records expire after 24 hours.

## Common failure patterns

| Symptom | Likely cause | Where to look |
|---|---|---|
| 202 but polling never completes | Async SFN execution failed | `<appName>-agent-execution` executions, agent-dispatcher logs |
| 400 with pii_detected | Comprehend flagged PII | pre-validation Lambda logs |
| 429 | Token budget exceeded | `<appName>-cost-budgets` DynamoDB table |
| 503 | Circuit breaker open (`enableAI` off) | AppConfig console → the `<appName>` application |
| cached=true but wrong answer | Cache namespace collision | Check useCaseId in request |
| Empty sources | No docs in the use case's index | Check ingestion table status — use the `troubleshoot-ingestion` skill |
| `escalated: true` in the response | Judge score below threshold | quality-exception logs, `<appName>-hitl-queue`, `<appName>-hitl-workflow` executions |
| judgeScore=1 | Judge model error or hallucination | llm-judge Lambda logs |
