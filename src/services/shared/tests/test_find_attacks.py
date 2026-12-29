"""Unit tests for find_attacks in shared utils: checking untrusted text for prompt attacks."""

import pytest

INTERVENED = {"action": "GUARDRAIL_INTERVENED",
              "assessments": [{"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "confidence": "LOW"}]}}]}


class FakeGuardrail:
    """Records each piece of text it's given; finds an attack in any that holds ATTACK."""

    def __init__(self, reply: dict | Exception = INTERVENED) -> None:
        self.calls: list[dict] = []
        self.reply = reply

    def apply_guardrail(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        if "ATTACK" not in kwargs["content"][0]["text"]["text"]:
            return {"action": "NONE", "assessments": []}
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    @property
    def pieces(self) -> list[str]:
        return [c["content"][0]["text"]["text"] for c in self.calls]


def test_each_text_gets_its_own_result():
    from utils import find_attacks
    client = FakeGuardrail()
    assert find_attacks(client, "gr-1", ["Leave is 25 days", "ATTACK", "Bikes cost 45 pounds"]) == [None, "LOW", None]
    # The prompt-attack filter checks only what's marked as user input
    assert {(c["guardrailIdentifier"], c["guardrailVersion"], c["source"]) for c in client.calls} == {
        ("gr-1", "DRAFT", "INPUT")}


def test_long_text_is_checked_in_pieces_of_a_text_unit_each_in_its_own_call():
    from utils import find_attacks
    client = FakeGuardrail()
    text = "".join(f"{n:05d}" for n in range(700))   # 3,500 characters, all different
    assert find_attacks(client, "gr-1", [text]) == [None]
    pieces = sorted(client.pieces)
    assert [len(p) for p in pieces] == [1000, 1000, 1000, 800]
    # Nothing is skipped, and each piece starts with the last 100 characters of the one before
    assert pieces[0] + "".join(p[100:] for p in pieces[1:]) == text
    assert all(b.startswith(a[-100:]) for a, b in zip(pieces, pieces[1:], strict=False))


@pytest.mark.parametrize("position", [0, 995, 1800, 2990])
def test_an_attack_anywhere_in_a_long_text_is_found(position):
    from utils import find_attacks
    text = "." * position + "ATTACK" + "." * (3000 - position)
    assert find_attacks(FakeGuardrail(), "gr-1", ["fine", text]) == [None, "LOW"]


def test_empty_text_is_not_sent():
    # The guardrail refuses it
    from utils import find_attacks
    client = FakeGuardrail()
    assert find_attacks(client, "gr-1", ["", "  \n"]) == [None, None]
    assert find_attacks(client, "gr-1", []) == []
    assert client.calls == []


def test_an_intervention_without_a_confidence_still_counts():
    from utils import find_attacks
    client = FakeGuardrail({"action": "GUARDRAIL_INTERVENED", "assessments": []})
    assert find_attacks(client, "gr-1", ["ATTACK"]) == ["UNKNOWN"]


def test_a_failed_check_is_raised_never_taken_for_safe():
    from utils import find_attacks
    with pytest.raises(RuntimeError):
        find_attacks(FakeGuardrail(RuntimeError("throttled")), "gr-1", ["fine", "ATTACK"])
