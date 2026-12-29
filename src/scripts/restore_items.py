#!/usr/bin/env python3
"""Restore items — copies items from a restored copy of a table back into the deployment's own table.

DynamoDB's point-in-time recovery always restores into a new table, but the
stacks and Lambdas use the original. This copies what was lost back into the
original, so no name, permission or stack has to change.

It compares the two tables and copies only items missing from the live one.
Items that differ are listed and left as they are; --overwrite replaces them
too, and only with --key, so newer changes to other items can't be undone by
accident. Items only in the live table, and expired ones in the copy, are left
alone. Without --copy it only says what it would do. It prints keys, never what
the items hold.

Restoring the table first, and what to check afterwards, is in
docs/runbooks/restoring-data.md.

Usage:
  python src/scripts/restore_items.py dev conversations --from my-copy             # dry run
  python src/scripts/restore_items.py dev conversations --from my-copy --copy      # copies missing items
  python src/scripts/restore_items.py dev conversations --from my-copy --key 3f2b9c1e --overwrite --copy
"""

import argparse
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import boto3
from accelerator_config import ConfigError, load_config
from botocore.exceptions import ClientError
from resource_names import ResourceNames

# The tables with point-in-time recovery, except the semantic cache, whose answers expire within a day or so
TABLE_KINDS = ["conversations", "hitl-queue", "metrics", "use-case-history", "use-case-registry"]
# BatchGetItem's limit
BATCH_SIZE = 100
# How many keys of each sort are listed before the rest are only counted
LISTED = 20
WRITERS = 10
UNPROCESSED_WAIT_SECONDS = 0.5

# An item as DynamoDB's low-level client gives it: {"useCaseId": {"S": "hr"}, …}
Item = dict[str, dict]


class RestoreError(Exception):
    """The tables can't be compared, so nothing was copied."""


@dataclass
class Comparison:
    """What comparing the two tables found."""

    missing: list[Item] = field(default_factory=list)
    different: list[Item] = field(default_factory=list)
    same: int = 0
    expired: int = 0


def key_names(client, table: str) -> list[str]:
    """The table's key attributes, partition key first."""
    try:
        description = client.describe_table(TableName=table)["Table"]
    except client.exceptions.ResourceNotFoundException:
        raise RestoreError(f"There's no table {table}") from None
    if description["TableStatus"] not in ("ACTIVE", "UPDATING"):
        raise RestoreError(f"{table} isn't ready: it's {description['TableStatus']}. Try again when it's ACTIVE")
    return [k["AttributeName"] for k in sorted(description["KeySchema"], key=lambda k: k["KeyType"] != "HASH")]


def expiry_attribute(client, table: str) -> str | None:
    """The attribute that holds when the table's items expire, or None if they don't."""
    ttl = client.describe_time_to_live(TableName=table)["TimeToLiveDescription"]
    return ttl.get("AttributeName") if ttl["TimeToLiveStatus"] in ("ENABLED", "ENABLING") else None


def read_copy(client, table: str, partition_key: str, only: list[str]) -> Iterator[list[Item]]:
    """The restored copy's items a page at a time: all of them, or those with the partition keys in `only`."""
    if not only:
        for page in client.get_paginator("scan").paginate(TableName=table):
            yield page["Items"]
        return
    for value in only:
        for page in client.get_paginator("query").paginate(
                TableName=table, KeyConditionExpression="#k = :k",
                ExpressionAttributeNames={"#k": partition_key}, ExpressionAttributeValues={":k": {"S": value}}):
            yield page["Items"]


def read_live(client, table: str, keys: list[Item]) -> list[Item]:
    """The live table's items with these keys, at most BATCH_SIZE; one that isn't there is left out."""
    found: list[Item] = []
    request = {table: {"Keys": keys, "ConsistentRead": True}}
    while request:
        response = client.batch_get_item(RequestItems=request)
        found += response["Responses"].get(table, [])
        request = response.get("UnprocessedKeys") or {}
        if request:
            time.sleep(UNPROCESSED_WAIT_SECONDS)
    return found


def compare(client, live: str, copy: str, only: list[str]) -> Comparison:
    """Find which of the copy's items the live table is missing, or has with other values."""
    if live == copy:
        raise RestoreError("--from must name the restored copy, not the live table")
    names = key_names(client, live)
    if key_names(client, copy) != names:
        raise RestoreError(f"{copy} isn't a copy of {live}: its key is different")
    expires = expiry_attribute(client, live)
    now = time.time()

    def key_of(item: Item) -> Item:
        return {n: item[n] for n in names}

    result = Comparison()
    for page in read_copy(client, copy, names[0], only):
        kept = [i for i in page if not (expires and float(i.get(expires, {}).get("N", "inf")) < now)]
        result.expired += len(page) - len(kept)
        for start in range(0, len(kept), BATCH_SIZE):
            batch = kept[start:start + BATCH_SIZE]
            live_items = {str(key_of(i)): i for i in read_live(client, live, [key_of(i) for i in batch])}
            for item in batch:
                current = live_items.get(str(key_of(item)))
                if current is None:
                    result.missing.append(item)
                elif current != item:
                    result.different.append(item)
                else:
                    result.same += 1
    return result


def describe_key(item: Item, names: list[str]) -> str:
    """An item's key on one line, such as "3f2b9c1e / 4"."""
    return " / ".join(str(next(iter(item[n].values()))) for n in names)


def add_missing(client, table: str, partition_key: str, item: Item) -> bool:
    """Write an item unless one with its key has appeared since the comparison; returns whether it was written."""
    try:
        client.put_item(TableName=table, Item=item, ConditionExpression="attribute_not_exists(#k)",
                        ExpressionAttributeNames={"#k": partition_key})
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def show(title: str, items: list[Item], names: list[str]) -> None:
    """Print how many items there are of a sort, and the first few keys."""
    print(f"{title}: {len(items)}")
    for item in items[:LISTED]:
        print(f"  {describe_key(item, names)}")
    if len(items) > LISTED:
        print(f"  … and {len(items) - LISTED} more")


def run(client, live: str, copy: str, only: list[str], overwrite: bool, write: bool) -> int:
    """Compare the tables, say what was found and, with `write`, copy the items; returns how many were written."""
    if overwrite and not only:
        raise RestoreError("--overwrite needs --key: it would undo every change made to the table since the copy")
    found = compare(client, live, copy, only)
    names = key_names(client, live)
    show(f"Missing from {live}", found.missing, names)
    show(f"Different in {live}, {'to be replaced' if overwrite else 'left as they are'}", found.different, names)
    print(f"The same in both: {found.same}")
    if found.expired:
        print(f"Expired since, so not copied: {found.expired}")

    replaced = found.different if overwrite else []
    total = len(found.missing) + len(replaced)
    if not total:
        print("\nNothing to copy.")
        return 0
    if not write:
        print(f"\nDry run: {total} to copy. Run again with --copy to copy them.")
        return 0
    with ThreadPoolExecutor(WRITERS) as pool:
        added = sum(pool.map(lambda i: add_missing(client, live, names[0], i), found.missing))
        list(pool.map(lambda i: client.put_item(TableName=live, Item=i), replaced))
    print(f"\nCopied {added + len(replaced)} into {live}.")
    if added < len(found.missing):
        print(f"{len(found.missing) - added} appeared in it meanwhile and were left as they are.")
    return added + len(replaced)


def main() -> None:
    """Parse arguments, find the deployment's table and copy the items back."""
    parser = argparse.ArgumentParser(
        description="Copy items from a restored copy of a table back into the deployment's own table.")
    parser.add_argument("env", help="environment name, as in env.<name>.json")
    parser.add_argument("table", choices=TABLE_KINDS, help="the table to copy into, without the appName")
    parser.add_argument("--from", dest="copy_table", required=True, help="full name of the restored copy")
    parser.add_argument("--key", action="append", default=[], metavar="VALUE",
                        help="only items with this partition key, such as a use case or session ID; can be repeated")
    parser.add_argument("--overwrite", action="store_true",
                        help="with --key: also replace items the live table has with other values")
    parser.add_argument("--copy", action="store_true", help="copy the items (default is a dry run)")
    args = parser.parse_args()

    try:
        config = load_config(args.env)
    except ConfigError as exc:
        sys.exit(str(exc))
    region = config["region"]
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    live = ResourceNames(config, account, region).table(args.table)
    try:
        run(boto3.client("dynamodb", region_name=region), live, args.copy_table, args.key, args.overwrite, args.copy)
    except RestoreError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
