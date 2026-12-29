"""Tests for restore_items.py: what it copies, what it leaves alone and what it refuses, against tables held in memory."""

import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import restore_items  # noqa: E402
from restore_items import RestoreError, run  # noqa: E402

LIVE, COPY = "gen-ai-accelerator-conversations", "conversations-copy"
PAST, FUTURE = "1000000000", "99999999999"


def turn(session: str, index: int, text: str = "hello", ttl: str = FUTURE) -> dict:
    return {"sessionId": {"S": session}, "turnIndex": {"N": str(index)}, "text": {"S": text}, "ttl": {"N": ttl}}


class FakeDynamoDB:
    """The DynamoDB calls the script makes, on tables held in memory."""

    class exceptions:  # noqa: N801 - boto3's own name
        """The client's exception classes."""

        class ResourceNotFoundException(Exception):
            """No such table."""

    def __init__(self, live: list[dict], copy: list[dict]):
        self.tables = {LIVE: list(live), COPY: list(copy)}
        self.keys = {LIVE: ["sessionId", "turnIndex"], COPY: ["sessionId", "turnIndex"]}
        self.status = "ACTIVE"
        self.unprocessed_once = False
        self.writes: list[dict] = []
        self.appears_before_write: dict | None = None

    def _key(self, table: str, item: dict) -> list:
        return [item[n] for n in self.keys[table]]

    def describe_table(self, TableName):  # noqa: N803
        if TableName not in self.tables:
            raise self.exceptions.ResourceNotFoundException
        # Sort key first, as DynamoDB doesn't promise an order
        schema = [{"AttributeName": n, "KeyType": t}
                  for n, t in zip(self.keys[TableName], ["HASH", "RANGE"], strict=False)]
        return {"Table": {"TableStatus": self.status, "KeySchema": schema[::-1]}}

    def describe_time_to_live(self, TableName):  # noqa: N803
        return {"TimeToLiveDescription": {"TimeToLiveStatus": "ENABLED", "AttributeName": "ttl"}}

    def get_paginator(self, operation):
        client = self

        class Paginator:
            """One item a page, so paging is exercised."""

            def paginate(self, TableName, **kwargs):  # noqa: N803
                items = client.tables[TableName]
                if operation == "query":
                    name = kwargs["ExpressionAttributeNames"]["#k"]
                    items = [i for i in items if i[name] == kwargs["ExpressionAttributeValues"][":k"]]
                return iter([{"Items": [i]} for i in items])

        return Paginator()

    def batch_get_item(self, RequestItems):  # noqa: N803
        if self.unprocessed_once:
            self.unprocessed_once = False
            return {"Responses": {}, "UnprocessedKeys": RequestItems}
        [(table, request)] = RequestItems.items()
        wanted = [self._key(table, k) for k in request["Keys"]]
        return {"Responses": {table: [i for i in self.tables[table] if self._key(table, i) in wanted]}}

    def put_item(self, TableName, Item, ConditionExpression=None, **_):  # noqa: N803
        if self.appears_before_write:
            self.tables[TableName].append(self.appears_before_write)
            self.appears_before_write = None
        others = [i for i in self.tables[TableName] if self._key(TableName, i) != self._key(TableName, Item)]
        if ConditionExpression and len(others) != len(self.tables[TableName]):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.tables[TableName] = [*others, Item]
        self.writes.append(Item)


def test_a_dry_run_lists_keys_and_copies_nothing(capsys):
    client = FakeDynamoDB([], [turn("s1", 0, "my private question")])
    assert run(client, LIVE, COPY, [], overwrite=False, write=False) == 0
    out = capsys.readouterr().out
    assert client.writes == []
    assert "s1 / 0" in out
    assert "Dry run: 1 to copy" in out
    assert "private" not in out


def test_missing_items_are_copied_and_the_rest_left_alone():
    same, changed, newer = turn("s1", 0), turn("s1", 1, "changed since"), turn("s9", 0)
    lost = turn("s2", 0)
    client = FakeDynamoDB([same, changed, newer], [same, turn("s1", 1, "before"), lost])
    assert run(client, LIVE, COPY, [], overwrite=False, write=True) == 1
    assert client.writes == [lost]
    assert changed in client.tables[LIVE]
    assert newer in client.tables[LIVE]


def test_an_item_that_has_expired_is_not_brought_back(capsys):
    client = FakeDynamoDB([], [turn("s1", 0, ttl=PAST)])
    assert run(client, LIVE, COPY, [], overwrite=False, write=True) == 0
    assert client.writes == []
    assert "Expired since, so not copied: 1" in capsys.readouterr().out


def test_a_key_limits_the_copy_to_its_items():
    client = FakeDynamoDB([], [turn("s1", 0), turn("s1", 1), turn("s2", 0)])
    assert run(client, LIVE, COPY, ["s1"], overwrite=False, write=True) == 2
    assert {i["sessionId"]["S"] for i in client.writes} == {"s1"}


def test_overwrite_replaces_only_the_named_items():
    client = FakeDynamoDB([turn("s1", 0, "bad"), turn("s2", 0, "newer")],
                          [turn("s1", 0, "good"), turn("s2", 0, "older")])
    assert run(client, LIVE, COPY, ["s1"], overwrite=True, write=True) == 1
    assert turn("s1", 0, "good") in client.tables[LIVE]
    assert turn("s2", 0, "newer") in client.tables[LIVE]


def test_overwrite_without_a_key_is_refused():
    client = FakeDynamoDB([turn("s1", 0, "bad")], [turn("s1", 0, "good")])
    with pytest.raises(RestoreError, match="needs --key"):
        run(client, LIVE, COPY, [], overwrite=True, write=True)
    assert client.writes == []


def test_an_item_written_since_the_comparison_is_kept(capsys):
    client = FakeDynamoDB([], [turn("s1", 0, "old")])
    client.appears_before_write = turn("s1", 0, "new")
    assert run(client, LIVE, COPY, [], overwrite=False, write=True) == 0
    assert client.tables[LIVE] == [turn("s1", 0, "new")]
    assert "1 appeared in it meanwhile" in capsys.readouterr().out


def test_keys_dynamodb_did_not_process_are_asked_for_again(monkeypatch):
    monkeypatch.setattr(restore_items.time, "sleep", lambda _: None)
    client = FakeDynamoDB([turn("s1", 0)], [turn("s1", 0)])
    client.unprocessed_once = True
    assert run(client, LIVE, COPY, [], overwrite=False, write=True) == 0
    assert client.writes == []


def test_long_lists_are_cut_short(capsys):
    run(FakeDynamoDB([], [turn("s1", i) for i in range(25)]), LIVE, COPY, [], overwrite=False, write=False)
    assert "… and 5 more" in capsys.readouterr().out


def test_the_live_table_a_missing_one_and_an_unready_one_are_refused():
    client = FakeDynamoDB([], [])
    with pytest.raises(RestoreError, match="not the live table"):
        run(client, LIVE, LIVE, [], overwrite=False, write=True)
    with pytest.raises(RestoreError, match="no table nowhere"):
        run(client, LIVE, "nowhere", [], overwrite=False, write=True)
    client.status = "CREATING"
    with pytest.raises(RestoreError, match="CREATING"):
        run(client, LIVE, COPY, [], overwrite=False, write=True)


def test_a_copy_of_another_table_is_refused():
    client = FakeDynamoDB([], [])
    client.keys[COPY] = ["useCaseId"]
    with pytest.raises(RestoreError, match="isn't a copy"):
        run(client, LIVE, COPY, [], overwrite=False, write=True)
