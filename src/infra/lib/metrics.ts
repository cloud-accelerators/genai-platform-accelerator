/** CloudWatch namespace for the platform metrics the Lambdas publish with Powertools. */
export const METRICS_NAMESPACE = "GenAIAccelerator";

/** CloudWatch namespace for the nightly evaluation scores. */
export const EVAL_METRICS_NAMESPACE = "GenAIAccelerator/Evaluation";

/**
 * Powertools service name (`POWERTOOLS_SERVICE_NAME`) for every Lambda and the
 * Strands container.
 *
 * Powertools adds it to every metric as the `service` dimension, and an alarm
 * only sees a metric whose dimensions match its own exactly. So every function
 * uses this one value, and the alarms and dashboard select it with
 * {@link platformDimensions}. It names the platform, not a resource, so it
 * doesn't follow `appName`.
 */
export const METRICS_SERVICE = "accelerator";

/**
 * Dimensions of the platform-wide series of a metric: `service` alone.
 *
 * A metric published after `add_dimension("UseCaseId", …)` is a separate,
 * per-use-case series and isn't included.
 */
export const platformDimensions: Record<string, string> = { service: METRICS_SERVICE };
