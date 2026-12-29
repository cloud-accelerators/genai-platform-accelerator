# ADR-030: Use Case Change History

**Date:** 29 Dec 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-2, in the [requirements](../../requirements.md)

---

## Context

The registry kept a use case's current settings, with who last changed it and when. Once a prompt, model, guardrail or threshold was edited, nobody could say what the use case was set to when it gave an earlier answer, or which change made its evaluation scores fall. [ADR-029](ADR-029-responsible-ai-shared-responsibility.md) made keeping each change a requirement.

Use cases change in more than one way:

- **The registry API**, which the admin console uses too. It records the caller.
- **The CDK use case constructs**, which write the record straight to the table when their stack is created, updated or deleted. An update replaces the whole record, and nothing says who deployed it.
- **By hand**, in the DynamoDB console or CLI.

---

## Decision

**A Lambda reads the registry table's DynamoDB stream and writes every change to its own table.**

- **What's recorded:** the full settings before and after, the names of the settings that changed, when, and what kind of change it was. A write that changes no setting isn't recorded.
- **Who made it:** the administrator, for a change made through the API. For any other, the entry says it was made outside the API, since the stream doesn't say who made it. The two are told apart by `updatedAt`, which only the API sets.
- **Kept for good**, after the use case is deleted too, like the record of its deletion. An expiry could remove the settings behind an answer someone asks about later. The table has point-in-time recovery and uses the deployment's key.
- **Read through the API** by administrators only, with `GET /registry/{useCaseId}/changes`. The Lambda can add to the history and read it, but not change or delete it.
- **Recorded once:** the entry's key comes from the stream's time and sequence number, so a retry writes the same entry again.
- **Failures are noticed:** a change that still fails after 10 retries goes to a dead-letter queue, which has an alarm. The queue holds only the change's place in the stream, which keeps it for 24 hours, so [Use case changes not recorded](../../runbooks/alarm-triage.md#use-case-changes-not-recorded) shows how to send it again.

---

## Consequences

**Positive**

- Every change is covered, including ones made by CDK, and any new way of writing to the registry is covered without extra code.
- Saving a use case doesn't depend on the history: if recording fails, the change is still made.

**Negative**

- A change shows a few seconds after it's made, not at once.
- A change made by a deploy or by hand has no name. CloudFormation's events or CloudTrail have to be searched for it.
- Old system prompts, and administrators' email addresses or names, are kept after a use case is deleted for good.
- History starts when this version is deployed. The first change after that records the settings the use case had until then.

**Not decided here**

- Showing the history in the example admin console.
- Changes to the deployment's own settings, such as its default models. Those are in the deployer's configuration and AppConfig's versions.

---

## Alternatives considered

- **Write the history in the registry Lambda, in one transaction with the change.** The two could never differ, but it would miss every change made by the CDK constructs, which is how a use case kept in code is changed.
- **Keep the history in the registry table**, beside the deletion records. Several Lambdas scan that table for use cases, so each would read, and have to skip, an ever-growing number of entries.
- **Rely on CloudTrail.** Its data events for DynamoDB record who wrote an item, but not its values, and cost extra for every read and write.
- **Rely on point-in-time recovery.** It goes back 35 days at most and restores a whole table to answer one question.

---

## Related

- [ADR-023: Roles and Use Case Access](ADR-023-roles-and-use-case-access.md)
- [ADR-029: Responsible AI Shared Responsibility](ADR-029-responsible-ai-shared-responsibility.md)
