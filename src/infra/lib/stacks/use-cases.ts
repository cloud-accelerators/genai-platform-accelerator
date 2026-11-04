import * as cdk from "aws-cdk-lib";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { Construct } from "constructs";
import { AcceleratorConfig } from "../config";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { sharedUtilsLayer } from "../shared-utils-layer";
import { FoundationOutputs } from "./foundation";
import { OrchestrationOutputs } from "./orchestration";
import {
  AcceleratorPrompt,
  SimpleRagUseCase,
  BedrockAgentUseCase,
  StrandsUseCase,
  MultiAgentPipeline,
} from "../constructs";

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
  orchestrationOutputs: OrchestrationOutputs;
}

/**
 * Example use cases, one per runtime. Skip or customise for production.
 * The legacy bedrock-agent example is only deployed with
 * deployBedrockAgentExample: true (ADR-020).
 *
 * This stack shows how to use the Accelerator CDK constructs to register
 * use cases. Copy, rename, and customise for your own use cases.
 *
 * Deploy order: this stack depends on AcceleratorOrchestration (which depends on
 * Foundation, Security, Knowledge).
 *
 *   cdk deploy AcceleratorUseCases-dev --context env=dev
 */
export class AcceleratorUseCasesStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));

    const { foundationOutputs: fo, orchestrationOutputs: oo } = props;

    const powertoolsLayer = lambda.LayerVersion.fromLayerVersionArn(
      this, "PowertoolsLayer", POWERTOOLS_LAYER_ARN(this)
    );

    // ─────────────────────────────────────────────────────────────────────────
    // Prompt Management — CDK-managed versioned prompts
    //
    // AcceleratorPrompt creates a prompt in Bedrock Prompt Management and
    // publishes version 1 automatically. Pass promptId + promptVersion to any
    // use case construct. When you update the template text and want to publish
    // a new version, add a AcceleratorPromptVersion construct and update the
    // registry entry (no stack redeploy needed beyond this stack).
    //
    // Alternatively, use the Bedrock console to author and version prompts —
    // then paste the ID into promptId below. Both approaches work identically
    // at runtime.
    // ─────────────────────────────────────────────────────────────────────────
    const hrSystemPrompt = new AcceleratorPrompt(this, "HrSystemPrompt", {
      name: "accelerator-hr-assistant",
      description: "System prompt for the HR Policy Assistant use case",
      templateText: [
        "You are a trusted HR assistant for {{useCaseId}}.",
        "Answer questions ONLY using the provided HR policy documents.",
        "If the answer is not in the documents, say clearly:",
        "  \"I don't have that information in the current policy documents.\"",
        "Always cite the source document for every claim you make.",
        "Do not speculate, infer, or use general knowledge.",
        "Today is {{date}}. Responding to: {{userName}}.",
      ].join("\n"),
      inputVariables: ["useCaseId", "date", "userName"],
      tags: props.tags,
    });

    // ─────────────────────────────────────────────────────────────────────────
    // Example 1 — HR Policy Assistant (simple-rag)
    //
    // Documents are uploaded to S3, chunked and embedded by the ingestion
    // Lambda, and stored in the Accelerator vector store (OpenSearch or S3 Vectors).
    // The model is constrained to answer only from those documents.
    //
    // To seed documents at deploy time, uncomment seedDocumentsPath and point
    // it at a local directory containing PDFs or DOCX files.
    // ─────────────────────────────────────────────────────────────────────────
    new SimpleRagUseCase(this, "HrAssistant", {
      useCaseId:   "hr-assistant",
      displayName: "HR Policy Assistant",
      description: "Answers questions about HR policies, annual leave, and employee benefits",
      category:    "HR",

      // Use the CDK-managed versioned prompt above.
      // Swap to systemPrompt: "..." for quick iteration without Bedrock Prompt Management.
      promptId:      hrSystemPrompt.promptId,
      promptVersion: hrSystemPrompt.promptVersion,

      judgeGroundingMode:       "rag",
      judgeConfidenceThreshold: 4,
      enableSemanticCache:      true,

      // seedDocumentsPath: "../seed-docs/hr-assistant",

      registryTable:   fo.useCaseRegistryTable,
      knowledgeBucket: fo.knowledgeBucket,
    });

    // ─────────────────────────────────────────────────────────────────────────
    // Example 2 — IT Service Desk (bedrock-agent, legacy)
    //
    // Only deployed with deployBedrockAgentExample: true. Bedrock Agents
    // Classic is in maintenance mode, so accounts that haven't used it in the
    // past 12 months can't create agents (ADR-020).
    //
    // A Bedrock Agent with its own knowledge base. The agent decides at runtime
    // whether to query the KB or call action groups (ticket APIs, user lookup).
    // Runs asynchronously — clients poll GET /query/{requestId}.
    //
    // The agentInstruction explicitly restricts the agent to the KB so the
    // LLM-as-Judge grounding check can enforce the policy automatically.
    //
    // Its Bedrock knowledge base stores vectors in whichever store the
    // vectorStoreBackend created — an S3 Vectors index (default) or the
    // OpenSearch Serverless collection. With bedrock-kb neither exists, so the
    // example is skipped.
    // ─────────────────────────────────────────────────────────────────────────
    if (props.config.deployBedrockAgentExample && (fo.s3VectorBucketArn || fo.openSearchCollectionArn)) {
      new BedrockAgentUseCase(this, "ItServiceDesk", {
        useCaseId:   "it-service-desk",
        displayName: "IT Service Desk",
        description: "Answers IT questions and raises support tickets using the IT knowledge base",
        category:    "IT",

        agentInstruction: [
          "You are an IT service desk assistant.",
          "You MUST answer using only the IT knowledge base. Do not use general knowledge.",
          "If the answer is not in the knowledge base:",
          "  1. Tell the user clearly that you could not find the answer.",
          "  2. Offer to raise a support ticket on their behalf.",
          "Never invent solutions or reference documentation you have not retrieved.",
        ].join("\n"),

        embeddingModelId:         props.config.embeddingModelId,
        judgeGroundingMode:       "rag",
        judgeConfidenceThreshold: 3,
        enableSemanticCache:      false, // disabled — agent may raise tickets on cache hit

        registryTable:           fo.useCaseRegistryTable,
        knowledgeBucket:         fo.knowledgeBucket,
        s3VectorBucketArn:       fo.s3VectorBucketArn,
        openSearchCollectionArn: fo.openSearchCollectionArn,
      });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // Example 3 — Research Assistant (strands)
    //
    // A Strands agent that can query multiple knowledge bases, synthesise
    // findings, and use additional tools. The handler at
    // services/use-cases/research-assistant/src/handler.py contains
    // the tool definitions and agent logic.
    //
    // For judgeGroundingMode "rag" to work, the handler MUST populate
    // RuntimeResult.chunks with the retrieved texts. See the handler for details.
    // ─────────────────────────────────────────────────────────────────────────
    new StrandsUseCase(this, "ResearchAssistant", {
      useCaseId:   "research-assistant",
      displayName: "Research Assistant",
      description: "Synthesises answers from multiple knowledge base sources",
      category:    "Research",

      handlerPath: "../services/use-cases/research-assistant",
      knowledgeIndexName: "research-assistant",

      judgeGroundingMode:       "rag",
      judgeConfidenceThreshold: 3,
      enableSemanticCache:      false,

      registryTable:    fo.useCaseRegistryTable,
      powertoolsLayer,
      sharedUtilsLayer: sharedUtilsLayer(this),
      vpc:              fo.vpc,
      securityGroup:    fo.lambdaSg,
      sharedEnv:        oo.sharedEnv,
    });

    // ─────────────────────────────────────────────────────────────────────────
    // Example 4 — HR Summary Formatter (simple-rag, pipeline step 2)
    //
    // Takes a draft HR answer and reformats it as a concise, professional
    // employee response. Used as the second step in the pipeline example below.
    // Can also be called directly as a standalone use case.
    // ─────────────────────────────────────────────────────────────────────────
    new SimpleRagUseCase(this, "HrSummarizer", {
      useCaseId:   "hr-summarizer",
      displayName: "HR Summary Formatter",
      description: "Reformats a draft HR answer as a concise, professional employee response",
      category:    "HR",

      systemPrompt: [
        "You are a professional HR communications specialist.",
        "Take the draft answer provided in the context and rewrite it as a clear,",
        "concise response suitable for an employee. Be direct and avoid jargon.",
      ].join(" "),

      judgeGroundingMode:       "coherence",
      judgeConfidenceThreshold: 3,
      enableSemanticCache:      false,

      registryTable:   fo.useCaseRegistryTable,
      knowledgeBucket: fo.knowledgeBucket,
    });

    // ─────────────────────────────────────────────────────────────────────────
    // Example 5 — HR Policy Q&A with Summary (pipeline)
    //
    // Demonstrates the pipeline runtime by chaining two simple-rag use cases:
    //   Step 1: hr-assistant  — retrieves the HR policy answer
    //   Step 2: hr-summarizer — reformats it as a polished employee response
    //
    // The pipeline runtime passes each step's answer as context to the next.
    // LLM-as-Judge runs once on the final step output.
    // ─────────────────────────────────────────────────────────────────────────
    new MultiAgentPipeline(this, "HrPolicyWithSummary", {
      useCaseId:   "hr-policy-with-summary",
      displayName: "HR Policy Q&A with Summary",
      description: "Retrieves the HR policy answer then reformats it as a polished employee response",
      category:    "HR",

      pipeline: [
        {
          stepId:      "retrieve",
          useCaseId:   "hr-assistant",
          description: "Retrieve the relevant HR policy and generate a draft answer",
        },
        {
          stepId:      "format",
          useCaseId:   "hr-summarizer",
          description: "Reformat the draft answer as a professional employee communication",
        },
      ],

      judgeGroundingMode:       "coherence",
      judgeConfidenceThreshold: 3,

      registryTable: fo.useCaseRegistryTable,
    });
  }
}
