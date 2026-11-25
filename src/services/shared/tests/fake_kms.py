"""A stand-in for KMS Sign and Verify with a real P-256 key, for tests of the caller assertion (ADR-025).

It returns DER signatures, as KMS does, so tests exercise the conversion to and
from the JWS form as well as the claims. `cryptography` comes with moto in the
dev requirements; Lambdas themselves never need it.
"""

from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

KEY_ALIAS = "alias/accelerator-caller-assertion"
PREFIX = "accelerator"

# The groups the deployment gives meaning to, as the CDK passes them
ENV = {
    "CALLER_ASSERTION_KEY": KEY_ALIAS,
    "RESOURCE_PREFIX":      PREFIX,
    "ADMIN_GROUPS":         '["admins"]',
    "REVIEWER_GROUPS":      '["reviewers"]',
}


class FakeKms:
    """Signs with one key under KEY_ALIAS; `verify` refuses a mismatch as KMS does."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.signed: list[bytes] = []
        self.verified = 0
        self.fail_signing = False

    def sign(self, KeyId, Message, MessageType, SigningAlgorithm):
        assert KeyId == KEY_ALIAS and MessageType == "RAW" and SigningAlgorithm == "ECDSA_SHA_256"
        if self.fail_signing:
            raise ClientError({"Error": {"Code": "KMSInternalException", "Message": "down"}}, "Sign")
        self.signed.append(Message)
        return {"Signature": self.key.sign(Message, ec.ECDSA(hashes.SHA256()))}

    def verify(self, KeyId, Message, MessageType, Signature, SigningAlgorithm):
        assert KeyId == KEY_ALIAS and MessageType == "RAW" and SigningAlgorithm == "ECDSA_SHA_256"
        self.verified += 1
        try:
            self.key.public_key().verify(Signature, Message, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            raise ClientError({"Error": {"Code": "KMSInvalidSignatureException", "Message": "bad"}}, "Verify")
        return {"SignatureValid": True}


def install(monkeypatch) -> FakeKms:
    """Set the environment the assertion needs and put a FakeKms in utils; returns it."""
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    import utils
    fake = FakeKms()
    monkeypatch.setattr(utils, "_kms_client", fake)
    return fake

