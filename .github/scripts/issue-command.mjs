/**
 * Main issue and pull request command processor for GitHub Actions.
 * Handles /claim, /assign, /unclaim, /help, /status, and maintainer /level commands.
 *
 * Implements hardened pagination, single-contributor concurrency verification,
 * and reliable policy re-evaluation dispatch.
 */

import { parseCommand, extractLinkedIssueNumber } from './lib/command-parser.mjs';
import * as templates from './lib/response-templates.mjs';
import {
  MAX_ACTIVE_WOCS_ISSUES,
  ASSIGNMENT_PR_WINDOW_MS,
  TRUSTED_BOT_LOGIN,
  isTrustedBotActor,
  resolveActiveAssignmentProvenance,
  formatAssignmentIntentMetadata,
  formatVoluntaryUnclaimMetadata,
  parseAssignmentMetadata,
  parseAssignmentIntentMetadata,
  isTrustedBotComment
} from './lib/constants.mjs';

export const DEFAULT_AUTHORIZED_ROLES = ['admin', 'maintain', 'write'];
export const VALID_LEVELS = ['1', '2', '3'];

/**
 * Checks if a collaborator role is authorized to use maintainer /level commands.
 * Default authorized roles: 'admin', 'maintain', 'write'.
 * Triage privileges are not authorized by default and require explicit opt-in.
 *
 * @param {string} permission - Collaborator permission/role from GitHub API
 * @param {object} [options]
 * @param {string[]} [options.authorizedRoles] - Custom authorized roles list
 * @param {boolean} [options.allowTriageRole] - Explicit toggle to permit triage role
 * @returns {boolean}
 */
export function isAuthorizedMaintainerRole(permission, options = {}) {
  const norm = (permission || '').toLowerCase();
  const allowed = options.authorizedRoles || DEFAULT_AUTHORIZED_ROLES;
  if (allowed.includes(norm)) {
    return true;
  }
  if (norm === 'triage' && (options.allowTriageRole === true || process.env.ALLOW_TRIAGE_WOCS_LEVEL === 'true')) {
    return true;
  }
  return false;
}

/**
 * Creates an authenticated GitHub REST API client using fetch.
 *
 * @param {string} token - GITHUB_TOKEN
 * @param {string} repoFull - 'owner/repo'
 * @param {typeof fetch} [fetchFn] - Optional fetch implementation for testing
 * @returns {object} API helper methods
 */
export function createGitHubClient(token, repoFull, fetchFn = globalThis.fetch) {
  const [owner, repo] = repoFull.split('/');
  const baseUrl = 'https://api.github.com';
  const headers = {
    'Accept': 'application/vnd.github+json',
    'Authorization': `Bearer ${token}`,
    'X-GitHub-Api-Version': '2022-11-28',
    'User-Agent': 'pycode-maintainer-automation'
  };

  async function request(path, options = {}) {
    const url = path.startsWith('http') ? path : `${baseUrl}${path}`;
    const res = await fetchFn(url, {
      ...options,
      headers: {
        ...headers,
        ...(options.headers || {})
      }
    });

    if (res.status === 204) {
      return null;
    }

    const data = await res.json().catch(() => null);
    if (!res.ok) {
      const error = new Error(`GitHub API error ${res.status}: ${JSON.stringify(data)}`);
      error.status = res.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  return {
    owner,
    repo,
    async getIssue(issueNumber) {
      return request(`/repos/${owner}/${repo}/issues/${issueNumber}`);
    },
    async createComment(issueNumber, body) {
      return request(`/repos/${owner}/${repo}/issues/${issueNumber}/comments`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ body })
      });
    },
    async addAssignees(issueNumber, assignees) {
      return request(`/repos/${owner}/${repo}/issues/${issueNumber}/assignees`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ assignees })
      });
    },
    async removeAssignees(issueNumber, assignees) {
      return request(`/repos/${owner}/${repo}/issues/${issueNumber}/assignees`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ assignees })
      });
    },
    /**
     * Paginates through all open issues assigned to a username to count active WOCS issues.
     * Excludes pull requests and non-WOCS issues.
     */
    async listOpenWocsIssuesForAssignee(username) {
      const allWocsIssues = [];
      let page = 1;
      const perPage = 100;

      while (true) {
        let issues;
        try {
          issues = await request(`/repos/${owner}/${repo}/issues?state=open&assignee=${encodeURIComponent(username)}&per_page=${perPage}&page=${page}`);
        } catch (err) {
          throw new Error(`Failed to query open issues for @${username} on page ${page}: ${err.message}`);
        }

        if (!Array.isArray(issues) || issues.length === 0) {
          break;
        }

        for (const item of issues) {
          if (item.pull_request) continue;
          const labels = item.labels || [];
          const hasWocs = labels.some(l => (typeof l === 'string' ? l : l.name) === 'wocs');
          if (hasWocs) {
            allWocsIssues.push(item);
          }
        }

        if (issues.length < perPage) {
          break;
        }
        page++;
      }

      return allWocsIssues;
    },
    /**
     * Lists all open issues with the 'wocs' label in the repository.
     * Excludes pull requests.
     */
    async listOpenWocsIssues() {
      const allWocsIssues = [];
      let page = 1;
      const perPage = 100;

      while (true) {
        let issues;
        try {
          issues = await request(`/repos/${owner}/${repo}/issues?state=open&labels=wocs&per_page=${perPage}&page=${page}`);
        } catch (err) {
          throw new Error(`Failed to query open WOCS issues on page ${page}: ${err.message}`);
        }

        if (!Array.isArray(issues) || issues.length === 0) {
          break;
        }

        for (const item of issues) {
          if (item.pull_request) continue;
          allWocsIssues.push(item);
        }

        if (issues.length < perPage) {
          break;
        }
        page++;
      }

      return allWocsIssues;
    },
    /**
     * Paginates through all comments on an issue or pull request.
     */
    async listIssueComments(issueNumber) {
      const allComments = [];
      let page = 1;
      const perPage = 100;

      while (true) {
        let comments;
        try {
          comments = await request(`/repos/${owner}/${repo}/issues/${issueNumber}/comments?per_page=${perPage}&page=${page}`);
        } catch (err) {
          throw new Error(`Failed to query comments for issue #${issueNumber} on page ${page}: ${err.message}`);
        }

        if (!Array.isArray(comments) || comments.length === 0) {
          break;
        }

        allComments.push(...comments);
        if (comments.length < perPage) {
          break;
        }
        page++;
      }

      return allComments;
    },
    /**
     * Paginates through issue events via the REST issue-events endpoint:
     * GET /repos/{owner}/{repo}/issues/{issue_number}/events
     */
    async listIssueEvents(issueNumber) {
      const allEvents = [];
      let page = 1;
      const perPage = 100;

      while (true) {
        let events;
        try {
          events = await request(`/repos/${owner}/${repo}/issues/${issueNumber}/events?per_page=${perPage}&page=${page}`);
        } catch (err) {
          throw new Error(`Failed to query events for issue #${issueNumber} on page ${page}: ${err.message}`);
        }

        if (!Array.isArray(events) || events.length === 0) {
          break;
        }

        allEvents.push(...events);
        if (events.length < perPage) {
          break;
        }
        page++;
      }

      return allEvents;
    },
    /**
     * Paginates through repository pull requests.
     */
    async listPullRequests({ state = 'all' } = {}) {
      const allPrs = [];
      let page = 1;
      const perPage = 100;

      while (true) {
        let prs;
        try {
          prs = await request(`/repos/${owner}/${repo}/pulls?state=${encodeURIComponent(state)}&per_page=${perPage}&page=${page}`);
        } catch (err) {
          throw new Error(`Failed to query pull requests on page ${page}: ${err.message}`);
        }

        if (!Array.isArray(prs) || prs.length === 0) {
          break;
        }

        allPrs.push(...prs);
        if (prs.length < perPage) {
          break;
        }
        page++;
      }

      return allPrs;
    },
    async getCollaboratorPermission(username) {
      try {
        const data = await request(`/repos/${owner}/${repo}/collaborators/${encodeURIComponent(username)}/permission`);
        return data.permission || data.role_name || 'none';
      } catch (err) {
        if (err.status === 404) return 'none';
        throw err;
      }
    },
    async getPullRequest(prNumber) {
      return request(`/repos/${owner}/${repo}/pulls/${prNumber}`);
    },
    async addLabels(issueNumber, labels) {
      return request(`/repos/${owner}/${repo}/issues/${issueNumber}/labels`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ labels })
      });
    },
    async removeLabel(issueNumber, labelName) {
      try {
        return await request(`/repos/${owner}/${repo}/issues/${issueNumber}/labels/${encodeURIComponent(labelName)}`, {
          method: 'DELETE'
        });
      } catch (err) {
        if (err.status === 404) return null; // Label already not present
        throw err;
      }
    },
    async dispatchWorkflow(workflowId, ref, inputs = {}) {
      return request(`/repos/${owner}/${repo}/actions/workflows/${encodeURIComponent(workflowId)}/dispatches`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ref, inputs })
      });
    }
  };
}

/**
 * Safely executes and verifies rollback of an assignment when a post-assignment step fails.
 *
 * @param {object} client - GitHub API client
 * @param {number} issueNumber - Issue number
 * @param {string} commentAuthor - Contributor to remove
 * @returns {Promise<{
 *   status: 'success' | 'failed' | 'unverified' | 'skipped_other_assignee' | 'skipped_manual_assignment' | 'unverified_provenance',
 *   verified: boolean,
 *   message: string
 * }>}
 */
async function executeAssignmentRollback(client, issueNumber, commentAuthor, { intentTimestamp, expectedEvent, maxCorrelationSkewMs = 120000 } = {}) {
  let liveIssue;
  try {
    liveIssue = await client.getIssue(issueNumber);
  } catch (err) {
    return {
      status: 'failed',
      verified: false,
      message: `Failed to re-fetch issue #${issueNumber} before rollback (${err.message})`
    };
  }

  const liveAssignees = (liveIssue.assignees || []).map(a => a.login);
  if (liveAssignees.length === 0) {
    return {
      status: 'success',
      verified: true,
      message: `No assignees present on issue #${issueNumber}`
    };
  }

  if (liveAssignees.length !== 1 || liveAssignees[0] !== commentAuthor) {
    return {
      status: 'skipped_other_assignee',
      verified: false,
      message: `Contributor @${commentAuthor} is not the sole assignee on issue #${issueNumber} (current: ${liveAssignees.join(', ')}). Rollback aborted to protect other assignees.`
    };
  }

  // Critical Remediation C: Verify assignment event provenance before attempting removal
  if (typeof client.listIssueEvents === 'function') {
    let events;
    try {
      events = await client.listIssueEvents(issueNumber);
    } catch (err) {
      return {
        status: 'unverified_provenance',
        verified: false,
        message: `Failed to retrieve issue events for rollback provenance check (${err.message}). Rollback aborted to prevent removing manual assignment.`
      };
    }

    if (!Array.isArray(events) || events.length === 0) {
      return {
        status: 'unverified_provenance',
        verified: false,
        message: `No issue events found for issue #${issueNumber}. Rollback aborted to prevent removing manual assignment.`
      };
    }

    const relevantEvents = events.filter(
      e => e && e.assignee?.login === commentAuthor && (e.event === 'assigned' || e.event === 'unassigned')
    );

    if (relevantEvents.length === 0) {
      return {
        status: 'unverified_provenance',
        verified: false,
        message: `No assignment event history found for @${commentAuthor} on issue #${issueNumber}. Rollback aborted to prevent removing manual assignment.`
      };
    }

    relevantEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
    const latestEvent = relevantEvents[relevantEvents.length - 1];

    if (latestEvent.event !== 'assigned') {
      return {
        status: 'unverified_provenance',
        verified: false,
        message: `Latest event for @${commentAuthor} is not an assignment event (${latestEvent.event}). Rollback aborted.`
      };
    }

    if (!latestEvent.actor) {
      return {
        status: 'unverified_provenance',
        verified: false,
        message: `Latest assignment event for @${commentAuthor} is missing actor information. Rollback aborted to prevent removing manual assignment.`
      };
    }

    if (!isTrustedBotActor(latestEvent.actor)) {
      return {
        status: 'skipped_manual_assignment',
        verified: false,
        message: `Assignment for @${commentAuthor} on issue #${issueNumber} was created or modified by a human maintainer (@${latestEvent.actor.login}). Rollback aborted to preserve manual assignment.`
      };
    }

    // If intent timestamp is provided, verify correlation
    if (intentTimestamp) {
      const eventTime = new Date(latestEvent.created_at).getTime();
      const intentTime = intentTimestamp instanceof Date ? intentTimestamp.getTime() : new Date(intentTimestamp).getTime();
      if (Math.abs(eventTime - intentTime) > maxCorrelationSkewMs) {
        return {
          status: 'unverified_provenance',
          verified: false,
          message: `Latest assignment event timestamp (${latestEvent.created_at}) differs significantly from current claim intent (${new Date(intentTime).toISOString()}). Rollback aborted.`
        };
      }
    }
  }

  // Attempt removeAssignees
  try {
    await client.removeAssignees(issueNumber, [commentAuthor]);
  } catch (err) {
    return {
      status: 'failed',
      verified: false,
      message: `GitHub API removeAssignees failed (${err.message})`
    };
  }

  // Re-verify removal against fresh GitHub state
  let verifiedIssue;
  try {
    verifiedIssue = await client.getIssue(issueNumber);
  } catch (err) {
    return {
      status: 'unverified',
      verified: false,
      message: `Assignee removal called, but verification re-fetch failed (${err.message})`
    };
  }

  const verifiedAssignees = (verifiedIssue.assignees || []).map(a => a.login);
  if (verifiedAssignees.includes(commentAuthor)) {
    return {
      status: 'failed',
      verified: false,
      message: `Contributor @${commentAuthor} remains assigned on issue #${issueNumber} after removal attempt`
    };
  }

  return {
    status: 'success',
    verified: true,
    message: `Assignment for @${commentAuthor} on issue #${issueNumber} was safely rolled back and verified`
  };
}

/**
 * Main execution handler for issue comment events.
 *
 * @param {object} params
 * @param {object} params.client - GitHub API client
 * @param {object} params.event - Webhook event payload
 * @returns {Promise<{ handled: boolean, action?: string, reason?: string }>}
 */
export async function handleIssueComment({ client, event, options = {} }) {
  const { action, issue, comment } = event;

  // 1. Filter: Process only newly created comments
  if (action !== 'created') {
    return { handled: false, reason: `Ignored action: ${action}` };
  }

  // 2. Filter: Ignore bot comments
  const author = comment?.user;
  if (!author || author.type === 'Bot' || author.login.endsWith('[bot]')) {
    return { handled: false, reason: 'Ignored bot comment' };
  }

  // 3. Filter: Strict command parsing
  const parsed = parseCommand(comment.body);
  if (!parsed) {
    return { handled: false, reason: 'No valid command found in comment' };
  }

  const { command, args } = parsed;
  const isPullRequest = Boolean(issue.pull_request);
  const commentAuthor = author.login;
  const issueNumber = issue.number;

  // ==========================================
  // PULL REQUEST CONTEXT COMMANDS
  // ==========================================
  if (isPullRequest) {
    if (command === 'claim' || command === 'assign' || command === 'unclaim') {
      return { handled: false, reason: 'Assignment commands are not processed on pull requests' };
    }

    if (command === 'help') {
      await client.createComment(issueNumber, templates.helpResponse());
      return { handled: true, action: 'help' };
    }

    if (command === 'status') {
      await client.createComment(issueNumber, 'The `/status` command is only available on issues. For pull requests, review the GitHub Actions status checks.');
      return { handled: true, action: 'status_on_pr' };
    }

    if (command === 'level') {
      // Module C: Maintainer-only WOCS level commands
      const userPermission = await client.getCollaboratorPermission(commentAuthor);
      if (!isAuthorizedMaintainerRole(userPermission, options)) {
        await client.createComment(issueNumber, templates.levelUnauthorized(commentAuthor));
        return { handled: true, action: 'level_unauthorized' };
      }

      const targetLevel = args[0];
      if (!targetLevel || !VALID_LEVELS.includes(targetLevel)) {
        await client.createComment(issueNumber, templates.levelInvalidSyntax());
        return { handled: true, action: 'level_invalid_syntax' };
      }

      // Fetch PR to inspect body and linked issue
      const pr = await client.getPullRequest(issueNumber);
      const linkedIssueNum = extractLinkedIssueNumber(pr.body);

      if (!linkedIssueNum) {
        await client.createComment(
          issueNumber,
          templates.levelInvalidIssue('No linked issue reference found in pull request description (e.g., `Closes #123`).')
        );
        return { handled: true, action: 'level_missing_linked_issue' };
      }

      let linkedIssue;
      try {
        linkedIssue = await client.getIssue(linkedIssueNum);
      } catch {
        await client.createComment(
          issueNumber,
          templates.levelInvalidIssue(`Linked issue #${linkedIssueNum} could not be retrieved.`)
        );
        return { handled: true, action: 'level_linked_issue_not_found' };
      }

      if (linkedIssue.pull_request) {
        await client.createComment(
          issueNumber,
          templates.levelInvalidIssue(`#${linkedIssueNum} is a pull request, not an issue.`)
        );
        return { handled: true, action: 'level_linked_issue_is_pr' };
      }

      const linkedLabels = (linkedIssue.labels || []).map(l => (typeof l === 'string' ? l : l.name));
      if (!linkedLabels.includes('wocs')) {
        await client.createComment(
          issueNumber,
          templates.levelInvalidIssue(`Linked issue #${linkedIssueNum} does not have the mandatory \`wocs\` label.`)
        );
        return { handled: true, action: 'level_linked_issue_not_wocs' };
      }

      const prAuthor = pr.user.login;
      const linkedAssignees = (linkedIssue.assignees || []).map(a => a.login);
      if (!linkedAssignees.includes(prAuthor)) {
        await client.createComment(
          issueNumber,
          templates.levelInvalidIssue(`Pull request author @${prAuthor} is not an assigned contributor on linked issue #${linkedIssueNum}.`)
        );
        return { handled: true, action: 'level_author_not_assigned' };
      }

      // Remove conflicting difficulty labels
      const existingPrLabels = (pr.labels || []).map(l => (typeof l === 'string' ? l : l.name));
      const conflictingLevels = VALID_LEVELS
        .map(lvl => `level ${lvl}`)
        .filter(lvlName => lvlName !== `level ${targetLevel}` && existingPrLabels.includes(lvlName));

      for (const conf of conflictingLevels) {
        await client.removeLabel(issueNumber, conf);
      }

      // Add exact wocs and target level
      await client.addLabels(issueNumber, ['wocs', `level ${targetLevel}`]);

      // Re-evaluate policy via workflow_dispatch
      let reevalStatus = 'initiated';
      try {
        await client.dispatchWorkflow('pull-request-policy.yml', pr.base?.ref || 'main', {
          pr_number: issueNumber
        });
      } catch (dispatchErr) {
        console.warn(`Could not dispatch pull-request-policy.yml: ${dispatchErr.message}`);
        reevalStatus = 'manual';
      }

      // Publish confirmation
      await client.createComment(issueNumber, templates.levelSuccess(commentAuthor, targetLevel, reevalStatus));
      return { handled: true, action: `level_${targetLevel}_applied` };
    }
  }

  // ==========================================
  // ISSUE CONTEXT COMMANDS
  // ==========================================
  if (command === 'level') {
    await client.createComment(issueNumber, templates.levelNotPr());
    return { handled: true, action: 'level_on_issue_rejected' };
  }

  if (command === 'help') {
    await client.createComment(issueNumber, templates.helpResponse());
    return { handled: true, action: 'help' };
  }

  if (command === 'status') {
    const currentIssue = await client.getIssue(issueNumber);
    const state = currentIssue.state;
    const locked = Boolean(currentIssue.locked);
    const assignees = (currentIssue.assignees || []).map(a => a.login);
    const labels = (currentIssue.labels || []).map(l => (typeof l === 'string' ? l : l.name));
    const isWocs = labels.includes('wocs');
    const difficultyLevels = labels.filter(l => ['level 1', 'level 2', 'level 3'].includes(l));

    let canClaim = true;
    let claimBlockReason = '';

    if (state !== 'open') {
      canClaim = false;
      claimBlockReason = 'Issue is closed';
    } else if (locked) {
      canClaim = false;
      claimBlockReason = 'Issue is locked';
    } else if (assignees.length > 0) {
      canClaim = false;
      claimBlockReason = `Already assigned to @${assignees[0]}`;
    } else if (!isWocs) {
      canClaim = false;
      claimBlockReason = 'Missing `wocs` label';
    } else if (difficultyLevels.length === 0) {
      canClaim = false;
      claimBlockReason = 'Missing difficulty level label';
    } else if (difficultyLevels.length > 1) {
      canClaim = false;
      claimBlockReason = 'Conflicting difficulty labels present';
    }

    // Evaluate requester-specific eligibility under maximum active WOCS issue limit
    let requesterActiveCount = 0;
    let requesterEligible = true;
    let requesterBlockReason = '';

    try {
      const activeWocs = await client.listOpenWocsIssuesForAssignee(commentAuthor);
      const otherActive = activeWocs.filter(i => i.number !== issueNumber);
      requesterActiveCount = otherActive.length;

      if (requesterActiveCount >= MAX_ACTIVE_WOCS_ISSUES) {
        requesterEligible = false;
        requesterBlockReason = `You currently have ${requesterActiveCount} active WOCS issues assigned (maximum limit: ${MAX_ACTIVE_WOCS_ISSUES})`;
      }
    } catch (err) {
      requesterEligible = false;
      requesterBlockReason = `Could not verify your active issue count (${err.message})`;
    }

    await client.createComment(
      issueNumber,
      templates.statusResponse({
        state,
        locked,
        assignees,
        isWocs,
        difficultyLevels,
        canClaim,
        claimBlockReason,
        requester: commentAuthor,
        requesterActiveCount,
        requesterEligible,
        requesterBlockReason
      })
    );
    return { handled: true, action: 'status' };
  }

  if (command === 'unclaim') {
    // Single-contributor guarantee: Fetch latest state before unclaim
    const currentIssue = await client.getIssue(issueNumber);
    const assignees = (currentIssue.assignees || []).map(a => a.login);

    if (!assignees.includes(commentAuthor)) {
      await client.createComment(issueNumber, templates.unassignNotAssignee(commentAuthor));
      return { handled: true, action: 'unclaim_not_assignee' };
    }

    // Retrieve issue comments and events to bind unclaim marker to exact active assignment metadata
    let comments = [];
    if (typeof client.listIssueComments === 'function') {
      try {
        comments = await client.listIssueComments(issueNumber);
      } catch (err) {
        console.warn(`Failed to retrieve comments during /unclaim on #${issueNumber}: ${err.message}`);
      }
    }

    // Find the latest trusted assignment metadata for this assignee
    const botRecords = [];
    for (const comment of comments) {
      if (isTrustedBotComment(comment)) {
        const meta = parseAssignmentMetadata(comment.body);
        if (meta && meta.assignee === commentAuthor) {
          botRecords.push(meta);
          continue;
        }
        const intent = parseAssignmentIntentMetadata(comment.body);
        if (intent && intent.assignee === commentAuthor) {
          botRecords.push(intent);
        }
      }
    }

    let authoritativeAssignedAt = null;
    let authoritativeExpiresAt = null;

    if (botRecords.length > 0 && typeof client.listIssueEvents === 'function') {
      try {
        const events = await client.listIssueEvents(issueNumber);
        const provenance = resolveActiveAssignmentProvenance({
          events,
          assignee: commentAuthor,
          metadataList: botRecords,
          maxCorrelationSkewMs: 120000
        });
        if (provenance.verified && provenance.isAutomated) {
          authoritativeAssignedAt = provenance.authoritativeAssignedAt;
          authoritativeExpiresAt = provenance.authoritativeExpiresAt;
        }
      } catch (evErr) {
        console.warn(`Failed to retrieve events for /unclaim provenance check on #${issueNumber}: ${evErr.message}`);
      }
    }

    if (!authoritativeAssignedAt && botRecords.length > 0) {
      botRecords.sort((a, b) => b.assignedAt.getTime() - a.assignedAt.getTime());
      authoritativeAssignedAt = botRecords[0].assignedAt;
      authoritativeExpiresAt = botRecords[0].expiresAt;
    }

    const unclaimTimestamp = options.now ? new Date(options.now) : new Date();
    const operationId = `unclaim-${issueNumber}-${commentAuthor}-${unclaimTimestamp.getTime()}`;

    const unclaimMarker = formatVoluntaryUnclaimMetadata({
      issueNumber,
      assignee: commentAuthor,
      assignedAt: authoritativeAssignedAt,
      expiresAt: authoritativeExpiresAt,
      requestedAt: unclaimTimestamp,
      operationId
    });

    // Persist durable voluntary unclaim intent marker BEFORE removing assignee
    try {
      await client.createComment(
        issueNumber,
        `${unclaimMarker}\n<!-- voluntary unclaim intent for @${commentAuthor} -->`
      );
    } catch (err) {
      await client.createComment(
        issueNumber,
        `Hi @${commentAuthor}, unassignment could not be initiated due to a GitHub API error (${err.message}). Assignment preserved.`
      );
      return { handled: true, action: 'unclaim_failed_marker_error' };
    }

    // Remove assignment via GitHub API
    try {
      await client.removeAssignees(issueNumber, [commentAuthor]);
    } catch (err) {
      await client.createComment(issueNumber, `Could not complete unassignment for @${commentAuthor} (${err.message}). Please ask a maintainer for assistance.`);
      return { handled: true, action: 'unclaim_failed_api_error' };
    }

    // Verify contributor is no longer assigned
    const updatedIssue = await client.getIssue(issueNumber);
    const updatedAssignees = (updatedIssue.assignees || []).map(a => a.login);

    if (!updatedAssignees.includes(commentAuthor)) {
      await client.createComment(issueNumber, templates.unassignSuccess(commentAuthor));
      return { handled: true, action: 'unclaim_success' };
    } else {
      await client.createComment(issueNumber, `Could not complete unassignment for @${commentAuthor}. Please ask a maintainer for assistance.`);
      return { handled: true, action: 'unclaim_failed' };
    }
  }

  if (command === 'claim' || command === 'assign') {
    // 1. Fetch latest issue state from GitHub
    const currentIssue = await client.getIssue(issueNumber);

    // 2. Check issue state
    if (currentIssue.state !== 'open') {
      await client.createComment(issueNumber, templates.issueNotClaimable('This issue is closed and cannot be claimed.'));
      return { handled: true, action: 'claim_rejected_closed' };
    }

    if (currentIssue.locked) {
      await client.createComment(issueNumber, templates.issueNotClaimable('This issue is locked and cannot be claimed.'));
      return { handled: true, action: 'claim_rejected_locked' };
    }

    // 3. Check existing assignees (Single-contributor guarantee)
    const currentAssignees = (currentIssue.assignees || []).map(a => a.login);
    if (currentAssignees.length > 0) {
      if (currentAssignees.includes(commentAuthor)) {
        await client.createComment(issueNumber, `Hi @${commentAuthor}, you are already assigned to this issue.`);
        return { handled: true, action: 'claim_already_own_assignee' };
      }
      await client.createComment(issueNumber, templates.alreadyAssigned(currentAssignees[0]));
      return { handled: true, action: 'claim_rejected_already_assigned' };
    }

    // 4. Verify exact 'wocs' label
    const labels = (currentIssue.labels || []).map(l => (typeof l === 'string' ? l : l.name));
    if (!labels.includes('wocs')) {
      await client.createComment(
        issueNumber,
        templates.issueNotClaimable('This issue does not have the mandatory `wocs` label and is not open for automated claiming.')
      );
      return { handled: true, action: 'claim_rejected_missing_wocs' };
    }

    // 5. Verify exactly one difficulty level
    const difficultyLevels = labels.filter(l => ['level 1', 'level 2', 'level 3'].includes(l));
    if (difficultyLevels.length === 0) {
      await client.createComment(
        issueNumber,
        templates.issueNotClaimable('This issue does not have an approved difficulty label (`level 1`, `level 2`, or `level 3`). A project maintainer or mentor must assign a level before claiming.')
      );
      return { handled: true, action: 'claim_rejected_missing_level' };
    }

    if (difficultyLevels.length > 1) {
      await client.createComment(
        issueNumber,
        templates.issueNotClaimable(`This issue has multiple conflicting difficulty labels (\`${difficultyLevels.join(', ')}\`). A maintainer must resolve these before the issue can be claimed.`)
      );
      return { handled: true, action: 'claim_rejected_conflicting_levels' };
    }

    // 6. Verify 3-active-WOCS-issues limit with reliable pagination
    let activeWocsIssues;
    try {
      activeWocsIssues = await client.listOpenWocsIssuesForAssignee(commentAuthor);
    } catch (err) {
      await client.createComment(
        issueNumber,
        `Hi @${commentAuthor}, could not verify your active issue count due to a GitHub API error (${err.message}). Please try again shortly or contact a maintainer.`
      );
      return { handled: true, action: 'claim_failed_pagination_error' };
    }

    // Exclude current issue if somehow already returned
    const otherActiveIssues = activeWocsIssues.filter(i => i.number !== issueNumber);

    if (otherActiveIssues.length >= MAX_ACTIVE_WOCS_ISSUES) {
      await client.createComment(issueNumber, templates.maxIssuesReached(commentAuthor, otherActiveIssues.length, MAX_ACTIVE_WOCS_ISSUES));
      return { handled: true, action: 'claim_rejected_max_issues' };
    }

    // 7. Transaction Phase 1: Capture intended assignment parameters and establish durable intent
    const intentTimestamp = options.now ? new Date(options.now) : new Date();
    const estimatedExpiresAt = new Date(intentTimestamp.getTime() + ASSIGNMENT_PR_WINDOW_MS);

    // Persist durable, trusted assignment-intent record before modifying GitHub assignees
    const intentRecord = formatAssignmentIntentMetadata({
      issueNumber,
      assignee: commentAuthor,
      assignedAt: intentTimestamp,
      expiresAt: estimatedExpiresAt
    });

    let intentComment;
    try {
      intentComment = await client.createComment(
        issueNumber,
        `${intentRecord}\n<!-- assignment intent established for @${commentAuthor} -->`
      );
    } catch (intentErr) {
      // If intent cannot be established, do not attempt assignment
      await client.createComment(
        issueNumber,
        `Hi @${commentAuthor}, automated assignment could not be initiated due to a GitHub API error (${intentErr.message}). Please try again shortly.`
      );
      return { handled: true, action: 'claim_failed_intent_error' };
    }

    const intentCreatedAt = intentComment?.created_at ? new Date(intentComment.created_at) : intentTimestamp;

    // 8. Transaction Phase 2: Perform GitHub assignment
    try {
      await client.addAssignees(issueNumber, [commentAuthor]);
    } catch (err) {
      await client.createComment(
        issueNumber,
        `Hi @${commentAuthor}, assignment could not be completed via GitHub API (${err.message || 'Unknown error'}). Please ensure you have accepted the repository invitation or interacted with the repository.`
      );
      return { handled: true, action: 'claim_failed_api_error' };
    }

    // 9. Transaction Phase 3: Post-assignment verification and confirmation
    // Failure-sensitive zone: if anything fails here, execute reliable rollback
    let updatedIssue;
    try {
      updatedIssue = await client.getIssue(issueNumber);
    } catch (fetchErr) {
      console.error(`Post-assignment getIssue failed on issue #${issueNumber}: ${fetchErr.message}`);
      const rollback = await executeAssignmentRollback(client, issueNumber, commentAuthor, { intentTimestamp: intentCreatedAt });
      if (rollback.verified) {
        throw new Error(`Post-assignment verification failed on issue #${issueNumber} (${fetchErr.message}). Assignment for @${commentAuthor} was safely rolled back and verified.`);
      } else {
        throw new Error(`Post-assignment verification failed on issue #${issueNumber} (${fetchErr.message}). Rollback failed or could not be verified (${rollback.message}). Assignment for @${commentAuthor} may still be active on GitHub.`);
      }
    }

    const updatedAssignees = (updatedIssue.assignees || []).map(a => a.login);

    // Handle concurrent manual assignment race without leaving multiple assignees
    if (updatedAssignees.includes(commentAuthor) && updatedAssignees.length > 1) {
      let issueEvents = [];
      if (typeof client.listIssueEvents === 'function') {
        try {
          issueEvents = await client.listIssueEvents(issueNumber);
        } catch (evErr) {
          console.warn(`Failed to retrieve events for race provenance check on #${issueNumber}: ${evErr.message}`);
        }
      }

      const otherAssignees = updatedAssignees.filter(login => login !== commentAuthor);

      // Verify automation added commentAuthor
      const botAssignAuthorEvents = (issueEvents || []).filter(e =>
        e.event === 'assigned' &&
        e.assignee?.login === commentAuthor &&
        isTrustedBotActor(e.actor) &&
        new Date(e.created_at).getTime() >= intentCreatedAt.getTime() - 5000
      );
      const automationAddedAuthor = botAssignAuthorEvents.length > 0;

      // Check if other assignees were added (manual maintainer assignment)
      const otherAssignEvents = (issueEvents || []).filter(e =>
        e.event === 'assigned' &&
        otherAssignees.includes(e.assignee?.login)
      );
      const manualAssigneesPreserved = otherAssignees.length > 0 && otherAssignEvents.length > 0;

      if (automationAddedAuthor && manualAssigneesPreserved) {
        // Safe race handling: remove ONLY commentAuthor, preserving the manual assignee(s)
        try {
          await client.removeAssignees(issueNumber, [commentAuthor]);
        } catch (remErr) {
          throw new Error(`Concurrent manual assignment race detected on issue #${issueNumber}. Attempted to remove automation-added @${commentAuthor} but removeAssignees failed (${remErr.message}). Issue now has multiple assignees (${updatedAssignees.join(', ')}).`);
        }

        // Verify final state: commentAuthor removed, otherAssignees intact
        let postRaceIssue;
        try {
          postRaceIssue = await client.getIssue(issueNumber);
        } catch (getErr) {
          throw new Error(`Concurrent manual assignment race: removed @${commentAuthor}, but post-race verification failed (${getErr.message}).`);
        }
        const postRaceAssignees = (postRaceIssue.assignees || []).map(a => a.login);
        if (!postRaceAssignees.includes(commentAuthor) && otherAssignees.every(o => postRaceAssignees.includes(o))) {
          await client.createComment(issueNumber, templates.alreadyAssigned(otherAssignees[0]));
          return { handled: true, action: 'claim_rejected_manual_assignment_race' };
        } else {
          throw new Error(`Concurrent manual assignment race on issue #${issueNumber}: rollback could not be verified. Current assignees: ${postRaceAssignees.join(', ')}.`);
        }
      } else {
        // Ambiguous provenance: do NOT perform destructive guess
        await client.createComment(
          issueNumber,
          `Hi @${commentAuthor}, an ambiguous concurrent assignment was detected on this issue with multiple assignees (${updatedAssignees.join(', ')}). Automation aborted rollback to avoid removing manual assignments. A maintainer must review and resolve issue assignees.`
        );
        return { handled: true, action: 'claim_ambiguous_race_error' };
      }
    }

    if (updatedAssignees.includes(commentAuthor) && updatedAssignees.length === 1) {
      // Retrieve relevant GitHub issue assignment event to anchor authoritative assignedAt
      let matchingEvent = null;
      if (typeof client.listIssueEvents === 'function') {
        for (let attempt = 1; attempt <= 2; attempt++) {
          try {
            const events = await client.listIssueEvents(issueNumber);
            const candidates = (events || []).filter(e =>
              e.event === 'assigned' &&
              e.assignee?.login === commentAuthor &&
              isTrustedBotActor(e.actor) &&
              new Date(e.created_at).getTime() >= intentCreatedAt.getTime() - 2000
            );
            if (candidates.length > 0) {
              candidates.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
              matchingEvent = candidates[0];
              break;
            }
          } catch (evErr) {
            console.warn(`Attempt ${attempt} to list issue events on #${issueNumber} failed: ${evErr.message}`);
          }
        }
      }

      if (!matchingEvent) {
        console.error(`Could not locate authoritative assignment event on issue #${issueNumber} for @${commentAuthor}. Executing rollback.`);
        const rollback = await executeAssignmentRollback(client, issueNumber, commentAuthor, { intentTimestamp: intentCreatedAt });
        if (rollback.verified) {
          throw new Error(`Assignment event could not be verified on issue #${issueNumber}. Assignment for @${commentAuthor} was safely rolled back to prevent untracked deadline state.`);
        } else {
          throw new Error(`Assignment event could not be verified on issue #${issueNumber}. Rollback failed or could not be verified (${rollback.message}). Assignment for @${commentAuthor} may still be active on GitHub.`);
        }
      }

      // Use event's created_at as authoritative assignedAt
      const authoritativeAssignedAt = new Date(matchingEvent.created_at);
      const authoritativeExpiresAt = new Date(authoritativeAssignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);

      try {
        await client.createComment(
          issueNumber,
          templates.successfulAssignment(commentAuthor, client.owner, client.repo, {
            assignedAt: authoritativeAssignedAt,
            expiresAt: authoritativeExpiresAt,
            issueNumber
          })
        );
        return { handled: true, action: 'claim_approved' };
      } catch (commentErr) {
        console.error(`Post-assignment confirmation comment failed on issue #${issueNumber}: ${commentErr.message}`);
        const rollback = await executeAssignmentRollback(client, issueNumber, commentAuthor, {
          intentTimestamp: intentCreatedAt,
          expectedEvent: matchingEvent
        });
        if (rollback.verified) {
          throw new Error(`Assignment confirmation comment failed to publish on issue #${issueNumber} (${commentErr.message}). Assignment for @${commentAuthor} was safely rolled back and verified.`);
        } else {
          throw new Error(`Assignment confirmation comment failed to publish on issue #${issueNumber} (${commentErr.message}). Rollback failed or could not be verified (${rollback.message}). Assignment for @${commentAuthor} may still be active on GitHub.`);
        }
      }
    } else if (updatedAssignees.length > 0 && !updatedAssignees.includes(commentAuthor)) {
      // Race condition lost
      await client.createComment(issueNumber, templates.alreadyAssigned(updatedAssignees[0]));
      return { handled: true, action: 'claim_lost_race' };
    } else {
      await client.createComment(
        issueNumber,
        `Hi @${commentAuthor}, assignment could not be confirmed. Please contact a maintainer to verify your assignment.`
      );
      return { handled: true, action: 'claim_unconfirmed' };
    }
  }

  return { handled: false, reason: `Unknown command: ${command}` };
}

// CLI runner for GitHub Actions workflow
if (process.env.GITHUB_EVENT_PATH && process.argv[1]?.endsWith('issue-command.mjs')) {
  import('node:fs').then(async fs => {
    try {
      const eventPath = process.env.GITHUB_EVENT_PATH;
      const event = JSON.parse(fs.readFileSync(eventPath, 'utf8'));
      const token = process.env.GITHUB_TOKEN;
      const repo = process.env.GITHUB_REPOSITORY;

      if (!token || !repo) {
        console.error('Missing GITHUB_TOKEN or GITHUB_REPOSITORY');
        process.exit(1);
      }

      const client = createGitHubClient(token, repo);
      const result = await handleIssueComment({ client, event });
      console.log('Result:', JSON.stringify(result));
    } catch (error) {
      console.error('Fatal error executing issue command:', error);
      process.exit(1);
    }
  });
}
