# Changelog

## [0.6.0](https://github.com/porteri101/aws-genai-accelerator/compare/v0.5.0...v0.6.0) (2026-11-17)


### Features

* **auth:** administrator and reviewer roles, with an admin console ([#239](https://github.com/porteri101/aws-genai-accelerator/issues/239)) ([7f811e4](https://github.com/porteri101/aws-genai-accelerator/commit/7f811e4112681b937ec9f4f1427cc554e32e5465))
* **frontend:** admin console use case form with every setting, and the registry and runtime fixes it found ([#244](https://github.com/porteri101/aws-genai-accelerator/issues/244)) ([dc1b4ea](https://github.com/porteri101/aws-genai-accelerator/commit/dc1b4ea67cf76f5e4cd62e61fc41526f3d38bd04))
* **frontend:** choose guardrails, models, prompts and agent Lambdas by name, and name reviewed answers readably ([#245](https://github.com/porteri101/aws-genai-accelerator/issues/245)) ([48b8f00](https://github.com/porteri101/aws-genai-accelerator/commit/48b8f0087a58fd53d8b98a0465b73fe4ffa9b959))
* **knowledge:** make the judge check relevance, and rename rag to grounded ([#218](https://github.com/porteri101/aws-genai-accelerator/issues/218)) ([4c6405f](https://github.com/porteri101/aws-genai-accelerator/commit/4c6405fbe941a5a1fedbf0bda6e4411d62a110ff))
* **orchestration:** make the deployment's judge, review and cache switches master switches ([#221](https://github.com/porteri101/aws-genai-accelerator/issues/221)) ([3d52948](https://github.com/porteri101/aws-genai-accelerator/commit/3d52948b4ac2ca28a7bff69b61d4f8661a1f78a7))
* **pipeline:** let a CDK pipeline turn its cache off, and document the shared construct props ([#222](https://github.com/porteri101/aws-genai-accelerator/issues/222)) ([8e92af1](https://github.com/porteri101/aws-genai-accelerator/commit/8e92af1da15b0953aacad1c220230ee450abad61))
* **review:** show reviewers' decisions in the asker's conversation and the chat app ([#247](https://github.com/porteri101/aws-genai-accelerator/issues/247)) ([f983a72](https://github.com/porteri101/aws-genai-accelerator/commit/f983a72f06e71700cba789b3613e76e63f90ee16))
* **sessions:** a session per conversation, owned by its caller, with list, reopen and delete in the chat app ([#246](https://github.com/porteri101/aws-genai-accelerator/issues/246)) ([0f218d2](https://github.com/porteri101/aws-genai-accelerator/commit/0f218d2f74956f442e42d372a78c6bb296a1bea6))
* **strands:** add an example AgentCore Gateway that the system tests use ([#231](https://github.com/porteri101/aws-genai-accelerator/issues/231)) ([916d065](https://github.com/porteri101/aws-genai-accelerator/commit/916d06562c66856b230739f1b1c28930f8a1e879))
* **strands:** give agents the tools of an AgentCore Gateway ([#230](https://github.com/porteri101/aws-genai-accelerator/issues/230)) ([342f5fa](https://github.com/porteri101/aws-genai-accelerator/commit/342f5fa65765f787ae5a7f3486fb8c67bd520d6d))


### Bug Fixes

* **cache:** don't cache personalised agent answers, and audit cached answers fully ([#249](https://github.com/porteri101/aws-genai-accelerator/issues/249)) ([1ccccfb](https://github.com/porteri101/aws-genai-accelerator/commit/1ccccfb40063720cda8329110b3e5eba36706017))
* **frontend:** admin console and chat fixes from trying them on dev ([#243](https://github.com/porteri101/aws-genai-accelerator/issues/243)) ([28fe9e5](https://github.com/porteri101/aws-genai-accelerator/commit/28fe9e562efe7f64cfbfef370c499b42c934a348))
* **frontend:** show a bin icon to delete a conversation in the chat app ([#251](https://github.com/porteri101/aws-genai-accelerator/issues/251)) ([17553a4](https://github.com/porteri101/aws-genai-accelerator/commit/17553a47327b206e63dc02a034cf91614ddfc84a))
* **oidc-authorizer:** find signing keys through the issuer's discovery document ([#238](https://github.com/porteri101/aws-genai-accelerator/issues/238)) ([2c4a0b7](https://github.com/porteri101/aws-genai-accelerator/commit/2c4a0b7bf872da86902eea5e55e3c00cb6a6c9b2))
* **orchestration:** accept only lowercase letters, numbers and hyphens in a use case ID ([#229](https://github.com/porteri101/aws-genai-accelerator/issues/229)) ([c0b1e8b](https://github.com/porteri101/aws-genai-accelerator/commit/c0b1e8ba53be51b2ab8eaa520c325b634c7323b0))
* **orchestration:** let only the caller who asked poll for an async answer ([#228](https://github.com/porteri101/aws-genai-accelerator/issues/228)) ([281912b](https://github.com/porteri101/aws-genai-accelerator/commit/281912b1086050209d4ed70e68cddbf13d9b4c7a))
* **orchestration:** store every per-use-case setting the registry is given ([#225](https://github.com/porteri101/aws-genai-accelerator/issues/225)) ([fda9d87](https://github.com/porteri101/aws-genai-accelerator/commit/fda9d877bcb71fd702baa2ce241b68b00ffd168b))
* **pipeline:** run agent steps in the Strands container, and check steps at registration ([#242](https://github.com/porteri101/aws-genai-accelerator/issues/242)) ([7906fdb](https://github.com/porteri101/aws-genai-accelerator/commit/7906fdbbf24232df6bcd968a160e8c602861d9c4))
* **strands:** log the Gateway's tool names, and let its test wait for a new tool ([#240](https://github.com/porteri101/aws-genai-accelerator/issues/240)) ([335d62d](https://github.com/porteri101/aws-genai-accelerator/commit/335d62da7c05272ca354d20f5ec1104c608af1f9))
* **strands:** re-read an AgentCore Gateway's tools while agents run ([#234](https://github.com/porteri101/aws-genai-accelerator/issues/234)) ([58a5938](https://github.com/porteri101/aws-genai-accelerator/commit/58a59387ebd970b56fabfbdfd0274175e22fbf30))

## [0.5.0](https://github.com/porteri101/aws-genai-accelerator/compare/v0.4.0...v0.5.0) (2026-11-11)


### Features

* **infra:** keep the judge for document answers, and let use cases turn it off ([#215](https://github.com/porteri101/aws-genai-accelerator/issues/215)) ([da6ba98](https://github.com/porteri101/aws-genai-accelerator/commit/da6ba9803cb44336aae592a588ea09b161778f42))
* **observability:** warn before a Bedrock model in use is retired ([#208](https://github.com/porteri101/aws-genai-accelerator/issues/208)) ([845e813](https://github.com/porteri101/aws-genai-accelerator/commit/845e813e7502839ee7d8e372d82f5b35fdb878ea))
* **orchestration:** erase AgentCore Memory with a session ([#213](https://github.com/porteri101/aws-genai-accelerator/issues/213)) ([ea5f6b3](https://github.com/porteri101/aws-genai-accelerator/commit/ea5f6b3af9fbea551706528aa18c4c9a5365e17e))


### Bug Fixes

* **observability:** rename the cfo-overview dashboard to platform-health ([#212](https://github.com/porteri101/aws-genai-accelerator/issues/212)) ([cf577a1](https://github.com/porteri101/aws-genai-accelerator/commit/cf577a14da515d1937702ac0f2fb22d96a286b42))
* **orchestration:** use the built-in SDK for use case registry entries ([#204](https://github.com/porteri101/aws-genai-accelerator/issues/204)) ([3b7d480](https://github.com/porteri101/aws-genai-accelerator/commit/3b7d480d4528dceee98aee83bd341cb10118cbba))

## [0.4.0](https://github.com/porteri101/aws-genai-accelerator/compare/v0.3.0...v0.4.0) (2026-11-10)


### Features

* add system tests for human review, failures, the network mode and the example use cases ([#167](https://github.com/porteri101/aws-genai-accelerator/issues/167)) ([9b91da7](https://github.com/porteri101/aws-genai-accelerator/commit/9b91da783362f5f85932d849c01dbd9b317dcc78))
* add system tests that run against a deployed environment, and a testing guide ([#164](https://github.com/porteri101/aws-genai-accelerator/issues/164)) ([58ca21d](https://github.com/porteri101/aws-genai-accelerator/commit/58ca21d6ec5b04db8369ee918bfe7d2c22454897))
* build the Strands container image in cdk deploy ([#190](https://github.com/porteri101/aws-genai-accelerator/issues/190)) ([23e6e16](https://github.com/porteri101/aws-genai-accelerator/commit/23e6e16f079eb0a332728b57cf1ecd16628cd365))
* **foundation:** create VPC interface endpoints only when a setting uses them ([#144](https://github.com/porteri101/aws-genai-accelerator/issues/144)) ([5ce1b14](https://github.com/porteri101/aws-genai-accelerator/commit/5ce1b14327ee07d1885652851fd30b20161ebd22))
* **infra:** add agentcoreInVpc to keep the AgentCore Runtime out of the VPC ([#154](https://github.com/porteri101/aws-genai-accelerator/issues/154)) ([56948b1](https://github.com/porteri101/aws-genai-accelerator/commit/56948b19d45de74f0b79229ccc84b796d06c82eb))
* **infra:** add serviceNetwork "public" to run the Lambdas outside a VPC ([#145](https://github.com/porteri101/aws-genai-accelerator/issues/145)) ([f69e415](https://github.com/porteri101/aws-genai-accelerator/commit/f69e415de8a5cf3d555e6a59b32d6f9eb6be75dd))
* **infra:** run every Lambda and the AgentCore Runtime in the VPC with serviceNetwork "vpc" ([#149](https://github.com/porteri101/aws-genai-accelerator/issues/149)) ([612df67](https://github.com/porteri101/aws-genai-accelerator/commit/612df6745c1033356bc3e1ed724c36c8af5f600f))


### Bug Fixes

* give the AgentCore Runtime its own security group, kept when Foundation is deleted ([#176](https://github.com/porteri101/aws-genai-accelerator/issues/176)) ([a3d8660](https://github.com/porteri101/aws-genai-accelerator/commit/a3d8660aee9d7281a9d59d4997617cf8024e7e60))
* grant Textract to the ingestion Lambda, which uses it, not pre-validation ([#126](https://github.com/porteri101/aws-genai-accelerator/issues/126)) ([7124940](https://github.com/porteri101/aws-genai-accelerator/commit/7124940bbdb52eb183470a3260cc2918c285c314))
* keep cached answers in the conversation, and document token budgets ([#168](https://github.com/porteri101/aws-genai-accelerator/issues/168)) ([6eb4017](https://github.com/porteri101/aws-genai-accelerator/commit/6eb40178755dcac7458e9bbd9cf2b5614345aa4c))
* keep CloudFormation template text ASCII and finish the FR-40 docs ([#146](https://github.com/porteri101/aws-genai-accelerator/issues/146)) ([026a62a](https://github.com/porteri101/aws-genai-accelerator/commit/026a62a7f0d00e44fd4d49029b7f56c20792964f))
* let the nightly evaluation publish its scores, and test it on every deploy ([#178](https://github.com/porteri101/aws-genai-accelerator/issues/178)) ([59d729a](https://github.com/porteri101/aws-genai-accelerator/commit/59d729aba02b9a16dc0e26417cef2b26c4e1c669))
* list every use case in GET /registry, sorted by display name ([#132](https://github.com/porteri101/aws-genai-accelerator/issues/132)) ([8ab1c9e](https://github.com/porteri101/aws-genai-accelerator/commit/8ab1c9eba6f9510e3fca77982bdaed8dd87f85f7))
* make the evaluation thresholds a setting, and drop the unused evaluation Lambda ([#179](https://github.com/porteri101/aws-genai-accelerator/issues/179)) ([bd79ab3](https://github.com/porteri101/aws-genai-accelerator/commit/bd79ab320a96b15c648b5d9e5463e6baa70e37ed))
* never serve a semantic cache answer after its TTL ([#186](https://github.com/porteri101/aws-genai-accelerator/issues/186)) ([1714311](https://github.com/porteri101/aws-genai-accelerator/commit/1714311eafd2ae67f265715df1056d5858b6d268))
* **orchestration:** jitter every Step Functions retry and stop repeating tasks that may have started ([#161](https://github.com/porteri101/aws-genai-accelerator/issues/161)) ([9436f20](https://github.com/porteri101/aws-genai-accelerator/commit/9436f20346a4a2b22ccbcd14c9d2ed03a23919b1))
* **orchestration:** retry Step Functions Lambda tasks that Lambda throttles ([#159](https://github.com/porteri101/aws-genai-accelerator/issues/159)) ([ad738f9](https://github.com/porteri101/aws-genai-accelerator/commit/ad738f98ca6394d69bd6e1af3a426075a1260b1b))
* refuse quoted true/false settings, check the Strands image before the Runtime, and skip a doomed teardown retry ([#156](https://github.com/porteri101/aws-genai-accelerator/issues/156)) ([b0db058](https://github.com/porteri101/aws-genai-accelerator/commit/b0db058b0300278abeabd163ef59f2ade3ea120a))
* **scripts:** let the teardown finish when AWS still holds the security group, and add a runbook ([#153](https://github.com/porteri101/aws-genai-accelerator/issues/153)) ([04af836](https://github.com/porteri101/aws-genai-accelerator/commit/04af836143391f383a58f762734c2b2c02dea631))
* **shared:** retry runtime invokes that Lambda or AgentCore throttles ([#158](https://github.com/porteri101/aws-genai-accelerator/issues/158)) ([b256f14](https://github.com/porteri101/aws-genai-accelerator/commit/b256f145baa782dfc93a7b75291cdea8e5e070b7))
* **simple-rag:** let a pipeline step with no documents work from the earlier steps ([#157](https://github.com/porteri101/aws-genai-accelerator/issues/157)) ([8fc3dde](https://github.com/porteri101/aws-genai-accelerator/commit/8fc3ddeee351d9b2abb3d77e1e78067cdb7213f5))

## [0.3.0](https://github.com/porteri101/aws-genai-accelerator/compare/v0.2.0...v0.3.0) (2026-11-06)


### Features

* add appName to name the deployment, replacing appConfigApplicationName ([#108](https://github.com/porteri101/aws-genai-accelerator/issues/108)) ([9579147](https://github.com/porteri101/aws-genai-accelerator/commit/9579147b83550f9d1435b4593520c5dcb5756603))
* let the daily token budgets be raised in AppConfig and use one Project tag ([#105](https://github.com/porteri101/aws-genai-accelerator/issues/105)) ([3192750](https://github.com/porteri101/aws-genai-accelerator/commit/3192750c625e56233cd07ee221b3d1eef367b205))
* make the AppConfig application name configurable ([#104](https://github.com/porteri101/aws-genai-accelerator/issues/104)) ([6664e98](https://github.com/porteri101/aws-genai-accelerator/commit/6664e98e4c3c29040baa93708e1d433ff06f3ddf))
* name every resource after appName ([#111](https://github.com/porteri101/aws-genai-accelerator/issues/111)) ([ba7f0af](https://github.com/porteri101/aws-genai-accelerator/commit/ba7f0aff16001bcdefc93d0af45cee1bd115d24b))
* name the stacks after appName and update the docs for the new names ([#112](https://github.com/porteri101/aws-genai-accelerator/issues/112)) ([a371ce8](https://github.com/porteri101/aws-genai-accelerator/commit/a371ce82e3e323f74686408753335fe0c2d57e92))


### Bug Fixes

* delete the log groups of CDK's own Lambdas in the teardown script ([#99](https://github.com/porteri101/aws-genai-accelerator/issues/99)) ([c64067b](https://github.com/porteri101/aws-genai-accelerator/commit/c64067b083ff41c353440cd05aaeedd7c152f050))
* grant the cost-budgets table where it's used and deploy the AppConfig flags ([#102](https://github.com/porteri101/aws-genai-accelerator/issues/102)) ([e4c7cb1](https://github.com/porteri101/aws-genai-accelerator/commit/e4c7cb14a9136d24b142b320fb89c1e5e4100524))
* make the custom-metric alarms and dashboard widgets see their metrics ([#114](https://github.com/porteri101/aws-genai-accelerator/issues/114)) ([62722b9](https://github.com/porteri101/aws-genai-accelerator/commit/62722b95b8669dbc833b9e2718ca83168927e757))
* stop the circuit breaker polling AppConfig before the interval it allows ([#103](https://github.com/porteri101/aws-genai-accelerator/issues/103)) ([9517bba](https://github.com/porteri101/aws-genai-accelerator/commit/9517bba5ba3cba6c7a2eb2a4c27a80e83f867108))
* treat a missing S3 Vectors index as no results when querying ([#106](https://github.com/porteri101/aws-genai-accelerator/issues/106)) ([f04646d](https://github.com/porteri101/aws-genai-accelerator/commit/f04646dc63a10cf530f6a750969a0c07cf6e08d4))

## [0.2.0](https://github.com/porteri101/aws-genai-accelerator/compare/v0.1.2...v0.2.0) (2026-11-04)


### ⚠ BREAKING CHANGES

* use cases registered with runtime "bedrock-agent" no longer run, and the registry rejects new ones. Re-register them as strands.
* WebSocket clients must sign in on connect (the token query parameter, or SigV4 in iam mode). Deployments with a private networkMode or api-key auth no longer have a WebSocket API or the WsApiUrl output.

### Features

* add a full clean-up for the smoke test ([#64](https://github.com/porteri101/aws-genai-accelerator/issues/64)) ([655edce](https://github.com/porteri101/aws-genai-accelerator/commit/655edcea653c9e0d7b75331aa157cc091fa60826))
* add a script that tears a deployment down completely ([#45](https://github.com/porteri101/aws-genai-accelerator/issues/45)) ([a4bfe03](https://github.com/porteri101/aws-genai-accelerator/commit/a4bfe0376dff932e4978d628c6c9cca95ac8badb))
* add agentcoreTracingEnabled and turn agentcore tracing off by default ([#24](https://github.com/porteri101/aws-genai-accelerator/issues/24)) ([9a368e8](https://github.com/porteri101/aws-genai-accelerator/commit/9a368e8331651727d11e96a06a99c37b396e57ab))
* add an end-to-end smoke test guide and a test-user login script ([#42](https://github.com/porteri101/aws-genai-accelerator/issues/42)) ([00d832c](https://github.com/porteri101/aws-genai-accelerator/commit/00d832c7a88a2c5a039789c29e87e2bbc927a6ef))
* add retainLogsOnDelete to choose whether log groups outlive their stack ([#22](https://github.com/porteri101/aws-genai-accelerator/issues/22)) ([5590a6f](https://github.com/porteri101/aws-genai-accelerator/commit/5590a6f254c570bb626cda45c11aa7fde26986b7))
* create the bedrock knowledge base in the foundation stack ([#53](https://github.com/porteri101/aws-genai-accelerator/issues/53)) ([3b50ba8](https://github.com/porteri101/aws-genai-accelerator/commit/3b50ba89e121611a1b0c9fbb5db7b38219576b5d))
* let each use case choose its vector store backend ([#54](https://github.com/porteri101/aws-genai-accelerator/issues/54)) ([012296c](https://github.com/porteri101/aws-genai-accelerator/commit/012296cc01df3377454bcdcff5866fa3ac183333))
* let the example UIs sign in and show async answers ([#76](https://github.com/porteri101/aws-genai-accelerator/issues/76)) ([e57c063](https://github.com/porteri101/aws-genai-accelerator/commit/e57c0637082dadfc014d508b0ca02a9d361e034f))
* let websocket clients get their connection id, and check push in the smoke test ([#71](https://github.com/porteri101/aws-genai-accelerator/issues/71)) ([1a2e007](https://github.com/porteri101/aws-genai-accelerator/commit/1a2e007d6b5c9ff7e28d4bfbb314b88db89eae29))
* make the bedrock-agent runtime legacy and its example opt-in ([#84](https://github.com/porteri101/aws-genai-accelerator/issues/84)) ([92555cb](https://github.com/porteri101/aws-genai-accelerator/commit/92555cbfe414ceba037d5448c31716405ea1e416))
* make the smoke test full clean-up one self-contained command ([#68](https://github.com/porteri101/aws-genai-accelerator/issues/68)) ([bf518bf](https://github.com/porteri101/aws-genai-accelerator/commit/bf518bf9f14ecee3dcd2e4de3e8cf9adf089da7d))
* make waf bot control optional and stop it blocking api clients ([#32](https://github.com/porteri101/aws-genai-accelerator/issues/32)) ([7872a0a](https://github.com/porteri101/aws-genai-accelerator/commit/7872a0ad3a5beb9eb1e622fdc0dfaa6610d1f563))
* remove the bedrock-agent runtime ([#96](https://github.com/porteri101/aws-genai-accelerator/issues/96)) ([1eb62a2](https://github.com/porteri101/aws-genai-accelerator/commit/1eb62a27f3845da4e3801f9d8d9c9b740e8a3805))


### Bug Fixes

* anonymise pii in user questions only, not in answers ([#43](https://github.com/porteri101/aws-genai-accelerator/issues/43)) ([27056ac](https://github.com/porteri101/aws-genai-accelerator/commit/27056ac06e4ad4b0651ee1c91b501bbff2799841))
* ask the judge whether information is missing, so "the policy doesn't say" answers aren't cached ([#92](https://github.com/porteri101/aws-genai-accelerator/issues/92)) ([31b085a](https://github.com/porteri101/aws-genai-accelerator/commit/31b085a296fc99db7d2df24bb3ba5fb0d8b6223f))
* audit escalated answers and let the clean-up remove any test use case ([#77](https://github.com/porteri101/aws-genai-accelerator/issues/77)) ([9e6d171](https://github.com/porteri101/aws-genai-accelerator/commit/9e6d171479ec1af455f1f808fdf4a7e8ccd1c03d))
* authenticate websocket connections and identify callers in every auth mode ([#70](https://github.com/porteri101/aws-genai-accelerator/issues/70)) ([c431927](https://github.com/porteri101/aws-genai-accelerator/commit/c43192726f4df99b43fc014ddbce99508445c81c))
* convert dynamodb numbers in use cases so queries don't fail with decimal errors ([#41](https://github.com/porteri101/aws-genai-accelerator/issues/41)) ([438f161](https://github.com/porteri101/aws-genai-accelerator/commit/438f161729f3e9f4b1ab8060bb37256581b95d6c))
* create s3 vectors indexes on first ingest and stop sharing the utils layer across stacks ([#34](https://github.com/porteri101/aws-genai-accelerator/issues/34)) ([6c72615](https://github.com/porteri101/aws-genai-accelerator/commit/6c72615dda40451712da3f22cd56bc42191549b8))
* delete a re-uploaded document's old s3 vectors chunks ([#55](https://github.com/porteri101/aws-genai-accelerator/issues/55)) ([6dabee4](https://github.com/porteri101/aws-genai-accelerator/commit/6dabee439c5055b45776e638b464a4915493695f))
* deliver websocket pushes and human review decisions reliably ([#72](https://github.com/porteri101/aws-genai-accelerator/issues/72)) ([f4f61f8](https://github.com/porteri101/aws-genai-accelerator/commit/f4f61f85c7d69a66a774b4c5b92d73382a664b5e))
* **deps:** upgrade cdk and clear npm audit findings ([#12](https://github.com/porteri101/aws-genai-accelerator/issues/12)) ([892f0a6](https://github.com/porteri101/aws-genai-accelerator/commit/892f0a67d95ae64c8deb9e48de078ea191b79e60))
* **deps:** upgrade powertools layer to 3.38.0 and apply in-range npm updates ([#14](https://github.com/porteri101/aws-genai-accelerator/issues/14)) ([4bcbeb5](https://github.com/porteri101/aws-genai-accelerator/commit/4bcbeb52b85cd695a816f808e2ed3db75daec934))
* don't judge, cache or remember guardrail refusals ([#51](https://github.com/porteri101/aws-genai-accelerator/issues/51)) ([f9f74f7](https://github.com/porteri101/aws-genai-accelerator/commit/f9f74f734c2bde0e9fdb911051169b9167a16b8c))
* give each use case its own knowledge index by default, and create OpenSearch indexes with a kNN mapping ([#95](https://github.com/porteri101/aws-genai-accelerator/issues/95)) ([bad25a2](https://github.com/porteri101/aws-genai-accelerator/commit/bad25a281a6185c778b103f3037ae60f8073d222))
* give strands agents their permissions and enforce the guardrail on async answers ([#86](https://github.com/porteri101/aws-genai-accelerator/issues/86)) ([835b84d](https://github.com/porteri101/aws-genai-accelerator/commit/835b84d600f5e0c9c864803aab6c2f7803585f95))
* guard only the user's question so documents aren't anonymised ([#44](https://github.com/porteri101/aws-genai-accelerator/issues/44)) ([6505428](https://github.com/porteri101/aws-genai-accelerator/commit/6505428fa1b3174a1ceb240c22707d558e18d9c3))
* keep each use case's cached answers to itself, and don't cache answers that don't answer ([#91](https://github.com/porteri101/aws-genai-accelerator/issues/91)) ([8e46440](https://github.com/porteri101/aws-genai-accelerator/commit/8e46440c6150a23892271041b26a1b518779b344))
* leave tests and python caches out of lambda packages ([#50](https://github.com/porteri101/aws-genai-accelerator/issues/50)) ([6ce6c5a](https://github.com/porteri101/aws-genai-accelerator/commit/6ce6c5aa84aa58698c084c55e7aa5116b095d890))
* leave the knowledge base's index to the foundation stack in teardown ([#65](https://github.com/porteri101/aws-genai-accelerator/issues/65)) ([8dd5f25](https://github.com/porteri101/aws-genai-accelerator/commit/8dd5f2525ef4cbb80193e13e74e0774ff5e07888))
* let bedrock callers apply the guardrail and the router use agentcore memory ([#35](https://github.com/porteri101/aws-genai-accelerator/issues/35)) ([0be51a5](https://github.com/porteri101/aws-genai-accelerator/commit/0be51a581165043bb24be1eace95eeb8f34705c4))
* let post /registry re-register a deregistered use case ([#62](https://github.com/porteri101/aws-genai-accelerator/issues/62)) ([982263b](https://github.com/porteri101/aws-genai-accelerator/commit/982263bb4043327642cecfe3073c5cca89f14074))
* let reviewers approve a draft as it is ([#82](https://github.com/porteri101/aws-genai-accelerator/issues/82)) ([d496d50](https://github.com/porteri101/aws-genai-accelerator/commit/d496d5063476690a16a21dd9b10b46d0e858ac6a))
* let reviewers approve, and put a review back to pending if a decision fails ([#39](https://github.com/porteri101/aws-genai-accelerator/issues/39)) ([fe47d26](https://github.com/porteri101/aws-genai-accelerator/commit/fe47d26b1f1ea080d3eec27c4371c71d08c27217))
* make the bedrock knowledge base backend work per use case ([#52](https://github.com/porteri101/aws-genai-accelerator/issues/52)) ([b68aac7](https://github.com/porteri101/aws-genai-accelerator/commit/b68aac735e4a5bf4087309511d5c43c6b97633a1))
* make the regional-waf api reachable by dropping its vpc-only policy ([#31](https://github.com/porteri101/aws-genai-accelerator/issues/31)) ([499c4a1](https://github.com/porteri101/aws-genai-accelerator/commit/499c4a181ad8f7dd50bf9473b44a971839d5b20c))
* make the s3 vectors fallback delete find a document's chunks ([#58](https://github.com/porteri101/aws-genai-accelerator/issues/58)) ([ad60014](https://github.com/porteri101/aws-genai-accelerator/commit/ad600141f99bb84c5294dce9e475e59a419f8400))
* make the strands and pipeline runtimes work in aws ([#85](https://github.com/porteri101/aws-genai-accelerator/issues/85)) ([1579930](https://github.com/porteri101/aws-genai-accelerator/commit/15799307ca908eee5c1bbf79ae1d81fce37dba86))
* **orchestration:** stop bundling container dependencies into the strands lambda ([#21](https://github.com/porteri101/aws-genai-accelerator/issues/21)) ([e467695](https://github.com/porteri101/aws-genai-accelerator/commit/e467695828448859dc8bb7917a557a3f54da3995))
* parse model json replies that come wrapped in a markdown fence ([#37](https://github.com/porteri101/aws-genai-accelerator/issues/37)) ([27f86ae](https://github.com/porteri101/aws-genai-accelerator/commit/27f86aece93526776c0ec553a4e55029bab02af2))
* remove use cases from the registry when their stack is deleted, and document the usecases stack ([#90](https://github.com/porteri101/aws-genai-accelerator/issues/90)) ([c340356](https://github.com/porteri101/aws-genai-accelerator/commit/c3403560e1ab0d1f2d9f23cf794af738f9d524f0))
* report guardrail blocks from get /query, and smoke test the agent runtime ([#88](https://github.com/porteri101/aws-genai-accelerator/issues/88)) ([0f7f61e](https://github.com/porteri101/aws-genai-accelerator/commit/0f7f61efdf31a7c0a1ab60a6860a0b17f41f9a84))
* return dynamodb numbers as json numbers, and use printf in smoke test step 9 ([#89](https://github.com/porteri101/aws-genai-accelerator/issues/89)) ([d5683f8](https://github.com/porteri101/aws-genai-accelerator/commit/d5683f8c61d2d209bfc7c69620bb84c620699cea))
* scope judge grounding on the shared knowledge base to the use case ([#67](https://github.com/porteri101/aws-genai-accelerator/issues/67)) ([fee3c71](https://github.com/porteri101/aws-genai-accelerator/commit/fee3c71eea03fdaede79ed1cd8401d3dda189c01))
* send converse message content as text blocks ([#36](https://github.com/porteri101/aws-genai-accelerator/issues/36)) ([0ddf43f](https://github.com/porteri101/aws-genai-accelerator/commit/0ddf43f9397bea61f3c5e3dfd99514523dcecb04))
* stop anonymising addresses in questions by default ([#56](https://github.com/porteri101/aws-genai-accelerator/issues/56)) ([4a30812](https://github.com/porteri101/aws-genai-accelerator/commit/4a30812be94544d20a336365d18979d40c2c9e9d))
* stop the guardrail blocking pipeline steps, and end a pipeline on a block ([#87](https://github.com/porteri101/aws-genai-accelerator/issues/87)) ([84ed50e](https://github.com/porteri101/aws-genai-accelerator/commit/84ed50e2c6686da9d95409c859dc28ca8dcf20bf))
* subscribe hitlNotificationEmail to the expert review topic ([#30](https://github.com/porteri101/aws-genai-accelerator/issues/30)) ([d213d73](https://github.com/porteri101/aws-genai-accelerator/commit/d213d73856eed8ce3666724c8e419cb7f71cf73d))
* turn on x-ray tracing for every lambda and the rest api ([#26](https://github.com/porteri101/aws-genai-accelerator/issues/26)) ([705773f](https://github.com/porteri101/aws-genai-accelerator/commit/705773f4a73a7eaef4e26b3486e2298c2b5d31ec))
* wire bedrock knowledge base retrieval to the functions that call it ([#49](https://github.com/porteri101/aws-genai-accelerator/issues/49)) ([8d4c1aa](https://github.com/porteri101/aws-genai-accelerator/commit/8d4c1aa97bcdc3d4c2c6a2ff00671504cb7a43cd))
