# ADR-022: Internal and External Use Cases in One Deployment

**Date:** 07 Nov 2026  
**Status:** Proposed  
**Deciders:** Platform Engineering  
**Requirements:** FR-88 to FR-96, FR-98, FR-99 and NFR-19 in the [requirements](../../requirements.md); NFR-7 restated

---

## Context

The [design envelope](../../design-envelope.md) describes the platform as "designed for enterprise internal use". That describes one kind of use case, not the platform's limit. An organisation that runs the platform as a shared service will put use cases for its own staff next to use cases for its customers, partners or the public, often in the same deployment. For example:

- **Internal:** an HR assistant answering staff questions about leave and policy, used from the intranet.
- **External:** a healthcare provider's patient assistant, used from its patient portal and mobile app. Some of its answers are general ("how do I order a repeat prescription?"), and some are personal and draw on the patient's own record ("when is my next appointment?").

**Scale is not the main difference.** External use cases usually have many more registered users than internal ones, but far fewer of them are active at once. A provider with 1,000,000 registered patients, 2% of them using the assistant on a given day, 15% of those in the busiest hour and 5 questions each, sends about 15,000 questions an hour, or roughly 4 requests a second. That's well inside the scale envelope. Hyperscale consumer workloads stay out of scope.

**The differences are who the users are and what data the answers hold.** Some settings are already per use case: the semantic cache, judge and human review can each be turned on or off, and each use case can name a guardrail (though only one is created, FR-52) and a vector store backend. Others are fixed for the whole deployment, and those clash when audiences mix:

| Concern | Today | Problem with mixed audiences |
|---|---|---|
| Access to use cases | Any signed-in user can query any use case | A patient could query the HR assistant. FR-83 adds per-use-case groups |
| Agent tools | Tools receive the user's ID as text | A tool that reads a user's own records needs to act as that user, with that user's permissions |
| API throttle | 100 requests a second, burst 200, hardcoded on the stage and the API-key usage plan | One ceiling shared by every audience, and not configurable |
| Browser access | CORS allows any origin | Customer-facing deployments should allow only their own portals |
| Capacity | One account-level pool of Lambda concurrency and Bedrock quota | A busy use case can starve the others; there's no per-use-case limit |
| Client compatibility | Stage `v1`, no stated compatibility promise | Mobile apps stay installed for years and can't be forced to update |
| Data handling | AWS-managed keys, 90-day audit retention, review emails that include the question | Health and other special-category data need customer-managed keys (FR-58), longer retention (FR-64), and no content in email |
| Per-IP rate limit | AWS WAF blocks an IP after 1,000 requests in 5 minutes, hardcoded | A portal or app backend that calls the API from one IP is blocked at about 3 requests a second, and mobile users behind carrier NAT share IPs |
| Semantic cache | Shared by every user of a use case (the key is use case plus question) | A personal answer can be returned to another user who asks the same question |
| Sign-in | One `authMode`, with one OIDC issuer | Staff sign in through a workforce identity provider, customers through a customer one. A deployment can accept only one |

An escalated answer already gets an immediate holding reply ("Your question has been escalated for expert review…"), so external users aren't left waiting with no answer; the reviewed outcome reaching the asker is FR-59.

## Decision

### 1. Each use case declares its audience and data class

Two new registry fields, set when a use case is registered:

| Field | Values | Default |
|---|---|---|
| `audience` | `internal` (the organisation's staff) or `external` (customers, partners or the public) | `internal` |
| `dataClass` | `general` (no personal data in answers), `personal` (answers about the signed-in user) or `special-category` (health, or other GDPR Article 9 data) | `general` |

The defaults keep every existing use case working as it does today.

### 2. The platform applies the controls each class needs

The registry refuses a use case whose settings contradict its class, and the router enforces the rest on every query. The deployer declares what a use case is, rather than remembering every control it needs:

| Control | `internal` | `external` | `personal` / `special-category` |
|---|---|---|---|
| Accepted sign-in | Workforce identity provider(s) | Customer identity provider(s) | As its audience |
| Access groups (FR-83) | Optional | Required, unless the use case is open to every customer | As its audience |
| AI disclosure (FR-98) | Optional | Required | As its audience |
| Deployment baseline | None | None | `special-category` is refused unless the deployment has a customer-managed key (FR-58), audit PII scrubbing on and content-free review emails (FR-95) |
| Guardrail | Optional | Required, with prompt-attack filtering on | Required |
| Rate limits | Deployment defaults | Per-user (FR-44) and per-use-case (FR-89) limits required | As its audience |
| Review routing | Use case's own reviewers (FR-48) | Required: never the shared address | As its audience |
| Semantic cache | Shared within the use case | Shared within the use case | Per user, or off; a shared cache is refused (FR-92) |

### 3. One deployment can accept more than one identity provider

A deployment can trust several token issuers, for example a workforce OIDC provider for staff and a Cognito user pool for customers. Each use case names the issuers it accepts, and the router refuses a token from any other. A customer's token can never reach an internal use case, whatever its groups say (FR-91).

### 4. Capacity is stated as load, and configurable

"Concurrent users" doesn't say how much load a deployment carries. NFR-7 is restated as requests a second, with the steps to turn a user count into load and then into the Lambda and Bedrock quotas it needs. The API throttle and the WAF per-IP limit become configuration (FR-88), and each use case can have its own limits (FR-89), so one audience can't use up capacity meant for another.

### 5. When to use separate deployments instead

Mixing audiences in one deployment is supported, not required. A separate deployment, in its own account (NFR-13), is still the better choice when:

- a use case needs its own compliance boundary, for example a healthcare service under HIPAA or the NHS DSP Toolkit, and the organisation doesn't want the whole shared platform in scope
- a use case needs a stronger availability promise than the others
- one audience's load, or its Bedrock quota needs, would crowd out the rest.

The design envelope says so, so deployers choose deliberately.

## Consequences

**Positive:**

- One platform can serve staff and customers, with safe defaults set by what a use case is, not by remembering each control.
- The most dangerous mistakes, a shared cache on personal answers and a customer reaching an internal use case, are refused by the registry and router rather than left to review.
- Existing use cases and deployments behave as before: the defaults are `internal` and `general`, and the new configuration defaults to today's values.

**Negative:**

- More registry validation, and more combinations to test.
- Several identity providers make the authorizer more complex, in every auth mode.
- A per-user cache has a much lower hit rate, so personal use cases cost more per question. That's the right trade-off for answers that differ by user.

**Not decided here:**

- The final field names and values. `audience` and `dataClass` are working names.
- **Several customer organisations (tenants) sharing one use case.** Isolating one tenant's documents from another's at the storage layer stays out of scope. Until a tenant model is designed, each tenant with its own documents gets its own use case.
- **Clinical safety and medical-device status.** Whether an assistant counts as a medical device, and its clinical safety case, are the deployer's responsibility. FR-95 lists what the platform provides towards them.
- The detail of each requirement, which is decided when it's built.

## Alternatives considered

- **Separate deployments as the only way to serve external users.** Rejected as the only option: it doubles fixed cost and operations for organisations whose external use cases don't need their own boundary. Kept as the recommended option for regulated or high-load use cases (Decision 5).
- **A deployment-wide audience setting.** Rejected: it forces a separate deployment for every audience, and misdescribes deployments that serve both.
- **Per-use-case settings with no classes.** Rejected: each control would be one more setting to remember, and the mistakes that matter most (a shared cache on personal data) are easy to make and hard to notice.
