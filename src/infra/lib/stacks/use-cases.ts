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
} from "../constructs";
import { resourceNames } from "../names";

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

      // seedDocumentsPath: "../seed-docs/hr-assistant",

      registryTable:   fo.useCaseRegistryTable,
      knowledgeBucket: fo.knowledgeBucket,
    });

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
    }

    // ─────────────────────────────────────────────────────────────────────────
    // Example 10 — Airline Assistant (strands and managed-agent, tools that act
    // for the signed-in user)
    //
    // A customer assistant for a made-up airline, Example Air, built twice on the
    // same tools: once as an agent in the shared AgentCore container, once on the
    // AgentCore Harness. It answers from the sample airline policy, gets a flight's
    // status and fares, and shows, changes, makes and cancels the signed-in
    // user's own bookings, asking them to confirm first. Those tools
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
            description: "Get a flight's status, times and gate, by flight number, such as EX101",
            arguments:   { flightNumber: { type: "string", description: "The flight number, such as EX101" } },
            required:    ["flightNumber"],
          },
          {
            name:        "list_flights",
            description: "List every flight of the airline, with its route, date, times, status and fares",
          },
        ],
      });

      // my-bookings: the signed-in user's own bookings. Seat changes, bookings
      // and cancellations are kept for 30 days in a table of this example's own
      const bookings = new dynamodb.Table(this, "AirlineBookings", {
        tableName:    names.name("example-airline-bookings"),
        partitionKey: { name: "callerId", type: dynamodb.AttributeType.STRING },
        sortKey:      { name: "bookingReference", type: dynamodb.AttributeType.STRING },
        timeToLiveAttribute: "ttl",
        billingMode:  dynamodb.BillingMode.PAY_PER_REQUEST,
        pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
        encryption:   dynamodb.TableEncryption.AWS_MANAGED,
        removalPolicy: cdk.RemovalPolicy.DESTROY,
      });
      const bookingsTool = new ExampleGatewayTool(this, "MyBookingsTool", {
        ...toolDefaults,
        targetName:      "my-bookings",
        description:     "The signed-in user's own bookings with the example airline",
        forSignedInUser: true,
        environment:     { BOOKINGS_TABLE: bookings.tableName },
        tools: [
          {
            name:        "get_my_bookings",
            description: "Get the user's bookings, with seats, flights and their status. Takes no user ID: "
                         + "the platform says who the user is",
          },
          {
            name:        "get_booking",
            description: "Get one of the user's bookings by its booking reference, such as EX1A2B3C",
            arguments:   { bookingReference: { type: "string", description: "The booking reference" } },
            required:    ["bookingReference"],
          },
          {
            name:        "change_seat",
            description: "Change the seat on one of the user's bookings, such as to 14C (rows 1 to 39, seats A to F)",
            arguments:   {
              bookingReference: { type: "string", description: "The booking reference" },
              seat:             { type: "string", description: "The new seat, such as 14C" },
            },
            required:    ["bookingReference", "seat"],
          },
          {
            name:        "book_flight",
            description: "Book the user on a flight. Only after the user has confirmed the flight, date, fare, "
                         + "price and seat. Nothing is charged",
            arguments:   {
              flightNumber: { type: "string", description: "The flight number, such as EX404" },
              fare:         { type: "string", description: "Standard or Flex; Standard if not given" },
              seat:         { type: "string", description: "A seat, such as 14C; one is given if not" },
            },
            required:    ["flightNumber"],
          },
          {
            name:        "cancel_booking",
            description: "Cancel one of the user's bookings. Only after the user has confirmed which one. "
                         + "Nothing is refunded",
            arguments:   { bookingReference: { type: "string", description: "The booking reference" } },
            required:    ["bookingReference"],
          },
        ],
      });
      bookings.grantReadWriteData(bookingsTool.lambdaFunction);

      const airline = {
        description: "Example Air's customer assistant: baggage and fees from the policy, flight status, "
                     + "and your own bookings: seats, new bookings and cancellations",
        allowedGroups: ["*"],
        suggestedQuestions: [
          "What are my bookings, and is my next flight on time?",
          "Change my seat on the Lisbon flight to 14C.",
          "Book me on a flight to Paris.",
          "How much checked baggage can I take, and what does an extra bag cost?",
        ],
        category:     "Customer service",
        knowledgeIndexName: "airline-assistant",
        allowedTools: ["gateway:flight-status", "gateway:my-bookings"],
        enableLlmJudge: false,
        registryTable: fo.useCaseRegistryTable,
      };
      const airlinePrompt = (search: string) => [
        "You are the customer assistant of Example Air, a made-up airline.",
        `${search} for questions about baggage, fees, changes and check-in, and follow the policy, citing it.`,
        "Use your tools for the customer's own bookings, seat changes, flights, fares and flight status,",
        "never guesses or memory.",
        "Before booking or cancelling, say exactly what you'll do (for a booking: the flight, date, fare, price",
        "and seat, or that a seat is given if they haven't chosen one) and ask the customer to confirm.",
        "Book or cancel only once they've said yes to that.",
        "Change a seat as soon as the customer asks for one, without asking again, since it's free and can be",
        "changed back, unless it's in row 1, 12 or 13: those cost extra, so say so and ask first.",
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
