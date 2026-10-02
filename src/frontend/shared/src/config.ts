/** Core config fields shared by every Accelerator frontend app. */
export interface BaseAcceleratorConfig {
  apiBase: string;
  cognitoDomain: string;
  cognitoClientId: string;
  redirectUri: string;
}
