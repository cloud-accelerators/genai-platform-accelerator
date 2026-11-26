# Example frontends

The repository has two small React apps in `src/frontend/` that show how a browser UI calls the API. They're examples to copy from, not production systems: the platform is a REST API and you bring your own UI or client application. This guide explains what each does and how to run them on your machine against a deployment.

| App | For | What it does |
|---|---|---|
| `hitl-review` | Reviewers and administrators | An admin console, titled HITL and Admin Portal, with two tabs. **Reviews**, for reviewers: lists the answers waiting for human review (`GET /hitl`). Opening one shows the question, the AI's draft answer, the judge's score and reasoning, and the sources it used. The reviewer approves or rejects it (`PUT /hitl/{reviewId}`), optionally with a corrected answer and notes; an approved correction goes into the knowledge base through the feedback loop. Expert emails link straight to a review when `hitlReviewUrl` points at it. **Use cases**, for administrators only: lists every registered use case with its category, access, and who last changed it and when, and registers, edits, copies and deregisters them (`/registry`). A **Status** filter switches between registered use cases, deregistered ones and those deleted for good. Registering a new use case with a deregistered one's ID shows a note saying its data comes back with the new settings; an ID that's registered, or being deleted, is refused. A deregistered one has **Re-register**, which switches it back on with its settings, and **Delete permanently** (`/registry/{useCaseId}/deletion`), which says what goes and what stays, asks for the use case's ID to be typed to confirm, and then shows each step as it finishes; it can be closed while the deletion carries on, and reopened from the same button. The Deleted view lists each deletion with who started it, when, and whether it finished. The list can be searched (by name, ID, description, category, tag or group), filtered by runtime, access and category, and sorted by any column; clicking a row opens it, and the search and sort are kept while you edit. Every setting has its own input, grouped into sections that fold away (General, Access, Agent or Pipeline steps, Prompt, Model, Knowledge Base, Safety and review, Cache and memory, Budget, Chat app display), with links at the top to jump to each; a section starts folded when the use case customises nothing in it, and its heading says how many settings are customised. The Model section starts with **Use the default models**, ticked when the use case sets no model of its own, which names the deployment's models; untick it to choose a model and fallback. The first entry in each model list is the deployment's model, marked "(default)". The Knowledge Base section's **Index name** offers **Own index**, with how many documents of the use case's own it holds ("no documents yet" when none, so it starts empty), and each other use case's index on the same vector store, by name (the Documents page's Shared index tag says who searches it); a name can't be typed, so a typo can't make a new, empty index. Changing it says that saving moves only the use case's own documents, and, when the use case has a golden dataset, that the dataset still asks about the documents searched until then. When the deployment sets `allowedModelIds`, only those are offered, with no **Other…** to type another, and a model the use case has that's since been taken off the list shows as "not allowed". When the deployment defines `promptRouters`, a `simple-rag` use case's Model list also has them, under **Prompt routers** (never the fallback's); a use case on a router that's been removed or switched off says so under its model, naming the model that answers instead, and is flagged in the use case list. A setting that has no effect is hidden: the judge's settings while the judge is off, the score threshold while human review is off, the cache match while the cache is off, turns remembered while the conversation isn't, the system prompt when a Prompt Management prompt is chosen, and how documents are split on a Knowledge Base. Problems, including the registry's refusals, are shown under the input they're about, and the Save bar stays in view and says when there are unsaved changes; leaving with unsaved changes asks first. Settings with a fixed set of values, such as what the judge checks, are drop-downs. That includes access (all signed-in users, or specific groups, which a new use case starts on so it's open only when chosen), an agent's hosting (the shared Strands container or a dedicated Lambda), its tools in the shared container or on the harness (all tools, or selected Gateway targets and MCP servers, which a new agent starts on with none selected; each shows its description, what kind of source it is, a Gateway target's tools, with each tool's description on hover, and whether it isn't ready yet; a managed agent is offered Gateway targets only) and a pipeline's steps (chosen from the registered use cases, in order). Settings that name an AWS resource (the model and fallback model, the guardrail, Prompt Management prompts and an agent's Lambda) are drop-downs showing each by name, from lists the registry reads, with "Other…" for typing an ID; one stored but no longer found is kept and marked "not found". Only the settings that apply to the use case's runtime are shown. A setting left empty uses the deployment's value, which the form shows in the empty input, such as 2048, or as the drop-down's first choice, such as S3 Vectors, taken from the registry; a customised setting has a link to reset it, such as "Reset to 2048". A switch that's off for the whole deployment, such as the judge during an outage, is flagged, since turning it on for one use case has no effect. Each use case's **Documents** button opens its documents (`/registry/{useCaseId}/documents`): the file names, whether each is indexed (Waiting, Indexing, Indexed or Failed, with the reason), how many passages it gave and when it was uploaded. A use case that shares its index with others has a **Shared index** tag next to its name (hover for the index and the other use cases that search it), and a note saying their documents can answer its questions too. **Upload** sends one or more files straight to S3, offering only the types the use case's vector store reads, and asks before replacing a document of the same name; **Delete** removes one after asking. The list refreshes itself while anything is being indexed. Below it, **Reviewed answers** lists the answers reviewers approved for the use case (`/registry/{useCaseId}/corrections`), and **Remove** stops one being used. For a simple-rag use case, **Golden dataset** (`/registry/{useCaseId}/golden-dataset`) shows the questions the nightly evaluation asks, who uploaded them and when, and the last evaluation's scores against their alarm thresholds. **Upload dataset** checks a `.jsonl` file and lists any problems by line, keeping the old dataset; **Run evaluation now** starts an evaluation in the background, and **Download** and **Delete dataset** do what they say. A user in neither group is told to ask for access. |
| `use-case-chat` | End users | A chat screen for trying the registered use cases open to you. Pick one, ask questions (`POST /query`), and follow-ups continue the same conversation. The sidebar lists your past conversations, newest first, each titled with its first question (`GET /sessions`): opening one switches to its use case, shows its turns (`GET /sessions/{sessionId}`) and lets you carry on, and its delete button erases it after asking (`DELETE /sessions/{sessionId}`). Conversations are kept for 7 days after they were last used. "New conversation" starts a fresh one that doesn't see the earlier turns. A new conversation shows the use case's description and its suggested questions, and use cases people don't ask directly (`userFacing: false`), such as a pipeline-only step, aren't offered. Each answer shows the judge's score, whether it came from the cache, and its sources. An answer sent for human review is marked "in review"; while one is, the app checks the conversation every 30 seconds, and when a reviewer decides it shows the approved answer marked "expert-reviewed", or "not confirmed" with the reviewer's note. Reopening a conversation later shows the decisions made meanwhile. Async runtimes (`strands`, `pipeline`) answer `202`, and the app polls `GET /query/{requestId}` until the answer is ready. |

Both sign in through the Cognito hosted sign-in page, so they need `authMode: "cognito"`. Neither uses the WebSocket API, so answers aren't streamed.

The admin console shows tabs by the user's Cognito groups, compared with the deployment's `adminGroups` and `reviewerGroups`, which `frontend_config.py` copies into its `config.js`. That only decides what's shown: the API checks the groups on every request, and the console shows its refusal when it refuses. It also copies `hitlTimeoutHours`, so the console can mark reviews whose window has passed. To use it, add yourself to the groups ([Roles: administrators and reviewers](../runbooks/managing-users.md#roles-administrators-and-reviewers)).

**How they sign in.** Each browser UI has its own app client on the platform's user pool, holding the addresses Cognito may send a signed-in user back to. The platform owns the pool and the sign-in domain but has no app client for browser UIs: whoever builds one creates its client, and the REST API and WebSocket API accept an ID token from any of the pool's app clients ([browser UIs in `cognito` mode](../configuration.md#auth-mode)). The example UIs' app client is in the optional ExampleFrontends stack, for dev and test, which allows their local addresses. Your own UIs need no platform setting or redeploy: create an app client for each, in your own stack or the console, like the one in `src/infra/lib/stacks/example-frontends.ts`.

The hosted copies aren't part of the stacks. To host one, build it (`npm run build`), put `dist/` and a `config.js` beside its `index.html` on any static host, add that address to `EXAMPLE_FRONTEND_URLS` in `src/infra/lib/stacks/example-frontends.ts` and deploy the ExampleFrontends stack.

---

## 1. Allow the UIs to sign in

If you deployed with `cdk deploy --all` in a dev account, as route A in [Getting started](../../README.md#-getting-started) does, this stack is already deployed: skip to step 2.

The deployment needs `authMode: "cognito"`, which gives the Security stack its sign-in domain (`<appName>-{account}`, or `cognitoUserPoolDomainPrefix`) and the `CognitoHostedUiDomain` output. Deploy the ExampleFrontends stack, which creates the UIs' app client with their local addresses, `http://localhost:5173/` for `hitl-review` and `http://localhost:5174/` for `use-case-chat`, as callback and sign-out URLs. Cognito only allows `http://` for `localhost`; any other address must be `https://`.

Run from the repository root in the virtual environment. The first two lines give the commands in this guide your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
cd src/infra
npx cdk deploy ${STACK}ExampleFrontends-${ENV} --context env=${ENV}
cd ../..
```

Its output `ExampleFrontendsClientId` is the UIs' app client. Never deploy this stack in production.

## 2. Create your user (once)

Sign-up is admin-only. Create a user for yourself with an address you can read: Cognito emails it a temporary password. Run from the repository root, in the virtual environment:

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
POOL=$(aws cloudformation describe-stacks --region ${REGION} --stack-name ${STACK}Security-${ENV} \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
aws cognito-idp admin-create-user --region ${REGION} --user-pool-id ${POOL} \
  --username you@example.com --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true
```

Replace both `you@example.com` with your address. On the first sign-in, the hosted page asks for a new password and then shows a QR code to set up MFA in an authenticator app.

[Managing Users](../runbooks/managing-users.md) covers adding other people, sending them their review outcomes, and resetting or removing users.

## 3. Write the apps' settings

The apps read the API URL, the sign-in domain and their app client ID from `public/config.js`, which isn't committed. Write it for both apps from the stack outputs, in the project's virtual environment:

```bash
source .venv/bin/activate
python src/scripts/frontend_config.py ${ENV}
```

To open the chat on a particular use case, add `--chat-use-case` and its ID; otherwise it opens on the first one registered.

## 4. Run an app

The apps' packages come with the rest of the repository's, from `npm ci` at the root (README, Getting Started step 3). Don't run `npm ci` inside an app's folder: the repository is one npm workspace, so that removes the CDK app's packages and `cdk` stops working until you run `npm ci` at the root again.

From the repository root, start the review UI:

```bash
npm run dev:hitl-review
```

Open `http://localhost:5173/` and sign in. For the chat UI, run `npm run dev:use-case-chat` in a second terminal and open `http://localhost:5174/`.

To have expert emails open reviews in your local copy, set `"hitlReviewUrl": "http://localhost:5173/"` and deploy the Orchestration stack.

---

## Things to know

- **Only reviewers and administrators get in.** The admin console shows reviews to members of a reviewer or administrator group and use cases to administrators; anyone else sees a message asking them to get access. Group changes reach the console when the user signs in again. No one can decide a review of their own question: the queue marks it **Your question**, and it opens without the decision buttons. A review waiting longer than `hitlTimeoutHours` is marked **Window passed**: it can still be decided, but the user won't be told.
- **Sessions last an hour.** The apps keep the ID token, not a refresh token, so you sign in again when it expires.
- **Errors show the API's message**, for example `409: This review isn't ready for a decision yet` when a review is opened within seconds of being escalated, and stay on screen until you dismiss them. In the chat app, a use case list that can't be loaded, such as when the deployment's `userGroups` doesn't include you, says so instead of showing an empty list.
- **Editing a use case sends only what you changed.** Clearing a field clears it; clearing the display name puts it back to the use case ID.
- **The Reviews tab shows the newest 50 reviews waiting**, as `GET /hitl` returns, and says so when there are that many.

## If something fails

| Symptom | Cause and fix |
|---|---|
| The sign-in page says `redirect_mismatch` | The app's address isn't in `EXAMPLE_FRONTEND_URLS` in the ExampleFrontends stack, or differs from it (port, trailing `/`). Match them exactly and deploy ExampleFrontends. |
| The sign-in page can't be reached ("This site can't be reached", `DNS_PROBE_FINISHED_NXDOMAIN`) just after the Security stack created the sign-in domain, or created it again | DNS resolvers, including your router's, remember a name that didn't exist for up to 15 minutes. The domain works once they forget: flush your Mac's cache (`sudo dscacheutil -flushcache` and `sudo killall -HUP mDNSResponder`) and the browser's (in Chrome, `chrome://net-internals/#dns`), and wait, or use a public resolver such as `1.1.1.1` meanwhile. |
| The page shows `REPLACE_…` addresses, or sign-in goes nowhere | `public/config.js` is missing. Run step 3. |
| `cdk` fails with `Cannot find module 'aws-cdk-lib'` | `npm ci` was run inside an app's folder, which reinstalled only that app's packages. Run `npm ci` at the repository root. |
| `npm run dev` says the port is in use | Another copy is running. The ports are fixed so they match the app client's callback URLs; stop the other one. |
| Requests fail with a CORS error in the browser console | The Orchestration stack predates the CORS settings for `PUT` and gateway errors. Deploy it. |
| The chat's use case list is empty | No use cases are registered yet, or none is open to you: the chat lists only use cases whose `allowedGroups` include one of your groups, or `["*"]`. Register one (README, Getting Started step 6), or add yourself to one of its groups and sign in again. |
