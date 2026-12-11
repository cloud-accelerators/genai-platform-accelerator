"""Tests for get_test_token.py: renewing a test user's ID token before it expires."""

import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from get_test_token import SignedInUser, TokenRenewalError, expires_at  # noqa: E402

NOW = 1_800_000_000.0
HOUR = 3600


def _token(name: str, exp: float) -> str:
    """A JWT-shaped token whose payload has only `exp` and a name to tell tokens apart."""
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp, "name": name}).encode()).decode().rstrip("=")
    return f"header.{payload}.signature"


class Clock:
    def __init__(self, now: float = NOW):
        self.now = now

    def __call__(self) -> float:
        return self.now


class Cognito:
    """Plays sign-in and refresh, recording calls; each can be made to fail."""

    def __init__(self, clock: Clock):
        self.clock, self.sign_ins, self.refreshes = clock, 0, []
        self.sign_in_fails = self.refresh_fails = False

    def sign_in(self) -> dict:
        if self.sign_in_fails:
            raise RuntimeError("NotAuthorizedException: Incorrect username or password")
        self.sign_ins += 1
        return {"IdToken": _token(f"signed-in-{self.sign_ins}", self.clock.now + HOUR),
                "RefreshToken": f"refresh-{self.sign_ins}"}

    def refresh(self, refresh_token: str) -> dict:
        if self.refresh_fails:
            raise RuntimeError("NotAuthorizedException: Refresh Token has expired")
        self.refreshes.append(refresh_token)
        # A refresh returns a new ID token but no new refresh token
        return {"IdToken": _token(f"refreshed-{len(self.refreshes)}", self.clock.now + HOUR)}


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def cognito(clock):
    return Cognito(clock)


def _user(cognito, clock):
    return SignedInUser(cognito.sign_in, cognito.refresh, margin=300, clock=clock)


def test_expires_at_reads_the_exp_claim():
    assert expires_at(_token("t", NOW + 42)) == NOW + 42


def test_a_token_with_time_left_is_kept(cognito, clock):
    user = _user(cognito, clock)
    first = user.id_token()
    clock.now += HOUR - 301
    assert user.id_token() == first
    assert cognito.sign_ins == 1 and cognito.refreshes == [] and user.renewals == 0


def test_a_token_near_expiry_is_renewed_with_the_refresh_token(cognito, clock):
    user = _user(cognito, clock)
    first = user.id_token()
    clock.now += HOUR - 299
    renewed = user.id_token()
    assert renewed != first and expires_at(renewed) == clock.now + HOUR
    assert cognito.refreshes == ["refresh-1"] and cognito.sign_ins == 1 and user.renewals == 1


def test_the_refresh_token_is_kept_for_later_renewals(cognito, clock):
    # A refresh returns no refresh token, so the first one is used again
    user = _user(cognito, clock)
    for _ in range(3):
        clock.now += HOUR
        user.id_token()
    assert cognito.refreshes == ["refresh-1"] * 3


def test_a_failed_refresh_signs_in_again(cognito, clock):
    user = _user(cognito, clock)
    cognito.refresh_fails = True
    clock.now += HOUR
    assert json.loads(base64.urlsafe_b64decode(user.id_token().split(".")[1] + "=="))["name"] == "signed-in-2"
    assert cognito.sign_ins == 2


def test_renewal_that_fails_both_ways_says_why(cognito, clock):
    user = _user(cognito, clock)
    cognito.refresh_fails = cognito.sign_in_fails = True
    clock.now += HOUR
    with pytest.raises(TokenRenewalError, match="Refresh Token has expired.*Incorrect username or password"):
        user.id_token()


def test_renew_gets_a_new_token_at_once(cognito, clock):
    user = _user(cognito, clock)
    first = user.id_token()
    user.renew()
    assert user.id_token() != first and user.renewals == 1
