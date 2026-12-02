"""Unit tests for the caller assertion (ADR-025): signing it for an agent run, and verified_caller() in a tool."""

import base64
import json
import os
import secrets
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import fake_kms  # noqa: E402


@pytest.fixture
def kms(monkeypatch):
    return fake_kms.install(monkeypatch)


@pytest.fixture
def utils(kms):
    import utils as module
    return module


def _request(**overrides):
    event = {
        "requestId":     "req-0001",
        "userId":        "user-sam",
        "callerGroups":  ["staff", "admins", "finance", "football-club"],
        "useCaseId":     "airline",
        "useCaseConfig": {"allowedGroups": ["staff", "contractors"]},
    }
    event.update(overrides)
    return event


def _context(baggage=None, encoding="nested"):
    """A Lambda context as a Gateway target gets it, with the baggage header if any."""
    headers = {} if baggage is None else {"baggage": baggage}
    if encoding == "string":
        headers = json.dumps(headers)
    custom = {"bedrockAgentCoreToolName": "staff-records___get_my_staff_number",
              "bedrockAgentCorePropagatedHeaders": headers}
    return SimpleNamespace(client_context=SimpleNamespace(custom=custom))


def _claims(assertion):
    payload = assertion.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def _resigned(utils, kms, claims):
    """An assertion with these claims, properly signed by the platform's key."""
    header = utils._b64url(json.dumps({"alg": "ES256", "typ": "JWT"}).encode())
    payload = utils._b64url(json.dumps(claims).encode())
    der = kms.sign(KeyId=fake_kms.KEY_ALIAS, Message=f"{header}.{payload}".encode(),
                   MessageType="RAW", SigningAlgorithm="ECDSA_SHA_256")["Signature"]
    return f"{header}.{payload}.{utils._b64url(utils._der_to_raw_signature(der))}"


class TestSigning:
    def test_it_names_the_caller_use_case_and_request(self, utils):
        claims = _claims(utils.sign_caller_assertion(_request(), 300))
        assert claims["iss"] == "accelerator" and claims["aud"] == "accelerator-tools"
        assert (claims["sub"], claims["useCaseId"], claims["jti"]) == ("user-sam", "airline", "req-0001")
        assert claims["exp"] - claims["iat"] == 300

    def test_it_keeps_only_the_groups_that_matter_here(self, utils):
        # The use case's allowedGroups and the platform roles' groups; not the football club
        assert _claims(utils.sign_caller_assertion(_request(), 300))["groups"] == ["admins", "staff"]

    def test_an_open_use_case_keeps_only_the_role_groups(self, utils):
        request = _request(useCaseConfig={"allowedGroups": ["*"]})
        assert _claims(utils.sign_caller_assertion(request, 300))["groups"] == ["admins"]

    def test_too_many_groups_to_fit_a_header_are_left_out(self, utils):
        many = [f"group-{i:04d}-{'x' * 30}" for i in range(200)]
        request = _request(callerGroups=many, useCaseConfig={"allowedGroups": many})
        assertion = utils.sign_caller_assertion(request, 300)
        claims = _claims(assertion)
        assert claims["groups"] == [] and claims["groupsLeftOut"] is True
        assert len(utils.caller_baggage(assertion)) <= 3500
        assert utils.verified_caller(_context(utils.caller_baggage(assertion)))["callerId"] == "user-sam"

    def test_a_run_goes_ahead_without_one_when_kms_cant_sign(self, utils, kms):
        kms.fail_signing = True
        with patch.object(utils, "count_platform_wide") as count:
            assert "callerAssertion" not in utils.with_caller_assertion(_request(callerAssertion="stale"), 300)
        # Counted where its alarm looks
        count.assert_called_once_with("CallerAssertionNotSigned")


class TestVerifiedCaller:
    def test_a_signed_assertion_in_the_baggage_names_the_caller(self, utils):
        baggage = utils.caller_baggage(utils.sign_caller_assertion(_request(), 300))
        assert utils.verified_caller(_context(baggage)) == {
            "callerId": "user-sam", "groups": ["admins", "staff"], "useCaseId": "airline", "requestId": "req-0001"}

    def test_it_finds_its_entry_among_the_harness_s_own(self, utils):
        entry = utils.caller_baggage(utils.sign_caller_assertion(_request(), 300))
        baggage = f"aws.session.id=abc;p=1, {entry} , other=value"
        assert utils.verified_caller(_context(baggage))["callerId"] == "user-sam"

    def test_it_reads_the_json_string_encoding_too(self, utils):
        baggage = utils.caller_baggage(utils.sign_caller_assertion(_request(), 300))
        assert utils.verified_caller(_context(baggage, encoding="string"))["callerId"] == "user-sam"

    @pytest.mark.parametrize("baggage", [None, "", "other=value", "x-accelerator-caller=", "x-accelerator-caller=not.a-jwt"])
    def test_no_usable_assertion_is_refused(self, utils, baggage):
        assert utils.verified_caller(_context(baggage)) is None

    def test_no_client_context_is_refused(self, utils):
        assert utils.verified_caller(SimpleNamespace(client_context=None)) is None

    def test_a_changed_caller_is_refused(self, utils):
        # Someone who can call the Gateway sets their own baggage, naming another user
        header, payload, signature = utils.sign_caller_assertion(_request(), 300).split(".")
        claims = _claims(f"{header}.{payload}.x")
        forged = utils._b64url(json.dumps({**claims, "sub": "user-alex"}).encode())
        assert utils.verified_caller(_context(f"x-accelerator-caller={header}.{forged}.{signature}")) is None

    def test_an_assertion_signed_with_another_key_is_refused(self, utils, kms):
        other = fake_kms.FakeKms()
        claims = _claims(utils.sign_caller_assertion(_request(), 300))
        forged = _resigned(utils, other, claims)
        assert utils.verified_caller(_context(utils.caller_baggage(forged))) is None
        assert kms.verified == 1   # checked by KMS, not trusted

    def test_a_random_signature_is_refused(self, utils):
        header, payload, _ = utils.sign_caller_assertion(_request(), 300).split(".")
        fake = utils._b64url(secrets.token_bytes(64))
        assert utils.verified_caller(_context(f"x-accelerator-caller={header}.{payload}.{fake}")) is None

    def test_an_expired_assertion_is_refused(self, utils, kms, monkeypatch):
        claims = _claims(utils.sign_caller_assertion(_request(), 300))
        expired = _resigned(utils, kms, {**claims, "exp": claims["iat"] - 120})
        assert utils.verified_caller(_context(utils.caller_baggage(expired))) is None

    @pytest.mark.parametrize("change", [{"iss": "someone-else"}, {"aud": "accelerator"}, {"sub": ""}])
    def test_the_wrong_issuer_audience_or_no_caller_is_refused(self, utils, kms, change):
        claims = _claims(utils.sign_caller_assertion(_request(), 300))
        assertion = _resigned(utils, kms, {**claims, **change})
        assert utils.verified_caller(_context(utils.caller_baggage(assertion))) is None

    def test_another_algorithm_is_refused(self, utils, kms):
        assertion = utils.sign_caller_assertion(_request(), 300)
        _, payload, signature = assertion.split(".")
        none_header = utils._b64url(json.dumps({"alg": "none"}).encode())
        assert utils.verified_caller(_context(f"x-accelerator-caller={none_header}.{payload}.{signature}")) is None

    def test_a_tool_can_refuse_other_use_cases(self, utils):
        baggage = utils.caller_baggage(utils.sign_caller_assertion(_request(), 300))
        assert utils.verified_caller(_context(baggage), use_case_ids={"airline"})["callerId"] == "user-sam"
        assert utils.verified_caller(_context(baggage), use_case_ids={"hr-assistant"}) is None


class TestSignatureEncoding:
    def test_der_and_jws_forms_round_trip(self, utils):
        for _ in range(500):
            raw = secrets.token_bytes(64)
            assert utils._der_to_raw_signature(utils._raw_to_der_signature(raw)) == raw

    def test_small_values_round_trip(self, utils):
        raw = bytes(31) + b"\x01" + bytes(31) + b"\x80"
        assert utils._der_to_raw_signature(utils._raw_to_der_signature(raw)) == raw
