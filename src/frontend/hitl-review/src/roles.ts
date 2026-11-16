import config from './config';
import { getGroups } from './auth';

/** Which tabs the signed-in user sees. */
export interface Roles {
  admin: boolean;
  reviewer: boolean;
}

/**
 * The signed-in user's platform roles, from their groups and the deployment's
 * adminGroups and reviewerGroups. This only decides which tabs to show: the API
 * refuses anything the user isn't allowed to do, whatever the app shows.
 */
export function currentRoles(groups: string[] = getGroups()): Roles {
  const admin = groups.some((g) => config.adminGroups.includes(g));
  // Administrators can do everything a reviewer can
  return { admin, reviewer: admin || groups.some((g) => config.reviewerGroups.includes(g)) };
}
