import { AcceleratorConfig, appName } from "./config";

/**
 * Builds the deployment's resource names, which all start with `appName`.
 *
 * `appName` is 2–20 characters (see `appName()` in config.ts), which keeps the
 * longest names within AWS limits: bucket names (63) include the account and
 * Region, and a load balancer name allows only 32.
 */
export class ResourceNames {
  /** The start of every name: the deployment's `appName`. */
  public readonly prefix: string;

  constructor(prefix: string) {
    this.prefix = prefix;
  }

  /** `<appName>-<suffix>`, for example `genai-accelerator-metrics`. */
  name(suffix: string): string {
    return `${this.prefix}-${suffix}`;
  }

  /**
   * `<app_name>_<suffix>`, for resources whose names allow no hyphens, such as
   * AgentCore Runtimes and Memory.
   */
  underscored(suffix: string): string {
    return `${this.prefix.replace(/-/g, "_")}_${suffix}`;
  }

  /** `<appName>-<suffix>-<account>-<region>`, for globally unique names such as S3 buckets. */
  global(suffix: string, account: string, region: string): string {
    return `${this.name(suffix)}-${account}-${region}`;
  }
}

/** The resource names for the deployment this config describes. */
export function resourceNames(config: Pick<AcceleratorConfig, "appName">): ResourceNames {
  return new ResourceNames(appName(config));
}
