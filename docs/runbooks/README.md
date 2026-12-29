# Runbooks

What to do when something goes wrong in operation. Each runbook covers the symptoms, how to diagnose them and how to fix them. [Alarms and Metrics](../guides/alarms-and-metrics.md) lists every alarm and the runbook for each.

**When an alarm emails, start with [Alarm Triage](alarm-triage.md).** It gives each alarm's likely causes and quick fix, links to the runbook below that covers it in full, and says what to check first when several alarms fire together.

| Runbook | When to use |
|---|---|
| **Deploying, updating and removing** | |
| [AgentCore Container Deployment](agentcore-container-deployment.md) | Testing and rolling out a change to the Strands/AgentCore container, rolling back, clearing old images, scanning the image for vulnerabilities and fixing findings |
| [CDK Deploy Failures](cdk-deploy-failures.md) | `cdk deploy` failed or rolled back; stack stuck in `ROLLBACK_COMPLETE` or `REVIEW_IN_PROGRESS`; "already exists" or "Cannot delete export" on retry; API returns 403 after deploying |
| [Teardown and Network Clean-up Failures](teardown-failures.md) | Removing a deployment or switching from `serviceNetwork: "vpc"` stalls: a stack stuck deleting, Foundation `DELETE_FAILED` on its security group, or a security group left behind |
| **Models and spend** | |
| [Bedrock Model Access](bedrock-model-access.md) | Enabling model access; model not available in region; model retirement alerts and lifecycle checks |
| [Circuit Breaker & Model Failover](circuit-breaker-failover.md) | A model keeps failing and its fallback is being called first, or a model must be switched by hand |
| [Cost Budget Exhaustion](cost-budget-exhaustion.md) | Users hitting 429 token-budget errors |
| **Answers and knowledge** | |
| [Document Ingestion Failures](document-ingestion-failures.md) | Uploaded documents not appearing in knowledge base |
| [Feedback Loop Failures](feedback-loop-failures.md) | HITL corrections not being indexed back into the vector store |
| [HITL Queue Management](hitl-queue-management.md) | Human review queue backed up; reviewer decisions not completing |
| [Knowledge Indexes](knowledge-indexes.md) | An orphaned index reported, or a use case's documents not moving after its index changed |
| [RAGAS Evaluation Alerts](ragas-evaluation.md) | Faithfulness, relevancy, precision, or recall scores drop in nightly evaluation |
| [Semantic Cache Invalidation](semantic-cache-invalidation.md) | Stale cached answers after knowledge base update |
| **Blocked questions and security** | |
| [Guardrails False Positives](guardrails-false-positives.md) | Legitimate queries blocked by topic denial, PII or content filters |
| [Pre-Validation False Positives](pre-validation-false-positives.md) | Comprehend blocking legitimate queries |
| [Security Incident Response](security-incident-response.md) | API key or Cognito token compromised; suspected prompt injection |
| **Lost data** | |
| [Restoring Data](restoring-data.md) | Documents, conversations, reviews, use case settings, an index or a whole table deleted, overwritten or changed by mistake |
| **Users** | |
| [Managing Users](managing-users.md) | Adding, resetting and removing users; sending users their review outcomes; adding reviewers |

Deploying for the first time, and removing a deployment, are in the [deployment guide](../guides/deployment.md).
