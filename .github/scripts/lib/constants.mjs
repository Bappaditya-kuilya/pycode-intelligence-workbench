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
  ASSIGNMENT_EXPIRED: '<!-- wocs-assignment-expired:v1',
  ASSIGNMENT_EXPIRED_LEGACY: '<!-- wocs-assignment-expired:v1 -->',
  EXPIRY_OPERATION_PREFIX: '<!-- wocs-expiry-operation:v1',
  ASSIGNMENT_INTENT_PREFIX: '<!-- wocs-assignment-intent:v1',
  VOLUNTARY_UNCLAIM_PREFIX: '<!-- wocs-voluntary-unclaim:v1',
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
 * @param {Date | string | number} [params.expiresAt] - Deadline timestamp (assignedAt + 144h)
 * @param {number} [params.issueNumber] - Optional issue number
 * @returns {string} Machine-readable HTML comment marker
 */
export function formatAssignmentMetadata({ assignee, assignedAt, expiresAt, issueNumber }) {
  const assignedDate = assignedAt instanceof Date ? assignedAt : new Date(assignedAt);
  const expiresDate = expiresAt
    ? (expiresAt instanceof Date ? expiresAt : new Date(expiresAt))
    : new Date(assignedDate.getTime() + ASSIGNMENT_PR_WINDOW_MS);
  const issueLine = issueNumber ? `issue=${issueNumber}\n` : '';
  return `<!-- wocs-auto-assignment:v1\n${issueLine}assignee=${assignee}\nassigned_at=${assignedDate.toISOString()}\nexpires_at=${expiresDate.toISOString()}\n-->`;
}

/**
 * Parses automated assignment metadata from a comment body.
 *
 * @param {string} commentBody - Raw comment markdown text
 * @returns {{ version: string, assignee: string, assignedAt: Date, expiresAt: Date, issueNumber?: number } | null}
 */
export function parseAssignmentMetadata(commentBody) {
  if (!commentBody || typeof commentBody !== 'string') {
    return null;
  }

  const match = commentBody.match(/<!--\s*wocs-auto-assignment:v1\s*\r?\n(?:issue=(\d+)\r?\n)?assignee=([^\r\n]+)\r?\nassigned_at=([^\r\n]+)\r?\nexpires_at=([^\r\n]+)\s*\r?\n-->/i);
  if (!match) {
    return null;
  }

  const issueNumber = match[1] ? parseInt(match[1].trim(), 10) : undefined;
  const assignee = match[2].trim();
  const assignedAt = new Date(match[3].trim());
  const expiresAt = new Date(match[4].trim());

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
    expiresAt,
    ...(issueNumber !== undefined && !isNaN(issueNumber) ? { issueNumber } : {})
  };
}

/**
 * Formats a durable, trusted assignment intent metadata record.
 *
 * @param {object} params
 * @param {number} params.issueNumber
 * @param {string} params.assignee
 * @param {Date | string | number} params.assignedAt
 * @param {Date | string | number} [params.expiresAt]
 * @returns {string} Machine-readable HTML comment marker
 */
export function formatAssignmentIntentMetadata({ issueNumber, assignee, assignedAt, expiresAt }) {
  const assignedDate = assignedAt instanceof Date ? assignedAt : new Date(assignedAt);
  const expiresDate = expiresAt
    ? (expiresAt instanceof Date ? expiresAt : new Date(expiresAt))
    : new Date(assignedDate.getTime() + ASSIGNMENT_PR_WINDOW_MS);
  return `<!-- wocs-assignment-intent:v1\nissue=${issueNumber}\nassignee=${assignee}\nassigned_at=${assignedDate.toISOString()}\nexpires_at=${expiresDate.toISOString()}\n-->`;
}

/**
 * Parses assignment intent metadata from a comment body.
 *
 * @param {string} commentBody
 * @returns {{ version: string, issueNumber: number, assignee: string, assignedAt: Date, expiresAt: Date } | null}
 */
export function parseAssignmentIntentMetadata(commentBody) {
  if (!commentBody || typeof commentBody !== 'string') {
    return null;
  }

  const match = commentBody.match(/<!--\s*wocs-assignment-intent:v1\s*\r?\nissue=(\d+)\r?\nassignee=([^\r\n]+)\r?\nassigned_at=([^\r\n]+)\r?\nexpires_at=([^\r\n]+)\s*\r?\n-->/i);
  if (!match) {
    return null;
  }

  const issueNumber = parseInt(match[1].trim(), 10);
  const assignee = match[2].trim();
  const assignedAt = new Date(match[3].trim());
  const expiresAt = new Date(match[4].trim());

  if (
    isNaN(issueNumber) ||
    !assignee ||
    isNaN(assignedAt.getTime()) ||
    isNaN(expiresAt.getTime()) ||
    assignedAt.getTime() <= 0
  ) {
    return null;
  }

  if (expiresAt.getTime() !== assignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS) {
    return null;
  }

  return {
    version: 'v1',
    issueNumber,
    assignee,
    assignedAt,
    expiresAt
  };
}

/**
 * Formats an assignment-specific expiry operation record.
 *
 * @param {object} params
 * @param {number} params.issueNumber
 * @param {string} params.assignee
 * @param {Date | string | number} params.assignedAt
 * @param {Date | string | number} params.expiresAt
 * @returns {string} Machine-readable HTML comment marker
 */
export function formatExpiryOperationMetadata({ issueNumber, assignee, assignedAt, expiresAt }) {
  const assignedDate = assignedAt instanceof Date ? assignedAt : new Date(assignedAt);
  const expiresDate = expiresAt instanceof Date ? expiresAt : new Date(expiresAt);
  return `<!-- wocs-expiry-operation:v1\nissue=${issueNumber}\nassignee=${assignee}\nassigned_at=${assignedDate.toISOString()}\nexpires_at=${expiresDate.toISOString()}\n-->`;
}

/**
 * Parses expiry operation metadata from a comment body.
 *
 * @param {string} commentBody
 * @returns {{ version: string, issueNumber: number, assignee: string, assignedAt: Date, expiresAt: Date } | null}
 */
export function parseExpiryOperationMetadata(commentBody) {
  if (!commentBody || typeof commentBody !== 'string') {
    return null;
  }

  const match = commentBody.match(/<!--\s*wocs-expiry-operation:v1\s*\r?\nissue=(\d+)\r?\nassignee=([^\r\n]+)\r?\nassigned_at=([^\r\n]+)\r?\nexpires_at=([^\r\n]+)\s*\r?\n-->/i);
  if (!match) {
    return null;
  }

  const issueNumber = parseInt(match[1].trim(), 10);
  const assignee = match[2].trim();
  const assignedAt = new Date(match[3].trim());
  const expiresAt = new Date(match[4].trim());

  if (
    isNaN(issueNumber) ||
    !assignee ||
    isNaN(assignedAt.getTime()) ||
    isNaN(expiresAt.getTime()) ||
    assignedAt.getTime() <= 0
  ) {
    return null;
  }

  return {
    version: 'v1',
    issueNumber,
    assignee,
    assignedAt,
    expiresAt
  };
}

/**
 * Formats a durable, assignment-specific voluntary-unclaim intent marker.
 *
 * @param {object} params
 * @param {number} params.issueNumber
 * @param {string} params.assignee
 * @param {Date | string | number} [params.assignedAt]
 * @param {Date | string | number} [params.expiresAt]
 * @param {Date | string | number} [params.requestedAt]
 * @param {string} [params.operationId]
 * @returns {string} Machine-readable HTML comment marker
 */
export function formatVoluntaryUnclaimMetadata({ issueNumber, assignee, assignedAt, expiresAt, requestedAt, operationId }) {
  const reqDate = requestedAt instanceof Date ? requestedAt : new Date(requestedAt || Date.now());
  const lines = [
    '<!-- wocs-voluntary-unclaim:v1',
    `issue=${issueNumber}`,
    `assignee=${assignee}`
  ];
  if (assignedAt) {
    const aDate = assignedAt instanceof Date ? assignedAt : new Date(assignedAt);
    if (!isNaN(aDate.getTime())) {
      lines.push(`assigned_at=${aDate.toISOString()}`);
    }
  }
  if (expiresAt) {
    const eDate = expiresAt instanceof Date ? expiresAt : new Date(expiresAt);
    if (!isNaN(eDate.getTime())) {
      lines.push(`expires_at=${eDate.toISOString()}`);
    }
  }
  lines.push(`requested_at=${reqDate.toISOString()}`);
  if (operationId) {
    lines.push(`operation_id=${operationId}`);
  }
  lines.push('-->');
  return lines.join('\n');
}

/**
 * Parses voluntary unclaim metadata from a comment body.
 *
 * @param {string} commentBody
 * @returns {{ version: string, issueNumber: number, assignee: string, assignedAt: Date | null, expiresAt: Date | null, requestedAt: Date | null, operationId: string | null } | null}
 */
export function parseVoluntaryUnclaimMetadata(commentBody) {
  if (!commentBody || typeof commentBody !== 'string') {
    return null;
  }

  const match = commentBody.match(/<!--\s*wocs-voluntary-unclaim:v1\s*\r?\n([\s\S]*?)\s*\r?\n-->/i);
  if (!match) {
    return null;
  }

  const lines = match[1].split(/\r?\n/);
  const data = {};
  for (const line of lines) {
    const [k, ...v] = line.split('=');
    if (k && v.length > 0) {
      data[k.trim()] = v.join('=').trim();
    }
  }

  const issueNumber = data.issue ? parseInt(data.issue, 10) : NaN;
  const assignee = data.assignee;
  const assignedAt = data.assigned_at ? new Date(data.assigned_at) : null;
  const expiresAt = data.expires_at ? new Date(data.expires_at) : null;
  const requestedAt = data.requested_at ? new Date(data.requested_at) : null;

  if (isNaN(issueNumber) || !assignee) {
    return null;
  }

  return {
    version: 'v1',
    issueNumber,
    assignee,
    assignedAt: assignedAt && !isNaN(assignedAt.getTime()) ? assignedAt : null,
    expiresAt: expiresAt && !isNaN(expiresAt.getTime()) ? expiresAt : null,
    requestedAt: requestedAt && !isNaN(requestedAt.getTime()) ? requestedAt : null,
    operationId: data.operation_id || null
  };
}

/**
 * Formats a versioned machine-readable expiry notification marker containing assignment identity.
 *
 * @param {object} params
 * @param {number} params.issueNumber
 * @param {string} params.assignee
 * @param {Date | string | number} params.assignedAt
 * @param {Date | string | number} [params.expiresAt]
 * @returns {string} Machine-readable HTML comment marker
 */
export function formatAssignmentExpiredMetadata({ issueNumber, assignee, assignedAt, expiresAt }) {
  const assignedDate = assignedAt instanceof Date ? assignedAt : new Date(assignedAt);
  const expiresDate = expiresAt
    ? (expiresAt instanceof Date ? expiresAt : new Date(expiresAt))
    : new Date(assignedDate.getTime() + ASSIGNMENT_PR_WINDOW_MS);
  return `<!-- wocs-assignment-expired:v1\nissue=${issueNumber}\nassignee=${assignee}\nassigned_at=${assignedDate.toISOString()}\nexpires_at=${expiresDate.toISOString()}\n-->`;
}

/**
 * Parses assignment-specific expired notification metadata from a comment body.
 *
 * @param {string} commentBody
 * @returns {{ version: string, issueNumber: number, assignee: string, assignedAt: Date, expiresAt: Date } | null}
 */
export function parseAssignmentExpiredMetadata(commentBody) {
  if (!commentBody || typeof commentBody !== 'string') {
    return null;
  }

  const match = commentBody.match(/<!--\s*wocs-assignment-expired:v1\s*\r?\nissue=(\d+)\r?\nassignee=([^\r\n]+)\r?\nassigned_at=([^\r\n]+)\r?\nexpires_at=([^\r\n]+)\s*\r?\n-->/i);
  if (!match) {
    return null;
  }

  const issueNumber = parseInt(match[1].trim(), 10);
  const assignee = match[2].trim();
  const assignedAt = new Date(match[3].trim());
  const expiresAt = new Date(match[4].trim());

  if (
    isNaN(issueNumber) ||
    !assignee ||
    isNaN(assignedAt.getTime()) ||
    isNaN(expiresAt.getTime()) ||
    assignedAt.getTime() <= 0
  ) {
    return null;
  }

  return {
    version: 'v1',
    issueNumber,
    assignee,
    assignedAt,
    expiresAt
  };
}

/**
 * Checks whether an expiry notification for a specific assignment has already been posted by the trusted bot.
 *
 * @param {Array<object>} comments - List of issue comments
 * @param {object} params
 * @param {number} params.issueNumber - Issue number
 * @param {string} params.assignee - Contributor login
 * @param {Date | string | number} params.assignedAt - Assignment timestamp
 * @returns {boolean}
 */
export function hasAssignmentExpiredNotification(comments, { issueNumber, assignee, assignedAt }) {
  if (!Array.isArray(comments) || !assignee || !assignedAt) {
    return false;
  }

  const targetAssignedTime = new Date(assignedAt).getTime();

  return comments.some(c => {
    if (!isTrustedBotComment(c) || !c.body) {
      return false;
    }

    // 1. Versioned assignment-specific expiry marker
    const meta = parseAssignmentExpiredMetadata(c.body);
    if (meta) {
      const matchAssignee = meta.assignee === assignee;
      const matchIssue = !meta.issueNumber || meta.issueNumber === issueNumber;
      const matchTime = Math.abs(meta.assignedAt.getTime() - targetAssignedTime) < 2000;
      return matchAssignee && matchIssue && matchTime;
    }

    // 2. Backward compatibility: legacy static marker
    // Only accept legacy static marker if it contains no other assignment metadata lines,
    // and was created at or after targetAssignedTime
    if (c.body.includes(MARKERS.ASSIGNMENT_EXPIRED_LEGACY) && !c.body.includes('assignee=')) {
      const commentTime = c.created_at ? new Date(c.created_at).getTime() : 0;
      return commentTime >= targetAssignedTime;
    }

    return false;
  });
}
