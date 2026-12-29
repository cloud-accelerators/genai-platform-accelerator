# Responsible AI

What the GenAI Platform Accelerator does for each of AWS's ten responsible AI dimensions, what each use case's owner still has to do, and what isn't built yet. It's organised to match the [AWS Well-Architected Responsible AI Lens](https://docs.aws.amazon.com/wellarchitected/latest/responsible-ai-lens/responsible-ai-lens.html), AWS's guidance for building one AI use case responsibly. Security controls are in [Security](security.md); this page links to them rather than repeating them.

---

## Who does what

The platform is shared by many use cases, so responsibility is split in two:

- **The platform** provides the controls that apply to every use case, whoever builds it: sign-in and access, guardrails, an LLM judge that checks answers against their sources, human review, a nightly evaluation, budgets, an audit record and switches that stop a model or a feature at once. It also records what each use case is set up to do and gives its owner the tools to test it.
- **Each use case's owner** decides whether the use case should exist at all, who it affects, which harms matter for it, how good its answers must be, and what its users are told. These depend on what the use case is for, so no shared platform can decide them. That owner is usually the team that registers the use case, and the organisation running the deployment approves it.

The Lens is written for one use case, so work through it for each use case you register. [Working through the Lens](#working-through-the-lens-for-a-use-case) says what the platform gives you for each of its areas. Like the Lens, this page isn't a compliance checklist: whether a use case meets the EU AI Act, ISO/IEC 42001 or your own policies is for your organisation and its legal advisers to decide.

---

## The ten dimensions

| Dimension | What the platform does | What's left to each use case's owner | Not built yet |
|---|---|---|---|
| Controllability | Switches in AppConfig turn the judge, cache and human review off for every use case at once, and `modelOverrides` stops every use case calling a model, at once. Daily token budgets for the deployment, each user and each use case. Agents get only the tools their use case allows, and the shared agent container stops an agent after `strandsMaxTurns` turns. A use case's settings can be changed at any time, without a deploy | Choose each use case's tools, thresholds and budgets. In agent Lambdas you write yourself, limit how many turns the agent can take: the platform can't do it for them ([building agents](guides/building-agents.md)) | Nothing planned. Users can't change how a use case behaves for them: its owner decides that |
| Explainability | Every answer comes with the documents it drew on, and the judge's score and reasoning are in its audit record. A reviewer sees the question and the draft answer before deciding | Show the sources to users, and explain what the score means if your app shows it | Sources are listed for the whole answer, not for each statement in it. To check one statement, someone has to read its documents and find it |
| Fairness | Nothing measures it. [Fairness](#fairness) explains why it's left to each use case | Decide which groups of people your use case could treat differently, and test for it with pairs of questions that differ only in a detail such as a name. Look for it in human reviews and complaints | An optional evaluation that compares the answers to such pairs of questions |
| Governance | Only administrators register and change use cases, and each use case records who created it and who last changed it. Every request writes an audit record. A use case that's no longer needed can be deleted with its data, leaving a record of who deleted it. `allowedModelIds` limits use cases to the models the organisation approves | Approve each use case before it's registered, and keep a record of what it's for, who owns it and its known limits until the platform can hold them | A place to record each use case's owner, purpose and known limits, shown beside its scores. A history of the changes to each use case's settings. Audit records that can't be changed and are kept longer than 90 days |
| Privacy | Personal details are refused or masked in questions, scrubbed from audit records when that's on, and checked before a reviewer's approved answer is added to the knowledge base for other users. Users can erase their own conversations, and what's remembered about a user stays within one use case ([security](security.md)) | Choose what goes into each use case's documents, and tell users what's recorded about their questions | Documents aren't checked for personal details when they're indexed. A person's data can't yet be erased across every use case ([explicitly not provided](security.md#explicitly-not-provided)) |
| Robustness | Pre-validation refuses questions in languages the platform doesn't support. A failing model call is tried again on a fallback model. The nightly evaluation alarms when a use case's scores fall | Include varied and awkward phrasings, typos and edge cases in the golden dataset | Agent and pipeline use cases aren't evaluated each night |
| Safety | Bedrock Guardrails check questions and answers against the deployment's denied topics, and questions for prompt attacks. The judge and human review keep doubtful answers from users. An agent's tools find out who the user is from a statement the platform signs, never from what's said in the conversation, so a user can't pretend to be someone else | Configure the guardrail's topics for your use cases, and set the judge threshold by how much harm a wrong answer could do: the more harm, the higher the threshold. Build agents that change things to the [design rules for agents that act](guides/building-agents.md#agents-that-act), which the platform doesn't enforce | The prompt-attack filter sees only what users type, unless a use case turns on the [content check](guides/documents-and-knowledge-indexes.md#checking-for-hidden-instructions) for its documents and tool results, which misses some attacks. Documents, a pipeline's earlier answers and agents' tool results reach the model marked as information, not instructions, which makes hidden instructions less likely to work, not impossible. Nothing checks that attack questions stay refused after a change. No alarm when someone keeps triggering the guardrail, for example by trying one attack after another |
| Security | See [Security](security.md): sign-in, roles, WAF, least-privilege IAM, encryption and tools per use case | See Security's [Landing Zone assumptions](security.md#assumed-from-your-landing-zone) | See Security's [gaps](security.md#explicitly-not-provided) |
| Transparency | The registry gives each use case a display name, description and suggested questions for chat apps to show. Each answer from the API says whether the judge scored it, and the score | Tell users they're talking to an AI, what it's for and what it can't do, in your app ([what you still need to build](../README.md#why-a-platform)) | A disclosure text on each use case, and a field in each answer saying whether a person reviewed it |
| Veracity | The judge checks that each answer's claims are in its sources and that it answers the question, before it's returned. A doubtful answer goes to a reviewer, and their correction can be added to the use case's knowledge, so later answers to the same question use it. The nightly evaluation scores how well each `simple-rag` use case finds the right passages and answers its golden dataset's questions | Write the golden dataset and its thresholds, keep the documents current, and review escalated answers | How often reviewers agree with the judge isn't reported, and answers the judge passes are never sampled for a person to check |

The [requirements](requirements.md) track each gap in the last column.

---

## Fairness

The platform doesn't measure bias, and each use case's owner decides whether and how to test for it. A shared platform can't do it well:

- **Fairness depends on the use case.** Which groups matter, and what an unfair answer looks like, are different for an HR policy assistant and a loan pre-screening agent. A platform-wide test would measure the wrong thing for most use cases.
- **Most answers come from documents.** When the judge checks answers against their sources, an answer repeats what the use case's documents say. So unfair content in an answer usually comes from the documents, and is fixed there.
- **The platform doesn't know who's asking.** It has a caller ID and their groups, not their age, gender or ethnicity, and it shouldn't collect them to measure fairness.

What the platform does give an owner: the golden dataset and the nightly evaluation, which can hold questions that differ only in a name or other personal detail, and human review, where a reviewer sees answers in context. An optional evaluation that pairs such questions and reports the pairs whose answers score differently is in the [requirements](requirements.md).

A use case that makes or informs decisions about people, such as hiring, lending or access to a service, needs a fairness assessment of its own before it goes live, whatever the platform provides.

---

## Working through the Lens for a use case

The Lens's eight areas follow a use case from idea to retirement. For each, what you do and what the platform gives you:

| Lens area | What you do | What the platform gives you |
|---|---|---|
| Use case | Define the problem, check that AI is the right answer, and identify who uses and is affected by the use case | [Choosing a runtime](guides/choosing-a-runtime.md) for the type of AI it needs; `allowedGroups` for who can ask it; human review, so a person checks doubtful answers |
| Benefits and risks | List the harms that could happen in each dimension, how likely and severe each is, and how you'll reduce them | The controls in [the ten dimensions](#the-ten-dimensions); the use case's system prompt, guardrail topics and documents, which limit what it will answer |
| Release criteria | Turn the benefits and harms into tests with thresholds | The nightly evaluation's scores and `evaluationThresholds`; the judge's `judgeConfidenceThreshold` |
| Dataset planning | Choose the documents and the golden dataset, check they're representative, correct and free of personal details they don't need | Document upload with a record of who uploaded each one; golden dataset upload, checked line by line ([maintaining the golden dataset](runbooks/ragas-evaluation.md#maintaining-the-golden-dataset)) |
| System planning | Choose the model, prompt, retrieval, guardrail and judge settings | Each one is a use case setting ([use case fields](use-case-fields.md)); a copy of the use case for trying changes, and the `/test-prompt` Claude Code skill, to test a new prompt before the live use case uses it ([prompt management](guides/prompt-management.md)) |
| Evaluate and release | Check the criteria are met before users get it, and again after each change | The nightly evaluation, which you can also start at any time from the admin console or the API; each use case's last scores |
| User guidance | Tell users what the use case is for, what it can't do and how to read its answers | A description and suggested questions on each use case; sources and judge score in each answer ([API reference](api-reference.md)) |
| Monitoring | Watch for falling quality, act on alarms and reviews, and plan for retiring the use case | The nightly evaluation's alarms, judge and review metrics and the dashboard ([alarms and metrics](guides/alarms-and-metrics.md)); reviewers' corrections, which improve later answers; deleting a use case with its data ([removing a use case](guides/building-use-cases.md#removing-a-use-case)) |

The decisions behind this split are in [ADR-029](architecture/adr/ADR-029-responsible-ai-shared-responsibility.md).
