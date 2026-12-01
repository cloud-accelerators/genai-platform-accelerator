"""Tests for finding the session a memory is filed under."""

import pytest
from resource_names import memory_session

ROOT = "/accelerator/users"


@pytest.mark.parametrize("path, session", [
    ("user-1/use-cases/hr-assistant/s1/preferences/", "s1"),
    ("user-1/s1/preferences", "s1"),
    ("user-1/b/use-cases/hr-assistant/s1/preferences/", None),   # a user whose ID starts with this one's
    ("user-1/b/s1/preferences/", None),
    ("user-10/s1/preferences/", None),
])
def test_only_the_users_own_memories_have_a_session(path, session):
    assert memory_session(f"{ROOT}/{path}", "user-1") == session
