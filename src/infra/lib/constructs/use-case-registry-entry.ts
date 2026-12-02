import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as iam from "aws-cdk-lib/aws-iam";
import * as cr from "aws-cdk-lib/custom-resources";
import { Construct, IConstruct } from "constructs";
import { cdkHelperLogGroup } from "../log-groups";

/**
 * How strictly the judge checks a use case's answers.
 *
 * - `grounded` (default): every claim must be in the documents retrieval found,
 *   and the answer must address the question. An answer with no documents
 *   behind it scores 1 and goes to human review.
 * - `coherence`: the answer must be relevant and make sense; claims aren't
 *   checked against documents. For use cases meant to draw on the model's own
 *   knowledge.
 */
export type JudgeGroundingMode = "grounded" | "coherence";

/** How apps offer a use case to people: its suggested questions, and whether people ask it at all. */
export interface UseCaseListingProps {
  /**
   * Up to 4 example questions, each 1–200 characters, that a chat UI offers
   * when someone starts a conversation with the use case.
   */
  suggestedQuestions?: string[];
  /**
   * Whether people ask this use case directly. Set false for one that only makes
   * sense as a pipeline step, or when called by another system: apps that let
   * people choose an assistant leave it out, though it can still be called by
   * its ID. Defaults to true.
   */
  userFacing?: boolean;
}

/** The registry attributes for a use case's listing props, after checking them as the registry API does. */
export function listingAttributes(useCaseId: string, props: UseCaseListingProps): Record<string, object> {
  const attributes: Record<string, object> = {};
  const questions = props.suggestedQuestions;
  if (questions !== undefined) {
    if (questions.length > 4 || questions.some((q) => q.trim() === "" || q.length > 200)) {
      throw new Error(`${useCaseId}: suggestedQuestions must be up to 4 questions, each 1-200 characters`);
    }
    attributes.suggestedQuestions = { L: questions.map((q) => ({ S: q })) };
  }
  if (props.userFacing !== undefined) attributes.userFacing = { BOOL: props.userFacing };
  return attributes;
}

/** Who may ask a use case (ADR-023). */
export interface UseCaseAccessProps {
  /**
   * The groups whose members may ask this use case, or `["*"]` for every
   * signed-in caller. Required, so a use case is open only when you say so.
   * Administrators aren't let in by their role: they need one of these groups
   * too. For a pipeline, callers must also be allowed on every step.
   */
  allowedGroups: string[];
}

/** The `"*"` that opens a use case to every signed-in caller. */
const EVERY_CALLER = "*";

/** The registry attribute for a use case's access props, after checking them as the registry API does. */
export function accessAttributes(useCaseId: string, props: UseCaseAccessProps): Record<string, object> {
  const groups = props.allowedGroups;
  if (!Array.isArray(groups) || groups.length === 0 || groups.some((g) => g.trim() === "" || g.length > 256)) {
    throw new Error(`${useCaseId}: allowedGroups must be a non-empty list of group names, each 1-256 characters, ` +
      `or ["${EVERY_CALLER}"] for every signed-in caller`);
  }
  if (groups.includes(EVERY_CALLER) && groups.length > 1) {
    throw new Error(`${useCaseId}: allowedGroups can't mix "${EVERY_CALLER}" with groups`);
  }
  return { allowedGroups: { L: groups.map((g) => ({ S: g })) } };
}

/** The `"*"` that gives an agent every tool. */
const EVERY_TOOL = "*";

/**
 * The registry attribute for an agent's `allowedTools`, after checking it as the registry API does.
 * Whether each Gateway target and MCP server exists is checked by the API only: the Gateway's
 * targets aren't known when the stack is synthesised.
 */
export function toolAttributes(useCaseId: string, allowedTools: string[]): Record<string, object> {
  const wellFormed = (t: string) => t === EVERY_TOOL
    || ["gateway:", "mcp:"].some((p) => t.startsWith(p) && t.length > p.length && t.length <= 100);
  if (!Array.isArray(allowedTools) || !allowedTools.every(wellFormed)) {
    throw new Error(`${useCaseId}: allowedTools must be a list of "gateway:<target name>" and ` +
      `"mcp:<server name>" entries, ["${EVERY_TOOL}"] for every tool, or [] for none`);
  }
  if (allowedTools.includes(EVERY_TOOL) && allowedTools.length > 1) {
    throw new Error(`${useCaseId}: allowedTools can't mix "${EVERY_TOOL}" with named tools`);
  }
  if (new Set(allowedTools).size !== allowedTools.length) {
    throw new Error(`${useCaseId}: allowedTools names a tool source more than once`);
  }
  return { allowedTools: { L: allowedTools.map((t) => ({ S: t })) } };
}

/**
 * The knowledge index for questions that name no use case and for files uploaded
 * outside a use case's folder (`DEFAULT_INDEX`). No registered use case may use it.
 */
export const DEFAULT_KNOWLEDGE_INDEX = "accelerator-knowledge";

/** What the index rules compare about a use case registered in this app. */
interface IndexUser {
  useCaseId: string;
  index: string;
  /** Unset means the deployment's backend, which could be the one another use case names. */
  backend?: string;
  /** Who may ask it, sorted, or just `"*"` when it's open, as the registry API compares them. */
  groups: string;
}

/** The use cases each app has registered so far, by its root construct. */
const indexUsers = new WeakMap<IConstruct, IndexUser[]>();

const stringAttribute = (item: Record<string, object>, name: string): string | undefined =>
  (item[name] as { S?: string } | undefined)?.S;

/**
 * Applies the registry API's index rules to a use case, against the others
 * registered in the same CDK app: it can't use the default index, and it can
 * share an index only with use cases whose `allowedGroups` are the same. Use
 * cases registered through the API aren't known when the app is synthesised,
 * so the daily index check covers those.
 */
function checkIndexAccess(scope: Construct, useCaseId: string, item: Record<string, object>): void {
  if ((item.active as { BOOL?: boolean } | undefined)?.BOOL === false) return;
  // As knowledge_index() in utils: its knowledgeIndexName, or else one named after it
  const index = stringAttribute(item, "knowledgeIndexName")
    || (useCaseId === "default" ? DEFAULT_KNOWLEDGE_INDEX : useCaseId);
  if (index === DEFAULT_KNOWLEDGE_INDEX) {
    throw new Error(`${useCaseId}: the index ${index} is reserved for questions that name no use case; ` +
      "choose another knowledgeIndexName");
  }
  const allowed = ((item.allowedGroups as { L?: { S: string }[] } | undefined)?.L ?? []).map((g) => g.S);
  const user: IndexUser = {
    useCaseId,
    index,
    backend: stringAttribute(item, "vectorStoreBackend"),
    groups: allowed.length === 0 || allowed.includes(EVERY_CALLER) ? EVERY_CALLER : [...new Set(allowed)].sort().join("\n"),
  };
  const root = scope.node.root;
  const registered = indexUsers.get(root) ?? [];
  const others = registered
    .filter((u) => u.index === index && (!u.backend || !user.backend || u.backend === user.backend)
      && u.groups !== user.groups)
    .map((u) => u.useCaseId)
    .sort();
  if (others.length > 0) {
    throw new Error(`${useCaseId}: the index ${index} is also used by ${others.join(", ")}, which different ` +
      "groups may ask, so sharing it would let each one's callers read the other's documents. Use cases can " +
      "share an index only if their allowedGroups are the same");
  }
  indexUsers.set(root, [...registered, user]);
}

/**
 * Registers a use case in the Accelerator registry for as long as its stack exists.
 *
 * On create it writes the record only if none exists, so changes made through
 * the API since aren't overwritten. On update it writes the record again. On
 * delete it removes the record, so deleting the stack leaves no use case that
 * points at resources the stack has removed, and redeploying registers it afresh.
 *
 * It refuses, at synth, a use case the registry API would refuse for its ID or
 * its index (see checkIndexAccess).
 *
 * The custom resource is created as `RegistryEntry` under `scope`, the ID the use
 * case constructs have always used, so existing stacks keep their resources.
 */
export function registerUseCase(
  scope: Construct,
  registryTable: dynamodb.ITable,
  useCaseId: string,
  item: Record<string, object>,
): cr.AwsCustomResource {
  // The same rule as the registry API: the ID goes in URLs, S3 folder names and,
  // by default, the knowledge index name
  if (!/^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$/.test(useCaseId)) {
    throw new Error(`useCaseId "${useCaseId}" must be 3-63 lowercase letters, numbers or hyphens, ` +
      "starting and ending with a letter or number, such as hr-assistant");
  }
  checkIndexAccess(scope, useCaseId, item);
  const physicalResourceId = cr.PhysicalResourceId.of(`${useCaseId}-registry`);
  return new cr.AwsCustomResource(scope, "RegistryEntry", {
    resourceType: "Custom::AcceleratorUseCaseRegistry",
    // putItem and deleteItem are in the SDK built into Lambda, so skip
    // downloading the latest SDK from npm on every run.
    installLatestAwsSdk: false,
    logGroup: cdkHelperLogGroup(scope),
    onCreate: {
      service: "DynamoDB",
      action: "putItem",
      parameters: {
        TableName: registryTable.tableName,
        Item: item,
        // Only create if the item doesn't exist — keeps changes made through the API.
        // Remove this expression if you want CDK to own the config fully.
        ConditionExpression: "attribute_not_exists(useCaseId)",
      },
      physicalResourceId,
      ignoreErrorCodesMatching: "ConditionalCheckFailedException",
    },
    onUpdate: {
      service: "DynamoDB",
      action: "putItem",
      parameters: {
        TableName: registryTable.tableName,
        Item: item,
      },
      physicalResourceId,
    },
    onDelete: {
      service: "DynamoDB",
      action: "deleteItem",
      parameters: {
        TableName: registryTable.tableName,
        Key: { useCaseId: { S: useCaseId } },
      },
    },
    policy: cr.AwsCustomResourcePolicy.fromStatements([
      new iam.PolicyStatement({
        actions: ["dynamodb:PutItem", "dynamodb:DeleteItem"],
        resources: [registryTable.tableArn],
      }),
    ]),
  });
}
