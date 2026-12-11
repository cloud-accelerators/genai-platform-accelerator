# Choosing a Network Setup

Two settings decide the platform's network. `networkMode` decides how clients reach the API: from the internet behind AWS WAF, or only from inside your VPC. `serviceNetwork` decides where the platform's Lambdas run, and so how they reach AWS services: outside any VPC, or in your VPC's private subnets. This guide helps you choose both, and change `serviceNetwork` on a deployment that's running. Every field, including the VPC fields and the WAF options, is in the configuration reference: [Network mode](../configuration.md#network-mode), [Service network](../configuration.md#service-network) and [Infrastructure](../configuration.md#infrastructure).

---

## Which to choose

| Scenario | `networkMode` | `serviceNetwork` | Why |
|---|---|---|---|
| High-throughput retrieval on OpenSearch Serverless | any | `vpc` | The collection is reachable only through its VPC endpoint |
| Internal tool used only from your corporate network (VPN, Direct Connect or Transit Gateway into the VPC), with WAF handled by your network | `private` | `vpc` | The API has no internet-facing endpoint |
| Internal tool used only from your corporate network, where WAF must sit in front of the API | `private-alb-waf` | `vpc` | The internal ALB carries the WAF and Cognito sign-in |
| Staff or customer app used over the internet, where policy keeps service traffic in your VPC | `regional-waf` | `vpc` | Clients reach the API directly; the Lambdas reach AWS through your VPC endpoints and egress |
| Trying it out, a dev account, or no Landing Zone VPC | `regional-waf` | `public` | Lowest cost: no VPC endpoints or NAT, and deletions don't wait for network interfaces |

The defaults, `regional-waf` and `public`, need no VPC. What each choice costs is in [Running costs](../running-costs.md).

## Which combinations work

Four of the six combinations work:

| `networkMode` | With `serviceNetwork: "vpc"` | With `serviceNetwork: "public"` (default) |
|---|---|---|
| `private` | API reachable only from inside your VPC. Clients poll `GET /query/{requestId}` for async results. Any vector store | Refused at synth |
| `private-alb-waf` | API reachable only from inside your VPC, through an internal ALB that carries AWS WAF and Cognito sign-in. Clients poll `GET /query/{requestId}` for async results. Needs `albCertificateArn`. Any vector store. Users signed in at the ALB aren't yet identified individually | Refused at synth |
| `regional-waf` (default) | API reachable from the internet behind AWS WAF; service traffic stays in your VPC. WebSocket push. Any vector store | API reachable from the internet behind AWS WAF; no VPC needed. WebSocket push. S3 Vectors or Bedrock Knowledge Bases, not OpenSearch Serverless |

WebSocket push also needs an `authMode` other than `api-key`. Bedrock Knowledge Bases and S3 Vectors work in every combination.

---

## How clients reach the API (`networkMode`)

| `networkMode` value | API Gateway type | WAF | WebSocket API | When to use |
|---|---|---|---|---|
| `private` | PRIVATE | None: your Landing Zone's network controls protect it | No: clients poll `GET /query/{requestId}` | Fully private: reachable only through the execute-api VPC endpoint, with no WAF of its own |
| `private-alb-waf` | PRIVATE | On internal ALB | No — clients poll `GET /query/{requestId}` | Fully private + WAF required |
| `regional-waf` | REGIONAL | On the REST API stage (not the WebSocket API) | Yes, signed in like the REST API (except with `authMode: "api-key"`) | Default — lowest friction, good for dev/staging. Reachable from the internet, protected by WAF and the authorizer |

The private modes also create the execute-api VPC endpoint (~$15/month), which `regional-waf` doesn't need.

The WebSocket API (pushed async results and streamed tokens) isn't created in the private modes because API Gateway can't make a WebSocket API private and AWS WAF can't be attached to one, so it would be the deployment's one internet-facing endpoint. The design is in [ADR-008](../architecture/adr/ADR-008-network-mode.md).

In `regional-waf`, AWS WAF protects the REST API but not the WebSocket API, which is reachable from the internet. What protects it is the `$connect` sign-in (the same JWT or SigV4 signing as the REST API), the router only pushing results to the caller's own connection, and its one client route, `$default`, which only replies with the connection ID. WAF's rate-based rules don't cover connection attempts. The stack sets no throttling on the WebSocket stage, so only API Gateway's account-wide limit applies. Each connection, message and disconnection is recorded in the `/<appName>/ws-access` log group for `logRetentionDays`, with the IP address, status and connection ID but never the sign-in token.

## Where the Lambdas run (`serviceNetwork`)

| `serviceNetwork` value | Lambdas run | Needs | VPC endpoints | When to use |
|---|---|---|---|---|
| `public` | Outside any VPC | No VPC, so the three VPC fields can be left out | None | Default. Dev and other `regional-waf` deployments with no private-network requirement. No endpoint or NAT cost, and deploys and deletions don't wait for Lambda to release network interfaces |
| `vpc` | Every Lambda and the AgentCore Runtime (unless `agentcoreInVpc` is `false`), except the authorizers, in the private subnets of `vpcId`. The Lambdas share one security group; the AgentCore Runtime has its own | A VPC with private subnets and a NAT or other egress: `vpcId`, `vpcCidrBlock`, `privateSubnetIds`, `availabilityZones`, `privateSubnetRouteTableIds` | Created for the features in use, ~$15/month each (~$44/month with the other settings at their defaults) | Required by the private network modes and the `opensearch` backend, and where policy keeps service traffic inside your VPC. Set it explicitly |

With `public`, Lambda traffic to AWS services goes over the services' public endpoints instead of through your VPC. It's still TLS and IAM-signed, but if your organisation requires that traffic to stay in the VPC, keep `vpc`. Synth refuses `public` with `networkMode` `private` or `private-alb-waf`, whose API is reachable only inside a VPC, and with `vectorStoreBackend: "opensearch"`, whose collection is reachable only through its VPC endpoint. The authorizers (the WebSocket `$connect` authorizer, and the REST API's in `oidc` mode) run outside the VPC with either setting: they handle only tokens, and fetch the identity provider's signing keys from the internet ([ADR-009](../architecture/adr/ADR-009-pluggable-auth.md)). So do the small helper functions CDK adds for custom resources.

### Keeping the agent out of the VPC

`agentcoreInVpc: false` runs the AgentCore Runtime on AgentCore's public network while every Lambda stays in the VPC. Its traffic to AWS services then uses their public endpoints (TLS, IAM-signed). It applies to the whole deployment: every use case that runs on the shared AgentCore Runtime gets the same network, while Strands use cases with their own agent Lambda follow `serviceNetwork`. Turn it off when:

- AgentCore doesn't support the Availability Zone of one of your subnets, so the Orchestration deploy fails on the Runtime
- the agent's tools are on the internet, such as public MCP servers or an AgentCore Gateway (an AWS endpoint reached over the internet), so its traffic would leave through the NAT anyway.

The [managed-agent harness](../configuration.md#managed-agent-runtime) follows the same setting.

Changing it on a live deployment updates the Runtime and the harness in place. From `false` to `true`, deploy Foundation with Orchestration, since Foundation only exports the AgentCore security group once a stack uses it:

```bash
cd src/infra
npx cdk deploy ${STACK}Foundation-${ENV} ${STACK}Orchestration-${ENV} --exclusively --context env=${ENV} --require-approval never
cd ../..
```

Set the variables first, as in [Switching an existing deployment](#switching-an-existing-deployment).

---

## Switching an existing deployment

Set these once per terminal, from the repository root in the virtual environment. They give the commands below your deployment's Region and the names of its stacks and resources (`dev` is the environment; use yours):

```bash
export AWS_PAGER=""
eval "$(python src/scripts/accelerator_config.py dev --shell)"
```

**From `vpc` to `public`:** Foundation stops creating the security groups that the Knowledge, Orchestration, Observability, UseCases and ExampleTools stacks import, and CloudFormation can't remove an export while another stack uses it. Deploy those stacks on their own first (leave out the example stacks you don't have), which moves their Lambdas and the AgentCore Runtime out of the VPC, then Foundation, which deletes the Lambdas' security group and the endpoints:

```bash
cd src/infra
npx cdk deploy ${STACK}Knowledge-${ENV} ${STACK}Orchestration-${ENV} ${STACK}Observability-${ENV} ${STACK}UseCases-${ENV} ${STACK}ExampleTools-${ENV} --exclusively --context env=${ENV} --require-approval never
npx cdk deploy ${STACK}Foundation-${ENV} --context env=${ENV} --require-approval never
cd ../..
```

Foundation's update can then sit in `UPDATE_COMPLETE_CLEANUP_IN_PROGRESS` for up to about an hour, with `resource sg-… has a dependent object` in its events: CloudFormation can't delete the Lambdas' security group while AWS still holds Lambda's network interfaces in it. The deployment already works on `"public"` meanwhile. If AWS hasn't deleted them by then, CloudFormation gives up, the stack still ends `UPDATE_COMPLETE`, and the group is left behind. Foundation also keeps the AgentCore Runtime's security group on purpose, because AgentCore can hold its interfaces for up to 8 hours. So once Foundation's update has finished, run the network clean-up, which deletes detached Lambda interfaces and then each group nothing holds:

The first command lists what was left behind; the second deletes it:

```bash
python src/scripts/clean_up_network.py ${ENV}
python src/scripts/clean_up_network.py ${ENV} --delete
```

Run it again later for the AgentCore Runtime's group. Don't skip it: until the Lambdas' group is gone, switching back to `vpc` fails, because the group's name is taken. The network system tests flag both groups. [Teardown and Network Clean-up Failures](../runbooks/teardown-failures.md) says how to check what holds a group.

**From `public` to `vpc`:** set the VPC fields and deploy the stacks as usual ([updating a deployment](deployment.md#updating-a-deployment)). Foundation deploys first and creates what the other stacks need.

---

**Next:** set the fields in `env.<env>.json` ([configuration reference](../configuration.md#infrastructure)) and deploy ([deployment guide](deployment.md)). The network [system tests](testing.md#system-tests) check the deployment matches its settings.
