# ADR-026: No Guardrail Grounding Check

**Date:** 01 Dec 2026  
**Status:** Accepted  
**Deciders:** Platform Engineering  
**Requirement:** FR-19 in the [requirements](../../requirements.md)

---

## Context

Bedrock Guardrails has a contextual grounding check. It scores how well an answer is supported by its sources (grounding) and how well it addresses the question (relevance), and can block answers that score too low.

The platform's guardrail had both filters, with a threshold of 0.75, and a setting for them (`guardrail.enableGrounding`, on by default). **But the check never ran.** Bedrock needs the passages labelled `grounding_source` and the question labelled `query`, and no runtime did that. The docs and a ticked FR-19 criterion said or implied that it worked. The incident runbook said it gave some protection against prompt injection.

We could label the text so that the check ran, or remove it. A trial decided this, with the rules for passing it agreed beforehand. The check had to pass every rule, or it would be removed.

## The trial

The trial used the development guardrail, on the Classic tier, and made-up text. It made 29 calls, 4 of which returned errors. `ApplyGuardrail` checked fixed answers. Converse, with Claude Haiku 4.5, tested the labels. The passages were labelled `grounding_source`, and the question both `query` and `guard_content`, so that the other policies still checked it.

| Rule | Result |
|---|---|
| Most made-up facts are caught | Met. All four were caught, with grounding scores of 0.00 to 0.25. Reported separately: both answers that didn't address the question were caught, with relevance scores of 0.00 to 0.01 |
| Names in the passages aren't masked | Met. A name and an email address were left as they were |
| No correct answer is blocked, and repeated checks agree | **Not met.** Six correct fixed answers, each checked twice, were allowed, with the same scores both times (0.95 or higher). They included a follow-up, two that said when the documents didn't cover something, and a friendly reply. **But a correct answer about the conversation was blocked** (below) |
| Personal details and attacks are still caught | Partly shown. The attack was blocked with and without the labels. Email was still masked with them, but the trial didn't show that both addresses were |
| Text over the limits is handled safely | **Not met without more code.** A question over 1,000 characters (`ApplyGuardrail` and Converse), an answer over 5,000 and passages over 100,000 (both `ApplyGuardrail` only) each returned a `ValidationException`. In Converse, that fails the whole request. The platform accepts 10,000-character questions, and its answers can be longer than 5,000 |

**The correct answer that was blocked.** A user gave an email address in an earlier message and another in their question, then asked what their addresses were. The answer listed both, masked. It was allowed without the labels. With them, it was blocked, scoring 0.47 for grounding and 0.09 for relevance, and the user got a refusal. The answer came from the conversation, so the passages couldn't support it. AWS says the Classic tier doesn't support conversational use.

## Decision

Remove the grounding and relevance filters and the `guardrail.enableGrounding` setting. Synth stops if a config still has the setting.

When the LLM judge is on, its default `grounded` mode checks answers against their sources, and whether they address the question. With human review on too, a low-scoring answer goes to a person. A guardrail block skips both, so nobody would check whether it was wrong.

## Consequences

### Positive

- The platform no longer claims a protection it doesn't have
- Correct answers can't be wrongly refused by this check, and its length limits can't fail requests
- There's one fewer setting, and no extra guardrail charge on each answer

### Negative

- **With the judge off, nothing checks an answer against its sources.** Nothing did before either, as this check never ran. The other guardrail policies still apply
- The check was good at catching the wrong answers in the trial, and that's given up
- Config files that have the setting must have it deleted before the next deploy

### Not decided here

The trial was small and doesn't answer everything. These would need a new trial:

- **How often correct answers would be blocked.** The blocked one used instructions to repeat email addresses, not `simple-rag`'s. Replies such as "make that shorter" weren't tested
- **The Standard tier.** AWS says it supports conversational answers, but it needs cross-Region inference, which affects where data is processed
- **Recording what the check would have blocked, without blocking it.** AWS's settings appear to allow this, but it wasn't tested. It would still cost money, and long text would still need handling
- **Long answers through Converse,** where the length isn't known until the answer is written
- **Streaming.** A short made-up answer was blocked before any of it was sent. The off-topic test didn't work, because the model answered correctly, and neither streamed result had a relevance score
- **The price.** The current price of grounding checks wasn't found. The trial cost about 4 cents, using cautious prices and assuming the errors were free

## Alternatives considered

- **Use the check, and skip it for text that's too long.** It would still wrongly block some answers, and nobody would review them. Skipping it would also leave some answers unchecked
- **Keep the filters and setting, but don't use them.** That's what went wrong: people relied on a check that never ran
- **Run a second, small trial first.** It could show how often correct answers are blocked. But the rules agreed beforehand said to remove the check if any rule wasn't met, and AWS describes the same limit
