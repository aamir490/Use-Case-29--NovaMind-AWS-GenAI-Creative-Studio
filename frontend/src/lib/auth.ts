import { AuthenticationDetails, CognitoUser, CognitoUserAttribute, CognitoUserPool, type CognitoUserSession } from "amazon-cognito-identity-js";
import { config } from "@/lib/config";

const region = config.cognitoRegion;
const poolId = config.cognitoUserPoolId;
const clientId = config.cognitoClientId;
const pool = poolId && clientId ? new CognitoUserPool({ UserPoolId: poolId, ClientId: clientId }) : null;

export const isCognitoConfigured = (): boolean => pool !== null;

export interface SessionUser { username: string; token: string; isAdmin: boolean; }
const sessionUser = (username: string, session: CognitoUserSession): SessionUser => {
  const idClaims = session.getIdToken().decodePayload();
  const groups = Array.isArray(idClaims["cognito:groups"]) ? idClaims["cognito:groups"] as string[] : [];
  return { username, token: session.getIdToken().getJwtToken(), isAdmin: groups.includes("NovaMindAdmins") };
};
function requirePool() { if (!pool) throw new Error("Cognito is not configured. Add the User Pool and Client ID to the deployment environment."); return pool; }

export function currentSession(): Promise<SessionUser | null> {
  const configured = pool;
  if (!configured) return Promise.resolve(null);
  return new Promise(resolve => {
    try {
      const user = configured.getCurrentUser();
      if (!user) return resolve(null);
      user.getSession((error: Error | null, session: CognitoUserSession | null) => {
        try {
          if (error || !session?.isValid()) return resolve(null);
          resolve(sessionUser(user.getUsername(), session));
        } catch {
          resolve(null);
        }
      });
    } catch {
      resolve(null);
    }
  });
}

export function signIn(username: string, password: string): Promise<SessionUser> {
  const userPool = requirePool();
  return new Promise((resolve, reject) => {
    const user = new CognitoUser({ Username: username, Pool: userPool });
    user.authenticateUser(new AuthenticationDetails({ Username: username, Password: password }), {
      onSuccess: session => resolve(sessionUser(username, session)), onFailure: reject,
      newPasswordRequired: () => reject(new Error("A password reset is required. Use the Cognito recovery flow.")),
    });
  });
}

export function signUp(username: string, email: string, password: string): Promise<void> {
  return new Promise((resolve, reject) => {
    try {
      requirePool().signUp(username, password, [new CognitoUserAttribute({ Name: "email", Value: email })], [], (error, result) => {
        if (error) reject(error); else if (result?.userConfirmed) resolve(); else resolve();
      });
    } catch (error) { reject(error); }
  });
}

export function confirmSignUp(username: string, code: string): Promise<void> {
  const userPool = requirePool();
  return new Promise((resolve, reject) => {
    const user = new CognitoUser({ Username: username, Pool: userPool });
    user.confirmRegistration(code, true, error => error ? reject(error) : resolve());
  });
}

export function signOut(): void { pool?.getCurrentUser()?.signOut(); }
export const cognitoRegion = region;
