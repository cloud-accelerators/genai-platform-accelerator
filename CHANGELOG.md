# Changelog

## [0.13.0](https://github.com/cloud-accelerators/genai-platform-accelerator/compare/v0.12.3...v0.13.0) (2026-12-29)


### Features

* alarm on guardrail interventions and count callers (NFR-5) ([#798](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/798)) ([09e01c6](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/09e01c6b4661458d35d51f5b7783c434fb78e3bc))
* check Knowledge Bases' embedding models for retirement (FR-37) ([#802](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/802)) ([91d67e8](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/91d67e8389a4149a6d1cdc1cb17765ab22d1a667))
* check passages and tool results for attacks (FR-130) ([#797](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/797)) ([0c04450](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/0c04450acbd7f11c7a3a0c86afe514bb1cec95e1))
* check the judge's input for prompt attacks (FR-15) ([#789](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/789)) ([eb89a62](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/eb89a62cc2c89a1221b3626f30eb91ddb730b25d))
* get the judge's verdict in a fixed format (FR-15) ([#788](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/788)) ([fd1f5a2](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/fd1f5a2c5577a0b0c7321249240869c29ca18564))
* keep a history of each use case's changes (FR-2) ([#799](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/799)) ([e9d3597](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/e9d35976abdce9d80791361c36635373038761d0))
* make the review queue recoverable (NFR-8) ([#800](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/800)) ([193921e](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/193921e4e0c393b6d338f506dab1bbd79dde11e8))
* tag agents' tool results as data (FR-130) ([#796](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/796)) ([28292aa](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/28292aa5218f53f70ca9bca4ca84cddccb5c3587))
* tag documents and pipeline steps as data (FR-130) ([#793](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/793)) ([1d833f3](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/1d833f31875ac54fd6dfbebd4ef540ffe2f7eb24))
* write and rehearse the steps for restoring data (FR-77) ([#801](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/801)) ([4a71a95](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/4a71a959c2274c68529b4dbb7b28c7fa8bd46bf6))


### Bug Fixes

* stop the judge marking good answers down for no sources (FR-15) ([#792](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/792)) ([0cf3c45](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/0cf3c453c35a9b54f8e109d020a37c41a415e8f5)), closes [#791](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/791)

## [0.12.3](https://github.com/cloud-accelerators/genai-platform-accelerator/compare/v0.12.2...v0.12.3) (2026-12-25)


### Bug Fixes

* close gaps in access and safety checks ([#759](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/759)) ([b170bdf](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/b170bdfcd830a51ff33d79091b089da1e4a0d1a2))
* don't tell users to retry an agent run that may have acted ([#783](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/783)) ([3799d8d](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/3799d8df3516827d1f5f6e3bfc5a4952cc5bd527))
* put the pipeline's container-step trace decorator back ([#785](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/785)) ([ce4da16](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/ce4da1670754de2a63966cb8289c421caa5d7d4c))
* warn the user after any agent failure that may have acted ([#784](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/784)) ([918a935](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/918a9350fada9562ed2348fa32a47bff0722cdc5))

## [0.12.2](https://github.com/cloud-accelerators/genai-platform-accelerator/compare/v0.12.1...v0.12.2) (2026-12-22)


### Bug Fixes

* **config:** use placeholders for the example prompt routers ([#746](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/746)) ([be66e27](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/be66e27723e46ccd6569860dc7a6477322baa5ab))

## [0.12.1](https://github.com/cloud-accelerators/genai-platform-accelerator/compare/v0.12.0...v0.12.1) (2026-12-20)


### Bug Fixes

* **deps:** bump semver ([#738](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/738)) ([39c66bf](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/39c66bfd704dbd9ea1aec37395c839ae0919820a))

## [0.12.0](https://github.com/cloud-accelerators/genai-platform-accelerator/compare/v0.11.0...v0.12.0) (2026-12-20)


### ⚠ BREAKING CHANGES

* a config that leaves out fallbackModelId or judgeFallbackModelId now fails synth. Set them to the models the deployment was already using if nothing should change: judgeModelId for fallbackModelId and bedrockModelId for judgeFallbackModelId.

### Features

* encrypt buckets, tables and queues with a chosen KMS key ([#724](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/724)) ([242ed24](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/242ed24a646ad9cf0f2feddc6aa8fb23321c25ca))
* encrypt logs, topics and workflow state with the chosen key ([#726](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/726)) ([10496d4](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/10496d4e0c1451724c54c8076347e34458cf13fe))
* encrypt the vector stores and AgentCore Memory with the chosen key ([#725](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/725)) ([8fabc0c](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/8fabc0c00321f21164ffa86e59c17a3982f9f566))
* require all four models, with no built-in defaults ([#730](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/730)) ([d828993](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/d828993f8f8fb004accd52204269b216d62dbdd5)), closes [#729](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/729)


### Bug Fixes

* **examples:** never give a booked seat in an extra-legroom row ([#735](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/735)) ([4425fef](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/4425fef0f11da7de8682aca04c02d183e7a80d69)), closes [#733](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/733)
* **orchestration:** stop the harness creating metrics per request ([#718](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/718)) ([b9a3378](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/b9a337833f6878e61ba253baaff28561e4300907)), closes [#717](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/717)
* show the teardown's progress as it runs when piped to tee ([#728](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/728)) ([cc366e3](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/cc366e37047f91a964fcbbf950e0c8b6c2eeb3e4))
* stop tracking the .venv symlink a worktree added ([#727](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/727)) ([018e38d](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/018e38dbc0a966a9e6bb4d429c9e576caab19e1e))

## [0.11.0](https://github.com/cloud-accelerators/genai-platform-accelerator/compare/v0.10.0...v0.11.0) (2026-12-15)


### Features

* **knowledge:** add a script to re-ingest after a store or model change ([#691](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/691)) ([792d779](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/792d779218e7921043eebafc888f5d84155cdd28))
* **knowledge:** add keyword search on OpenSearch Serverless ([#693](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/693)) ([06ec660](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/06ec6603f2096d6da444ebd7fd41578ab71d71e2))
* **knowledge:** let a use case choose its rerank model ([#686](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/686)) ([e3187b2](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/e3187b2b05b7a0edab6e8a7efffb32cc7aade34d))
* **knowledge:** rerank search results on every backend ([#685](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/685)) ([360edca](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/360edca0321ca5394954a41f0d8f759748615b00)), closes [#659](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/659)
* parse Knowledge Base documents with a foundation model ([#673](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/673)) ([e5dc92c](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/e5dc92cafea71280fd7dd4d87a35b8585bfcf304))


### Bug Fixes

* **ci:** run the PR title check on every push to a PR ([#709](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/709)) ([07705c5](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/07705c53f673336adebcde47b32167807e400784))
* **config:** stop synth when a model's prefix is for another geography ([#713](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/713)) ([560e2f4](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/560e2f44b3b5ee812c1c2e08fb56334e56a31483))
* **knowledge:** make the OpenSearch Serverless backend work on a deployment ([#692](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/692)) ([a509efd](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/a509efd29e66c8d7a3037569e6ac79b926151b31))
* log which guardrail policy blocked a managed agent's request ([#677](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/677)) ([646a8c8](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/646a8c841761a4848bbe6b200c079d1c4a43f1e5))
* name Knowledge Base sources by their key, as other backends do ([#669](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/669)) ([ecf01e4](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/ecf01e497debaa50bccee264369c203ac82df0ba))
* renew the system tests' sign-in before its hour runs out ([#680](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/680)) ([07df1fa](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/07df1fa590ecb99743d0ca2c73872ae7decb8deb))
* run the root package.json CDK scripts with the pinned CLI ([#712](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/712)) ([b6a4805](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/b6a4805a1fa2a2ae3c2edb17264ee1b867360154))
* **scripts:** retry a stack delete that fails on Lambda permission 409s ([#699](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/699)) ([b445f72](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/b445f729d5fd2a291c2d3a9229ef619a9e52dfe9))

## [0.10.0](https://github.com/cloud-accelerators/genai-platform-accelerator/compare/v0.9.0...v0.10.0) (2026-12-08)


### ⚠ BREAKING CHANGES

* **infra:** a deployment that relied on the default "vpc" must now set serviceNetwork to "vpc", or its next deploy moves its Lambdas out of the VPC (or fails at synth with a private network mode or OpenSearch).
* **registry:** synth stops if ragTopK, maxTokens or maxConversationTurns in a config isn't a whole number from 1 to its maximum, or if a SimpleRagUseCase's ragTopK isn't one from 1 to 50. The registry refuses new values above these maximums.
* **runtimes:** the deployment's enableStreaming setting is removed. Synth stops if a config still has it, so delete it before the next deploy and set enableStreaming on each use case that should stream.
* **security:** guardrail.enableGrounding is removed. Synth stops if a config still has it, so delete it before the next deploy.
* **hitl:** PUT /hitl/{reviewId} adds an approved answer to the knowledge base only when knowledgeQuestion is given.
* **evaluation:** evaluationMode no longer accepts bedrock or both. Set it to ragas, or to disabled to turn evaluation off.

### Features

* **evaluation:** alarm on score drops and harden the judge prompt ([#530](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/530)) ([2494516](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/24945162752c1baa2fa1dc746a0fb8684a34bd70))
* **evaluation:** remove the Bedrock evaluation modes ([#485](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/485)) ([1d33263](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/1d332638889c80d3e3f4d25c91a6c01a220a6431))
* **foundation:** give every log and old file version a retention period ([#511](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/511)) ([e5826c1](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/e5826c1d3227733be254fed16cb227a51e036a93))
* **foundation:** keep each user's memories within one use case ([#512](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/512)) ([0cedc0c](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/0cedc0c71f7616924b277ae972267587676ba15f))
* **hitl:** let reviewers choose which answers join the knowledge base ([#513](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/513)) ([79a4ee2](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/79a4ee25c3ba7f865931fc535769adfc11893f0d))
* **infra:** check every stack with cdk-nag and fix its findings ([#589](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/589)) ([d965ace](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/d965acec31fe6c5a569acd06143b3adef5984ef4))
* **infra:** make public the default serviceNetwork ([#544](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/544)) ([c965a3d](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/c965a3db5825fef8ea4e1fddf108a353ead4143a)), closes [#378](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/378)
* **observability:** alarm on agent, API, queue and review failures ([#531](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/531)) ([9853476](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/9853476668b69881cbe15ea539a4d99406025210))
* **orchestration:** add capacity and personal data check settings ([#528](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/528)) ([89664a9](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/89664a97c97de26b223eb24a5c56118ded8e745c))
* **registry:** set maximums for ragTopK, maxTokens and turns ([#525](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/525)) ([655af64](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/655af64f3e29889932ac93988911e4ccb5b3d775))
* **security:** add WAF rules, WebSocket logs and deploymentType ([#507](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/507)) ([75f6c7a](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/75f6c7a373993aa0a15c6cfa3077cabc25f0dd5e))
* **security:** remove the guardrail grounding check that never ran ([#521](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/521)) ([43ca55e](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/43ca55e04fd084d6c9420a981aedd8768ec9dce4))
* **semantic-cache:** search only the use case's cached answers ([#527](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/527)) ([232fda7](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/232fda7167ff77ba0ae55735c4604e60780bbc9c))
* **strands-runtime:** limit agent turns and count failed runs ([#524](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/524)) ([054a66a](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/054a66a8ee6e9062c280cd64cd6ded99108809d2))


### Bug Fixes

* **agents:** give the airline agent its fares and reword the privacy note ([#503](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/503)) ([9fb07d7](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/9fb07d706c704569c8b75cf4845834535c1942de))
* apply the index access rules to CDK-registered use cases ([#567](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/567)) ([bb175a9](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/bb175a911a37a2053b2ba9dd0093bb24301a89d1))
* **ci:** work out a PR's changes from where its branch left main ([#592](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/592)) ([1b1a484](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/1b1a484331511b4bbdc6f39e445fe9819ea734bb))
* delete the log groups named after the stacks in a teardown ([#632](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/632)) ([961e6b6](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/961e6b6291b782b54c419aa9e4a00deebce60c7a))
* **deps:** bump aws-cdk-lib ([#593](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/593)) ([b04fea6](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/b04fea6c762cc1ad687f5ca5c6756b041604f37a))
* **deps:** bump the lambda-packages group across 3 directories with 2 updates ([#594](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/594)) ([e11cb12](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/e11cb1285e35d79912b80fdc7972aff5996423ca))
* **deps:** bump ws from 8.22.1 to 8.23.1 ([#599](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/599)) ([de0d1fe](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/de0d1fed64e55764f443f45dd0a01be3b645f0d8))
* **failover:** handle failures partway through without repeating actions ([#502](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/502)) ([0fac07f](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/0fac07ff5ac2b2cdb854d88ebb0c941e97f769c7))
* **guardrails:** stop agents' replies being checked as user input ([#496](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/496)) ([7fae92b](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/7fae92b8b9a7c633468b97bcc9a420490f7a457a))
* **hitl:** add a reviewed answer only once its approval goes through ([#603](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/603)) ([496c5ac](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/496c5ac125d6627e592c848629e795d5bc9e2313))
* **ingestion:** retry when Textract doesn't recognise a new job yet ([#494](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/494)) ([ac0bfd9](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/ac0bfd9e8a412158b1afb4d77e672deee686507b))
* keep metrics on in Lambda tests and pin Powertools to the layer ([#566](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/566)) ([31448c0](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/31448c0a5fd29c7d8d806d81a3dd2d3b660c76e8))
* limit EventBridge on the alert topic and stop forging router calls ([#569](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/569)) ([109fb0c](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/109fb0c08f053eff6837ad8fd1dda3b5024e5508))
* log the request ID in every Lambda a request passes through ([#627](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/627)) ([896e662](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/896e662e8f36c2600c6d1d9f8e06fd8366a602f0))
* never upload example documents without the UseCases stack ([#630](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/630)) ([0159934](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/01599340a84c3cb77278c0464387953b677c797b))
* **observability:** keep message text out of agent logs and traces ([#499](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/499)) ([ce35908](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/ce359084ca4e6b3facb49a7944502fc6b38ed9ea))
* **observability:** let CloudWatch alarms email the alert topic ([#492](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/492)) ([1411a71](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/1411a71882be63363815c0b8ce0e3e98b5d1339a))
* open a new connection for a runtime call after 30 s idle ([#607](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/607)) ([7881618](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/7881618faba079765257877352e0a5d9b440ea3e))
* remove deploy:prod, which deployed the examples to production ([#565](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/565)) ([907bd75](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/907bd75ec0027808a801e937947f39a73e28ac3f))
* remove the built-in default use case ([#608](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/608)) ([484b3f8](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/484b3f8d73325e8939345c147f12cce96842ec15))
* **runtime-router:** never stream an answer that could go to review ([#519](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/519)) ([0608da9](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/0608da93be76899ddba7ac146ae6cb82d24550e0))
* **runtime-router:** process requests with the same key only once ([#526](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/526)) ([f083b03](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/f083b03a7c9ce27a44cd952dad7c9aaad7f9d047))
* **runtime-router:** refuse unchecked budgets and count missing tokens ([#523](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/523)) ([10bee60](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/10bee6039a156ede458a384585c16e75f2517834))
* **security:** hide error details and keep shared documents to their groups ([#506](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/506)) ([44b8449](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/44b84498fd1db338b0f539dbe8771776616d109c))
* **security:** narrow who can invoke Lambdas and sign for tools ([#505](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/505)) ([d5e3b71](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/d5e3b71c6bae6bd167ab34ec93d44e650e4981a5))
* **security:** never store audit text that PII scrubbing didn't check ([#509](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/509)) ([11323cb](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/11323cb9fee3e2cd1a717b93e58d98fb123e8a44))
* **security:** refuse card numbers anywhere in a question ([#516](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/516)) ([c1a4ebf](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/c1a4ebfa2dd7e2a8865df01a7f07110fd17a2f8c))
* **simple-rag:** check earlier user messages with the guardrail ([#501](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/501)) ([8eeaf80](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/8eeaf8019017e370c0504a7f3e4be8ffe44f15fb))
* **simple-rag:** finish a streamed answer when its connection closes ([#596](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/596)) ([24f5649](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/24f5649e35322e0533a306e07bfee019e6b6e6e4)), closes [#518](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/518)
* skip system tests for missing features before fixtures fail ([#629](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/629)) ([63c808e](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/63c808ed95c59be551ba054c7ff46f915edba5b6))
* stop pending review workflows in the system test clean-up ([#610](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/610)) ([f3e271e](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/f3e271e84dcf4c7d1a156d0bfa6cca9a2f1dff08)), closes [#609](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/609)
* **use-cases:** book airline flights only from a quote the user confirmed ([#572](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/572)) ([9293486](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/9293486389cc4bddffb6e0d1f205011302f9032f))


### Code Refactoring

* **runtimes:** make streaming each use case's own choice ([#522](https://github.com/cloud-accelerators/genai-platform-accelerator/issues/522)) ([eb7a4e1](https://github.com/cloud-accelerators/genai-platform-accelerator/commit/eb7a4e1810cab789f61b4704b7a791a37e514017))

## [0.9.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.8.0...v0.9.0) (2026-11-26)


### ⚠ BREAKING CHANGES

* **orchestration:** exampleGateway is removed. Deploy Orchestration (and UseCases) without it first, so the old Gateway and Lambda are deleted, then deploy ExampleTools and set agentcoreGatewayId to its output.

### Features

* **agents:** add an expenses assistant on a mock MCP server ([#321](https://github.com/porteri101/genai-platform-accelerator/issues/321)) ([614db92](https://github.com/porteri101/genai-platform-accelerator/commit/614db92eba7d7d03662e5610b26a309f3ed0cb57))
* **agents:** give managed agents Gateway tools, add IT Service Desk ([#313](https://github.com/porteri101/genai-platform-accelerator/issues/313)) ([1ffca96](https://github.com/porteri101/genai-platform-accelerator/commit/1ffca96ca5d500ba099afbd3d1c54d73ad84603a))
* **agents:** give managed agents MCP servers through the Gateway ([#326](https://github.com/porteri101/genai-platform-accelerator/issues/326)) ([7cfbb66](https://github.com/porteri101/genai-platform-accelerator/commit/7cfbb665f773deef7177cef80d8be1c506c08ee0))
* **agents:** tell agents' tools who the signed-in user is (FR-93) ([#342](https://github.com/porteri101/genai-platform-accelerator/issues/342)) ([9622eca](https://github.com/porteri101/genai-platform-accelerator/commit/9622eca5d2620641d7569900715b80c4453e3bed))
* **auth:** give the example frontends their own Cognito app client ([#345](https://github.com/porteri101/genai-platform-accelerator/issues/345)) ([6d2fff6](https://github.com/porteri101/genai-platform-accelerator/commit/6d2fff607220779ba9a6836d4512bdb1f5a221da))
* **config:** take the Region from the AWS setup when unset ([#316](https://github.com/porteri101/genai-platform-accelerator/issues/316)) ([b271c02](https://github.com/porteri101/genai-platform-accelerator/commit/b271c02c194f42bdc845e9a3811ee56aff7752a8))
* **console:** mark own questions and reviews past their window ([#332](https://github.com/porteri101/genai-platform-accelerator/issues/332)) ([3df58c9](https://github.com/porteri101/genai-platform-accelerator/commit/3df58c96094bba11c8a4043342506c5b0bbf860a))
* **console:** show what each tool source offers ([#327](https://github.com/porteri101/genai-platform-accelerator/issues/327)) ([e39aa38](https://github.com/porteri101/genai-platform-accelerator/commit/e39aa381ded301af10098dd366c77694d0718719))
* **examples:** add the airline assistant, acting for the signed-in user ([#344](https://github.com/porteri101/genai-platform-accelerator/issues/344)) ([27fe16a](https://github.com/porteri101/genai-platform-accelerator/commit/27fe16acffba7c6c27f0cd8b3b9a058d0a059bfa))
* **examples:** airline travellers, with passports kept out of the chat ([#349](https://github.com/porteri101/genai-platform-accelerator/issues/349)) ([48e8a8b](https://github.com/porteri101/genai-platform-accelerator/commit/48e8a8b09815e3f2ae4376e49ebb50911671dc7d))
* **examples:** let other stacks add tools to the example Gateway ([#343](https://github.com/porteri101/genai-platform-accelerator/issues/343)) ([3a3e6e6](https://github.com/porteri101/genai-platform-accelerator/commit/3a3e6e6454754b5bc4e6957977f6f5958458d37d))
* **examples:** let the airline assistant book and cancel flights ([#348](https://github.com/porteri101/genai-platform-accelerator/issues/348)) ([1ca39b4](https://github.com/porteri101/genai-platform-accelerator/commit/1ca39b439d8cf821d45141cb8b51d10a42bf9bb8))
* **examples:** upload the sample documents with the UseCases stack ([#356](https://github.com/porteri101/genai-platform-accelerator/issues/356)) ([63ca954](https://github.com/porteri101/genai-platform-accelerator/commit/63ca9547de80414ce7e40fe187400532d29f8bfc))
* **orchestration:** move the example Gateway into its own stack ([#318](https://github.com/porteri101/genai-platform-accelerator/issues/318)) ([0ec28b7](https://github.com/porteri101/genai-platform-accelerator/commit/0ec28b790331fff3b49db158cf534a4c17807fc9))


### Bug Fixes

* **agents:** stop managed-agent sessions through the harness ([#338](https://github.com/porteri101/genai-platform-accelerator/issues/338)) ([6b1780e](https://github.com/porteri101/genai-platform-accelerator/commit/6b1780ef39412e04f19955ce860391a44407bbcd))
* **cache:** don't cache an agent's answer after it used a tool ([#341](https://github.com/porteri101/genai-platform-accelerator/issues/341)) ([18e20e0](https://github.com/porteri101/genai-platform-accelerator/commit/18e20e0629f2b0b8a1a67d9e61f523b9104c9ff6))
* **cdk:** use addResourceDependency for the incident switches deployment ([#337](https://github.com/porteri101/genai-platform-accelerator/issues/337)) ([c66ea1e](https://github.com/porteri101/genai-platform-accelerator/commit/c66ea1e4d0bf536139ca37f6898fa55821a80c49))
* **console:** say document search is always included, above the tools ([#330](https://github.com/porteri101/genai-platform-accelerator/issues/330)) ([3b886cd](https://github.com/porteri101/genai-platform-accelerator/commit/3b886cd949d7dfedb3358505b856ba1616a7a47f))
* **examples:** fix the example MCP server's type errors ([#323](https://github.com/porteri101/genai-platform-accelerator/issues/323)) ([465d9b8](https://github.com/porteri101/genai-platform-accelerator/commit/465d9b890e506575696fbbf095edea03eb9a3b66))
* **examples:** stop the airline guardrail blocking booking confirmations ([#359](https://github.com/porteri101/genai-platform-accelerator/issues/359)) ([a443f72](https://github.com/porteri101/genai-platform-accelerator/commit/a443f723a205ea020104ddf2571fac4fa7b60e65))
* **examples:** stop the airline guardrail blocking booking references ([#361](https://github.com/porteri101/genai-platform-accelerator/issues/361)) ([24230b0](https://github.com/porteri101/genai-platform-accelerator/commit/24230b015624d6ce572db4039667faf460f1dd3a))
* **orchestration:** keep incident switches through deploys ([#311](https://github.com/porteri101/genai-platform-accelerator/issues/311)) ([7cf3634](https://github.com/porteri101/genai-platform-accelerator/commit/7cf363436e81ecdb34eb110a6070bc33c1dc8de4))
* **orchestration:** let a VPC harness pull its managed image ([#320](https://github.com/porteri101/genai-platform-accelerator/issues/320)) ([d856983](https://github.com/porteri101/genai-platform-accelerator/commit/d856983d9ab0216e32aff62a323712ecb665bb45))
* **pre-validation:** stop claiming Rekognition runs, and drop unused calls ([#354](https://github.com/porteri101/genai-platform-accelerator/issues/354)) ([88337e4](https://github.com/porteri101/genai-platform-accelerator/commit/88337e4a87d2906b39560ec41068f146cb040e0e))
* **python:** fix what mypy found and type check the Lambdas in the gate ([#322](https://github.com/porteri101/genai-platform-accelerator/issues/322)) ([2c75516](https://github.com/porteri101/genai-platform-accelerator/commit/2c7551632d9ea78991fd5e624c841029167a0e91))
* **python:** type check the Strands container and developer scripts ([#324](https://github.com/porteri101/genai-platform-accelerator/issues/324)) ([3b37cf4](https://github.com/porteri101/genai-platform-accelerator/commit/3b37cf47d64b9c8311786a898d467b8c93985c86))
* **scripts:** clean up the security groups a switch to public leaves ([#331](https://github.com/porteri101/genai-platform-accelerator/issues/331)) ([170d7f6](https://github.com/porteri101/genai-platform-accelerator/commit/170d7f67f58253dfefe4d78366c5e60d8a17d2e8))
* **tests:** clean up after the knowledge index move test ([#328](https://github.com/porteri101/genai-platform-accelerator/issues/328)) ([0bc5f04](https://github.com/porteri101/genai-platform-accelerator/commit/0bc5f04e292495bc067b19b2f3298cb6e974ad8e))

## [0.8.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.7.0...v0.8.0) (2026-11-23)


### ⚠ BREAKING CHANGES

* **orchestration:** a router ARN is no longer accepted as a use case's modelId, in allowedModelIds or as bedrockModelId. Define the router in promptRouters and choose it as prompt-router:<name>. The PromptRoutingResolved metric is replaced by PromptRouterCalls.

### Features

* **console:** add managed-agent to the console, an example and docs ([#294](https://github.com/porteri101/genai-platform-accelerator/issues/294)) ([f460470](https://github.com/porteri101/genai-platform-accelerator/commit/f460470031cce4f283ec4fa39d808eb880924ce8))
* **orchestration:** define prompt routers in config, chosen per use case ([#304](https://github.com/porteri101/genai-platform-accelerator/issues/304)) ([663bdc5](https://github.com/porteri101/genai-platform-accelerator/commit/663bdc56bee93289630dd5bcc436ecd67c0371ae))
* **runtime:** add the managed-agent runtime on AgentCore Harness ([#292](https://github.com/porteri101/genai-platform-accelerator/issues/292)) ([8c155d7](https://github.com/porteri101/genai-platform-accelerator/commit/8c155d7995e83f556aaa81757c76e880c3b010e8))


### Bug Fixes

* **console:** choose an index from a list, name the default models ([#306](https://github.com/porteri101/genai-platform-accelerator/issues/306)) ([5e81681](https://github.com/porteri101/genai-platform-accelerator/commit/5e816816f3420ee8065c1655f04f406f35c401b8))
* **console:** say what own index holds, warn about the golden dataset ([#307](https://github.com/porteri101/genai-platform-accelerator/issues/307)) ([728253d](https://github.com/porteri101/genai-platform-accelerator/commit/728253dbf7ddb8fd61db40607225900a67d6b14d))
* **console:** tag a shared index on the Documents page, plain index names ([#310](https://github.com/porteri101/genai-platform-accelerator/issues/310)) ([0fd0429](https://github.com/porteri101/genai-platform-accelerator/commit/0fd04290cf40b6640e71d4498a89c479ab52df8a))
* **knowledge:** move documents on index change, report orphaned indexes ([#305](https://github.com/porteri101/genai-platform-accelerator/issues/305)) ([792cf19](https://github.com/porteri101/genai-platform-accelerator/commit/792cf19008a6415da3f7732c45d6bf7c7d437fa0))
* **scripts:** delete CDK helper and harness log groups in teardown ([#301](https://github.com/porteri101/genai-platform-accelerator/issues/301)) ([d87619c](https://github.com/porteri101/genai-platform-accelerator/commit/d87619c10cf914dbb7f8eb5ccf44524f66e67b68))
* **tests:** upload the sample documents before the evaluation runs ([#302](https://github.com/porteri101/genai-platform-accelerator/issues/302)) ([b6f1f3a](https://github.com/porteri101/genai-platform-accelerator/commit/b6f1f3a0bc69a6ee4be136d0960f9019a53ed77f))

## [0.7.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.6.0...v0.7.0) (2026-11-19)


### ⚠ BREAKING CHANGES

* **evaluation:** goldenDatasetS3Key is removed and synth refuses a config that still sets it. Move the dataset to eval/{useCaseId}/golden-dataset.jsonl in the knowledge bucket, one per use case, and delete the setting.

### Features

* **access:** let each use case name the groups that may ask it ([#254](https://github.com/porteri101/genai-platform-accelerator/issues/254)) ([16405c4](https://github.com/porteri101/genai-platform-accelerator/commit/16405c4ed59297ef00b828968c8cb67b88a61daf))
* **console:** make use cases easier to find and edit in the admin console ([#257](https://github.com/porteri101/genai-platform-accelerator/issues/257)) ([ec9c92e](https://github.com/porteri101/genai-platform-accelerator/commit/ec9c92e7800a7d0dc112a27c640f90b9e62bac95))
* **console:** manage a use case's documents and reviewed answers ([#263](https://github.com/porteri101/genai-platform-accelerator/issues/263)) ([118ee52](https://github.com/porteri101/genai-platform-accelerator/commit/118ee5284c78b84f80c64b532ab54e80263b8a39))
* **evaluation:** count the use cases left unevaluated for want of a golden dataset ([#282](https://github.com/porteri101/genai-platform-accelerator/issues/282)) ([fd9b460](https://github.com/porteri101/genai-platform-accelerator/commit/fd9b46077ca44b7fc718bb396654ede409a557cf))
* **evaluation:** evaluate each use case through its own retrieval, prompt and model ([#280](https://github.com/porteri101/genai-platform-accelerator/issues/280)) ([3777ba0](https://github.com/porteri101/genai-platform-accelerator/commit/3777ba0bb99973f05946226c8222d459acd95609))
* **models:** allowed models, operator overrides and a standard-models choice in the console ([#271](https://github.com/porteri101/genai-platform-accelerator/issues/271)) ([ff44775](https://github.com/porteri101/genai-platform-accelerator/commit/ff44775876d1da034442fd71753950ca84865db0))
* **registry:** delete a deregistered use case and its data for good ([#275](https://github.com/porteri101/genai-platform-accelerator/issues/275)) ([4a6657e](https://github.com/porteri101/genai-platform-accelerator/commit/4a6657e42134485e1144a541c4c38dc0f7acca07))
* **registry:** manage a use case's golden dataset and start its evaluation from the console and API ([#284](https://github.com/porteri101/genai-platform-accelerator/issues/284)) ([b53fb88](https://github.com/porteri101/genai-platform-accelerator/commit/b53fb88d247237e1707745c4247ecf400a88ed97))
* **tools:** let each agent use only the tools its use case names ([#256](https://github.com/porteri101/genai-platform-accelerator/issues/256)) ([ddc3234](https://github.com/porteri101/genai-platform-accelerator/commit/ddc32343dff210ff51f0a07c32eb200e30e65012))


### Bug Fixes

* **console:** call the sign-in page the HITL and Admin Portal ([#264](https://github.com/porteri101/genai-platform-accelerator/issues/264)) ([b2d6d67](https://github.com/porteri101/genai-platform-accelerator/commit/b2d6d67f70c1a16b1d1ae95132bc6702d6920eed))
* **console:** no Other… for models when only the allowed ones can be saved ([#272](https://github.com/porteri101/genai-platform-accelerator/issues/272)) ([bca52ab](https://github.com/porteri101/genai-platform-accelerator/commit/bca52abbb3c303db1f343a6bc0a734cb4c707c43))
* **console:** re-register a deregistered use case with its settings ([#276](https://github.com/porteri101/genai-platform-accelerator/issues/276)) ([862ea1a](https://github.com/porteri101/genai-platform-accelerator/commit/862ea1a0911d5b20362a090ba42ce8d768926643))
* **console:** rename the use case editor's sections and labels, and show inherited values as they are ([#258](https://github.com/porteri101/genai-platform-accelerator/issues/258)) ([fcb8216](https://github.com/porteri101/genai-platform-accelerator/commit/fcb821655b5a30f8235612a47afddd9bdd43d2ff))
* **console:** warn when a new use case takes a deregistered one's ID ([#277](https://github.com/porteri101/genai-platform-accelerator/issues/277)) ([a3dabec](https://github.com/porteri101/genai-platform-accelerator/commit/a3dabec42c2b9f7596b82268b15b183655269b5b))
* **embeddings:** every listed embedding model works, and two models' vectors are never compared ([#274](https://github.com/porteri101/genai-platform-accelerator/issues/274)) ([6d00fc2](https://github.com/porteri101/genai-platform-accelerator/commit/6d00fc2cb20121733291f48d9b83f0eb15fcab76))
* **failover:** fail over every model, the judge's from AppConfig, for 15 minutes not a day ([#270](https://github.com/porteri101/genai-platform-accelerator/issues/270)) ([a7d6250](https://github.com/porteri101/genai-platform-accelerator/commit/a7d6250b397e8783792edd39002aa648c2a814a2))
* **foundation:** take the VPC from the configuration instead of looking it up ([#261](https://github.com/porteri101/genai-platform-accelerator/issues/261)) ([2618093](https://github.com/porteri101/genai-platform-accelerator/commit/2618093c22584508c214d2872d140c73b77bcfa1))
* **iam:** limit Bedrock permissions to the allowed models, and keep AppConfig within them ([#273](https://github.com/porteri101/genai-platform-accelerator/issues/273)) ([195ce72](https://github.com/porteri101/genai-platform-accelerator/commit/195ce72cf81d27abcd309fc190b12659a09bf446))
* **ingestion:** delete a document's chunks when the document is deleted ([#255](https://github.com/porteri101/genai-platform-accelerator/issues/255)) ([3e557d9](https://github.com/porteri101/genai-platform-accelerator/commit/3e557d9652996a7875f3bb201166667a3716ac75))
* **ingestion:** read PDFs page by page and keep short documents whole ([#265](https://github.com/porteri101/genai-platform-accelerator/issues/265)) ([e1f864c](https://github.com/porteri101/genai-platform-accelerator/commit/e1f864c38aeafbc451fbfcb09e42edab2dedc1fb))
* **ingestion:** read scanned PDFs of any length, HTML and CSV documents ([#262](https://github.com/porteri101/genai-platform-accelerator/issues/262)) ([0a5983c](https://github.com/porteri101/genai-platform-accelerator/commit/0a5983c41686c2b17b122dd15e289418ef4f22e3))
* **registry:** delete a use case's golden dataset and evaluation files with it ([#283](https://github.com/porteri101/genai-platform-accelerator/issues/283)) ([cceaffd](https://github.com/porteri101/genai-platform-accelerator/commit/cceaffda02b2529b4696fd5e7e059e61f7104702))
* **runtimes:** tell the model what the guardrail's privacy masks mean ([#260](https://github.com/porteri101/genai-platform-accelerator/issues/260)) ([540d863](https://github.com/porteri101/genai-platform-accelerator/commit/540d86327801a5385376749939ffae12e3e37228))
* **s3:** refuse plain HTTP on every bucket, and record who uploaded each document ([#286](https://github.com/porteri101/genai-platform-accelerator/issues/286)) ([92ba63c](https://github.com/porteri101/genai-platform-accelerator/commit/92ba63cb909415e47d8b332540c21b82b7d0b3fb))
* **sessions:** don't bring back a deleted conversation when a late answer arrives ([#252](https://github.com/porteri101/genai-platform-accelerator/issues/252)) ([ee16498](https://github.com/porteri101/genai-platform-accelerator/commit/ee1649805d061a394d63d94c8595f2bea3b7f94c))
* **strands:** let agents follow up from the conversation, drop unused packages, and document the standard agent ([#259](https://github.com/porteri101/genai-platform-accelerator/issues/259)) ([6630b8a](https://github.com/porteri101/genai-platform-accelerator/commit/6630b8ad056bc7daa7c7c89ec5ea6c229f8ebd41))
* **waf:** let request bodies over 8 KB through, with the API's own limits ([#285](https://github.com/porteri101/genai-platform-accelerator/issues/285)) ([2586676](https://github.com/porteri101/genai-platform-accelerator/commit/2586676d0d81c70d27dde6f867fb468d80d554ea))

## [0.6.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.5.0...v0.6.0) (2026-11-17)


### Features

* **auth:** administrator and reviewer roles, with an admin console ([#239](https://github.com/porteri101/genai-platform-accelerator/issues/239)) ([7f811e4](https://github.com/porteri101/genai-platform-accelerator/commit/7f811e4112681b937ec9f4f1427cc554e32e5465))
* **frontend:** admin console use case form with every setting, and the registry and runtime fixes it found ([#244](https://github.com/porteri101/genai-platform-accelerator/issues/244)) ([dc1b4ea](https://github.com/porteri101/genai-platform-accelerator/commit/dc1b4ea67cf76f5e4cd62e61fc41526f3d38bd04))
* **frontend:** choose guardrails, models, prompts and agent Lambdas by name, and name reviewed answers readably ([#245](https://github.com/porteri101/genai-platform-accelerator/issues/245)) ([48b8f00](https://github.com/porteri101/genai-platform-accelerator/commit/48b8f0087a58fd53d8b98a0465b73fe4ffa9b959))
* **knowledge:** make the judge check relevance, and rename rag to grounded ([#218](https://github.com/porteri101/genai-platform-accelerator/issues/218)) ([4c6405f](https://github.com/porteri101/genai-platform-accelerator/commit/4c6405fbe941a5a1fedbf0bda6e4411d62a110ff))
* **orchestration:** make the deployment's judge, review and cache switches master switches ([#221](https://github.com/porteri101/genai-platform-accelerator/issues/221)) ([3d52948](https://github.com/porteri101/genai-platform-accelerator/commit/3d52948b4ac2ca28a7bff69b61d4f8661a1f78a7))
* **pipeline:** let a CDK pipeline turn its cache off, and document the shared construct props ([#222](https://github.com/porteri101/genai-platform-accelerator/issues/222)) ([8e92af1](https://github.com/porteri101/genai-platform-accelerator/commit/8e92af1da15b0953aacad1c220230ee450abad61))
* **review:** show reviewers' decisions in the asker's conversation and the chat app ([#247](https://github.com/porteri101/genai-platform-accelerator/issues/247)) ([f983a72](https://github.com/porteri101/genai-platform-accelerator/commit/f983a72f06e71700cba789b3613e76e63f90ee16))
* **sessions:** a session per conversation, owned by its caller, with list, reopen and delete in the chat app ([#246](https://github.com/porteri101/genai-platform-accelerator/issues/246)) ([0f218d2](https://github.com/porteri101/genai-platform-accelerator/commit/0f218d2f74956f442e42d372a78c6bb296a1bea6))
* **strands:** add an example AgentCore Gateway that the system tests use ([#231](https://github.com/porteri101/genai-platform-accelerator/issues/231)) ([916d065](https://github.com/porteri101/genai-platform-accelerator/commit/916d06562c66856b230739f1b1c28930f8a1e879))
* **strands:** give agents the tools of an AgentCore Gateway ([#230](https://github.com/porteri101/genai-platform-accelerator/issues/230)) ([342f5fa](https://github.com/porteri101/genai-platform-accelerator/commit/342f5fa65765f787ae5a7f3486fb8c67bd520d6d))


### Bug Fixes

* **cache:** don't cache personalised agent answers, and audit cached answers fully ([#249](https://github.com/porteri101/genai-platform-accelerator/issues/249)) ([1ccccfb](https://github.com/porteri101/genai-platform-accelerator/commit/1ccccfb40063720cda8329110b3e5eba36706017))
* **frontend:** admin console and chat fixes from trying them on dev ([#243](https://github.com/porteri101/genai-platform-accelerator/issues/243)) ([28fe9e5](https://github.com/porteri101/genai-platform-accelerator/commit/28fe9e562efe7f64cfbfef370c499b42c934a348))
* **frontend:** show a bin icon to delete a conversation in the chat app ([#251](https://github.com/porteri101/genai-platform-accelerator/issues/251)) ([17553a4](https://github.com/porteri101/genai-platform-accelerator/commit/17553a47327b206e63dc02a034cf91614ddfc84a))
* **oidc-authorizer:** find signing keys through the issuer's discovery document ([#238](https://github.com/porteri101/genai-platform-accelerator/issues/238)) ([2c4a0b7](https://github.com/porteri101/genai-platform-accelerator/commit/2c4a0b7bf872da86902eea5e55e3c00cb6a6c9b2))
* **orchestration:** accept only lowercase letters, numbers and hyphens in a use case ID ([#229](https://github.com/porteri101/genai-platform-accelerator/issues/229)) ([c0b1e8b](https://github.com/porteri101/genai-platform-accelerator/commit/c0b1e8ba53be51b2ab8eaa520c325b634c7323b0))
* **orchestration:** let only the caller who asked poll for an async answer ([#228](https://github.com/porteri101/genai-platform-accelerator/issues/228)) ([281912b](https://github.com/porteri101/genai-platform-accelerator/commit/281912b1086050209d4ed70e68cddbf13d9b4c7a))
* **orchestration:** store every per-use-case setting the registry is given ([#225](https://github.com/porteri101/genai-platform-accelerator/issues/225)) ([fda9d87](https://github.com/porteri101/genai-platform-accelerator/commit/fda9d877bcb71fd702baa2ce241b68b00ffd168b))
* **pipeline:** run agent steps in the Strands container, and check steps at registration ([#242](https://github.com/porteri101/genai-platform-accelerator/issues/242)) ([7906fdb](https://github.com/porteri101/genai-platform-accelerator/commit/7906fdbbf24232df6bcd968a160e8c602861d9c4))
* **strands:** log the Gateway's tool names, and let its test wait for a new tool ([#240](https://github.com/porteri101/genai-platform-accelerator/issues/240)) ([335d62d](https://github.com/porteri101/genai-platform-accelerator/commit/335d62da7c05272ca354d20f5ec1104c608af1f9))
* **strands:** re-read an AgentCore Gateway's tools while agents run ([#234](https://github.com/porteri101/genai-platform-accelerator/issues/234)) ([58a5938](https://github.com/porteri101/genai-platform-accelerator/commit/58a59387ebd970b56fabfbdfd0274175e22fbf30))

## [0.5.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.4.0...v0.5.0) (2026-11-11)


### Features

* **infra:** keep the judge for document answers, and let use cases turn it off ([#215](https://github.com/porteri101/genai-platform-accelerator/issues/215)) ([da6ba98](https://github.com/porteri101/genai-platform-accelerator/commit/da6ba9803cb44336aae592a588ea09b161778f42))
* **observability:** warn before a Bedrock model in use is retired ([#208](https://github.com/porteri101/genai-platform-accelerator/issues/208)) ([845e813](https://github.com/porteri101/genai-platform-accelerator/commit/845e813e7502839ee7d8e372d82f5b35fdb878ea))
* **orchestration:** erase AgentCore Memory with a session ([#213](https://github.com/porteri101/genai-platform-accelerator/issues/213)) ([ea5f6b3](https://github.com/porteri101/genai-platform-accelerator/commit/ea5f6b3af9fbea551706528aa18c4c9a5365e17e))


### Bug Fixes

* **observability:** rename the cfo-overview dashboard to platform-health ([#212](https://github.com/porteri101/genai-platform-accelerator/issues/212)) ([cf577a1](https://github.com/porteri101/genai-platform-accelerator/commit/cf577a14da515d1937702ac0f2fb22d96a286b42))
* **orchestration:** use the built-in SDK for use case registry entries ([#204](https://github.com/porteri101/genai-platform-accelerator/issues/204)) ([3b7d480](https://github.com/porteri101/genai-platform-accelerator/commit/3b7d480d4528dceee98aee83bd341cb10118cbba))

## [0.4.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.3.0...v0.4.0) (2026-11-10)


### Features

* add system tests for human review, failures, the network mode and the example use cases ([#167](https://github.com/porteri101/genai-platform-accelerator/issues/167)) ([9b91da7](https://github.com/porteri101/genai-platform-accelerator/commit/9b91da783362f5f85932d849c01dbd9b317dcc78))
* add system tests that run against a deployed environment, and a testing guide ([#164](https://github.com/porteri101/genai-platform-accelerator/issues/164)) ([58ca21d](https://github.com/porteri101/genai-platform-accelerator/commit/58ca21d6ec5b04db8369ee918bfe7d2c22454897))
* build the Strands container image in cdk deploy ([#190](https://github.com/porteri101/genai-platform-accelerator/issues/190)) ([23e6e16](https://github.com/porteri101/genai-platform-accelerator/commit/23e6e16f079eb0a332728b57cf1ecd16628cd365))
* **foundation:** create VPC interface endpoints only when a setting uses them ([#144](https://github.com/porteri101/genai-platform-accelerator/issues/144)) ([5ce1b14](https://github.com/porteri101/genai-platform-accelerator/commit/5ce1b14327ee07d1885652851fd30b20161ebd22))
* **infra:** add agentcoreInVpc to keep the AgentCore Runtime out of the VPC ([#154](https://github.com/porteri101/genai-platform-accelerator/issues/154)) ([56948b1](https://github.com/porteri101/genai-platform-accelerator/commit/56948b19d45de74f0b79229ccc84b796d06c82eb))
* **infra:** add serviceNetwork "public" to run the Lambdas outside a VPC ([#145](https://github.com/porteri101/genai-platform-accelerator/issues/145)) ([f69e415](https://github.com/porteri101/genai-platform-accelerator/commit/f69e415de8a5cf3d555e6a59b32d6f9eb6be75dd))
* **infra:** run every Lambda and the AgentCore Runtime in the VPC with serviceNetwork "vpc" ([#149](https://github.com/porteri101/genai-platform-accelerator/issues/149)) ([612df67](https://github.com/porteri101/genai-platform-accelerator/commit/612df6745c1033356bc3e1ed724c36c8af5f600f))


### Bug Fixes

* give the AgentCore Runtime its own security group, kept when Foundation is deleted ([#176](https://github.com/porteri101/genai-platform-accelerator/issues/176)) ([a3d8660](https://github.com/porteri101/genai-platform-accelerator/commit/a3d8660aee9d7281a9d59d4997617cf8024e7e60))
* grant Textract to the ingestion Lambda, which uses it, not pre-validation ([#126](https://github.com/porteri101/genai-platform-accelerator/issues/126)) ([7124940](https://github.com/porteri101/genai-platform-accelerator/commit/7124940bbdb52eb183470a3260cc2918c285c314))
* keep cached answers in the conversation, and document token budgets ([#168](https://github.com/porteri101/genai-platform-accelerator/issues/168)) ([6eb4017](https://github.com/porteri101/genai-platform-accelerator/commit/6eb40178755dcac7458e9bbd9cf2b5614345aa4c))
* keep CloudFormation template text ASCII and finish the FR-40 docs ([#146](https://github.com/porteri101/genai-platform-accelerator/issues/146)) ([026a62a](https://github.com/porteri101/genai-platform-accelerator/commit/026a62a7f0d00e44fd4d49029b7f56c20792964f))
* let the nightly evaluation publish its scores, and test it on every deploy ([#178](https://github.com/porteri101/genai-platform-accelerator/issues/178)) ([59d729a](https://github.com/porteri101/genai-platform-accelerator/commit/59d729aba02b9a16dc0e26417cef2b26c4e1c669))
* list every use case in GET /registry, sorted by display name ([#132](https://github.com/porteri101/genai-platform-accelerator/issues/132)) ([8ab1c9e](https://github.com/porteri101/genai-platform-accelerator/commit/8ab1c9eba6f9510e3fca77982bdaed8dd87f85f7))
* make the evaluation thresholds a setting, and drop the unused evaluation Lambda ([#179](https://github.com/porteri101/genai-platform-accelerator/issues/179)) ([bd79ab3](https://github.com/porteri101/genai-platform-accelerator/commit/bd79ab320a96b15c648b5d9e5463e6baa70e37ed))
* never serve a semantic cache answer after its TTL ([#186](https://github.com/porteri101/genai-platform-accelerator/issues/186)) ([1714311](https://github.com/porteri101/genai-platform-accelerator/commit/1714311eafd2ae67f265715df1056d5858b6d268))
* **orchestration:** jitter every Step Functions retry and stop repeating tasks that may have started ([#161](https://github.com/porteri101/genai-platform-accelerator/issues/161)) ([9436f20](https://github.com/porteri101/genai-platform-accelerator/commit/9436f20346a4a2b22ccbcd14c9d2ed03a23919b1))
* **orchestration:** retry Step Functions Lambda tasks that Lambda throttles ([#159](https://github.com/porteri101/genai-platform-accelerator/issues/159)) ([ad738f9](https://github.com/porteri101/genai-platform-accelerator/commit/ad738f98ca6394d69bd6e1af3a426075a1260b1b))
* refuse quoted true/false settings, check the Strands image before the Runtime, and skip a doomed teardown retry ([#156](https://github.com/porteri101/genai-platform-accelerator/issues/156)) ([b0db058](https://github.com/porteri101/genai-platform-accelerator/commit/b0db058b0300278abeabd163ef59f2ade3ea120a))
* **scripts:** let the teardown finish when AWS still holds the security group, and add a runbook ([#153](https://github.com/porteri101/genai-platform-accelerator/issues/153)) ([04af836](https://github.com/porteri101/genai-platform-accelerator/commit/04af836143391f383a58f762734c2b2c02dea631))
* **shared:** retry runtime invokes that Lambda or AgentCore throttles ([#158](https://github.com/porteri101/genai-platform-accelerator/issues/158)) ([b256f14](https://github.com/porteri101/genai-platform-accelerator/commit/b256f145baa782dfc93a7b75291cdea8e5e070b7))
* **simple-rag:** let a pipeline step with no documents work from the earlier steps ([#157](https://github.com/porteri101/genai-platform-accelerator/issues/157)) ([8fc3dde](https://github.com/porteri101/genai-platform-accelerator/commit/8fc3ddeee351d9b2abb3d77e1e78067cdb7213f5))

## [0.3.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.2.0...v0.3.0) (2026-11-06)


### Features

* add appName to name the deployment, replacing appConfigApplicationName ([#108](https://github.com/porteri101/genai-platform-accelerator/issues/108)) ([9579147](https://github.com/porteri101/genai-platform-accelerator/commit/9579147b83550f9d1435b4593520c5dcb5756603))
* let the daily token budgets be raised in AppConfig and use one Project tag ([#105](https://github.com/porteri101/genai-platform-accelerator/issues/105)) ([3192750](https://github.com/porteri101/genai-platform-accelerator/commit/3192750c625e56233cd07ee221b3d1eef367b205))
* make the AppConfig application name configurable ([#104](https://github.com/porteri101/genai-platform-accelerator/issues/104)) ([6664e98](https://github.com/porteri101/genai-platform-accelerator/commit/6664e98e4c3c29040baa93708e1d433ff06f3ddf))
* name every resource after appName ([#111](https://github.com/porteri101/genai-platform-accelerator/issues/111)) ([ba7f0af](https://github.com/porteri101/genai-platform-accelerator/commit/ba7f0aff16001bcdefc93d0af45cee1bd115d24b))
* name the stacks after appName and update the docs for the new names ([#112](https://github.com/porteri101/genai-platform-accelerator/issues/112)) ([a371ce8](https://github.com/porteri101/genai-platform-accelerator/commit/a371ce82e3e323f74686408753335fe0c2d57e92))


### Bug Fixes

* delete the log groups of CDK's own Lambdas in the teardown script ([#99](https://github.com/porteri101/genai-platform-accelerator/issues/99)) ([c64067b](https://github.com/porteri101/genai-platform-accelerator/commit/c64067b083ff41c353440cd05aaeedd7c152f050))
* grant the cost-budgets table where it's used and deploy the AppConfig flags ([#102](https://github.com/porteri101/genai-platform-accelerator/issues/102)) ([e4c7cb1](https://github.com/porteri101/genai-platform-accelerator/commit/e4c7cb14a9136d24b142b320fb89c1e5e4100524))
* make the custom-metric alarms and dashboard widgets see their metrics ([#114](https://github.com/porteri101/genai-platform-accelerator/issues/114)) ([62722b9](https://github.com/porteri101/genai-platform-accelerator/commit/62722b95b8669dbc833b9e2718ca83168927e757))
* stop the circuit breaker polling AppConfig before the interval it allows ([#103](https://github.com/porteri101/genai-platform-accelerator/issues/103)) ([9517bba](https://github.com/porteri101/genai-platform-accelerator/commit/9517bba5ba3cba6c7a2eb2a4c27a80e83f867108))
* treat a missing S3 Vectors index as no results when querying ([#106](https://github.com/porteri101/genai-platform-accelerator/issues/106)) ([f04646d](https://github.com/porteri101/genai-platform-accelerator/commit/f04646dc63a10cf530f6a750969a0c07cf6e08d4))

## [0.2.0](https://github.com/porteri101/genai-platform-accelerator/compare/v0.1.2...v0.2.0) (2026-11-04)


### ⚠ BREAKING CHANGES

* use cases registered with runtime "bedrock-agent" no longer run, and the registry rejects new ones. Re-register them as strands.
* WebSocket clients must sign in on connect (the token query parameter, or SigV4 in iam mode). Deployments with a private networkMode or api-key auth no longer have a WebSocket API or the WsApiUrl output.

### Features

* add a full clean-up for the smoke test ([#64](https://github.com/porteri101/genai-platform-accelerator/issues/64)) ([655edce](https://github.com/porteri101/genai-platform-accelerator/commit/655edcea653c9e0d7b75331aa157cc091fa60826))
* add a script that tears a deployment down completely ([#45](https://github.com/porteri101/genai-platform-accelerator/issues/45)) ([a4bfe03](https://github.com/porteri101/genai-platform-accelerator/commit/a4bfe0376dff932e4978d628c6c9cca95ac8badb))
* add agentcoreTracingEnabled and turn agentcore tracing off by default ([#24](https://github.com/porteri101/genai-platform-accelerator/issues/24)) ([9a368e8](https://github.com/porteri101/genai-platform-accelerator/commit/9a368e8331651727d11e96a06a99c37b396e57ab))
* add an end-to-end smoke test guide and a test-user login script ([#42](https://github.com/porteri101/genai-platform-accelerator/issues/42)) ([00d832c](https://github.com/porteri101/genai-platform-accelerator/commit/00d832c7a88a2c5a039789c29e87e2bbc927a6ef))
* add retainLogsOnDelete to choose whether log groups outlive their stack ([#22](https://github.com/porteri101/genai-platform-accelerator/issues/22)) ([5590a6f](https://github.com/porteri101/genai-platform-accelerator/commit/5590a6f254c570bb626cda45c11aa7fde26986b7))
* create the bedrock knowledge base in the foundation stack ([#53](https://github.com/porteri101/genai-platform-accelerator/issues/53)) ([3b50ba8](https://github.com/porteri101/genai-platform-accelerator/commit/3b50ba89e121611a1b0c9fbb5db7b38219576b5d))
* let each use case choose its vector store backend ([#54](https://github.com/porteri101/genai-platform-accelerator/issues/54)) ([012296c](https://github.com/porteri101/genai-platform-accelerator/commit/012296cc01df3377454bcdcff5866fa3ac183333))
* let the example UIs sign in and show async answers ([#76](https://github.com/porteri101/genai-platform-accelerator/issues/76)) ([e57c063](https://github.com/porteri101/genai-platform-accelerator/commit/e57c0637082dadfc014d508b0ca02a9d361e034f))
* let websocket clients get their connection id, and check push in the smoke test ([#71](https://github.com/porteri101/genai-platform-accelerator/issues/71)) ([1a2e007](https://github.com/porteri101/genai-platform-accelerator/commit/1a2e007d6b5c9ff7e28d4bfbb314b88db89eae29))
* make the bedrock-agent runtime legacy and its example opt-in ([#84](https://github.com/porteri101/genai-platform-accelerator/issues/84)) ([92555cb](https://github.com/porteri101/genai-platform-accelerator/commit/92555cbfe414ceba037d5448c31716405ea1e416))
* make the smoke test full clean-up one self-contained command ([#68](https://github.com/porteri101/genai-platform-accelerator/issues/68)) ([bf518bf](https://github.com/porteri101/genai-platform-accelerator/commit/bf518bf9f14ecee3dcd2e4de3e8cf9adf089da7d))
* make waf bot control optional and stop it blocking api clients ([#32](https://github.com/porteri101/genai-platform-accelerator/issues/32)) ([7872a0a](https://github.com/porteri101/genai-platform-accelerator/commit/7872a0ad3a5beb9eb1e622fdc0dfaa6610d1f563))
* remove the bedrock-agent runtime ([#96](https://github.com/porteri101/genai-platform-accelerator/issues/96)) ([1eb62a2](https://github.com/porteri101/genai-platform-accelerator/commit/1eb62a27f3845da4e3801f9d8d9c9b740e8a3805))


### Bug Fixes

* anonymise pii in user questions only, not in answers ([#43](https://github.com/porteri101/genai-platform-accelerator/issues/43)) ([27056ac](https://github.com/porteri101/genai-platform-accelerator/commit/27056ac06e4ad4b0651ee1c91b501bbff2799841))
* ask the judge whether information is missing, so "the policy doesn't say" answers aren't cached ([#92](https://github.com/porteri101/genai-platform-accelerator/issues/92)) ([31b085a](https://github.com/porteri101/genai-platform-accelerator/commit/31b085a296fc99db7d2df24bb3ba5fb0d8b6223f))
* audit escalated answers and let the clean-up remove any test use case ([#77](https://github.com/porteri101/genai-platform-accelerator/issues/77)) ([9e6d171](https://github.com/porteri101/genai-platform-accelerator/commit/9e6d171479ec1af455f1f808fdf4a7e8ccd1c03d))
* authenticate websocket connections and identify callers in every auth mode ([#70](https://github.com/porteri101/genai-platform-accelerator/issues/70)) ([c431927](https://github.com/porteri101/genai-platform-accelerator/commit/c43192726f4df99b43fc014ddbce99508445c81c))
* convert dynamodb numbers in use cases so queries don't fail with decimal errors ([#41](https://github.com/porteri101/genai-platform-accelerator/issues/41)) ([438f161](https://github.com/porteri101/genai-platform-accelerator/commit/438f161729f3e9f4b1ab8060bb37256581b95d6c))
* create s3 vectors indexes on first ingest and stop sharing the utils layer across stacks ([#34](https://github.com/porteri101/genai-platform-accelerator/issues/34)) ([6c72615](https://github.com/porteri101/genai-platform-accelerator/commit/6c72615dda40451712da3f22cd56bc42191549b8))
* delete a re-uploaded document's old s3 vectors chunks ([#55](https://github.com/porteri101/genai-platform-accelerator/issues/55)) ([6dabee4](https://github.com/porteri101/genai-platform-accelerator/commit/6dabee439c5055b45776e638b464a4915493695f))
* deliver websocket pushes and human review decisions reliably ([#72](https://github.com/porteri101/genai-platform-accelerator/issues/72)) ([f4f61f8](https://github.com/porteri101/genai-platform-accelerator/commit/f4f61f85c7d69a66a774b4c5b92d73382a664b5e))
* **deps:** upgrade cdk and clear npm audit findings ([#12](https://github.com/porteri101/genai-platform-accelerator/issues/12)) ([892f0a6](https://github.com/porteri101/genai-platform-accelerator/commit/892f0a67d95ae64c8deb9e48de078ea191b79e60))
* **deps:** upgrade powertools layer to 3.38.0 and apply in-range npm updates ([#14](https://github.com/porteri101/genai-platform-accelerator/issues/14)) ([4bcbeb5](https://github.com/porteri101/genai-platform-accelerator/commit/4bcbeb52b85cd695a816f808e2ed3db75daec934))
* don't judge, cache or remember guardrail refusals ([#51](https://github.com/porteri101/genai-platform-accelerator/issues/51)) ([f9f74f7](https://github.com/porteri101/genai-platform-accelerator/commit/f9f74f734c2bde0e9fdb911051169b9167a16b8c))
* give each use case its own knowledge index by default, and create OpenSearch indexes with a kNN mapping ([#95](https://github.com/porteri101/genai-platform-accelerator/issues/95)) ([bad25a2](https://github.com/porteri101/genai-platform-accelerator/commit/bad25a281a6185c778b103f3037ae60f8073d222))
* give strands agents their permissions and enforce the guardrail on async answers ([#86](https://github.com/porteri101/genai-platform-accelerator/issues/86)) ([835b84d](https://github.com/porteri101/genai-platform-accelerator/commit/835b84d600f5e0c9c864803aab6c2f7803585f95))
* guard only the user's question so documents aren't anonymised ([#44](https://github.com/porteri101/genai-platform-accelerator/issues/44)) ([6505428](https://github.com/porteri101/genai-platform-accelerator/commit/6505428fa1b3174a1ceb240c22707d558e18d9c3))
* keep each use case's cached answers to itself, and don't cache answers that don't answer ([#91](https://github.com/porteri101/genai-platform-accelerator/issues/91)) ([8e46440](https://github.com/porteri101/genai-platform-accelerator/commit/8e46440c6150a23892271041b26a1b518779b344))
* leave tests and python caches out of lambda packages ([#50](https://github.com/porteri101/genai-platform-accelerator/issues/50)) ([6ce6c5a](https://github.com/porteri101/genai-platform-accelerator/commit/6ce6c5aa84aa58698c084c55e7aa5116b095d890))
* leave the knowledge base's index to the foundation stack in teardown ([#65](https://github.com/porteri101/genai-platform-accelerator/issues/65)) ([8dd5f25](https://github.com/porteri101/genai-platform-accelerator/commit/8dd5f2525ef4cbb80193e13e74e0774ff5e07888))
* let bedrock callers apply the guardrail and the router use agentcore memory ([#35](https://github.com/porteri101/genai-platform-accelerator/issues/35)) ([0be51a5](https://github.com/porteri101/genai-platform-accelerator/commit/0be51a581165043bb24be1eace95eeb8f34705c4))
* let post /registry re-register a deregistered use case ([#62](https://github.com/porteri101/genai-platform-accelerator/issues/62)) ([982263b](https://github.com/porteri101/genai-platform-accelerator/commit/982263bb4043327642cecfe3073c5cca89f14074))
* let reviewers approve a draft as it is ([#82](https://github.com/porteri101/genai-platform-accelerator/issues/82)) ([d496d50](https://github.com/porteri101/genai-platform-accelerator/commit/d496d5063476690a16a21dd9b10b46d0e858ac6a))
* let reviewers approve, and put a review back to pending if a decision fails ([#39](https://github.com/porteri101/genai-platform-accelerator/issues/39)) ([fe47d26](https://github.com/porteri101/genai-platform-accelerator/commit/fe47d26b1f1ea080d3eec27c4371c71d08c27217))
* make the bedrock knowledge base backend work per use case ([#52](https://github.com/porteri101/genai-platform-accelerator/issues/52)) ([b68aac7](https://github.com/porteri101/genai-platform-accelerator/commit/b68aac735e4a5bf4087309511d5c43c6b97633a1))
* make the regional-waf api reachable by dropping its vpc-only policy ([#31](https://github.com/porteri101/genai-platform-accelerator/issues/31)) ([499c4a1](https://github.com/porteri101/genai-platform-accelerator/commit/499c4a181ad8f7dd50bf9473b44a971839d5b20c))
* make the s3 vectors fallback delete find a document's chunks ([#58](https://github.com/porteri101/genai-platform-accelerator/issues/58)) ([ad60014](https://github.com/porteri101/genai-platform-accelerator/commit/ad600141f99bb84c5294dce9e475e59a419f8400))
* make the strands and pipeline runtimes work in aws ([#85](https://github.com/porteri101/genai-platform-accelerator/issues/85)) ([1579930](https://github.com/porteri101/genai-platform-accelerator/commit/15799307ca908eee5c1bbf79ae1d81fce37dba86))
* **orchestration:** stop bundling container dependencies into the strands lambda ([#21](https://github.com/porteri101/genai-platform-accelerator/issues/21)) ([e467695](https://github.com/porteri101/genai-platform-accelerator/commit/e467695828448859dc8bb7917a557a3f54da3995))
* parse model json replies that come wrapped in a markdown fence ([#37](https://github.com/porteri101/genai-platform-accelerator/issues/37)) ([27f86ae](https://github.com/porteri101/genai-platform-accelerator/commit/27f86aece93526776c0ec553a4e55029bab02af2))
* remove use cases from the registry when their stack is deleted, and document the usecases stack ([#90](https://github.com/porteri101/genai-platform-accelerator/issues/90)) ([c340356](https://github.com/porteri101/genai-platform-accelerator/commit/c3403560e1ab0d1f2d9f23cf794af738f9d524f0))
* report guardrail blocks from get /query, and smoke test the agent runtime ([#88](https://github.com/porteri101/genai-platform-accelerator/issues/88)) ([0f7f61e](https://github.com/porteri101/genai-platform-accelerator/commit/0f7f61efdf31a7c0a1ab60a6860a0b17f41f9a84))
* return dynamodb numbers as json numbers, and use printf in smoke test step 9 ([#89](https://github.com/porteri101/genai-platform-accelerator/issues/89)) ([d5683f8](https://github.com/porteri101/genai-platform-accelerator/commit/d5683f8c61d2d209bfc7c69620bb84c620699cea))
* scope judge grounding on the shared knowledge base to the use case ([#67](https://github.com/porteri101/genai-platform-accelerator/issues/67)) ([fee3c71](https://github.com/porteri101/genai-platform-accelerator/commit/fee3c71eea03fdaede79ed1cd8401d3dda189c01))
* send converse message content as text blocks ([#36](https://github.com/porteri101/genai-platform-accelerator/issues/36)) ([0ddf43f](https://github.com/porteri101/genai-platform-accelerator/commit/0ddf43f9397bea61f3c5e3dfd99514523dcecb04))
* stop anonymising addresses in questions by default ([#56](https://github.com/porteri101/genai-platform-accelerator/issues/56)) ([4a30812](https://github.com/porteri101/genai-platform-accelerator/commit/4a30812be94544d20a336365d18979d40c2c9e9d))
* stop the guardrail blocking pipeline steps, and end a pipeline on a block ([#87](https://github.com/porteri101/genai-platform-accelerator/issues/87)) ([84ed50e](https://github.com/porteri101/genai-platform-accelerator/commit/84ed50e2c6686da9d95409c859dc28ca8dcf20bf))
* subscribe hitlNotificationEmail to the expert review topic ([#30](https://github.com/porteri101/genai-platform-accelerator/issues/30)) ([d213d73](https://github.com/porteri101/genai-platform-accelerator/commit/d213d73856eed8ce3666724c8e419cb7f71cf73d))
* turn on x-ray tracing for every lambda and the rest api ([#26](https://github.com/porteri101/genai-platform-accelerator/issues/26)) ([705773f](https://github.com/porteri101/genai-platform-accelerator/commit/705773f4a73a7eaef4e26b3486e2298c2b5d31ec))
* wire bedrock knowledge base retrieval to the functions that call it ([#49](https://github.com/porteri101/genai-platform-accelerator/issues/49)) ([8d4c1aa](https://github.com/porteri101/genai-platform-accelerator/commit/8d4c1aa97bcdc3d4c2c6a2ff00671504cb7a43cd))
