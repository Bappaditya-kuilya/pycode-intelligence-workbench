/**
 * Shared maintainer automation configuration constants.
 * Single authoritative source of truth across issue handling, expiry, onboarding, and response templates.
 */

export const MAX_ACTIVE_WOCS_ISSUES = 3;

export const ASSIGNMENT_PR_WINDOW_DAYS = 6;
export const ASSIGNMENT_PR_WINDOW_HOURS = ASSIGNMENT_PR_WINDOW_DAYS * 24; // 144 hours
export const ASSIGNMENT_PR_WINDOW_MS = ASSIGNMENT_PR_WINDOW_HOURS * 60 * 60 * 1000;

export const WHATSAPP_GROUP_URL = 'https://chat.whatsapp.com/GZC6R5GKCpWDbr8ozYPp5q?s=cl&p=a&iam=2';

export const TRUSTED_BOT_LOGIN = 'github-actions[bot]';

export const MARKERS = {
  ISSUE_INTAKE: '<!-- pycode-workbench-issue-intake -->',
  PR_CI_SUMMARY: '<!-- pycode-pr-ci-summary -->',
  AUTO_ASSIGNMENT_V1_PREFIX: '<!-- wocs-auto-assignment:v1',
  ASSIGNMENT_EXPIRED: '<!-- wocs-assignment-expired:v1 -->',
  PR_INTAKE: '<!-- pycode-pr-intake:v1 -->'
};

/**
 * Checks whether a comment was authored by the trusted GitHub Actions bot identity.
 *
 * @param {object} comment - GitHub issue/PR comment object
 * @returns {boolean}
 */
export function isTrustedBotComment(comment) {
  if (!comment || typeof comment !== 'object') {
    return false;
  }
  return comment.user?.login === TRUSTED_BOT_LOGIN;
}

/**
 * Formats a versioned machine-readable automated assignment metadata marker.
 *
 * @param {object} params
 * @param {string} params.assignee - GitHub username of the assignee
 * @param {Date | string | number} params.assignedAt - Assignment timestamp
 * @param {Date | string | number} params.expiresAt - Deadline timestamp (assignedAt + 144h)
 * @returns {string} Machine-readable HTML comment marker
 */
export function formatAssignmentMetadata({ assignee, assignedAt, expiresAt }) {
  const assignedDate = assignedAt instanceof Date ? assignedAt : new Date(assignedAt);
  const expiresDate = expiresAt
    ? (expiresAt instanceof Date ? expiresAt : new Date(expiresAt))
    : new Date(assignedDate.getTime() + ASSIGNMENT_PR_WINDOW_MS);
  return `<!-- wocs-auto-assignment:v1\nassignee=${assignee}\nassigned_at=${assignedDate.toISOString()}\nexpires_at=${expiresDate.toISOString()}\n-->`;
}

/**
 * Parses automated assignment metadata from a comment body.
 *
 * @param {string} commentBody - Raw comment markdown text
 * @returns {{ version: string, assignee: string, assignedAt: Date, expiresAt: Date } | null}
 */
export function parseAssignmentMetadata(commentBody) {
  if (!commentBody || typeof commentBody !== 'string') {
    return null;
  }

  const match = commentBody.match(/<!--\s*wocs-auto-assignment:v1\s*\r?\nassignee=([^\r\n]+)\r?\nassigned_at=([^\r\n]+)\r?\nexpires_at=([^\r\n]+)\s*\r?\n-->/i);
  if (!match) {
    return null;
  }

  const assignee = match[1].trim();
  const assignedAt = new Date(match[2].trim());
  const expiresAt = new Date(match[3].trim());

  // Validate valid timestamps, non-empty assignee, and positive timestamp
  if (
    !assignee ||
    isNaN(assignedAt.getTime()) ||
    isNaN(expiresAt.getTime()) ||
    assignedAt.getTime() <= 0
  ) {
    return null;
  }

  // Strict interval validation: expiresAt MUST be exactly assignedAt + 144 hours (ASSIGNMENT_PR_WINDOW_MS)
  const expectedExpiresAtMs = assignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS;
  if (expiresAt.getTime() !== expectedExpiresAtMs) {
    return null;
  }

  return {
    version: 'v1',
    assignee,
    assignedAt,
    expiresAt
  };
}
