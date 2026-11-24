import config from './config';
import { getUserId } from './auth';
import type { Review } from './types';

/**
 * Whether the review is of the signed-in user's own question. The API refuses a
 * decision on one, administrators included, so the console doesn't offer it.
 */
export function isOwnReview(review: Review, userId: string | null = getUserId()): boolean {
  return Boolean(userId && review.userId && review.userId === userId);
}

/**
 * Whether the review's window (hitlTimeoutHours) has passed. The review can still
 * be decided, but its asker is no longer waiting and won't be told the outcome.
 */
export function windowPassed(
  review: Review,
  now: number = Date.now(),
  hours: number = config.hitlTimeoutHours,
): boolean {
  const created = Date.parse(review.createdAt);
  return !Number.isNaN(created) && now - created > hours * 3_600_000;
}
