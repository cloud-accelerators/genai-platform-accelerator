# Example frontends

The repository has two small React apps in `src/frontend/` that show how a browser UI calls the API. They're examples to copy from, not production systems: the platform is a REST API, and you bring your own UI or client application. Everything they do, from asking a question to registering a use case, is an API call your own UI can make ([API reference](../api-reference.md#endpoints)). This guide explains how to run them on your machine against a deployment, and what each one does.

| App | For | What you do with it | Address |
|---|---|---|---|
| `hitl-review`, the admin console | Reviewers and administrators | Decide human reviews, and register and manage use cases, their documents and their golden datasets | `http://localhost:5173/` |
| `use-case-chat` | Anyone who asks use cases | Chat with the use cases open to you, and see your past conversations | `http://localhost:5174/` |

Both sign in through the Cognito hosted sign-in page, so the deployment needs `authMode: "cognito"`. Neither uses the WebSocket API, so answers aren't streamed.

---

## Running them

Run every command from the repository root, in the virtual environment. These two lines give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

### 1. Let the apps sign in

If you deployed with `cdk deploy --all` in a dev account, as route A in [Getting started](../getting-started.md) does, this is already done: skip to step 2.

Deploy the ExampleFrontends stack. It creates the apps' app client on the platform's user pool, with their local addresses as the places Cognito may send a signed-in user back to. Never deploy it in production.

```bash
(cd src/infra && npx cdk deploy ${STACK}ExampleFrontends-${ENV} --context env=${ENV})
```

### 2. Create your user (once)

The apps sign in as you, a real user, not the command line's test user ([your users](deployment.md#your-users)). Sign-up is admin-only. Create a user for yourself with an address you can read, replacing both `you@example.com`. Cognito emails it a temporary password:

```bash
POOL=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
aws cognito-idp admin-create-user --region ${REGION} --user-pool-id ${POOL} \
  --username you@example.com --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true
```

On the first sign-in, the sign-in page asks for a new password, then shows a QR code to set up MFA in an authenticator app.

Any signed-in user can use the chat app. For the admin console, add yourself to the administrator group, `admins` by default, and the reviewer group, `reviewers`; administrators see both tabs, reviewers only Reviews:

```bash
aws cognito-idp admin-add-user-to-group --region ${REGION} --user-pool-id ${POOL} --username you@example.com --group-name admins
aws cognito-idp admin-add-user-to-group --region ${REGION} --user-pool-id ${POOL} --username you@example.com --group-name reviewers
```

These are the [add a user](../runbooks/managing-users.md#add-a-user) and [roles](../runbooks/managing-users.md#roles-administrators-and-reviewers) steps of the users runbook, which also covers adding other people, sending them their review outcomes, and resetting or removing users.

### 3. Write the apps' settings

The apps read the API's address, the sign-in domain and their app client ID from `public/config.js`, which isn't committed. This writes it for both apps from the stack outputs:

```bash
python src/scripts/frontend_config.py ${ENV}
```

For the admin console, it also copies the deployment's administrator and reviewer groups and `hitlTimeoutHours`. To open the chat on a particular use case, add `--chat-use-case` and its ID; otherwise it opens on the first one registered.

### 4. Start an app

The apps' packages came with the rest of the repository's, from `npm ci` at the root ([Getting started](../getting-started.md#3-install-dependencies), step 3). Don't run `npm ci` inside an app's folder: the repository is one npm workspace, so that removes the CDK app's packages, and `cdk` stops working until you run `npm ci` at the root again.

Start the chat app, then open `http://localhost:5174/` and sign in:

```bash
npm run dev:use-case-chat
```

For the admin console, run `npm run dev:hitl-review` in a second terminal and open `http://localhost:5173/`. To have expert review emails open reviews in your local copy, set `"hitlReviewUrl": "http://localhost:5173/"` and deploy the Orchestration stack.

---

## The chat app

- **Choosing a use case.** It lists the registered use cases open to you, those whose `allowedGroups` include one of your groups or `["*"]`, and leaves out ones people don't ask directly (`userFacing: false`), such as a pipeline-only step. A new conversation shows the use case's description and its suggested questions.
- **Asking.** Questions go to `POST /query`, and follow-ups continue the same conversation. Asynchronous runtimes (`strands`, `managed-agent`, `pipeline`) answer `202`, and the app polls `GET /query/{requestId}` until the answer is ready. Each answer shows its judge score, whether it came from the cache, and its sources.
- **Past conversations.** The sidebar lists yours, newest first, each titled with its first question (`GET /sessions`). Opening one switches to its use case, shows its turns (`GET /sessions/{sessionId}`) and lets you carry on; its delete button erases it after asking (`DELETE /sessions/{sessionId}`). Conversations are kept for 7 days after they were last used. **New conversation** starts one that doesn't see the earlier turns.
- **Human review.** An answer sent for review is marked "in review". While one is, the app checks the conversation every 30 seconds, and when a reviewer decides it shows the approved answer marked "expert-reviewed", or "not confirmed" with the reviewer's note. Reopening a conversation later shows the decisions made meanwhile.

## The admin console

Its title is HITL and Admin Portal. It shows its two tabs by your Cognito groups, compared with the deployment's `adminGroups` and `reviewerGroups`; anyone in neither is asked to get access. That only decides what's shown: the API checks the groups on every request, and the console shows its refusal when it refuses.

### Reviews, for reviewers and administrators

- **The queue** lists the answers waiting for human review (`GET /hitl`), the newest 50, and says so when there are that many.
- **A review** shows the question, the AI's draft answer, the judge's score and reasoning, and the sources it used. The reviewer approves or rejects it (`PUT /hitl/{reviewId}`), optionally with a corrected answer and notes. **Add to the knowledge base** is off by default. It adds the approved answer to the use case's knowledge through the feedback loop, with a general question the reviewer writes ([what's checked](../api-reference.md#adding-an-answer-to-the-knowledge-base) and [how it's used](../api-reference.md#how-an-added-answer-is-used)). Expert emails link straight to a review when `hitlReviewUrl` points at the console.
- **Your own questions** are marked **Your question** and open without the decision buttons: no one can decide a review of their own question.
- **A review waiting longer than `hitlTimeoutHours`** is marked **Window passed**. It can still be decided, but the user won't be told.

### Use cases, for administrators

**The list** shows every registered use case with its category, access, and who last changed it and when. You can search it (by name, ID, description, category, tag or group), filter it by runtime, access and category, and sort it by any column; clicking a row opens it, and the search and sort are kept while you edit. A **Status** filter switches between registered use cases, deregistered ones, and those deleted for good, each with who deleted it, when, and whether it finished.

**Registering, editing and copying** use one form (`/registry`):

- Every setting has its own input, grouped into sections that fold away: General, Access, Agent or Pipeline steps, Prompt, Model, Knowledge Base, Safety and review, Cache and memory, Budget, and Chat app display, with links at the top to jump to each. A section starts folded when the use case customises nothing in it, and its heading says how many settings are customised.
- Only the settings that apply to the use case's runtime are shown, and a setting that has no effect is hidden: the judge's settings while the judge is off, the score threshold while human review is off, the cache match while the cache is off, turns remembered while the conversation isn't, the system prompt when a Prompt Management prompt is chosen, and how documents are split on a Knowledge Base.
- A setting left empty uses the deployment's value, which the form shows in the empty input, such as 2048, or as a drop-down's first choice, such as S3 Vectors. A customised setting has a link to reset it, such as "Reset to 2048". A switch that's off for the whole deployment, such as the judge during an outage, is flagged, since turning it on for one use case has no effect.
- Settings with a fixed set of values are drop-downs. That includes access (all signed-in users, or specific groups, which a new use case starts on so it's open only when chosen), an agent's hosting (the shared Strands container or a dedicated Lambda), a pipeline's steps (chosen from the registered use cases, in order), and an agent's tools (all tools, or selected Gateway targets and MCP servers, which a new agent starts on with none selected). Each tool source shows its description, its kind, a Gateway target's tools, with each tool's description on hover, and whether it isn't ready yet. A managed agent is offered Gateway targets only.
- Settings that name an AWS resource (the model and fallback model, the guardrail, Prompt Management prompts and an agent's Lambda) are drop-downs showing each by name, from lists the registry reads, with **Other…** for typing an ID. One stored but no longer found is kept and marked "not found".
- **Model.** The section starts with **Use the default models**, ticked when the use case sets no model of its own, which names the deployment's models; untick it to choose a model and fallback. The first entry in each list is the deployment's model, marked "(default)". When the deployment sets `allowedModelIds`, only those are offered, with no **Other…**, and a model taken off the list since shows as "not allowed". When the deployment defines `promptRouters`, a `simple-rag` use case's list also has them, under **Prompt routers** (never for the fallback). A use case on a router that's been removed or switched off says so, naming the model that answers instead, and is flagged in the list.
- **Index name**, in Knowledge Base, offers **Own index**, with how many documents of the use case's own it holds ("no documents yet" when none), and each other use case's index on the same vector store, by name. A name can't be typed, so a typo can't make a new, empty index. Changing it says that saving moves only the use case's own documents, and, when the use case has a golden dataset, that the dataset still asks about the documents searched until then.
- Problems, including the registry's refusals, are shown under the input they're about. The Save bar stays in view and says when there are unsaved changes, and leaving with unsaved changes asks first. Saving sends only what you changed: clearing a field clears it, and clearing the display name puts it back to the use case ID.

**Documents** (`/registry/{useCaseId}/documents`), from each use case's **Documents** button:

- The list shows each file's name, whether it's indexed (Waiting, Indexing, Indexed or Failed, with the reason), how many passages it gave and when it was uploaded. It refreshes itself while anything is being indexed.
- **Upload** sends one or more files straight to S3, offering only the types the use case's vector store reads ([document types](documents-and-knowledge-indexes.md#document-types)), and asks before replacing a document of the same name. **Delete** removes one after asking.
- A use case that shares its index with others has a **Shared index** tag next to its name (hover for the index and the other use cases that search it), and a note saying their documents can answer its questions too.
- **Reviewed answers** (`/registry/{useCaseId}/corrections`) lists the approved answers that reviewers added for the use case, and **Remove** stops one being used. Remove an answer once it's out of date, because that doesn't happen automatically.
- **Golden dataset** (`/registry/{useCaseId}/golden-dataset`), for a `simple-rag` use case, shows the questions the nightly evaluation asks, who uploaded them and when, and the last evaluation's scores against their alarm thresholds. **Upload dataset** checks a `.jsonl` file and lists any problems by line, keeping the old dataset; **Run evaluation now** starts an evaluation in the background, and **Download** and **Delete dataset** do what they say.

**Deregistering and deleting:**

- **Deregister** switches a use case off and keeps its data. A deregistered one has **Re-register**, which switches it back on with its settings. Registering a new use case with a deregistered one's ID shows a note saying its data comes back with the new settings; an ID that's registered, or being deleted, is refused.
- **Delete permanently** (`/registry/{useCaseId}/deletion`), on a deregistered use case, says what goes and what stays, asks for the use case's ID to be typed to confirm, then shows each step as it finishes. It can be closed while the deletion carries on, and reopened from the same button.

---

## Things to know

- **Sessions last an hour.** The apps keep the ID token, not a refresh token, so you sign in again when it expires. Group changes reach the apps when you sign in again.
- **Errors show the API's message**, for example `409: This review isn't ready for a decision yet` when a review is opened within seconds of being escalated, and stay on screen until you dismiss them. In the chat app, a use case list that can't be loaded, such as when the deployment's `userGroups` doesn't include you, says so instead of showing an empty list.

## Your own UIs

**How browser sign-in works.** Each browser UI has its own app client on the platform's user pool, holding the addresses Cognito may send a signed-in user back to. The platform owns the pool and the sign-in domain (`<appName>-{account}`, or `cognitoUserPoolDomainPrefix`; the Security stack's `CognitoHostedUiDomain` output) but has no app client for browser UIs: whoever builds one creates its client. The REST API and WebSocket API accept an ID token from any of the pool's app clients ([browser UIs in `cognito` mode](sign-in-and-access.md#browser-uis-in-cognito-mode)).

So your own UIs need no platform setting or redeploy: create an app client for each, in your own stack or the console, like the one in `src/infra/lib/stacks/example-frontends.ts`. Cognito only allows `http://` addresses for `localhost`; any other address must be `https://`.

**Hosting the examples.** The hosted copies aren't part of the stacks. To host one, build it (`npm run build`), put `dist/` and a `config.js` beside its `index.html` on any static host, add that address to `EXAMPLE_FRONTEND_URLS` in `src/infra/lib/stacks/example-frontends.ts`, and deploy the ExampleFrontends stack.

## If something fails

| Symptom | Cause and fix |
|---|---|
| `cdk` fails with `Cannot find module 'aws-cdk-lib'` | `npm ci` was run inside an app's folder, which reinstalled only that app's packages. Run `npm ci` at the repository root. |
| `npm run dev` says the port is in use | Another copy is running. The ports are fixed so they match the app client's addresses; stop the other one. |
| The admin console asks you to get access | You're in neither an administrator nor a reviewer group, or you were added after signing in. Add yourself (step 2) and sign in again. |
| The chat's use case list is empty | No use cases are registered yet, or none is open to you: the chat lists only use cases whose `allowedGroups` include one of your groups, or `["*"]`. Register one ([Getting started](../getting-started.md), step 6), or add yourself to one of its groups and sign in again. |
| The page shows `REPLACE_…` addresses, or sign-in goes nowhere | `public/config.js` is missing. Run step 3. |
| The sign-in page can't be reached ("This site can't be reached", `DNS_PROBE_FINISHED_NXDOMAIN`) just after the Security stack created the sign-in domain, or created it again | DNS resolvers, including your router's, remember a name that didn't exist for up to 15 minutes. The domain works once they forget: flush your Mac's cache (`sudo dscacheutil -flushcache` and `sudo killall -HUP mDNSResponder`) and the browser's (in Chrome, `chrome://net-internals/#dns`), and wait, or use a public resolver such as `1.1.1.1` meanwhile. |
| The sign-in page says `redirect_mismatch` | The app's address isn't in `EXAMPLE_FRONTEND_URLS` in the ExampleFrontends stack, or differs from it (port, trailing `/`). Match them exactly and deploy ExampleFrontends. |
