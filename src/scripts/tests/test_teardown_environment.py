"""Tests for teardown_environment.py: the stuck-resource handling, with mocked AWS clients."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest
from botocore.exceptions import ClientError, WaiterError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resource_names import ResourceNames  # noqa: E402
from teardown_environment import Teardown  # noqa: E402

CONFIG = {"appName": "gen-ai-accelerator"}
FOUNDATION = "GenAiAcceleratorFoundation-dev"
SG = "sg-0123"


def client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


def lambda_eni(eni_id: str, status: str) -> dict:
    return {"NetworkInterfaceId": eni_id, "Status": status, "InterfaceType": "lambda",
            "Description": "AWS Lambda VPC ENI-gen-ai-accelerator-pre-validation"}


def agentcore_eni(eni_id: str) -> dict:
    return {"NetworkInterfaceId": eni_id, "Status": "in-use", "InterfaceType": "agentic_ai", "Description": ""}


@pytest.fixture
def teardown() -> Teardown:
    """A Teardown with every AWS client mocked."""
    t = Teardown.__new__(Teardown)
    t.env, t.region, t.account, t.dry_run, t.config = "dev", "eu-west-2", "123456789012", False, CONFIG
    t.names = ResourceNames(CONFIG, t.account, t.region)
    t.cfn, t.ec2, t.sfn = MagicMock(), MagicMock(), MagicMock()
    t.left_behind = []
    t.status = "CREATE_COMPLETE"   # the stack's status, as describe_stacks reports it
    t.cfn.describe_stacks.side_effect = lambda **_: {"Stacks": [{"StackStatus": t.status}]}
    # The security groups Foundation manages: none, unless a test says so
    t.cfn.list_stack_resources.return_value = {"StackResourceSummaries": []}
    # The Lambdas' group exists, found by its name; no AgentCore group, found by its tag
    t.ec2.describe_security_groups.side_effect = lambda Filters: {
        "SecurityGroups": [{"GroupId": SG}] if Filters[0]["Name"] == "group-name" else []}
    return t


def failed_event(logical_id: str, reason: str = "resource sg-0123 has a dependent object") -> dict:
    return {"LogicalResourceId": logical_id, "ResourceStatus": "DELETE_FAILED", "ResourceStatusReason": reason}


def permission_conflict(logical_id: str = "ApiDocumentsGETApiPermission1234") -> dict:
    return {"LogicalResourceId": logical_id, "ResourceType": "AWS::Lambda::Permission", "ResourceStatus": "DELETE_FAILED",
            "ResourceStatusReason": "Resource handler returned message: \"The function could not be updated due to a "
                                    "concurrent update operation. (Service: Lambda, Status Code: 409)\""}


def waiter_fails_then_succeeds(teardown: Teardown, failures: int, status: str = "DELETE_FAILED") -> MagicMock:
    """Make the delete waiter fail `failures` times, leaving the stack in `status`, then succeed."""
    attempts = {"n": 0}

    def wait(**_):
        attempts["n"] += 1
        if attempts["n"] <= failures:
            teardown.status = status
            raise WaiterError("w", "failed", {})
        teardown.status = "DELETE_COMPLETE"

    waiter = MagicMock()
    waiter.wait.side_effect = wait
    teardown.cfn.get_waiter.return_value = waiter
    return waiter


class TestStopExecutions:
    def test_stops_each_running_execution(self, teardown):
        teardown.stop_executions(["arn:x:execution:sm:a", "arn:x:execution:sm:b"])
        assert teardown.sfn.stop_execution.call_count == 2

    def test_ignores_an_execution_that_already_ended(self, teardown):
        teardown.sfn.stop_execution.side_effect = client_error("ExecutionDoesNotExist")
        teardown.stop_executions(["arn:x:execution:sm:a"])   # no exception

    def test_finds_running_executions_of_the_deployments_state_machines_only(self, teardown):
        machines, executions = MagicMock(), MagicMock()
        machines.paginate.return_value = [{"stateMachines": [
            {"name": "gen-ai-accelerator-hitl-workflow", "stateMachineArn": "arn:hitl"},
            {"name": "someone-elses-workflow", "stateMachineArn": "arn:other"}]}]
        executions.paginate.return_value = [{"executions": [{"executionArn": "arn:hitl:exec1"}]}]
        teardown.sfn.get_paginator.side_effect = lambda op: machines if op == "list_state_machines" else executions
        assert teardown.running_executions() == ["arn:hitl:exec1"]
        executions.paginate.assert_called_once_with(stateMachineArn="arn:hitl", statusFilter="RUNNING")


class TestDetachedLambdaInterfaces:
    def test_deletes_only_detached_lambda_interfaces(self, teardown):
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [
            lambda_eni("eni-detached", "available"), lambda_eni("eni-attached", "in-use"), agentcore_eni("eni-ac")]}
        teardown.delete_detached_lambda_interfaces(SG)
        teardown.ec2.delete_network_interface.assert_called_once_with(NetworkInterfaceId="eni-detached")

    def test_ignores_one_lambda_deleted_first(self, teardown):
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [lambda_eni("eni-1", "available")]}
        teardown.ec2.delete_network_interface.side_effect = client_error("InvalidNetworkInterfaceID.NotFound")
        teardown.delete_detached_lambda_interfaces(SG)   # no exception

    def test_names_what_holds_the_group(self, teardown):
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [
            agentcore_eni("eni-1"), agentcore_eni("eni-2"), lambda_eni("eni-3", "in-use")]}
        assert teardown.holders(SG) == "2 AgentCore Runtime, 1 Lambda (in-use)"


class TestDeleteFoundationWithHeldSecurityGroup:
    def setup_events(self, teardown, *events):
        teardown.cfn.describe_stack_events.return_value = {"StackEvents": list(events)}

    def test_deletes_without_the_group_while_agentcore_holds_it(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        self.setup_events(teardown, failed_event("LambdaSecurityGroup0BD9FC99"))
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [agentcore_eni("eni-1")]}
        teardown.delete_stack("Foundation")
        assert teardown.cfn.delete_stack.call_args_list[-1].kwargs == {
            "StackName": FOUNDATION, "RetainResources": ["LambdaSecurityGroup0BD9FC99"]}

    def test_retries_normally_once_the_lambda_interfaces_are_cleared(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        self.setup_events(teardown, failed_event("LambdaSecurityGroup0BD9FC99"))
        teardown.ec2.describe_network_interfaces.side_effect = [
            {"NetworkInterfaces": [lambda_eni("eni-1", "available")]},   # cleared here
            {"NetworkInterfaces": []},                                    # then nothing holds the group
        ]
        teardown.delete_stack("Foundation")
        teardown.ec2.delete_network_interface.assert_called_once_with(NetworkInterfaceId="eni-1")
        assert teardown.cfn.delete_stack.call_args_list[-1].kwargs == {"StackName": FOUNDATION}

    def test_stops_on_any_other_failure(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        self.setup_events(teardown, failed_event("KnowledgeBucketD7C8B00D", "bucket not empty"))
        with pytest.raises(SystemExit, match="KnowledgeBucketD7C8B00D: bucket not empty"):
            teardown.delete_stack("Foundation")

    def test_a_held_group_in_another_stack_is_not_skipped(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        self.setup_events(teardown, failed_event("LambdaSecurityGroup0BD9FC99"))
        with pytest.raises(SystemExit):
            teardown.delete_stack("Orchestration")

    def test_stops_when_the_wait_runs_out(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1, status="DELETE_IN_PROGRESS")
        with pytest.raises(SystemExit, match="still DELETE_IN_PROGRESS"):
            teardown.delete_stack("Foundation")

    def test_goes_straight_to_leaving_the_group_when_an_earlier_run_failed_on_it(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=0)
        teardown.status = "DELETE_FAILED"
        self.setup_events(teardown, failed_event("LambdaSecurityGroup0BD9FC99"))
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [agentcore_eni("eni-1")]}
        teardown.delete_stack("Foundation")
        assert teardown.cfn.delete_stack.call_args_list == [
            call(StackName=FOUNDATION, RetainResources=["LambdaSecurityGroup0BD9FC99"])]

    def test_retries_an_earlier_failure_for_any_other_reason(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=0)
        teardown.status = "DELETE_FAILED"
        self.setup_events(teardown, failed_event("KnowledgeBucketD7C8B00D", "bucket not empty"))
        teardown.delete_stack("Foundation")
        assert teardown.cfn.delete_stack.call_args_list == [call(StackName=FOUNDATION)]

    def test_uses_the_latest_event_per_resource(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        # newest first: the bucket failed before but has since deleted
        self.setup_events(teardown,
                          failed_event("LambdaSecurityGroup0BD9FC99"),
                          {"LogicalResourceId": "KnowledgeBucketD7C8B00D", "ResourceStatus": "DELETE_COMPLETE"},
                          failed_event("KnowledgeBucketD7C8B00D", "bucket not empty"))
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [agentcore_eni("eni-1")]}
        teardown.delete_stack("Foundation")
        assert teardown.cfn.delete_stack.call_args_list[-1].kwargs["RetainResources"] == ["LambdaSecurityGroup0BD9FC99"]


class TestLambdaPermissionConflicts:
    @pytest.fixture(autouse=True)
    def no_pause(self, monkeypatch):
        monkeypatch.setattr("teardown_environment.time.sleep", lambda _: None)

    def setup_events(self, teardown, *events):
        teardown.cfn.describe_stack_events.return_value = {"StackEvents": list(events)}

    def test_deletes_the_stack_again_until_it_goes(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=2)
        self.setup_events(teardown, permission_conflict())
        teardown.delete_stack("Orchestration")
        assert teardown.cfn.delete_stack.call_count == 3

    def test_stops_after_three_retries(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=4)
        self.setup_events(teardown, permission_conflict())
        with pytest.raises(SystemExit, match="concurrent update operation"):
            teardown.delete_stack("Orchestration")
        assert teardown.cfn.delete_stack.call_count == 4

    def test_retries_when_several_permissions_conflict(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        self.setup_events(teardown, permission_conflict("PermA"), permission_conflict("PermB"))
        teardown.delete_stack("Orchestration")
        assert teardown.cfn.delete_stack.call_count == 2

    def test_does_not_retry_when_anything_else_failed_too(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        self.setup_events(teardown, permission_conflict(), failed_event("KnowledgeBucketD7C8B00D", "bucket not empty"))
        with pytest.raises(SystemExit):
            teardown.delete_stack("Orchestration")
        assert teardown.cfn.delete_stack.call_count == 1

    def test_finds_a_failure_more_than_a_page_of_events_back(self, teardown):
        # CloudFormation goes on deleting other resources after a permission fails
        waiter_fails_then_succeeds(teardown, failures=1)
        done = [{"LogicalResourceId": f"Fn{i}", "ResourceStatus": "DELETE_COMPLETE"} for i in range(100)]
        pages = [{"StackEvents": [{"LogicalResourceId": "GenAiAcceleratorOrchestration-dev",
                                   "ResourceStatus": "DELETE_FAILED"}, *done], "NextToken": "2"},
                 {"StackEvents": [permission_conflict(), {"LogicalResourceId": "GenAiAcceleratorOrchestration-dev",
                                                          "ResourceStatus": "DELETE_IN_PROGRESS"}]}]
        teardown.cfn.describe_stack_events.side_effect = lambda **kw: pages[1 if kw.get("NextToken") else 0]
        teardown.delete_stack("Orchestration")
        assert teardown.cfn.delete_stack.call_count == 2

    def test_ignores_failures_from_an_earlier_deletion(self, teardown):
        stack = "GenAiAcceleratorOrchestration-dev"
        self.setup_events(teardown, {"LogicalResourceId": stack, "ResourceStatus": "DELETE_FAILED"},
                          failed_event("ApiPermissionB", "this attempt"),
                          {"LogicalResourceId": stack, "ResourceStatus": "DELETE_IN_PROGRESS"},
                          failed_event("ApiPermissionA", "an earlier attempt"))
        assert [e["LogicalResourceId"] for e in teardown.failed_resources(stack)] == ["ApiPermissionB"]

    def test_never_takes_a_failed_deletion_for_a_deleted_stack(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        self.setup_events(teardown)   # no failed resource found
        with pytest.raises(SystemExit, match="didn't delete"):
            teardown.delete_stack("Orchestration")

    def test_does_not_retry_another_permission_failure(self, teardown):
        waiter_fails_then_succeeds(teardown, failures=1)
        other = {**permission_conflict(), "ResourceStatusReason": "AccessDenied"}
        self.setup_events(teardown, other)
        with pytest.raises(SystemExit, match="AccessDenied"):
            teardown.delete_stack("Orchestration")
        assert teardown.cfn.delete_stack.call_count == 1


class TestLeftoverSecurityGroup:
    def no_foundation(self, teardown):
        teardown.cfn.describe_stacks.side_effect = client_error("ValidationError")

    def test_deletes_it_once_nothing_holds_it(self, teardown):
        self.no_foundation(teardown)
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": []}
        teardown.delete_leftover_security_groups()
        teardown.ec2.delete_security_group.assert_called_once_with(GroupId=SG)
        assert teardown.left_behind == []

    def test_reports_it_while_agentcore_holds_it(self, teardown):
        self.no_foundation(teardown)
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [agentcore_eni("eni-1")]}
        teardown.delete_leftover_security_groups()
        teardown.ec2.delete_security_group.assert_not_called()
        assert "held by 1 AgentCore Runtime" in teardown.left_behind[0]
        assert "8 hours" in teardown.left_behind[0]

    def test_leaves_a_live_deployments_group_alone(self, teardown):
        # A deployment on "vpc": Foundation still manages the group
        teardown.status = "UPDATE_COMPLETE"
        teardown.cfn.list_stack_resources.return_value = {"StackResourceSummaries": [
            {"ResourceType": "AWS::EC2::SecurityGroup", "PhysicalResourceId": SG}]}
        teardown.delete_leftover_security_groups()
        teardown.ec2.delete_network_interface.assert_not_called()
        teardown.ec2.delete_security_group.assert_not_called()

    def test_deletes_the_group_a_switch_to_public_left_behind(self, teardown):
        # Foundation is deployed on "public", so it no longer manages the group, though
        # its clean-up couldn't delete it while Lambda's detached interfaces were there
        teardown.status = "UPDATE_COMPLETE"
        teardown.ec2.describe_network_interfaces.side_effect = [
            {"NetworkInterfaces": [lambda_eni("eni-1", "available"), lambda_eni("eni-2", "available")]},
            {"NetworkInterfaces": []}]
        teardown.delete_leftover_security_groups()
        assert teardown.ec2.delete_network_interface.call_args_list == [
            call(NetworkInterfaceId="eni-1"), call(NetworkInterfaceId="eni-2")]
        teardown.ec2.delete_security_group.assert_called_once_with(GroupId=SG)


class TestCleanUpNetwork:
    """clean_up_network.py: only the left-behind security groups, with a dry run first."""

    def test_a_dry_run_lists_the_group_and_deletes_nothing(self, teardown, capsys):
        teardown.status, teardown.dry_run = "UPDATE_COMPLETE", True
        teardown.ec2.describe_network_interfaces.return_value = {
            "NetworkInterfaces": [lambda_eni("eni-1", "available")]}
        teardown.clean_up_network()
        out = capsys.readouterr().out
        assert f"Lambdas' security group: {SG}, held by 1 Lambda (available)" in out
        assert "Dry run: nothing deleted" in out
        teardown.ec2.delete_network_interface.assert_not_called()
        teardown.ec2.delete_security_group.assert_not_called()

    def test_deletes_with_delete(self, teardown):
        teardown.status = "UPDATE_COMPLETE"
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": []}
        teardown.clean_up_network()
        teardown.ec2.delete_security_group.assert_called_once_with(GroupId=SG)

    def test_says_when_nothing_was_left_behind(self, teardown, capsys):
        teardown.status = "UPDATE_COMPLETE"
        teardown.ec2.describe_security_groups.side_effect = lambda Filters: {"SecurityGroups": []}
        teardown.clean_up_network()
        assert "no security groups left behind" in capsys.readouterr().out

    def test_waits_while_foundation_is_being_updated(self, teardown):
        teardown.status = "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS"
        with pytest.raises(SystemExit, match="wait for it to finish"):
            teardown.clean_up_network()
        teardown.ec2.delete_security_group.assert_not_called()


class TestLeftoverAgentCoreSecurityGroup:
    """The AgentCore Runtime's group, which Foundation keeps when it's deleted."""

    AGENTCORE_SG = "sg-0456"

    @pytest.fixture(autouse=True)
    def only_the_agentcore_group(self, teardown):
        teardown.cfn.describe_stacks.side_effect = client_error("ValidationError")   # Foundation is gone

        def groups(Filters):
            return {"SecurityGroups": [{"GroupId": self.AGENTCORE_SG}] if Filters[0]["Name"] == "tag:Name" else []}
        teardown.ec2.describe_security_groups.side_effect = groups

    def test_finds_it_by_its_name_tag(self, teardown):
        assert teardown.agentcore_security_groups() == [self.AGENTCORE_SG]
        teardown.ec2.describe_security_groups.assert_called_with(
            Filters=[{"Name": "tag:Name", "Values": ["gen-ai-accelerator-agentcore-sg"]}])

    def test_deletes_it_once_nothing_holds_it(self, teardown):
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": []}
        teardown.delete_leftover_security_groups()
        teardown.ec2.delete_security_group.assert_called_once_with(GroupId=self.AGENTCORE_SG)
        assert teardown.left_behind == []

    def test_reports_it_while_agentcore_holds_it_without_blocking_a_deploy(self, teardown):
        teardown.ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": [agentcore_eni("eni-1")]}
        teardown.delete_leftover_security_groups()
        teardown.ec2.delete_security_group.assert_not_called()
        assert "held by 1 AgentCore Runtime" in teardown.left_behind[0]
        assert "doesn't block a new deploy" in teardown.left_behind[0]
        assert f"delete-security-group --region eu-west-2 --group-id {self.AGENTCORE_SG}" in teardown.left_behind[0]


class TestLogGroups:
    """The log groups the teardown finds, including ones AWS and CDK name themselves."""

    LEFT_OVER = [
        "/aws/lambda/gen-ai-accelerator-runtime-router",
        "/aws/lambda/GenAiAcceleratorFoundatio-BucketNotificationsHandl-6A93xXPbpaK4",
        "/aws/lambda/GenAiAcceleratorOrchestra-AWS679f53fac002430cb0da5-DtMKs2ocdDcT",
        "/aws/lambda/GenAiAcceleratorUseCases--AWS679f53fac002430cb0da5-Cee3PDkNPsFS",
        "/aws/bedrock-agentcore/runtimes/gen_ai_accelerator_strands_agent-abc123-DEFAULT",
        "/aws/bedrock-agentcore/runtimes/harness_gen_ai_accelerator_managed_agent-T7A7ppHKHA-DEFAULT",
        "API-Gateway-Execution-Logs_of67byn863/v1",
        "GenAiAcceleratorFoundation-dev-CdkHelperLogGroup0CC90167-S9NyqlTdtWZw",
        "GenAiAcceleratorUseCases-dev-SeedDocumentsLogGroup65997703-KBBXLJLB8HZ8",
    ]
    NOT_OURS = [
        "GenAiAcceleratorFoundation-prod-CdkHelperLogGroup0CC90167-Xq2mJ8kTt1aa",
        "VpcLight-CdkHelperLogGroup0CC90167-pP3nKk9zLm2Q",
        "/aws/apigateway/welcome",
        "/aws/lambda/VpcLight-CustomVpcRestrictDefaultSGCustomResourceP-8gMjPSMbQqxH",
        "/aws/bedrock-agentcore/runtimes/harness_other_app_agent-xyz-DEFAULT",
        "API-Gateway-Execution-Logs_someoneelse/v1",
    ]

    @pytest.fixture(autouse=True)
    def account_log_groups(self, teardown):
        groups = self.LEFT_OVER + self.NOT_OURS

        def paginate(logGroupNamePrefix):
            return [{"logGroups": [{"logGroupName": g} for g in groups if g.startswith(logGroupNamePrefix)]}]
        teardown.logs = MagicMock()
        teardown.logs.get_paginator.return_value.paginate.side_effect = paginate

    def test_finds_the_deployments_log_groups_and_no_others(self, teardown):
        assert sorted(teardown.log_groups(["of67byn863"])) == sorted(self.LEFT_OVER)

    def test_finds_the_cdk_helper_lambdas_by_the_cut_stack_name(self, teardown):
        found = teardown.log_groups([])
        assert "/aws/lambda/GenAiAcceleratorFoundatio-BucketNotificationsHandl-6A93xXPbpaK4" in found
        assert "/aws/lambda/GenAiAcceleratorUseCases--AWS679f53fac002430cb0da5-Cee3PDkNPsFS" in found

    def test_finds_the_log_groups_named_after_the_stacks(self, teardown):
        # A custom resource's Lambda recreates them after the stack deletes them;
        # another environment's stacks keep theirs
        found = teardown.log_groups([])
        assert "GenAiAcceleratorFoundation-dev-CdkHelperLogGroup0CC90167-S9NyqlTdtWZw" in found
        assert "GenAiAcceleratorUseCases-dev-SeedDocumentsLogGroup65997703-KBBXLJLB8HZ8" in found
        assert not [g for g in found if "-prod-" in g or g.startswith("VpcLight")]

    def test_finds_the_managed_agent_harness_log_groups(self, teardown):
        assert ("/aws/bedrock-agentcore/runtimes/harness_gen_ai_accelerator_managed_agent-T7A7ppHKHA-DEFAULT"
                in teardown.log_groups([]))

    def test_lists_each_group_once(self, teardown):
        found = teardown.log_groups(["of67byn863"])
        assert len(found) == len(set(found))


class TestDataKey:
    """The KMS key the Foundation stack creates with kmsEncryptionKey "create"."""

    KEY = "1234abcd-12ab-34cd-56ef-1234567890ab"

    @pytest.fixture(autouse=True)
    def kms(self, teardown):
        teardown.kms = MagicMock()
        teardown.kms.describe_key.return_value = {"KeyMetadata": {"KeyId": self.KEY, "KeyState": "Enabled"}}
        teardown.kms.list_resource_tags.return_value = {
            "Tags": [{"TagKey": "accelerator:created-by", "TagValue": "gen-ai-accelerator"}]}

    def test_finds_the_key_the_stack_created(self, teardown):
        teardown.config = {**CONFIG, "kmsEncryptionKey": "create"}
        assert teardown.data_key_to_delete() == self.KEY
        teardown.kms.describe_key.assert_called_once_with(KeyId="alias/gen-ai-accelerator-data")

    @pytest.mark.parametrize("setting", [None, "aws-managed",
                                         "arn:aws:kms:eu-west-2:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"])
    def test_never_touches_a_key_it_did_not_create(self, teardown, setting):
        teardown.config = {**CONFIG, "kmsEncryptionKey": setting} if setting else CONFIG
        assert teardown.data_key_to_delete() is None
        teardown.kms.describe_key.assert_not_called()

    def test_leaves_a_key_without_the_platforms_tag(self, teardown):
        teardown.config = {**CONFIG, "kmsEncryptionKey": "create"}
        teardown.kms.list_resource_tags.return_value = {
            "Tags": [{"TagKey": "accelerator:created-by", "TagValue": "another-app"}]}
        assert teardown.data_key_to_delete() is None
        assert "not the platform's tag" in teardown.left_behind[0]

    def test_skips_a_key_already_scheduled_for_deletion(self, teardown):
        teardown.config = {**CONFIG, "kmsEncryptionKey": "create"}
        teardown.kms.describe_key.return_value = {"KeyMetadata": {"KeyId": self.KEY, "KeyState": "PendingDeletion"}}
        assert teardown.data_key_to_delete() is None

    def test_nothing_to_delete_when_the_alias_is_gone(self, teardown):
        teardown.config = {**CONFIG, "kmsEncryptionKey": "create"}
        teardown.kms.describe_key.side_effect = client_error("NotFoundException")
        assert teardown.data_key_to_delete() is None

    def test_schedules_deletion_after_30_days_and_says_how_to_cancel(self, teardown, capsys):
        from datetime import datetime
        teardown.kms.schedule_key_deletion.return_value = {"DeletionDate": datetime(2027, 1, 15)}
        teardown.delete_data_key(self.KEY)
        teardown.kms.delete_alias.assert_called_once_with(AliasName="alias/gen-ai-accelerator-data")
        teardown.kms.schedule_key_deletion.assert_called_once_with(KeyId=self.KEY, PendingWindowInDays=30)
        out = capsys.readouterr().out
        assert "15 Jan 2027" in out
        assert f"aws kms cancel-key-deletion --key-id {self.KEY}" in out
