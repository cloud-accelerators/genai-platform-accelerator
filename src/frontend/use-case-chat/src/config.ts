import type { BaseAcceleratorConfig } from '@shared/config';

/** Runtime config for the use case chat, injected as window.ACCELERATOR_CONFIG. */
export interface AcceleratorConfig extends BaseAcceleratorConfig {
  /** Use case selected when the chat screen opens. */
  defaultUseCaseId: string;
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
//   defaultUseCaseId → the use case the chat opens on (otherwise the first registered one)
// redirectUri defaults to this page; it must be one of EXAMPLE_FRONTEND_URLS in the ExampleFrontends stack.
const defaults: AcceleratorConfig = {
  apiBase: 'https://REPLACE_API_ID.execute-api.REPLACE_REGION.amazonaws.com/v1',
  cognitoDomain: 'https://REPLACE_DOMAIN.auth.REPLACE_REGION.amazoncognito.com',
  cognitoClientId: 'REPLACE_CLIENT_ID',
  redirectUri: window.location.origin + window.location.pathname,
  defaultUseCaseId: '',
};

const config: AcceleratorConfig = { ...defaults, ...window.ACCELERATOR_CONFIG };

export default config;
