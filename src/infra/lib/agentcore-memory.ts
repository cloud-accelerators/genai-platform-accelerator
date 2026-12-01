/**
 * Where AgentCore Memory files the memories it extracts from conversations.
 *
 * Every memory sits under its user, then its use case and session:
 * `/accelerator/users/{actorId}/use-cases/{usecase}/{sessionId}/<type>`. The
 * router retrieves a user's memories from their sessions with one use case, so
 * one use case never sees another's. Erasing a session deletes every memory of
 * the user's that's filed under it. AgentCore fills in `{actorId}` (the caller's
 * user ID) and `{sessionId}` from each stored event, and `{usecase}` from the
 * event's namespace variables, which `store_event()` in `utils.py` sends.
 */
export const MEMORY_NAMESPACE_ROOT = "/accelerator/users";

/**
 * The namespace variable for the use case: AgentCore allows only lowercase
 * letters and numbers in its name. `utils.py` has the same name, as `MEMORY_USE_CASE_KEY`.
 */
export const USE_CASE_KEY = "usecase";

/**
 * How many days AgentCore keeps conversation events, and each extracted memory.
 * Extracted memories need an expiry of their own (at least 31 days): without
 * one they're kept for good.
 */
export const MEMORY_EXPIRY_DAYS = 90;

/**
 * The one kind of memory extracted: each user's preferences. The router only
 * passes memories filed under this type to a runtime.
 */
export const PREFERENCES = "preferences";

/** Namespace template for one extraction strategy's memories, such as `preferences`. */
export function memoryNamespace(type: string): string {
  return `${MEMORY_NAMESPACE_ROOT}/{actorId}/use-cases/{${USE_CASE_KEY}}/{sessionId}/${type}`;
}
