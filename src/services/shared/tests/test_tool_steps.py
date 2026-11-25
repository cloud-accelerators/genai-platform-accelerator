"""Unit tests for tool_steps() and used_tools_beyond_search(), which keep tool answers out of the semantic cache."""

import pytest


@pytest.fixture(autouse=True)
def _helpers():
    # utils is importable only once the conftest has put it on the path
    global DOCUMENT_SEARCH_TOOLS, tool_steps, used_tools_beyond_search
    from utils import DOCUMENT_SEARCH_TOOLS, tool_steps, used_tools_beyond_search


def _tool_use(name, tool_input=None):
    return {"toolUse": {"toolUseId": f"id-{name}", "name": name, "input": tool_input or {}}}


class TestToolSteps:
    def test_every_tool_call_in_order(self):
        messages = [
            {"role": "user", "content": [{"text": "When is HR open?"}]},
            {"role": "assistant", "content": [{"text": "Checking."}, _tool_use("search_knowledge_base", {"query": "hr"})]},
            {"role": "user", "content": [{"toolResult": {"toolUseId": "id-search_knowledge_base", "content": []}}]},
            {"role": "assistant", "content": [_tool_use("office-hours___get_office_hours", {"office": "hr-helpdesk"})]},
            {"role": "assistant", "content": [{"text": "07:45 to 16:15."}]},
        ]
        assert tool_steps(messages) == [
            {"tool": "search_knowledge_base", "input": {"query": "hr"}},
            {"tool": "office-hours___get_office_hours", "input": {"office": "hr-helpdesk"}},
        ]

    def test_no_tool_calls(self):
        assert tool_steps([{"role": "assistant", "content": [{"text": "Hello."}]}]) == []
        assert tool_steps([]) == []

    def test_ignores_what_isnt_an_assistant_tool_call(self):
        messages = [
            {"role": "user", "content": [_tool_use("not_from_the_agent")]},
            "not a message",
            {"role": "assistant", "content": None},
            {"role": "assistant", "content": ["not a block", {"toolUse": "not a dict"}]},
        ]
        assert tool_steps(messages) == []


class TestUsedToolsBeyondSearch:
    def test_document_search_alone_doesnt_count(self):
        assert not used_tools_beyond_search([{"tool": name} for name in DOCUMENT_SEARCH_TOOLS])
        assert not used_tools_beyond_search([])

    def test_the_managed_agents_at_prefix_is_ignored(self):
        assert not used_tools_beyond_search([{"tool": "@search_documents"}])

    def test_any_other_tool_counts(self):
        assert used_tools_beyond_search([{"tool": "search_knowledge_base"}, {"tool": "expenses-rates___convert_currency"}])

    def test_steps_that_werent_reported_count(self):
        # An agent that doesn't say what it did could have used any tool
        assert used_tools_beyond_search(None)

    def test_a_step_it_cant_read_counts(self):
        assert used_tools_beyond_search(["search_knowledge_base"])
        assert used_tools_beyond_search([{"name": "search_knowledge_base"}])
