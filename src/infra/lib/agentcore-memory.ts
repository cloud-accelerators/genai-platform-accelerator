/**
 * Where AgentCore Memory files the memories it extracts from conversations.
 *
 * Every memory sits under its user, then its session:
 * `/accelerator/users/{actorId}/{sessionId}/<type>`. The router retrieves a
 * user's memories from every session with the prefix `<root>/<userId>/`, and
 * erasing a session deletes everything under `<root>/<userId>/<sessionId>/`.
 * AgentCore fills in `{actorId}` (the caller's user ID) and `{sessionId}` from
 * each stored event.
 */
export const MEMORY_NAMESPACE_ROOT = "/accelerator/users";

/** Namespace template for one extraction strategy's memories, such as `summaries`. */
export function memoryNamespace(type: string): string {
  return `${MEMORY_NAMESPACE_ROOT}/{actorId}/{sessionId}/${type}`;
}
