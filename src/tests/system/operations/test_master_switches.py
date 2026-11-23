"""Switches set in AppConfig reach every request, with no deploy.

Turning human review off for the deployment is disruptive: for about a minute,
human review is off for every use case on the deployment. It runs only with
-m disruptive. A model override in the incident-switches profile names a model
nothing calls, so it runs every time. The flags are always put back, even if the
test fails; if the run is killed first, the failure message says how to put them
back by hand.
"""

import json
import time

import pytest

RESTORE_HELP = ("If human review is still off, deploy the previous version of the circuit-breakers flags "
                "in AppConfig (docs/runbooks/hitl-queue-management.md#disabling-hitl-temporarily).")


class AppConfigProfile:
    """One of the deployment's AppConfig profiles: read what's deployed, and deploy a new version."""

    def __init__(self, deployment, profile_name: str):
        self.profile_name = profile_name
        self.client = deployment.session.client("appconfig")
        self.app = self._id(self.client.list_applications()["Items"], deployment.names.prefix)
        self.env = self._id(self.client.list_environments(ApplicationId=self.app)["Items"], deployment.env)
        self.profile = self._id(self.client.list_configuration_profiles(ApplicationId=self.app)["Items"],
                                profile_name)
        self.strategy = self._id(self.client.list_deployment_strategies()["Items"],
                                 f"{deployment.names.prefix}-all-at-once")

    @staticmethod
    def _id(items: list[dict], name: str) -> str:
        found = [item["Id"] for item in items if item["Name"] == name]
        assert found, f"AppConfig has nothing named {name}"
        return found[0]

    def read(self) -> dict:
        # The environment's deployments are of every profile in it
        deployments = [d for d in self.client.list_deployments(ApplicationId=self.app, EnvironmentId=self.env)["Items"]
                       if d["ConfigurationName"] == self.profile_name]
        latest = max(deployments, key=lambda d: d["DeploymentNumber"])
        version = self.client.get_hosted_configuration_version(
            ApplicationId=self.app, ConfigurationProfileId=self.profile,
            VersionNumber=int(latest["ConfigurationVersion"]))
        return json.loads(version["Content"].read())

    def deploy(self, flags: dict) -> None:
        version = self.client.create_hosted_configuration_version(
            ApplicationId=self.app, ConfigurationProfileId=self.profile,
            Content=json.dumps(flags).encode(), ContentType="application/json")["VersionNumber"]
        number = self.client.start_deployment(
            ApplicationId=self.app, EnvironmentId=self.env, DeploymentStrategyId=self.strategy,
            ConfigurationProfileId=self.profile, ConfigurationVersion=str(version),
            Description="System test: switches")["DeploymentNumber"]
        for _ in range(60):
            state = self.client.get_deployment(ApplicationId=self.app, EnvironmentId=self.env,
                                               DeploymentNumber=number)["State"]
            if state == "COMPLETE":
                return
            assert state not in ("ROLLED_BACK", "REVERTED"), f"AppConfig deployment {number} ended {state}"
            time.sleep(2)
        pytest.fail(f"AppConfig deployment {number} didn't finish")


@pytest.mark.disruptive
def test_human_review_off_for_the_deployment_delivers_low_scored_answers(api, deployment, test_use_cases):
    # system-test-hitl turns human review on and every answer scores below its threshold of 6
    flags = AppConfigProfile(deployment, "circuit-breakers")
    original = flags.read()
    assert original.get("enableHitlEscalation", True), "human review is already off for this deployment"
    try:
        flags.deploy({**original, "enableHitlEscalation": False})
        # The circuit breaker re-reads AppConfig about every 15 seconds
        for _ in range(4):
            time.sleep(20)
            result = api.ask("system-test-hitl", "How much is the home office allowance?")
            if not result.get("escalated"):
                break
        assert not result.get("escalated"), f"still escalated with human review off for the deployment: {result}"
        assert result.get("judged") is True and result.get("judgeScore") is not None, result
    finally:
        try:
            flags.deploy(original)
        except Exception as exc:  # noqa: BLE001 — say how to recover, then fail
            pytest.fail(f"couldn't put the flags back: {exc}. {RESTORE_HELP}")


def test_a_model_override_in_the_incident_switches_reaches_the_circuit_breaker(deployment):
    # A deploy never redeploys this profile, so an override set here outlasts it
    switches = AppConfigProfile(deployment, "incident-switches")
    original = switches.read()
    unused_model = "system-test-unused-model"
    lam = deployment.session.client("lambda")

    def current_flags() -> dict:
        return json.loads(lam.invoke(FunctionName=f"{deployment.names.prefix}-circuit-breaker",
                                     Payload=b"{}")["Payload"].read())

    # A model the deployment always allows, so the override isn't dropped
    replacement = current_flags()["judgeModel"]
    try:
        switches.deploy({**original, "modelOverrides": {**original.get("modelOverrides", {}),
                                                        unused_model: replacement}})
        # The circuit breaker re-reads AppConfig about every 15 seconds
        for _ in range(6):
            time.sleep(15)
            flags = current_flags()
            if flags.get("modelOverrides", {}).get(unused_model) == replacement:
                break
        assert flags.get("modelOverrides", {}).get(unused_model) == replacement, flags
    finally:
        try:
            switches.deploy(original)
        except Exception as exc:  # noqa: BLE001 — say how to recover, then fail
            pytest.fail(f"couldn't put the incident switches back: {exc}. Deploy the previous version "
                        f"of the incident-switches profile, or remove {unused_model} from modelOverrides there.")
