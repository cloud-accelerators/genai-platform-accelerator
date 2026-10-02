import type { BaseAcceleratorConfig } from '@shared/config';

/** Runtime config for the HITL reviewer app, injected as window.ACCELERATOR_CONFIG. */
export type AcceleratorConfig = BaseAcceleratorConfig;

declare global {
  interface Window {
    ACCELERATOR_CONFIG?: AcceleratorConfig;
  }
}

// Inject window.ACCELERATOR_CONFIG at deploy time from CDK stack outputs:
//   apiBase         → AcceleratorSecurity: RestApiUrl
//   cognitoDomain   → AcceleratorSecurity: CognitoHostedUiDomain
//   cognitoClientId → AcceleratorSecurity: UserPoolClientId
const config: AcceleratorConfig = window.ACCELERATOR_CONFIG ?? {
  apiBase: 'https://REPLACE_API_ID.execute-api.REPLACE_REGION.amazonaws.com/v1',
  cognitoDomain: 'https://REPLACE_DOMAIN.auth.REPLACE_REGION.amazoncognito.com',
  cognitoClientId: 'REPLACE_CLIENT_ID',
  redirectUri: window.location.origin + window.location.pathname,
};

export default config;
