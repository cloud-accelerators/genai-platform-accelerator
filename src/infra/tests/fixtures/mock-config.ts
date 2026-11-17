import { AcceleratorConfig } from '../../lib/config';

export const mockConfig: AcceleratorConfig = {
  region: 'eu-west-1',
  // The resource names the tests check start with this
  appName: 'accelerator',
  tags: { Project: 'GenAI-Accelerator', Application: 'GenAI-Platform', Owner: 'platform-team', CostCentre: 'platform-engineering', ManagedBy: 'CDK', DataClassification: 'Internal' },
  vpcId: 'vpc-12345678',
  vpcCidrBlock: '10.0.0.0/16',
  privateSubnetIds: ['subnet-aaa111', 'subnet-bbb222'],
  availabilityZones: ['eu-west-1a', 'eu-west-1b'],
  privateSubnetRouteTableIds: ['rtb-aaa111', 'rtb-bbb222'],

  bedrockModelId: 'anthropic.claude-3-sonnet-20240229-v1:0',
  judgeModelId: 'anthropic.claude-3-haiku-20240307-v1:0',
  embeddingModelId: 'amazon.titan-embed-text-v1',

  similarityThreshold: 0.92,
  judgeConfidenceThreshold: 3,
  ragTopK: 5,
  maxTokens: 2048,
  chunkSize: 512,
  chunkOverlap: 50,
  defaultChunkStrategy: 'semantic',

  enableSemanticCache: true,
  enableLlmJudge: true,
  enableHitlEscalation: true,
  enableStreaming: true,
  enableConversationMemory: true,
  maxConversationTurns: 20,

  globalDailyTokenBudget: 1000000,
  perUserDailyTokenBudget: 50000,
  costAlertThresholdUsd: 100,

  guardrail: {
    deniedTopics: ['competitor-pricing'],
    competitorNames: ['CompetitorA'],
    enableGrounding: true,
    piiTypesToBlock: ['US_SOCIAL_SECURITY_NUMBER'],
    piiTypesToAnonymize: ['EMAIL', 'PHONE'],
  },

  useCases: [
    {
      id: 'hr-assistant',
      name: 'HR Assistant',
      description: 'Answers HR policy questions',
      runtime: 'simple-rag',
      knowledgeIndexName: 'hr-knowledge',
      enableSemanticCache: true,
    },
  ],

  vectorStoreBackend: 's3vectors',
  networkMode: 'regional-waf',
  authMode: 'cognito',

  evaluationSchedule: 'cron(0 2 * * ? *)',
  goldenDatasetS3Key: 'eval/golden-dataset.jsonl',
  alarmEmailAddress: 'platform@example.com',
  hitlNotificationEmail: 'hitl@example.com',
};
