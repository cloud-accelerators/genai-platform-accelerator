/** A low-confidence answer escalated for human review. */
export interface Review {
  reviewId: string;
  useCaseId: string;
  query: string;
  draftAnswer: string;
  judgeScore: number | null;
  judgeReasoning: string;
  sources: string[];
  createdAt: string;
  status: 'PENDING' | 'APPROVED' | 'REJECTED';
  requestId?: string;
  userId?: string;
}

/** Response from submitting a review decision. */
export interface SubmitReviewResult {
  reviewId: string;
  status: string;
}
