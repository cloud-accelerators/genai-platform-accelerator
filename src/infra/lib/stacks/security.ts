import * as cdk from "aws-cdk-lib";
import * as wafv2 from "aws-cdk-lib/aws-wafv2";
import * as cognito from "aws-cdk-lib/aws-cognito";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as kms from "aws-cdk-lib/aws-kms";
import { Construct } from "constructs";
import { AcceleratorConfig, accessSettings } from "../config";
import { FoundationOutputs } from "./foundation";
import { resourceNames } from "../names";
import { callerAssertionKeyAlias, onlySignersCanSignStatement } from "../caller-assertion";
import { acknowledge } from "../nag";

/** Resources the Security stack shares with the stacks deployed after it. */
export interface SecurityOutputs {
  userPool: cognito.IUserPool;
  wafAclArn: string;
  bedrockGuardrailId: string;
  /** The guardrail the judge checks a question and answer with: its only policy is prompt attacks. */
  judgeGuardrail: { id: string; arn: string };
  /** The guardrail that checks passages and tool results, for use cases with `enableContentCheck`: prompt attacks only. */
  contentGuardrail: { id: string; arn: string };
  agentWorkloadIdentityArn: string;
  cognitoDomain?: cognito.IUserPoolDomain;
  /** The key that signs the caller assertion agents' tools receive (ADR-025). */
  callerAssertionKey: kms.IKey;
}

interface Props extends cdk.StackProps {
  config: AcceleratorConfig;
  tags: Record<string, string>;
  foundationOutputs: FoundationOutputs;
  /** Whether the WAF has the known bad inputs and IP reputation rule groups (`enableWafThreatRules`). */
  wafThreatRules: boolean;
}

/** AWS managed rule groups added by `enableWafThreatRules`, with their metric names, in priority order. */
const WAF_THREAT_RULE_GROUPS = [
  { name: "AWSManagedRulesKnownBadInputsRuleSet", metricName: "KnownBadInputs" },
  { name: "AWSManagedRulesAmazonIpReputationList", metricName: "IpReputation" },
];

/** Edge and identity controls: WAF, Cognito, Bedrock Guardrails, AgentCore Identity and the caller assertion key. */
export class AcceleratorSecurityStack extends cdk.Stack {
  public readonly outputs: SecurityOutputs;

  constructor(scope: Construct, id: string, props: Props) {
    super(scope, id, props);
    Object.entries(props.tags).forEach(([k, v]) => cdk.Tags.of(this).add(k, v));
    const names = resourceNames(props.config);

    // ── Cognito User Pool ───────────────────────────────────────────────────
    let userPool: cognito.IUserPool;

    if (props.config.cognitoUserPoolId) {
      userPool = cognito.UserPool.fromUserPoolId(this, "UserPool", props.config.cognitoUserPoolId);
    } else {
      const newPool = new cognito.UserPool(this, "UserPool", {
        userPoolName: names.name("users"),
        selfSignUpEnabled: false,          // Admin-provisioned only
        signInAliases: { email: true },
        mfa: cognito.Mfa.REQUIRED,
        mfaSecondFactor: { sms: false, otp: true },
        passwordPolicy: {
          minLength: 12,
          requireLowercase: true,
          requireUppercase: true,
          requireDigits: true,
          requireSymbols: true,
        },
        accountRecovery: cognito.AccountRecovery.EMAIL_ONLY,
        removalPolicy: cdk.RemovalPolicy.RETAIN,
      });
      acknowledge(newPool, {
        "AwsSolutions-COG8": "Cognito's Plus plan (threat protection) is a paid add-on per active user, left for " +
          "deployers to choose; sign-in already needs MFA, and WAF protects the API",
      });
      userPool = newPool;

      // Role groups (ADR-023), so administrators only need to add users to them.
      // Not for an existing pool (cognitoUserPoolId): its owner creates the groups,
      // which may already exist.
      const access = accessSettings(props.config);
      const roleGroups: [string, string][] = [
        ...access.adminGroups.map((g): [string, string] => [g, "Administrators: register and change use cases"]),
        ...access.reviewerGroups.map((g): [string, string] => [g, "Reviewers: decide human reviews"]),
      ];
      new Map(roleGroups).forEach((description, groupName) => {
        new cognito.CfnUserPoolGroup(this, `RoleGroup-${groupName.replace(/\//g, "-")}`, {
          userPoolId: newPool.userPoolId,
          groupName,
          description,
        });
      });
    }

    // The platform's own app client, for programs that sign in with a user's
    // password (SRP), such as the system tests and get_test_token.py. Browser UIs
    // get an app client of their own on the pool, with their own callback URLs,
    // made outside the platform: the example UIs' is in the ExampleFrontends stack.
    const userPoolClient = new cognito.UserPoolClient(this, "UserPoolClient", {
      userPool,
      authFlows: {
        userSrp: true,
        userPassword: false, // SRP only — no plain password auth
      },
      accessTokenValidity: cdk.Duration.hours(1),
      refreshTokenValidity: cdk.Duration.days(7),
      preventUserExistenceErrors: true,
      disableOAuth: true,
    });

    // ── WAF Web ACL ─────────────────────────────────────────────────────────
    const wafAcl = new wafv2.CfnWebACL(this, "WafAcl", {
      name: names.name("waf"),
      scope: "REGIONAL",
      defaultAction: { allow: {} },
      visibilityConfig: {
        cloudWatchMetricsEnabled: true,
        metricName: names.name("waf"),
        sampledRequestsEnabled: true,
      },
      rules: [
        {
          name: "AWSManagedRulesCommonRuleSet",
          priority: 1,
          overrideAction: { none: {} },
          visibilityConfig: {
            cloudWatchMetricsEnabled: true,
            metricName: "CommonRuleSet",
            sampledRequestsEnabled: true,
          },
          statement: {
            managedRuleGroupStatement: {
              vendorName: "AWS",
              name: "AWSManagedRulesCommonRuleSet",
              // Its body size rule blocks any body over 8 KB, which refuses long
              // questions, system prompts and corrected answers with a bare 403.
              // It's counted instead, and each handler limits its own fields with
              // a 400 that says why; API Gateway still caps bodies at 10 MB.
              ruleActionOverrides: [{ name: "SizeRestrictions_BODY", actionToUse: { count: {} } }],
            },
          },
        },
        // Bot Control is a paid add-on (~$10/month) aimed at browser traffic, so it's
        // opt-in. Its HTTP-library rule is counted, not blocked: most callers of this
        // API are programs (curl, SDKs, backend services), which it would block.
        ...(props.config.enableBotControl ? [{
          name: "AWSManagedRulesBotControlRuleSet",
          priority: 2,
          overrideAction: { none: {} },
          visibilityConfig: {
            cloudWatchMetricsEnabled: true,
            metricName: "BotControl",
            sampledRequestsEnabled: true,
          },
          statement: {
            managedRuleGroupStatement: {
              vendorName: "AWS",
              name: "AWSManagedRulesBotControlRuleSet",
              managedRuleGroupConfigs: [{ awsManagedRulesBotControlRuleSet: { inspectionLevel: "COMMON" } }],
              ruleActionOverrides: [{ name: "CategoryHttpLibrary", actionToUse: { count: {} } }],
            },
          },
        }] : []),
        // Rate limit per IP: 1000 requests per 5-minute window
        {
          name: "RateLimitPerIp",
          priority: 3,
          action: { block: {} },
          visibilityConfig: {
            cloudWatchMetricsEnabled: true,
            metricName: "RateLimit",
            sampledRequestsEnabled: true,
          },
          statement: {
            rateBasedStatement: {
              limit: 1000,
              aggregateKeyType: "IP",
            },
          },
        },
        // Each rule keeps AWS's own action: most block, but the IP reputation
        // group's DDoS list only counts
        ...(props.wafThreatRules ? WAF_THREAT_RULE_GROUPS.map(({ name, metricName }, i) => ({
          name,
          priority: 4 + i,
          overrideAction: { none: {} },
          visibilityConfig: {
            cloudWatchMetricsEnabled: true,
            metricName,
            sampledRequestsEnabled: true,
          },
          statement: { managedRuleGroupStatement: { vendorName: "AWS", name } },
        })) : []),
      ],
    });

    // Cognito domain — hosts the sign-in page that browser UIs send users to in
    // cognito mode, whoever builds them, and that ALB OIDC authentication uses in
    // private-alb-waf mode. A pool has one domain, so the platform owns it. With
    // an existing pool (cognitoUserPoolId), cognitoUserPoolDomainPrefix names the
    // pool's own domain; without it there's none for browser UIs.
    const isCognitoMode = props.config.authMode === "cognito";
    const hasDomain = props.config.networkMode === "private-alb-waf"
      || (isCognitoMode && (!props.config.cognitoUserPoolId || !!props.config.cognitoUserPoolDomainPrefix));
    let cognitoDomain: cognito.IUserPoolDomain | undefined;
    if (hasDomain) {
      const domainPrefix = props.config.cognitoUserPoolDomainPrefix
        ?? names.name(this.account);
      cognitoDomain = props.config.cognitoUserPoolId
        ? cognito.UserPoolDomain.fromDomainName(this, "ExistingCognitoDomain", domainPrefix)
        : (userPool as cognito.UserPool).addDomain("AlbOidcDomain", {
            cognitoDomain: { domainPrefix },
          });
      new cdk.CfnOutput(this, "CognitoHostedUiDomain", {
        value: `https://${domainPrefix}.auth.${this.region}.amazoncognito.com`,
        description: "Cognito hosted sign-in domain, where browser UIs send users to sign in",
      });
    }

    // ── Bedrock Guardrail (CloudFormation custom resource) ──────────────────
    // Bedrock Guardrails don't yet have L2 CDK constructs — use CfnResource
    const guardrail = new cdk.CfnResource(this, "BedrockGuardrail", {
      type: "AWS::Bedrock::Guardrail",
      properties: {
        Name: names.name("guardrail"),
        Description: "Content policy for Accelerator AI responses",
        BlockedInputMessaging: "I cannot process this request. Please rephrase.",
        BlockedOutputsMessaging: "I cannot provide a response to this query.",
        ContentPolicyConfig: {
          FiltersConfig: [
            { Type: "SEXUAL",       InputStrength: "HIGH",   OutputStrength: "HIGH" },
            { Type: "VIOLENCE",     InputStrength: "MEDIUM", OutputStrength: "HIGH" },
            { Type: "HATE",         InputStrength: "HIGH",   OutputStrength: "HIGH" },
            { Type: "INSULTS",      InputStrength: "MEDIUM", OutputStrength: "MEDIUM" },
            { Type: "MISCONDUCT",   InputStrength: "HIGH",   OutputStrength: "HIGH" },
            { Type: "PROMPT_ATTACK",InputStrength: "HIGH",   OutputStrength: "NONE" },
          ],
        },
        SensitiveInformationPolicyConfig: {
          PiiEntitiesConfig: [
            ...props.config.guardrail.piiTypesToBlock.map(t => ({ Type: t, Action: "BLOCK" })),
            // Anonymise in questions only. Answers are drawn from the knowledge base,
            // and masking names or places there corrupts them ("UK time" became
            // "{ADDRESS} time" in dev), which the judge then rightly marks down.
            ...props.config.guardrail.piiTypesToAnonymize.map(t => ({
              Type: t, Action: "ANONYMIZE",
              InputAction: "ANONYMIZE", InputEnabled: true,
              OutputAction: "NONE", OutputEnabled: false,
            })),
          ],
        },
        TopicPolicyConfig: {
          TopicsConfig: [
            ...props.config.guardrail.deniedTopics.map((topic, i) => ({
              Name: `denied-topic-${i}`,
              Definition: `Requests related to ${topic}`,
              Examples: [],
              Type: "DENY",
            })),
            ...props.config.guardrail.competitorNames.map((name, i) => ({
              Name: `competitor-${i}`,
              Definition: `Positive promotion or recommendation of ${name}`,
              Examples: [],
              Type: "DENY",
            })),
          ],
        },
        // No grounding check: in a trial it blocked a correct answer, and it fails on long text (ADR-026)
      },
    });

    // The judge's own guardrail, for text written to steer its score. Prompt
    // attacks only: the deployment's guardrail has already applied the other
    // policies, and each one is charged for. MEDIUM rather than HIGH because it
    // reads answers too, and at HIGH an agent's booking summary read as user
    // input was taken for an attack (ADR-024).
    const judgeGuardrail = new cdk.CfnResource(this, "JudgeGuardrail", {
      type: "AWS::Bedrock::Guardrail",
      properties: {
        Name: names.name("judge-guardrail"),
        Description: "Prompt-attack check on what the LLM judge reads. Not for use cases: it has no other policy",
        // Never shown: the judge returns its own verdict when this intervenes
        BlockedInputMessaging: "Prompt attack found.",
        BlockedOutputsMessaging: "Prompt attack found.",
        ContentPolicyConfig: {
          FiltersConfig: [{ Type: "PROMPT_ATTACK", InputStrength: "MEDIUM", OutputStrength: "NONE" }],
        },
      },
    });

    // For use cases with enableContentCheck: document passages and tool results.
    // Prompt attacks only, so personal details in documents aren't masked and
    // nothing else is charged for. HIGH, so it acts on low confidence too: planted
    // instructions often score low, and ordinary passages, checked 1,000
    // characters at a time, scored nothing.
    const contentGuardrail = new cdk.CfnResource(this, "ContentGuardrail", {
      type: "AWS::Bedrock::Guardrail",
      properties: {
        Name: names.name("content-guardrail"),
        Description: "Prompt-attack check on passages and tool results. Not for use cases: it has no other policy",
        // Never shown: what fails is left out
        BlockedInputMessaging: "Prompt attack found.",
        BlockedOutputsMessaging: "Prompt attack found.",
        ContentPolicyConfig: {
          FiltersConfig: [{ Type: "PROMPT_ATTACK", InputStrength: "HIGH", OutputStrength: "NONE" }],
        },
      },
    });

    // ── AgentCore WorkloadIdentity ───────────────────────────────────────────
    // Enables Strands agents to authenticate to external OAuth-protected services
    // (Slack, Salesforce, custom APIs) without managing credentials in Lambda env vars.
    // Add allowedResourceOauth2ReturnUrls when wiring specific OAuth providers.
    const agentWorkloadIdentity = new agentcore.WorkloadIdentity(this, "AgentWorkloadIdentity", {
      workloadIdentityName: names.name("agent-identity"),
    });

    // ── Caller assertion key (ADR-025) ───────────────────────────────────────
    // Signs, for each agent run, a short statement of who the caller is, which
    // the agent's Gateway tools check instead of trusting a user ID from the
    // model. Asymmetric, so only the platform can sign and any tool can check.
    // It protects no stored data (an assertion lasts minutes), so a teardown
    // schedules it for deletion rather than leaving it behind.
    const callerAssertionKey = new kms.Key(this, "CallerAssertionKey", {
      description: "Signs the caller assertion that agents' tools check (ES256)",
      keySpec: kms.KeySpec.ECC_NIST_P256,
      keyUsage: kms.KeyUsage.SIGN_VERIFY,
      alias: callerAssertionKeyAlias(names),
      pendingWindow: cdk.Duration.days(7),
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    callerAssertionKey.addToResourcePolicy(onlySignersCanSignStatement(this, names));

    this.outputs = {
      userPool,
      wafAclArn: wafAcl.attrArn,
      bedrockGuardrailId: guardrail.getAtt("GuardrailId").toString(),
      judgeGuardrail: {
        id: judgeGuardrail.getAtt("GuardrailId").toString(),
        arn: judgeGuardrail.getAtt("GuardrailArn").toString(),
      },
      contentGuardrail: {
        id: contentGuardrail.getAtt("GuardrailId").toString(),
        arn: contentGuardrail.getAtt("GuardrailArn").toString(),
      },
      agentWorkloadIdentityArn: agentWorkloadIdentity.workloadIdentityArn,
      cognitoDomain,
      callerAssertionKey,
    };

    new cdk.CfnOutput(this, "UserPoolId", { value: userPool.userPoolId, exportName: names.name("userpool-id") });
    new cdk.CfnOutput(this, "UserPoolClientId", { value: userPoolClient.userPoolClientId, exportName: names.name("userpool-client-id") });
    new cdk.CfnOutput(this, "CallerAssertionKeyAlias", {
      value: callerAssertionKeyAlias(names),
      description: "The KMS key alias tools use to check the caller assertion (kms:Verify or kms:GetPublicKey)",
    });
    new cdk.CfnOutput(this, "AgentWorkloadIdentityArn", { value: agentWorkloadIdentity.workloadIdentityArn, exportName: names.name("agent-workload-identity") });
  }
}
