# ADR-018: Agent Skills in Strands Runtime

**Date:** 04 Oct 2026  
**Status:** Proposed  
**Deciders:** Platform Engineering  
**Requirement:** FR-73 in the [requirements](../../requirements.md)

---

## Context

[Agent Skills](https://agentskills.io) is an open format for packaging procedural knowledge an agent loads on demand. A skill is a folder holding a `SKILL.md` (YAML frontmatter with `name` and `description`, then Markdown instructions), plus optional reference files and scripts. The agent sees only each skill's name and description up front. It loads the full instructions when a task needs them, and reads further files only when the instructions point to them. Many procedures can therefore be available without each one taking up space in every prompt.

Today a use case's behaviour comes from its system prompt (registry `systemPrompt` or Bedrock Prompt Management), its knowledge base and, for `strands`, its tools (`search_knowledge_base` plus MCP servers, ADR-012). There is no way to give an agent procedures it should apply only when relevant, such as "how to check an expense claim against policy" or "how to write up a security incident". Teams either pack these into an ever-longer system prompt or upload them as documents and hope retrieval finds them.

The Strands SDK supports skills natively. The `AgentSkills` plugin (`strands.vended_plugins.skills`) takes skill folders, adds the name and description of each skill to the system prompt, and registers a `skills` tool the agent calls to activate one. AgentCore's managed harness can also load skills from S3, but the Accelerator runs its own Strands container on AgentCore Runtime, not the managed harness.

As with MCP, only one runtime is a natural fit:

| Runtime | Agent loop | Skills viability |
|---|---|---|
| `bedrock-agent` | Bedrock Agent orchestration | Not supported natively — would need an action group that returns skill text; no progressive loading |
| `pipeline` | No loop — sequential step executor | Not applicable — each step's use case can use skills if its runtime does |
| `simple-rag` | None — single Converse API call | Not applicable — nothing decides when to load a skill |
| `strands` | Strands SDK agent loop | **Native** — `AgentSkills` plugin |

## Decision

Add Agent Skills support **to the Strands AgentCore Runtime container only** (`agentcore_handler.py`), using the Strands `AgentSkills` plugin.

- **Skills live in the repository and ship in the container image.** Each skill is a folder under `src/services/runtimes/strands/skills/{skill-name}/` with a `SKILL.md` in the standard format. The Dockerfile copies the folder into the image. A skill is reviewed in a PR and released with a version tag like any other code.
- **Use cases opt in through the registry.** A new optional registry field, `skills` (list of skill names), selects which skills a use case's agent can see. With no `skills` field the agent gets none, so existing use cases behave exactly as before.
- **The catalog is loaded once at container startup.** All skills are read and validated at startup (the same lifespan hook that connects MCP servers). Each request then builds `AgentSkills` with only the use case's skills and passes it to `Agent(plugins=[...])`. A skill that fails validation is logged and left out, and the container still starts. A name in the registry that isn't in the catalog is logged as a warning and ignored.
- **Instructions and reference files only, no script execution.** The agent has no shell or code-execution tool, so scripts bundled in a skill are never run. A skill can still tell the agent to use the tools it already has (`search_knowledge_base`, MCP tools).
- **Registry validation stays light.** The registry Lambda checks that `skills` is a list of kebab-case names and is only set on `strands` use cases. It doesn't check names against the catalog, because the catalog lives in the container image and not in the registry.
- **Activations are observable.** The container logs each skill activation with the request ID, use case and skill name, and emits a `SkillActivated` metric with a `SkillName` dimension. That shows which skills are used and which are dead weight.

Guardrails, LLM-as-Judge, HITL escalation and cost enforcement are unchanged. They act on the agent's answer whatever skills shaped it.

## Alternatives considered

**Load skills from S3 at runtime** (e.g. a `skills/` prefix in the knowledge bucket, as the AgentCore managed harness does). This matches how use cases are registered without a deploy. Rejected for now: a skill is instructions that steer the agent, closer to code than to a document, and anyone with write access to the prefix could change agent behaviour with no review or version history. Revisit if teams need to ship skills faster than the release cycle allows, with S3 versioning, a separate prefix with tight write access and an audit trail.

**Load skills from HTTPS URLs** (supported by the plugin). Rejected: it lets content outside the account steer the agent and adds an outbound dependency at startup.

**Put the procedures in the system prompt.** This works today with no change. Rejected as the answer for anything beyond a few procedures: every token is paid on every request, and long prompts make the agent less reliable at following any one instruction.

**Upload procedures as knowledge base documents.** This works today. Rejected as the main approach: retrieval is tuned for answering questions from documents, not for finding the right procedure, and chunking splits procedures apart.

**Run on the AgentCore managed harness instead of our own container.** Rejected: the container carries the runtime contract, MCP connections (ADR-012), AgentCore Memory and the guardrail configuration. Moving would be a much larger change than adding a plugin.

**Allow skill scripts to run** through a shell tool or AgentCore Code Interpreter. Deferred: running code from a skill needs its own sandboxing and permissions decision. A future ADR can add it, most likely through Code Interpreter rather than a shell inside the runtime container.

## Configuration

Add a skill to the repository:

```
src/services/runtimes/strands/skills/expense-policy-check/
├── SKILL.md
└── reference/
    └── limits-by-grade.md
```

```markdown
---
name: expense-policy-check
description: Check an expense claim against company expense policy. Use when the user asks whether a claim, receipt or purchase is allowed.
---

1. Search the knowledge base for the expense policy section that matches the claim type...
2. Compare the amount with the limit for the employee's grade in reference/limits-by-grade.md...
```

Enable it for a use case at runtime:

```bash
curl -X PUT https://{api}/registry/finance-assistant \
  -H "Authorization: Bearer {token}" \
  -d '{"skills": ["expense-policy-check"]}'
```

## Consequences

- Strands use cases can carry many procedures without making every prompt longer, and each one loads only when needed.
- Adding or changing a skill needs a PR, a release and a rebuild of the Strands container image. Turning a skill on or off for a use case needs only a registry update.
- `strands-agents` must be pinned to a release that includes `strands.vended_plugins.skills`. The current `>=0.1.0` floor is too loose.
- Only containers built after this change support skills. Strands agents running as Lambdas (`strandsAgentFunctionName`) are owned by the use case team, who can add the same plugin to their own function.
- `docs/configuration.md`, `docs/api-reference.md`, `docs/guides/building-use-cases.md` and the `add-use-case` skill need the new `skills` registry field when this is built.
- The registry can't tell a deployer that a skill name is misspelt. The startup log and a missing `SkillActivated` metric are the only signals. If that causes problems, the container could publish its catalog for the registry to check against.
