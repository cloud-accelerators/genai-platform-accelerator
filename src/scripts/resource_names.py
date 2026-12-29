"""Names of the resources a deployment creates, for the scripts that find them.

The CDK stacks give these resources fixed names that all start with the
deployment's appName (default genai-accelerator), as lib/names.ts builds them.
The scripts build every name here, from the same config.
"""

import re

# appName when the config doesn't set one; the same default and rules as
# appName() in src/infra/lib/config.ts
DEFAULT_APP_NAME = "genai-accelerator"
_APP_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,18}[a-z0-9]$")

# The DynamoDB tables the Foundation stack keeps when it's deleted
KEPT_TABLE_KINDS = [
    "semantic-cache", "metrics", "hitl-queue", "use-case-registry", "use-case-history",
    "conversations", "cost-budgets", "ingestion", "ws-connections",
]
# The S3 buckets the Foundation stack keeps when it's deleted
KEPT_BUCKET_KINDS = ["knowledge", "feedback"]
# The tag on the KMS key the Foundation stack creates with kmsEncryptionKey "create",
# whose value is the appName; DATA_KEY_TAG in src/infra/lib/data-key.ts
DATA_KEY_TAG = "accelerator:created-by"


def resource_prefix(config: dict) -> str:
    """The start of every resource name in the deployment this config describes: its appName."""
    name = config.get("appName", DEFAULT_APP_NAME)
    if not _APP_NAME_PATTERN.match(name):
        raise ValueError(
            "appName must be 2–20 characters: lowercase letters, numbers and hyphens, "
            f'starting with a letter and not ending in a hyphen. Got "{name}"')
    return name


def stack_name(config: dict, kind: str, env: str) -> str:
    """A stack name, such as GenaiAcceleratorFoundation-dev: appName in PascalCase, the kind and the environment.

    Matches ResourceNames.stack in src/infra/lib/names.ts.
    """
    pascal = "".join(part[:1].upper() + part[1:] for part in resource_prefix(config).split("-"))
    return f"{pascal}{kind}-{env}"


# Where AgentCore Memory files extracted memories:
# <root>/<userId>/use-cases/<useCaseId>/<sessionId>/<type>, or for older ones
# <root>/<userId>/<sessionId>/<type>.
# Keep in step with MEMORY_NAMESPACE_ROOT in src/infra/lib/agentcore-memory.ts.
MEMORY_NAMESPACE_ROOT = "/accelerator/users"


def memory_session(namespace: str, user_id: str) -> str | None:
    """The session a memory is filed under, or None if it isn't this user's.

    The whole path has to match, as one user's ID can be the start of another's
    (see AgentCoreMemoryStore in utils.py, which has the same rule).
    """
    root = f"{MEMORY_NAMESPACE_ROOT}/{user_id}/"
    if not namespace.startswith(root):
        return None
    match namespace[len(root):].strip("/").split("/"):
        case ["use-cases", _, session_id, _] | [session_id, _]:
            return session_id
    return None


class ResourceNames:
    """The names of one deployment's resources in an account and Region."""

    def __init__(self, config: dict, account: str, region: str):
        self.config = config
        self.prefix = resource_prefix(config)
        self.account = account
        self.region = region

    def table(self, kind: str) -> str:
        """The DynamoDB table of a kind, such as "metrics"."""
        return f"{self.prefix}-{kind}"

    def bucket(self, kind: str) -> str:
        """The S3 bucket of a kind, such as "knowledge"; bucket names include the account and Region."""
        return f"{self.prefix}-{kind}-{self.account}-{self.region}"

    def stack(self, kind: str, env: str) -> str:
        """A stack name, such as GenaiAcceleratorFoundation-dev."""
        return stack_name(self.config, kind, env)

    @property
    def vector_bucket(self) -> str:
        """The S3 Vectors bucket."""
        return self.bucket("vectors")

    @property
    def agentcore_memory(self) -> str:
        """The AgentCore Memory's name; its ID is this name, a hyphen and a generated suffix."""
        return f"{self.prefix.replace('-', '_')}_conversation_memory"

    @property
    def knowledge_base(self) -> str:
        """The Bedrock Knowledge Base the Foundation stack creates."""
        return f"{self.prefix}-knowledge-base"

    @property
    def knowledge_base_index(self) -> str:
        """The Knowledge Base's own S3 Vectors index, which the Foundation stack owns."""
        return f"{self.prefix}-bedrock-kb"

    @property
    def knowledge_index_function(self) -> str:
        """The Lambda that moves and re-ingests use cases' documents, which the Orchestration stack creates."""
        return f"{self.prefix}-knowledge-index"

    @property
    def state_machines(self) -> list[str]:
        """The Step Functions state machines the Orchestration stack creates."""
        return [f"{self.prefix}-hitl-workflow", f"{self.prefix}-agent-execution"]

    @property
    def lambda_security_group(self) -> str:
        """The security group the Foundation stack creates with serviceNetwork "vpc"."""
        return f"{self.prefix}-lambda-sg"

    @property
    def agentcore_security_group(self) -> str:
        """The Name tag of the AgentCore Runtime's security group.

        Its group name is generated, and the Foundation stack keeps it when it's
        deleted, so this tag is how to find one left behind.
        """
        return f"{self.prefix}-agentcore-sg"

    @property
    def data_key_alias(self) -> str:
        """The alias of the KMS key the Foundation stack creates with kmsEncryptionKey "create"."""
        return f"alias/{self.prefix}-data"

    @property
    def user_pool(self) -> str:
        """The Cognito user pool the Security stack creates."""
        return f"{self.prefix}-users"

    @property
    def ecr_repository(self) -> str:
        """The ECR repository older deployments used for the Strands container, before CDK built the image."""
        return f"{self.prefix}-strands-runtime"

    @property
    def rest_api(self) -> str:
        """The REST API."""
        return f"{self.prefix}-api"

    @property
    def log_group_prefixes(self) -> list[str]:
        """The starts of the log groups the stacks and AgentCore create.

        AgentCore Runtime names allow no hyphens, so its log groups use underscores.
        The managed-agent harness runs on a runtime AgentCore names
        ``harness_<harness name>``, so its log groups start with ``harness_``.
        """
        underscored = self.prefix.replace("-", "_")
        return [
            f"/aws/lambda/{self.prefix}-", f"/aws/states/{self.prefix}-", f"/{self.prefix}/",
            f"/aws/bedrock-agentcore/runtimes/{underscored}_strands_agent-",
            f"/aws/bedrock-agentcore/runtimes/harness_{underscored}_",
        ]
