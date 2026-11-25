import type { BaseAcceleratorConfig } from '@shared/config';

/** Runtime config for the HITL reviewer app, injected as window.ACCELERATOR_CONFIG. */
export interface AcceleratorConfig extends BaseAcceleratorConfig {
  /** The deployment's adminGroups: their members see the Use cases tab. */
  adminGroups: string[];
  /** The deployment's reviewerGroups: their members see the Reviews tab. */
  reviewerGroups: string[];
  /** The deployment's hitlTimeoutHours: how long a review's asker waits for the decision. */
  hitlTimeoutHours: number;
}

declare global {
  interface Window {
    ACCELERATOR_CONFIG?: Partial<AcceleratorConfig>;
  }
}

// Set at run time by public/config.js (window.ACCELERATOR_CONFIG), which
// src/scripts/frontend_config.py writes from the deployed stacks' outputs:
//   apiBase          → AcceleratorOrchestration: ApiEndpoint
//   cognitoDomain    → AcceleratorSecurity: CognitoHostedUiDomain (cognito auth mode)
//   cognitoClientId  → AcceleratorExampleFrontends: ExampleFrontendsClientId
//   adminGroups, reviewerGroups → env.<name>.json (defaults ["admins"], ["reviewers"])
//   hitlTimeoutHours → env.<name>.json (default 24)
// redirectUri defaults to this page; it must be one of EXAMPLE_FRONTEND_URLS in the ExampleFrontends stack.
const defaults: AcceleratorConfig = {
  apiBase: 'https://REPLACE_API_ID.execute-api.REPLACE_REGION.amazonaws.com/v1',
  cognitoDomain: 'https://REPLACE_DOMAIN.auth.REPLACE_REGION.amazoncognito.com',
  cognitoClientId: 'REPLACE_CLIENT_ID',
  redirectUri: window.location.origin + window.location.pathname,
  adminGroups: ['admins'],
  reviewerGroups: ['reviewers'],
  hitlTimeoutHours: 24,
};

const config: AcceleratorConfig = { ...defaults, ...window.ACCELERATOR_CONFIG };

export default config;
