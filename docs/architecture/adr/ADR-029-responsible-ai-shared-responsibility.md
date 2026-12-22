# ADR-029: Responsible AI Shared Responsibility

**Date:** 22 Dec 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** NFR-17, with FR-2, FR-9, FR-15 and FR-25, in the [requirements](../../requirements.md)

---

## Context

The platform exists so that every use case gets safe, responsible AI controls whoever builds it. AWS's guidance for checking that is the [Well-Architected Responsible AI Lens](https://docs.aws.amazon.com/wellarchitected/latest/responsible-ai-lens/responsible-ai-lens.html), published in November 2025. It has eight focus areas, 28 questions and about 85 best practices, organised around ten dimensions: controllability, explainability, fairness, governance, privacy, robustness, safety, security, transparency and veracity.

The Lens is written for a team building one AI use case. Most of its best practices are decisions only that team can make: whether AI is the right answer, who the use case affects, which harms matter, what thresholds it must meet before release, and what its users are told. A shared platform runs many use cases it knows nothing about in advance, so it can't make those decisions. What it can do is give every use case the controls and the means to test them.

Working through every best practice against the platform found:

- **Already provided:** controllability (switches, budgets, tools per use case), veracity (the judge, human review, the nightly evaluation), safety and privacy controls, and governance through administrator-only registration, an audit record and use case deletion.
- **Gaps already tracked:** claim-level provenance, AI disclosure, a use case card with an owner and purpose, long-term audit records, evaluating agents and pipelines, untrusted content in prompts, attack-question regression tests and an alarm on repeated guardrail interventions.
- **Gaps not tracked before:** no record of the changes to a use case's settings, nothing reporting how often reviewers agree with the judge, and no check for personal details in documents when they're indexed.
- **An open question:** whether the platform should measure fairness.

---

## Decision

**The platform provides the controls that apply to every use case and the means to test them. Each use case's owner works through the Lens for their use case, and decides whether and how to test it for fairness.**

- [Responsible AI](../../responsible-ai.md) states the split for each of the ten dimensions: what the platform does, what's left to each use case's owner and what isn't built yet. It also says what the platform gives an owner for each of the Lens's eight areas. Security stays in [Security](../../security.md), which the Lens also leaves to other guidance.
- **Fairness isn't measured by the platform.** Which groups matter and what an unfair answer looks like depend on the use case. Grounded answers repeat their documents, whose owner reviews them. The platform knows a caller's ID and groups, not personal characteristics, and shouldn't collect them for this. The optional paired-question evaluation already in the requirements stays optional: a tool for owners who want it, not a platform check.
- The three new gaps become acceptance criteria:
  - **FR-2:** each change to a use case is kept, with who made it, when, and its settings before and after. The Lens asks for a registry of each system's design, updated with each change; without it, a score drop can't be traced to the change that caused it.
  - **FR-15:** how often reviewers approve an answer the judge failed is reported per use case, and, as an option, a share of the answers the judge passes goes to review. The Lens asks for subjective evaluations to be checked independently; the judge is the platform's.
  - **FR-9 (optional):** ingestion reports documents that contain personal details, so an administrator can check they belong in the use case's knowledge.

---

## Consequences

**Positive**

- A deployer can see in one page what the platform covers and what they must do for each use case, in the terms AWS's own guidance uses.
- Fairness has a clear owner, with tools the platform already has: the golden dataset and human review.
- The gaps the Lens found are in the requirements with the rest of the platform's work.

**Negative**

- Each use case owner still has most of the Lens to work through. The platform shortens it, but doesn't remove it.
- A deployer who expects the platform to report bias won't find it, and has to test each use case themselves.

**Not decided here**

- How a use case's owner records their Lens assessment. The use case card in the requirements will hold its owner, purpose and known limits; anything more is the organisation's own process.

---

## Related

- [ADR-022: Use Case Audience](ADR-022-use-case-audience.md)
- [ADR-026: No Guardrail Grounding Check](ADR-026-no-guardrail-grounding-check.md)
