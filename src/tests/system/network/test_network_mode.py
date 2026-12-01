"""Network: the API and its WAF match the settings (docs/configuration.md#network-mode)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from accelerator_config import is_production  # noqa: E402


def _rest_api(deployment) -> dict:
    apis = deployment.session.client("apigateway").get_rest_apis(limit=500)["items"]
    matches = [a for a in apis if a["name"] == f"{deployment.names.prefix}-api"]
    assert matches, f"no REST API named {deployment.names.prefix}-api"
    return matches[0]


def _network_mode(deployment) -> str:
    return deployment.config.get("networkMode", "regional-waf")


def test_api_type_matches_network_mode(deployment):
    types = _rest_api(deployment)["endpointConfiguration"]["types"]
    assert types == (["REGIONAL"] if _network_mode(deployment) == "regional-waf" else ["PRIVATE"])


def test_websocket_api_exists_only_where_supported(deployment):
    apis = deployment.session.client("apigatewayv2").get_apis()["Items"]
    exists = any(a["Name"] == f"{deployment.names.prefix}-ws" for a in apis)
    supported = _network_mode(deployment) == "regional-waf" and deployment.config.get("authMode", "cognito") != "api-key"
    assert exists == supported


def _waf_acl(deployment) -> dict | None:
    """The web ACL on the API, or on the ALB in front of it."""
    waf = deployment.session.client("wafv2")
    if _network_mode(deployment) == "private-alb-waf":
        albs = deployment.session.client("elbv2").describe_load_balancers(Names=[f"{deployment.names.prefix}-alb"])
        arn = albs["LoadBalancers"][0]["LoadBalancerArn"]
    else:
        region = deployment.config["region"]
        partition = deployment.session.get_partition_for_region(region)
        arn = f"arn:{partition}:apigateway:{region}::/restapis/{_rest_api(deployment)['id']}/stages/v1"
    return waf.get_web_acl_for_resource(ResourceArn=arn).get("WebACL")


def test_waf_protects_the_api(deployment):
    acl = _waf_acl(deployment)
    if _network_mode(deployment) == "private":
        assert acl is None, "networkMode private leaves WAF to the Landing Zone"
    else:
        assert acl, "no WAF web ACL on the API or its ALB"


def test_waf_has_the_threat_rule_groups_when_they_are_on(deployment):
    if _network_mode(deployment) == "private":
        pytest.skip("networkMode private leaves WAF to the Landing Zone")
    acl = _waf_acl(deployment)
    assert acl, "no WAF web ACL on the API or its ALB"
    expected = deployment.config.get("enableWafThreatRules", is_production(deployment.config))
    names = {rule["Name"] for rule in acl["Rules"]}
    for group in ("AWSManagedRulesKnownBadInputsRuleSet", "AWSManagedRulesAmazonIpReputationList"):
        assert (group in names) == expected, f"{group}: expected {expected}, the web ACL has {sorted(names)}"
