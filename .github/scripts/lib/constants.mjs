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
 * Checks whether an event or commit actor is the trusted GitHub Actions bot.
 * Strictly checks actor.login === 'github-actions[bot]'.
 * Does NOT accept arbitrary usernames containing 'github-actions'.
 *
 * @param {object} actor - GitHub user/actor object
 * @returns {boolean}
 */
export function isTrustedBotActor(actor) {
  if (!actor || typeof actor !== 'object') {
    return false;
  }
  return actor.login === TRUSTED_BOT_LOGIN;
}

/**
 * Resolves assignment event provenance for an actively assigned contributor.
 * Evaluates chronological issue events to determine whether the active assignment
 * was performed by the trusted automation or by a human maintainer.
 *
 * @param {object} params
 * @param {Array<object>} params.events - Issue events array from GitHub REST API
 * @param {string} params.assignee - Currently assigned contributor username
 * @param {Array<object>} [params.metadataList] - Trusted bot metadata/intent records
 * @param {number} [params.maxCorrelationSkewMs=120000] - Maximum timestamp delta for correlation
 * @returns {{
 *   verified: boolean,
 *   isAutomated: boolean,
 *   isManual: boolean,
 *   reason?: string,
 *   event?: object,
 *   metadata?: object,
 *   authoritativeAssignedAt?: Date,
 *   authoritativeExpiresAt?: Date
 * }}
 */
export function resolveActiveAssignmentProvenance({ events, assignee, metadataList = [], maxCorrelationSkewMs = 120000 }) {
  if (!Array.isArray(events) || events.length === 0) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'missing_events' };
  }

  // Filter relevant events for this assignee
  const relevantEvents = events.filter(
    e => e && e.assignee?.login === assignee && (e.event === 'assigned' || e.event === 'unassigned')
  );

  if (relevantEvents.length === 0) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'no_assignee_events' };
  }

  // Check for missing or invalid timestamps
  if (relevantEvents.some(e => !e.created_at || isNaN(new Date(e.created_at).getTime()))) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'invalid_event_timestamps' };
  }

  // Sort chronologically (oldest to newest)
  relevantEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());

  // Latest event for this assignee
  const latestEvent = relevantEvents[relevantEvents.length - 1];

  if (latestEvent.event !== 'assigned') {
    return { verified: false, isAutomated: false, isManual: false, reason: 'latest_event_is_unassigned' };
  }

  // Check if actor is missing
  if (!latestEvent.actor) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'missing_actor_information' };
  }

  // Check if latest assignment was performed by human maintainer (or untrusted actor)
  if (!isTrustedBotActor(latestEvent.actor)) {
    return { verified: true, isAutomated: false, isManual: true, reason: 'human_assigned', event: latestEvent };
  }

  // The latest assignment event was performed by the trusted bot identity (github-actions[bot]).
  // Correlate with trusted bot metadata comments (confirmation or intent records)
  const eventTime = new Date(latestEvent.created_at).getTime();

  let matchingMetadata = null;
  if (Array.isArray(metadataList) && metadataList.length > 0) {
    const candidates = metadataList.filter(m => {
      if (!m || m.assignee !== assignee) return false;
      const metaTime = m.assignedAt instanceof Date ? m.assignedAt.getTime() : new Date(m.assignedAt).getTime();
      return Math.abs(eventTime - metaTime) <= maxCorrelationSkewMs;
    });

    if (candidates.length === 1) {
      matchingMetadata = candidates[0];
    } else if (candidates.length > 1) {
      // Pick the closest matching record
      candidates.sort((a, b) => {
        const diffA = Math.abs(eventTime - new Date(a.assignedAt).getTime());
        const diffB = Math.abs(eventTime - new Date(b.assignedAt).getTime());
        return diffA - diffB;
      });
      matchingMetadata = candidates[0];
    }
  }

  if (!matchingMetadata) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'no_matching_metadata', event: latestEvent };
  }

  const authoritativeAssignedAt = new Date(latestEvent.created_at);
  const authoritativeExpiresAt = new Date(authoritativeAssignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);

  return {
    verified: true,
    isAutomated: true,
    isManual: false,
    event: latestEvent,
    metadata: matchingMetadata,
    authoritativeAssignedAt,
    authoritativeExpiresAt
  };
}

/**
 * Resolves assignment and unassignment event provenance for an expiry operation on an unassigned issue.
 * Used during Case B notification recovery to verify that the unassignment was performed
 * by the trusted automation and belongs to the exact assignment cycle of the expiry operation.
 *
 * @param {object} params
 * @param {Array<object>} params.events - Issue events array from GitHub REST API
 * @param {string} params.assignee - Contributor username from the expiry operation
 * @param {object} params.operationMetadata - Parsed expiry operation metadata
 * @param {number} [params.maxCorrelationSkewMs=120000] - Tolerance for intent-to-event correlation
 * @returns {{
 *   verified: boolean,
 *   isAutomated: boolean,
 *   isManual: boolean,
 *   reason?: string,
 *   assignEvent?: object,
 *   unassignEvent?: object,
 *   authoritativeAssignedAt?: Date,
 *   authoritativeExpiresAt?: Date
 * }}
 */
export function resolveExpiryOperationProvenance({ events, assignee, operationMetadata, maxCorrelationSkewMs = 120000 }) {
  if (!Array.isArray(events) || events.length === 0) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'missing_events' };
  }

  if (!operationMetadata || !operationMetadata.assignedAt) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'invalid_operation_metadata' };
  }

  const targetAssignedTime = operationMetadata.assignedAt instanceof Date
    ? operationMetadata.assignedAt.getTime()
    : new Date(operationMetadata.assignedAt).getTime();

  // Find matching bot assignment events for this contributor
  const botAssignEvents = events.filter(e =>
    e &&
    e.event === 'assigned' &&
    e.assignee?.login === assignee &&
    isTrustedBotActor(e.actor) &&
    Math.abs(new Date(e.created_at).getTime() - targetAssignedTime) <= maxCorrelationSkewMs
  );

  if (botAssignEvents.length === 0) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'no_matching_bot_assign_event' };
  }

  if (botAssignEvents.length > 1) {
    // If multiple assignment events match within skew tolerance, classify as ambiguous if tied
    const diffs = botAssignEvents.map(e => Math.abs(new Date(e.created_at).getTime() - targetAssignedTime));
    const minDiff = Math.min(...diffs);
    const closeCandidates = botAssignEvents.filter(e => Math.abs(new Date(e.created_at).getTime() - targetAssignedTime) === minDiff);
    if (closeCandidates.length > 1) {
      return { verified: false, isAutomated: false, isManual: false, reason: 'ambiguous_assignment_events' };
    }
  }

  botAssignEvents.sort((a, b) => Math.abs(new Date(a.created_at).getTime() - targetAssignedTime) - Math.abs(new Date(b.created_at).getTime() - targetAssignedTime));
  const assignEvent = botAssignEvents[0];
  const authoritativeAssignedAt = new Date(assignEvent.created_at);
  const authoritativeExpiresAt = new Date(authoritativeAssignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);
  const assignEventTime = authoritativeAssignedAt.getTime();

  // Find any subsequent assignment event on this issue (any assignee) to define the upper bound of this assignment cycle
  const allAssignEvents = events.filter(e => e && e.event === 'assigned');
  const subsequentAssignEvents = allAssignEvents.filter(e => new Date(e.created_at).getTime() > assignEventTime);
  subsequentAssignEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
  const nextAssignTime = subsequentAssignEvents.length > 0 ? new Date(subsequentAssignEvents[0].created_at).getTime() : Infinity;

  // Find unassignment event for this assignee within this assignment cycle [assignEventTime, nextAssignTime)
  const unassignEvents = events.filter(e =>
    e &&
    e.event === 'unassigned' &&
    e.assignee?.login === assignee &&
    new Date(e.created_at).getTime() >= assignEventTime &&
    new Date(e.created_at).getTime() < nextAssignTime
  );

  if (unassignEvents.length === 0) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'no_unassigned_event' };
  }

  unassignEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
  const relevantUnassignEvent = unassignEvents[unassignEvents.length - 1];

  if (!relevantUnassignEvent.actor) {
    return { verified: false, isAutomated: false, isManual: false, reason: 'missing_actor_information', assignEvent, unassignEvent: relevantUnassignEvent };
  }

  if (!isTrustedBotActor(relevantUnassignEvent.actor)) {
    return { verified: true, isAutomated: false, isManual: true, reason: 'human_unassigned', assignEvent, unassignEvent: relevantUnassignEvent };
  }

  return {
    verified: true,
    isAutomated: true,
    isManual: false,
    assignEvent,
    unassignEvent: relevantUnassignEvent,
    authoritativeAssignedAt,
    authoritativeExpiresAt
  };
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
