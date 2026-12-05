/// <reference types="vite/client" />

interface Window {
  NOVAMIND_CONFIG?: {
    apiBaseUrl?: string;
    environment?: string;
    cognitoRegion?: string;
    cognitoUserPoolId?: string;
    cognitoClientId?: string;
    premiumBedrockEnabled?: boolean;
  };
}
