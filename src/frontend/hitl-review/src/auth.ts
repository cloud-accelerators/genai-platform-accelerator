import { createAuth } from '@shared/auth';
import config from './config';

const auth = createAuth(config);

/** Cognito sign-in helpers bound to this app's config. */
export const { startLogin, handleCallback, getToken, getEmail, getGroups, getUserId, signOut } = auth;
