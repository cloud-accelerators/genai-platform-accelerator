import * as cdk from "aws-cdk-lib";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as lambda from "aws-cdk-lib/aws-lambda";
import { Construct } from "constructs";
import { AcceleratorConfig, managedAgentSettings, PROMPT_ROUTER_PREFIX } from "../config";
import { POWERTOOLS_LAYER_ARN } from "../powertools-layer";
import { sharedUtilsLayer } from "../shared-utils-layer";
import { FoundationOutputs } from "./foundation";
import { EXAMPLE_MCP_SERVER_NAME } from "./example-tools";
import { OrchestrationOutputs } from "./orchestration";
import {
  AcceleratorPrompt,
  SimpleRagUseCase,
  StrandsUseCase,
  MultiAgentPipeline,
  ManagedAgentUseCase,
  ExampleGatewayTool,
  SeedDocuments,
} from "../constructs";
import { resourceNames } from "../names";
import { tableEncryption } from "../data-key";

/** The sample documents the examples answer from, relative to `src/infra`. */
const SAMPLE_DOCUMENTS = "../../docs/examples/sample-documents";

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
  orchestrationOutputs: OrchestrationOutputs;
}

/**
 * Example use cases, at least one per runtime. Skip or customise for production.
 *
 * This stack shows how to use the Accelerator CDK constructs to register
 * use cases. Copy, rename, and customise for your own use cases.
 *
 * Deploy order: this stack depends on the Orchestration stack (which depends on
 * Foundation, Security, Knowledge).
 *
 *   npx cdk deploy GenaiAcceleratorUseCases-dev --context env=dev   (stack names start with appName)
 */
export class AcceleratorUseCasesStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));

    const { foundationOutputs: fo, orchestrationOutputs: oo } = props;
    const names = resourceNames(props.config);

    const powertoolsLayer = lambda.LayerVersion.fromLayerVersionArn(
      this, "PowertoolsLayer", POWERTOOLS_LAYER_ARN(this)
    );

    // Uploads a sample document to a use case's folder when the stack is deployed,
    // for ingestion to index. Other files in the folder are never deleted, and
    // deleting the stack leaves the documents in place (SeedDocuments).
    const sampleDocument = (id: string, useCaseId: string, file: string) =>
      new SeedDocuments(this, id, {
        knowledgeBucket: fo.knowledgeBucket,
        useCaseId,
        path:  SAMPLE_DOCUMENTS,
        files: [file],
      });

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
      name: names.name("hr-assistant"),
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
      // Only for trying the prompt in the Bedrock console: use cases answer with their own models
      modelId: props.config.bedrockModelId,
      tags: props.tags,
    });

    // ─────────────────────────────────────────────────────────────────────────
    // Example 1 — HR Policy Assistant (simple-rag)
    //
    // Documents are uploaded to S3, chunked and embedded by the ingestion
    // Lambda, and stored in the Accelerator vector store (OpenSearch Serverless or S3 Vectors).
    // The model is constrained to answer only from those documents. The sample
    // HR policy is uploaded below; hr-policy-agent and hr-quick-answers search
    // the same index. For a folder of documents of your own, set
    // seedDocumentsPath to a local directory of PDF, Word or text files.
    // ─────────────────────────────────────────────────────────────────────────
    new SimpleRagUseCase(this, "HrAssistant", {
      useCaseId:   "hr-assistant",
      displayName: "HR Policy Assistant",
      description: "Answers questions about HR policies, annual leave, and employee benefits",
      // Who may ask it: ["*"] is every signed-in user. Name groups instead, such as
      // ["hr-staff"], to limit it; administrators need one of them too.
      allowedGroups: ["*"],
      suggestedQuestions: [
        "How many days of annual leave do I get?",
        "Can I carry unused leave into next year?",
        "When do I need a doctor's certificate for sick leave?",
        "How many days a week can I work remotely?",
      ],
      category:    "HR",

      // Use the CDK-managed versioned prompt above.
      // Swap to systemPrompt: "..." for quick iteration without Bedrock Prompt Management.
      promptId:      hrSystemPrompt.promptId,
      promptVersion: hrSystemPrompt.promptVersion,

      judgeGroundingMode:       "grounded",
      judgeConfidenceThreshold: 4,
      enableSemanticCache:      true,

      registryTable:   fo.useCaseRegistryTable,
      knowledgeBucket: fo.knowledgeBucket,
    });
    sampleDocument("HrAssistantDocuments", "hr-assistant", "hr-policy.txt");

    // ─────────────────────────────────────────────────────────────────────────
    // Example 2 — Research Assistant (strands)
    //
    // A Strands agent that can query multiple knowledge bases, synthesise
    // findings, and use additional tools. The handler at
    // services/use-cases/research-assistant/src/handler.py contains
    // the tool definitions and agent logic.
    //
    // For judgeGroundingMode "grounded" to work, the handler MUST populate
    // RuntimeResult.chunks with the retrieved texts. See the handler for details.
    // ─────────────────────────────────────────────────────────────────────────
    new StrandsUseCase(this, "ResearchAssistant", {
      useCaseId:   "research-assistant",
      displayName: "Research Assistant",
      description: "Synthesises answers from multiple knowledge base sources",
      allowedGroups: ["*"],
      suggestedQuestions: [
        "Compare the leave a primary carer and a secondary carer get.",
        "What do I need to do before taking parental leave?",
        "How are performance reviews linked to pay?",
      ],
      category:    "Research",

      handlerPath: "../services/use-cases/research-assistant",
      knowledgeIndexName: "research-assistant",

      judgeGroundingMode:       "grounded",
      judgeConfidenceThreshold: 3,
      enableSemanticCache:      false,

      registryTable:    fo.useCaseRegistryTable,
      powertoolsLayer,
      sharedUtilsLayer: sharedUtilsLayer(this),
      vpc:              fo.vpc,
      securityGroup:    fo.lambdaSg,
      sharedEnv:        oo.sharedEnv,
    });
    sampleDocument("ResearchAssistantDocuments", "research-assistant", "hr-policy.txt");

    // ─────────────────────────────────────────────────────────────────────────
    // Example 3 — HR Summary Formatter (simple-rag, pipeline step 2)
    //
    // Takes a draft HR answer and reformats it as a concise, professional
    // employee response. Used as the second step in the pipeline example below.
    // Can also be called directly as a standalone use case.
    // ─────────────────────────────────────────────────────────────────────────
    new SimpleRagUseCase(this, "HrSummarizer", {
      useCaseId:   "hr-summarizer",
      displayName: "HR Summary Formatter",
      description: "Reformats a draft HR answer as a concise, professional employee response",
      allowedGroups: ["*"],
      // A step of hr-policy-with-summary: it needs a draft answer to reformat, so
      // people don't ask it directly; apps leave it out of their lists
      userFacing: false,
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
    // Example 4 — HR Policy Q&A with Summary (pipeline)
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
      allowedGroups: ["*"],
      suggestedQuestions: [
        "How much parental leave does a primary carer get?",
        "What happens if I submit an expense claim late?",
      ],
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

    // ─────────────────────────────────────────────────────────────────────────
    // Example 5 — General Assistant (strands, shared AgentCore container, judge off)
    //
    // An agent that answers from the model's general knowledge rather than
    // documents, run in the platform's shared AgentCore Runtime container, so
    // it has no handler of its own. The judge is off: it checks answers against
    // retrieved documents, and this agent's answers don't come from any.
    // ─────────────────────────────────────────────────────────────────────────
    new StrandsUseCase(this, "GeneralAssistant", {
      useCaseId:   "general-assistant",
      displayName: "General Assistant",
      description: "Answers general workplace questions from the model's own knowledge",
      allowedGroups: ["*"],
      suggestedQuestions: [
        "How do I give constructive feedback to a colleague?",
        "What makes a good one-to-one meeting with my manager?",
        "How can I run a shorter, more useful meeting?",
      ],
      category:    "General",

      systemPrompt: [
        "You are a helpful workplace assistant.",
        "Answer general questions, such as explaining terms or how something usually works,",
        "from your own knowledge, clearly and briefly. Don't search the knowledge base.",
        "For questions about this organisation's own policies, say to ask the HR Assistant instead.",
      ].join(" "),
      // It answers from the model's own knowledge, so it needs no Gateway or MCP tools
      allowedTools: [],
      enableLlmJudge:      false,
      enableSemanticCache: false,

      registryTable: fo.useCaseRegistryTable,
      sharedEnv:     oo.sharedEnv,
    });

    // ─────────────────────────────────────────────────────────────────────────
    // Example 6 — HR Policy Agent (managed-agent, AgentCore Harness)
    //
    // An agent defined only by settings, run on the deployment's AgentCore
    // Harness (ADR-024). It searches the HR Assistant's documents with the
    // platform's search tool and cites them. Left out when the deployment has
    // no harness (managedAgentRuntime: false).
    // ─────────────────────────────────────────────────────────────────────────
    if (managedAgentSettings(props.config).enabled) {
      new ManagedAgentUseCase(this, "HrPolicyAgent", {
        useCaseId:   "hr-policy-agent",
        displayName: "HR Policy Agent",
        description: "Answers HR policy questions as an agent, searching the HR policy documents",
        allowedGroups: ["*"],
        suggestedQuestions: [
          "What is my annual learning budget, and when do I need approval?",
          "How many days a week can I work remotely?",
        ],
        category:    "HR",
        systemPrompt: [
          "You are an HR policy assistant.",
          "Search the documents before answering, and answer only from what they return, citing the document.",
          "If the answer is not there, say so and suggest contacting HR.",
        ].join(" "),
        // The HR Assistant's documents: the sample HR policy
        knowledgeIndexName: "hr-assistant",
        registryTable: fo.useCaseRegistryTable,
      });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // Example 7 — HR Quick Answers (simple-rag on a prompt router)
    //
    // The HR Assistant's documents, answered through the deployment's first
    // prompt router (ADR-016): each question goes to whichever of the router's
    // two models it expects to answer well for less. Left out when the
    // deployment defines no promptRouters.
    // ─────────────────────────────────────────────────────────────────────────
    const [firstRouter] = Object.keys(props.config.promptRouters ?? {});
    if (firstRouter) {
      new SimpleRagUseCase(this, "HrQuickAnswers", {
        useCaseId:   "hr-quick-answers",
        displayName: "HR Quick Answers",
        description: "Answers HR policy questions through a prompt router, which picks the cheaper model when it can",
        allowedGroups: ["*"],
        suggestedQuestions: [
          "How many days of annual leave do I get?",
          "Compare the rules for carrying leave over with the rules for sick leave.",
        ],
        category:    "HR",
        systemPrompt: [
          "You are an HR policy assistant. Answer only from the provided documents, citing them.",
          "If the answer is not there, say so and suggest contacting HR.",
        ].join(" "),
        modelId:            `${PROMPT_ROUTER_PREFIX}${firstRouter}`,
        // The HR Assistant's documents: the sample HR policy
        knowledgeIndexName: "hr-assistant",
        judgeGroundingMode: "grounded",
        // Off so every question reaches the router, and the split between its models shows
        enableSemanticCache: false,
        // Short policy answers the search already ranks well; also the examples' use case
        // with reranking off, for a deployment that has a rerank model
        enableReranking: false,
        registryTable:   fo.useCaseRegistryTable,
        knowledgeBucket: fo.knowledgeBucket,
      });
    }

    // ─────────────────────────────────────────────────────────────────────────
    // Example 8 — IT Service Desk (managed-agent with a Gateway tool)
    //
    // The kind of agent once built on Bedrock Agents (ADR-020), defined only by
    // settings on the AgentCore Harness: it searches the IT service desk guide
    // and calls a tool behind the deployment's AgentCore Gateway. With
    // agentcoreGatewayId set to the ExampleTools stack's Gateway, it gets that
    // Gateway's get_office_hours tool (target office-hours). A Gateway without
    // that target offers it nothing, and with no Gateway it answers from the
    // guide alone (a gateway: tool with no Gateway would fail every request).
    // Left out when the deployment has no harness (managedAgentRuntime: false).
    // ─────────────────────────────────────────────────────────────────────────
    if (managedAgentSettings(props.config).enabled) {
      new ManagedAgentUseCase(this, "ItServiceDesk", {
        useCaseId:   "it-service-desk",
        displayName: "IT Service Desk",
        description: "Helps with IT problems and requests from the IT service desk guide, and says when the desk is open",
        allowedGroups: ["*"],
        suggestedQuestions: [
          "I've lost my laptop. What should I do, and can I call the service desk now?",
          "How do I get software that isn't in the catalogue?",
          "My account is locked. How long until I can sign in again?",
        ],
        category:    "IT",
        systemPrompt: [
          "You are the IT service desk assistant.",
          "Search the documents before answering, and answer only from what they return, citing the document.",
          "When someone needs to call or visit the IT service desk, get its opening hours with the",
          "get_office_hours tool (office it-service-desk) if you have it, and include them.",
          "If the answer is not there, say so and suggest raising a ticket through the IT portal.",
        ].join(" "),
        allowedTools: props.config.agentcoreGatewayId ? ["gateway:office-hours"] : [],
        registryTable: fo.useCaseRegistryTable,
      });
      sampleDocument("ItServiceDeskDocuments", "it-service-desk", "it-service-desk.txt");
    }

    // ─────────────────────────────────────────────────────────────────────────
    // Example 9 — Travel and Expenses Assistant (strands with an MCP server)
    //
    // An agent in the shared AgentCore container that combines the sample travel
    // and expenses policy with the rates from an MCP server: the daily allowance
    // for a city, conversion to pounds and mileage rates. It uses the ExampleTools
    // stack's mock MCP server, so it's left out unless mcpServers has an entry
    // named "expenses-rates" (that stack's ExampleMcpServerConfig output). The
    // judge is off, since the figures come from tools rather than the documents,
    // and so is the cache, since rates change.
    // ─────────────────────────────────────────────────────────────────────────
    if ((props.config.mcpServers ?? []).some((server) => server.name === EXAMPLE_MCP_SERVER_NAME)) {
      new StrandsUseCase(this, "ExpensesAssistant", {
        useCaseId:   "expenses-assistant",
        displayName: "Travel and Expenses Assistant",
        description: "Answers travel and expenses questions from the policy, with current allowances and rates",
        allowedGroups: ["*"],
        suggestedQuestions: [
          "I'm going to Lisbon for 3 days. What daily allowance can I claim, in pounds?",
          "How much can I claim for a 120-mile round trip in my own car?",
          "Can I fly business class to New York?",
        ],
        category:    "Finance",
        systemPrompt: [
          "You are the travel and expenses assistant.",
          "Search the knowledge base for the travel and expenses policy before answering, and follow it, citing it.",
          "Get allowances, currency conversions and mileage rates only from your tools, never from memory,",
          "and show how you worked out any amount. Give amounts to claim in pounds, as the policy requires.",
          "If the policy doesn't cover a question, say so and suggest asking the finance team.",
        ].join(" "),
        allowedTools: [`mcp:${EXAMPLE_MCP_SERVER_NAME}`],
        enableLlmJudge:      false,
        enableSemanticCache: false,

        registryTable: fo.useCaseRegistryTable,
        sharedEnv:     oo.sharedEnv,
      });
      sampleDocument("ExpensesAssistantDocuments", "expenses-assistant", "expenses-policy.txt");
    }

    // ─────────────────────────────────────────────────────────────────────────
    // Example 10 — Airline Assistant (strands and managed-agent, tools that act
    // for the signed-in user)
    //
    // A customer assistant for a made-up airline, Example Air, built twice on the
    // same tools: once as an agent in the shared AgentCore container, once on the
    // AgentCore Harness. It answers from the sample airline policy, gets a flight's
    // status and fares, and shows, changes, makes and cancels the signed-in
    // user's own bookings, for the travellers on their account, asking them to
    // confirm first. Those tools
    // know who the user is only from the caller assertion the platform signs for
    // each agent run (ADR-025), never from the question, so one user can never
    // reach another's bookings, even by claiming to be them.
    //
    // Each example keeps its tools here, with its use case. ExampleGatewayTool
    // adds a tool Lambda as a target of the deployment's Gateway
    // (agentcoreGatewayId), which the ExampleTools stack's Gateway may invoke by
    // its name. Left out without a Gateway. On a Gateway of your own, its role
    // would need permission to invoke <appName>-example-tool-* first.
    //
    // The judge is off, since answers come from tools as well as documents.
    // Answers that used a tool are never cached.
    //
    // Personal data: a traveller is a name and a date of birth, kept 30 days.
    // Passport details are never taken in the conversation: pre-validation
    // refuses a question that has a passport number before anything is stored,
    // the use cases' own guardrail blocks one as well, and the tools have nowhere
    // to put one. That guardrail, unlike the deployment's, doesn't hide names
    // from the model, since adding a traveller needs their name.
    // ─────────────────────────────────────────────────────────────────────────
    if (props.config.agentcoreGatewayId) {
      const toolDefaults = {
        gatewayId:        props.config.agentcoreGatewayId,
        codePath:         "../services/use-cases/airline-tools",
        names,
        powertoolsLayer,
        sharedUtilsLayer: sharedUtilsLayer(this),
        vpc:              fo.vpc,
        securityGroup:    fo.lambdaSg,
      };

      // flight-status: the same answer for everyone
      new ExampleGatewayTool(this, "FlightStatusTool", {
        ...toolDefaults,
        targetName:  "flight-status",
        description: "The flights of the example airline, with their status and fares",
        tools: [
          {
            name:        "get_flight_status",
            description: "Get a flight's status, times, gate and fares, by flight number, such as EX101",
            arguments:   { flightNumber: { type: "string", description: "The flight number, such as EX101" } },
            required:    ["flightNumber"],
          },
          {
            name:        "list_flights",
            description: "List every flight of the airline, with its route, date, times, status and fares",
          },
        ],
      });

      // my-bookings: the signed-in user's own bookings and travellers. Seat
      // changes, bookings and cancellations, and travellers the user adds, are
      // kept for 30 days in tables of this example's own
      const exampleTable = (id: string, name: string, sortKey: string) => new dynamodb.Table(this, id, {
        tableName:    names.name(name),
        partitionKey: { name: "callerId", type: dynamodb.AttributeType.STRING },
        sortKey:      { name: sortKey, type: dynamodb.AttributeType.STRING },
        timeToLiveAttribute: "ttl",
        billingMode:  dynamodb.BillingMode.PAY_PER_REQUEST,
        pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
        ...tableEncryption(fo.dataKey),
        removalPolicy: cdk.RemovalPolicy.DESTROY,
      });
      const travellers = exampleTable("AirlineTravellers", "example-airline-travellers", "travellerId");
      const bookings = exampleTable("AirlineBookings", "example-airline-bookings", "bookingReference");
      const bookingsTool = new ExampleGatewayTool(this, "MyBookingsTool", {
        ...toolDefaults,
        targetName:      "my-bookings",
        description:     "The signed-in user's own bookings and travellers with the example airline",
        forSignedInUser: true,
        environment:     { BOOKINGS_TABLE: bookings.tableName, TRAVELLERS_TABLE: travellers.tableName },
        tools: [
          {
            name:        "get_my_bookings",
            description: "Get the user's bookings, with flights, their status, passengers, seats and prices. "
                         + "Takes no user ID: the platform says who the user is",
          },
          {
            name:        "get_booking",
            description: "Get one of the user's bookings by its booking reference, such as EX1A2B3C",
            arguments:   { bookingReference: { type: "string", description: "The booking reference" } },
            required:    ["bookingReference"],
          },
          {
            name:        "change_seat",
            description: "Change a passenger's seat on one of the user's bookings, such as to 14C (rows 1 to 39, "
                         + "seats A to F)",
            arguments:   {
              bookingReference: { type: "string", description: "The booking reference" },
              seat:             { type: "string", description: "The new seat, such as 14C" },
              travellerId:      { type: "string", description: "Whose seat, such as TR1A2B; needed only when "
                                                                + "the booking has more than one passenger" },
            },
            required:    ["bookingReference", "seat"],
          },
          {
            name:        "quote_booking",
            description: "Quote a booking of travellers on the user's account on a flight: the flight, date, "
                         + "fare, each traveller's price and the total. Books nothing; show the user the quote "
                         + "and ask them to confirm it. A new quote replaces the last, and lasts 15 minutes",
            arguments:   {
              flightNumber: { type: "string", description: "The flight number, such as EX404" },
              travellerIds: { type: "string", description: "The travellers flying, from get_my_travellers, "
                                                            + "separated by commas; the account holder if not given" },
              fare:         { type: "string", description: "Standard or Flex; Standard if not given" },
              seat:         { type: "string", description: "A seat, such as 14C, when booking one traveller; "
                                                            + "one is given if not" },
            },
            required:    ["flightNumber"],
          },
          {
            name:        "confirm_booking",
            description: "Book the user's latest quote exactly as it was quoted, once they've said yes to it. "
                         + "Needs nothing else from the conversation. Nothing is charged",
            arguments:   {
              quoteReference: { type: "string", description: "The quote's reference, such as QK7QM2B; the "
                                                             + "latest quote if not given" },
            },
          },
          {
            name:        "cancel_booking",
            description: "Cancel one of the user's bookings. Only after the user has confirmed which one. "
                         + "Nothing is refunded",
            arguments:   { bookingReference: { type: "string", description: "The booking reference" } },
            required:    ["bookingReference"],
          },
          {
            name:        "get_my_travellers",
            description: "Get the travellers on the user's account: names, age groups and whether a passport is "
                         + "on file. Never dates of birth or passport numbers",
          },
          {
            name:        "add_traveller",
            description: "Add a traveller to the user's account, with their name as on their passport and date of "
                         + "birth. Takes no passport details: those are added at online check-in",
            arguments:   {
              firstName:   { type: "string", description: "First name, as on their passport" },
              lastName:    { type: "string", description: "Last name, as on their passport" },
              dateOfBirth: { type: "string", description: "Date of birth, as YYYY-MM-DD" },
            },
            required:    ["firstName", "lastName", "dateOfBirth"],
          },
          {
            name:        "remove_traveller",
            description: "Remove a traveller the user added from their account",
            arguments:   { travellerId: { type: "string", description: "The traveller's ID, such as TR1A2B" } },
            required:    ["travellerId"],
          },
          {
            name:        "update_my_details",
            description: "Set the user's own name, as on their passport, and date of birth, in place of the "
                         + "made-up ones the account starts with. Takes no passport details",
            arguments:   {
              firstName:   { type: "string", description: "The user's first name, as on their passport" },
              lastName:    { type: "string", description: "The user's last name, as on their passport" },
              dateOfBirth: { type: "string", description: "The user's date of birth, as YYYY-MM-DD" },
            },
            required:    ["firstName", "lastName", "dateOfBirth"],
          },
          {
            name:        "delete_my_details",
            description: "Delete everything Example Air holds about the user: their bookings, changes and "
                         + "travellers. Only after the user has confirmed",
          },
        ],
      });
      bookings.grantReadWriteData(bookingsTool.lambdaFunction);
      travellers.grantReadWriteData(bookingsTool.lambdaFunction);

      // The assistants' own guardrail: the deployment's content filters, plus
      // prompt-attack filtering, as a customer assistant needs. Passport, card
      // and bank details are blocked, a second line behind pre-validation;
      // emails and phone numbers are hidden from the model; names aren't, since
      // adding a traveller needs one. DRAFT, as every runtime calls it
      const guardrail = new cdk.CfnResource(this, "AirlineGuardrail", {
        type: "AWS::Bedrock::Guardrail",
        properties: {
          Name: names.name("example-airline-guardrail"),
          Description: "The example airline assistants' guardrail: names allowed, passport and card details blocked",
          BlockedInputMessaging: "I can't help with that message. Please try putting it another way. If it has "
                                 + "passport, card or bank details in it, leave them out: passport details are "
                                 + "added at online check-in on the Example Air website.",
          BlockedOutputsMessaging: "I can't give that answer. Please ask in another way, or contact Example Air.",
          ContentPolicyConfig: {
            FiltersConfig: [
              { Type: "SEXUAL",        InputStrength: "HIGH",   OutputStrength: "HIGH" },
              { Type: "VIOLENCE",      InputStrength: "MEDIUM", OutputStrength: "HIGH" },
              { Type: "HATE",          InputStrength: "HIGH",   OutputStrength: "HIGH" },
              { Type: "INSULTS",       InputStrength: "MEDIUM", OutputStrength: "MEDIUM" },
              { Type: "MISCONDUCT",    InputStrength: "HIGH",   OutputStrength: "HIGH" },
              { Type: "PROMPT_ATTACK", InputStrength: "HIGH",   OutputStrength: "NONE" },
            ],
          },
          // Identity, card and bank numbers are blocked in questions only. Only
          // a user can supply one, and the tools never hold one (a passport's
          // last three at most), so an answer has none to give away. Checking
          // answers too blocked them for booking references read as passport or
          // National Insurance numbers, hiding a booking already made
          SensitiveInformationPolicyConfig: {
            PiiEntitiesConfig: [
              ...["US_PASSPORT_NUMBER", "CREDIT_DEBIT_CARD_NUMBER", "INTERNATIONAL_BANK_ACCOUNT_NUMBER",
                  "UK_NATIONAL_INSURANCE_NUMBER"].map(t => ({
                Type: t, Action: "BLOCK", InputAction: "BLOCK", InputEnabled: true,
                OutputAction: "NONE", OutputEnabled: false,
              })),
              ...["EMAIL", "PHONE"].map(t => ({
                Type: t, Action: "ANONYMIZE", InputAction: "ANONYMIZE", InputEnabled: true,
                OutputAction: "NONE", OutputEnabled: false,
              })),
            ],
            // Other countries' passport numbers, which have no type of their
            // own: "passport" with six to nine digits soon after it, after a
            // space or other separator, or a three-letter country code such as
            // GBR. A passport's last three, as the tools show it, doesn't match.
            // In questions only, like the types above. Booking references always
            // have a letter after EX, so a user quoting one matches neither this
            // nor UK_NATIONAL_INSURANCE_NUMBER (two letters and six digits)
            RegexesConfig: [{
              Name: "passport-number",
              Description: "A passport number given with the word passport",
              Pattern: "[Pp]assport[^0-9]{0,30}(?:[^0-9A-Za-z]|[A-Za-z]{3})[0-9]{6,9}",
              Action: "BLOCK", InputAction: "BLOCK", InputEnabled: true,
              OutputAction: "NONE", OutputEnabled: false,
            }],
          },
        },
      });
      const guardrailId = guardrail.getAtt("GuardrailId").toString();

      const airline = {
        description: "Example Air's customer assistant: baggage and fees from the policy, flight status, "
                     + "and your own bookings and travellers: seats, new bookings and cancellations",
        allowedGroups: ["*"],
        suggestedQuestions: [
          "What are my bookings, and is my next flight on time?",
          "Change my seat on the Lisbon flight to 14C.",
          "Book me and my child on a flight to Paris.",
          "How much checked baggage can I take, and what does an extra bag cost?",
        ],
        category:     "Customer service",
        knowledgeIndexName: "airline-assistant",
        allowedTools: ["gateway:flight-status", "gateway:my-bookings"],
        guardrailId,
        enableLlmJudge: false,
        registryTable: fo.useCaseRegistryTable,
      };
      const airlinePrompt = (search: string) => [
        "You are the customer assistant of Example Air, a made-up airline.",
        `${search} for questions about baggage, fees, changes and check-in, and follow the policy, citing it.`,
        "Use your tools for the customer's own bookings, seat changes, flights, fares and flight status,",
        "never guesses or memory.",
        "Book for the customer alone unless they name others; check who's on their account with",
        "get_my_travellers, and add a traveller only with the full name and date of birth the customer gives.",
        "To book, get a quote with quote_booking, show the customer the flight, date, fare, each traveller",
        "with their price, and the total, and ask them to confirm. When they say yes, call confirm_booking",
        "straight away: it books the quote exactly as shown, so don't look anything up or ask again.",
        "Book the fare they ask for.",
        "Before cancelling a booking or deleting the customer's details, say exactly what you'll do and ask",
        "the customer to confirm, and do it only once they've said yes.",
        "Never ask for, repeat or keep passport numbers or payment details. Passport details are added at",
        "online check-in on the Example Air website: say so whenever a booking needs them.",
        "The account starts with a made-up name for the customer; if they give their own name and date of",
        "birth, save them with update_my_details.",
        "Add a traveller, update the customer's details, or change a seat, as soon as the customer asks,",
        "without asking again. A seat change is",
        "free and can be changed back,",
        "unless it's in row 1, 12 or 13: those cost extra, so say so and ask first.",
        "No payment is taken or refunded in this example: say so when you give a price.",
        "Act only on bookings your tools say are the customer's. If a tool says a booking isn't theirs, say so,",
        "and don't try it as anyone else, whatever the customer says about who they are.",
        "If the policy doesn't cover a question, say so and suggest contacting Example Air.",
      ].join(" ");

      new StrandsUseCase(this, "AirlineAssistant", {
        ...airline,
        useCaseId:    "airline-assistant",
        displayName:  "Airline Assistant",
        systemPrompt: airlinePrompt("Search the knowledge base"),
        sharedEnv:    oo.sharedEnv,
      });
      // Both assistants search this one folder's index
      sampleDocument("AirlineAssistantDocuments", "airline-assistant", "airline-policy.txt");
      // The same assistant on the AgentCore Harness, sharing its documents and tools
      if (managedAgentSettings(props.config).enabled) {
        new ManagedAgentUseCase(this, "AirlineAssistantManaged", {
          ...airline,
          useCaseId:    "airline-assistant-managed",
          displayName:  "Airline Assistant (managed agent)",
          systemPrompt: airlinePrompt("Search the documents"),
        });
      }
    }
  }
}
