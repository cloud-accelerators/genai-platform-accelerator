# Runbook: Teardown and Network Clean-up Failures

## What this is

What to do when removing a deployment, or switching it from `serviceNetwork: "vpc"` to `"public"`, stalls or fails. Almost every case has the same cause: with `"vpc"`, AWS creates network interfaces in your subnets for the Lambdas and the AgentCore Runtime, all in the deployment's Lambda security group. When those go, AWS removes the interfaces in the background, and CloudFormation can't delete the security group until they're gone. The other cause is workflows that are still running.

Commands use `eu-west-2`, the default `appName` (`genai-accelerator`) and the `dev` environment; substitute yours. Set `export AWS_PAGER=""` first.

---

## What the teardown script handles itself

`src/scripts/teardown_environment.py` ([Removing a deployment](../guides/deployment.md#removing-a-deployment)) deals with these cases, so a stalled teardown usually needs nothing more than time and a second run:

- It **stops running Step Functions executions** first, such as answers waiting for human review, so the state machines delete promptly.
- It **deletes detached Lambda network interfaces** in the security group when the group's deletion fails, and retries.
- If **AgentCore Runtime still holds interfaces** in the group, it finishes deleting the Foundation stack without the group, removes everything else, and ends by saying the group was left behind and why.
- If an **earlier run already failed** on the group and AgentCore still holds it, it skips straight to deleting the stack without it.
- On a **later run**, it deletes a left-behind group once nothing holds it.

---

## Symptoms

| Symptom | Cause | Fix |
|---|---|---|
| Orchestration stays `DELETE_IN_PROGRESS` for a long time, with the last events on `HitlStateMachine` or `AgentExecutionStateMachine` | The state machine has running executions, for example an answer waiting up to 24 hours for a reviewer. Step Functions doesn't finish deleting it until they end | [Stop the running executions](#stop-running-executions) |
| Foundation stays `DELETE_IN_PROGRESS` or `UPDATE_COMPLETE_CLEANUP_IN_PROGRESS`, and its events show `resource sg-… has a dependent object` on `LambdaSecurityGroup` | Network interfaces still use the security group. CloudFormation retries about every 20 minutes | [Find what holds the security group](#step-1--find-what-holds-the-security-group) |
| Foundation is `DELETE_FAILED`, failing only on `LambdaSecurityGroup` | As above, after CloudFormation stopped retrying | [Delete the stack without the group](#a-teardown) |
| A deploy with `serviceNetwork: "vpc"` fails because the security group `genai-accelerator-lambda-sg` already exists | An earlier teardown left the group behind | [Delete the left-behind group](#a-left-behind-security-group) once nothing holds it, or deploy with `"public"` meanwhile |

---

## Step 1 — Find what holds the security group

```bash
SG=$(aws ec2 describe-security-groups --region eu-west-2 \
  --filters Name=group-name,Values=genai-accelerator-lambda-sg --query 'SecurityGroups[0].GroupId' --output text)
aws ec2 describe-network-interfaces --region eu-west-2 --filters Name=group-id,Values=${SG} \
  --query 'NetworkInterfaces[].[NetworkInterfaceId,Status,InterfaceType,Description]' --output text
```

| What you see | What it is | What to do |
|---|---|---|
| `available`, described as `AWS Lambda VPC ENI-…` | A Lambda interface that Lambda has detached but not yet deleted | Delete it: `aws ec2 delete-network-interface --region eu-west-2 --network-interface-id ENI_ID` |
| `in-use`, described as `AWS Lambda VPC ENI-…` | Lambda is still releasing it. Lambda shares one set of interfaces between all functions with the same subnets and security group, so the name may be a different function's | Wait. It becomes `available` once every VPC function using it is gone, usually within 40 minutes |
| `in-use`, type `agentic_ai` | An AgentCore Runtime interface. AgentCore can keep it for **up to 8 hours** after the runtime is deleted | Wait. You can't detach or delete it yourself |
| Described as `VPC Endpoint Interface …` | A VPC endpoint's interface | Nothing to do: it goes with its endpoint, in the same stack |

---

## Step 2 — Fix it

### A switch from `vpc` to `public`

Follow [Switching an existing deployment](../configuration.md#switching-an-existing-deployment). Foundation's update only cleans up the old resources, so the deployment already works on `"public"` while it waits. Delete any detached Lambda interfaces from Step 1, and CloudFormation's next retry deletes the group. If AgentCore holds it, the update can finish with the group still there; delete it later, as for [a left-behind security group](#a-left-behind-security-group).

### A teardown

Run the teardown script again: it skips what's already gone and handles the held group as described above.

```bash
python src/scripts/teardown_environment.py dev --delete
```

If you're deleting the stacks another way, such as `cdk destroy`, and Foundation is `DELETE_FAILED` on the group, delete the stack without it, then run the script to remove the kept buckets, tables and other resources:

```bash
aws cloudformation delete-stack --region eu-west-2 --stack-name GenaiAcceleratorFoundation-dev \
  --retain-resources LambdaSecurityGroup0BD9FC99
python src/scripts/teardown_environment.py dev --delete
```

`--retain-resources` is only accepted when the stack is `DELETE_FAILED`; while it's still `DELETE_IN_PROGRESS`, wait for that attempt to finish.

### A left-behind security group

Once Step 1 shows no interfaces, run the teardown script again, or delete the group directly:

```bash
aws ec2 delete-security-group --region eu-west-2 --group-id ${SG}
```

Until then, a deploy with `serviceNetwork: "vpc"` and the same `appName` fails because the group's name is taken. A deploy with `"public"` doesn't create the group, so it isn't affected.

### Stop running executions

```bash
for SM in genai-accelerator-hitl-workflow genai-accelerator-agent-execution; do
  ARN=$(aws stepfunctions list-state-machines --region eu-west-2 --query "stateMachines[?name=='${SM}'].stateMachineArn" --output text)
  for EX in $(aws stepfunctions list-executions --region eu-west-2 --state-machine-arn ${ARN} --status-filter RUNNING --query 'executions[].executionArn' --output text); do
    aws stepfunctions stop-execution --region eu-west-2 --execution-arn ${EX} --cause "Teardown"
  done
done
```

A stopped review workflow is lost, so on a deployment with real users, resolve pending reviews first ([HITL Queue Management](hitl-queue-management.md)).

---

## Planning ahead

- **Allow up to 8 hours** after tearing down a `"vpc"` deployment before you can deploy `"vpc"` again with the same `appName`. Deploy `"public"` meanwhile, or use another `appName`. An environment you tear down often can avoid the wait with `agentcoreInVpc: false`, which keeps the agent off the VPC ([Keeping the agent out of the VPC](../configuration.md#keeping-the-agent-out-of-the-vpc)).
- **Resolve test reviews** before a teardown. The smoke test approves its own; queries you send by hand can leave reviews waiting.
- Dev and sandbox deployments on `"public"` have no network interfaces, so none of this applies to them.
