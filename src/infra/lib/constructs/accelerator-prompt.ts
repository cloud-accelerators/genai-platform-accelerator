import * as bedrock from "aws-cdk-lib/aws-bedrock";
import { Construct } from "constructs";

/** Props for {@link AcceleratorPrompt}. */
export interface AcceleratorPromptProps {
  /**
   * Name of the prompt in Bedrock Prompt Management.
   * Must be unique within your AWS account.
   */
  name: string;
  /** Description shown in the Bedrock console. */
  description?: string;

  /**
   * The prompt template text. Use {{variableName}} syntax for dynamic values.
   *
   * Standard variables injected automatically at runtime by build_prompt_variables()
   * — declare these in inputVariables if your template references them:
   *
   *   {{date}}           Today's date (YYYY-MM-DD UTC)
   *   {{userName}}       Authenticated user's sub / IAM principal ID
   *   {{useCaseId}}      Use case slug (e.g. "hr-assistant")
   *   {{sessionId}}      Conversation session ID (empty string for single-turn)
   *   {{language}}       BCP-47 language code detected by Comprehend (e.g. "en")
   *
   * Built-in variables injected by resolve_prompt() itself (always available,
   * no need to declare in inputVariables):
   *
   *   {{promptId}}       Bedrock Prompt ID
   *   {{promptVersion}}  Resolved version number
   *
   * Example template:
   *   "You are an HR assistant for {{useCaseId}}.
   *    Answer ONLY from provided documents. Today is {{date}}.
   *    Respond in {{language}}."
   */
  templateText: string;

  /**
   * Names of variables referenced in the template (beyond the built-ins above).
   * Bedrock uses this list to validate that all declared variables are substituted
   * before the prompt is invoked.
   *
   * Only declare variables that actually appear in templateText — Bedrock will
   * error if a declared variable is missing at invocation time.
   *
   * Standard variables (date, userName, useCaseId, sessionId, language) must be
   * declared here if you reference them in your template.
   */
  inputVariables?: string[];

  /**
   * Foundation model used when testing the prompt in the Bedrock console.
   * This does NOT affect which model Accelerator uses at runtime — that is
   * controlled by BEDROCK_MODEL_ID / judgeModelId in env.dev.json.
   * Defaults to Claude Haiku (cheapest option for prompt testing).
   */
  modelId?: string;

  /** Inference configuration for Bedrock console testing only. */
  inferenceConfig?: {
    maxTokens?:  number;
    temperature?: number;
    topP?:        number;
  };

  tags?: Record<string, string>;
}

/**
 * Creates a versioned prompt in Bedrock Prompt Management and publishes
 * version 1 automatically. Pass promptId + promptVersion to any Accelerator
 * use case construct or registry field.
 *
 * Versioning model:
 *   The CfnPrompt holds the working copy (always "DRAFT").
 *   CfnPromptVersion creates an immutable, numbered snapshot.
 *   This construct publishes v1 on first deploy.
 *   To publish v2: add a second AcceleratorPromptVersion or use the Bedrock console,
 *   then update promptVersion in the registry (no CDK stack redeploy needed).
 *
 * Usage:
 *   const hrPrompt = new AcceleratorPrompt(this, "HrSystemPrompt", {
 *     name: "accelerator-hr-assistant",
 *     templateText: [
 *       "You are a trusted HR assistant for {{useCaseId}}.",
 *       "Answer ONLY from the provided HR policy documents.",
 *       "Today is {{date}}. Responding to user: {{userName}}.",
 *       "If the answer is not in the documents, say so clearly.",
 *     ].join("\n"),
 *     inputVariables: ["useCaseId", "date", "userName"],
 *     tags: props.tags,
 *   });
 *
 *   new SimpleRagUseCase(this, "HrAssistant", {
 *     useCaseId:     "hr-assistant",
 *     promptId:      hrPrompt.promptId,
 *     promptVersion: hrPrompt.promptVersion,
 *     ...
 *   });
 */
export class AcceleratorPrompt extends Construct {
  /** Bedrock Prompt ID — pass to promptId or judgePromptId in use case constructs. */
  public readonly promptId: string;

  /**
   * Published version number as a string ("1", "2", ...).
   * Pass to promptVersion or judgePromptVersion in use case constructs.
   */
  public readonly promptVersion: string;

  /** Full ARN of the prompt — useful for IAM policies or cross-stack references. */
  public readonly promptArn: string;

  constructor(scope: Construct, id: string, props: AcceleratorPromptProps) {
    super(scope, id);

    const inputVars = (props.inputVariables ?? []).map(name => ({ name }));

    const prompt = new bedrock.CfnPrompt(this, "Prompt", {
      name:        props.name,
      description: props.description,
      variants: [{
        name:         "default",
        templateType: "TEXT",
        templateConfiguration: {
          text: {
            text:           props.templateText,
            inputVariables: inputVars,
          },
        },
        modelId: props.modelId ?? "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
        inferenceConfiguration: props.inferenceConfig ? {
          text: {
            maxTokens:   props.inferenceConfig.maxTokens   ?? 2048,
            temperature: props.inferenceConfig.temperature ?? 0,
            topP:        props.inferenceConfig.topP        ?? 1,
          },
        } : undefined,
      }],
      defaultVariant: "default",
      tags: props.tags,
    });

    // Publish the initial immutable version. To publish v2, add another
    // AcceleratorPromptVersion construct (or use the Bedrock console) and
    // update promptVersion in the use case registry — no stack redeploy needed.
    const v1 = new bedrock.CfnPromptVersion(this, "V1", {
      promptArn:   prompt.attrArn,
      description: "v1 — initial release",
    });
    v1.addResourceDependency(prompt);

    this.promptArn     = prompt.attrArn;
    this.promptId      = prompt.attrId;
    this.promptVersion = v1.attrVersion;
  }
}

/**
 * Publishes an additional version of an existing AcceleratorPrompt.
 *
 * Use this when you have updated the prompt template and want to publish
 * and test a new version before updating the live registry entry.
 *
 * Usage:
 *   const v2 = new AcceleratorPromptVersion(this, "HrPromptV2", {
 *     promptArn:   hrPrompt.promptArn,
 *     description: "v2 - added language instruction",
 *   });
 *
 *   // Update the use case to use the new version:
 *   // PUT /registry/hr-assistant  { "promptVersion": v2.promptVersion }
 */
export class AcceleratorPromptVersion extends Construct {
  /** Version number as a string ("2", "3", ...) */
  public readonly promptVersion: string;

  constructor(scope: Construct, id: string, props: {
    promptArn:    string;
    description?: string;
  }) {
    super(scope, id);
    const version = new bedrock.CfnPromptVersion(this, "Version", {
      promptArn:   props.promptArn,
      description: props.description,
    });
    this.promptVersion = version.attrVersion;
  }
}
