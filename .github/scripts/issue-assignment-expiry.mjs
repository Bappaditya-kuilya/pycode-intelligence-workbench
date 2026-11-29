/**
 * Automated issue assignment expiry processor.
 * Scans open WOCS issues with automated assignments, checks the 144-hour (6-day) deadline,
 * verifies whether a qualifying linked PR was submitted by the deadline,
 * and safely releases expired assignments while protecting manual maintainer assignments.
 */

import { extractAllLinkedIssueNumbers } from './lib/command-parser.mjs';
import * as templates from './lib/response-templates.mjs';
import {
  MARKERS,
  TRUSTED_BOT_LOGIN,
  parseAssignmentMetadata,
  parseAssignmentIntentMetadata,
  formatExpiryOperationMetadata,
  parseExpiryOperationMetadata,
  hasAssignmentExpiredNotification,
  isTrustedBotComment
} from './lib/constants.mjs';

/**
 * Scans open WOCS issues and safely expires automated assignments exceeding the 6-day deadline
 * without a qualifying pull request.
 *
 * @param {object} params
 * @param {object} params.client - GitHub API client
 * @param {object} [params.options]
 * @param {Date | string | number} [params.options.now] - Current time override for deterministic testing
 * @returns {Promise<{
 *   scanned: number,
 *   expired: number,
 *   skippedManual: number,
 *   skippedNotExpired: number,
 *   skippedProtectedByPr: number,
 *   errors: string[]
 * }>}
 */
export async function scanAndExpireAssignments({ client, options = {} }) {
  const now = options.now ? new Date(options.now) : new Date();
  const summary = {
    scanned: 0,
    expired: 0,
    skippedManual: 0,
    skippedNotExpired: 0,
    skippedProtectedByPr: 0,
    errors: []
  };

  let openWocsIssues;
  try {
    openWocsIssues = await client.listOpenWocsIssues();
  } catch (err) {
    throw new Error(`Failed to list open WOCS issues: ${err.message}`);
  }

  summary.scanned = openWocsIssues.length;

  // Cached PR list retrieval: fetched at most once across the entire scan
  let cachedAllPrs = null;
  let prListError = null;

  async function getRepositoryPullRequests() {
    if (cachedAllPrs !== null) {
      return cachedAllPrs;
    }
    if (prListError !== null) {
      throw prListError;
    }
    try {
      cachedAllPrs = await client.listPullRequests({ state: 'all' });
      return cachedAllPrs;
    } catch (err) {
      prListError = err;
      throw err;
    }
  }

  for (const issue of openWocsIssues) {
    try {
      const issueNumber = issue.number;

      // Ensure open state
      if (issue.state !== 'open') {
        continue;
      }

      // Check assignees
      const assignees = (issue.assignees || []).map(a => a.login);

      // Case B: Unassigned issue (assignees.length === 0)
      // Safe Notification Recovery: ONLY retries an expiry notification when a trusted
      // expiry operation record exists, the bot performed the unassignment, and no qualifying PR exists.
      if (assignees.length === 0) {
        try {
          const comments = await client.listIssueComments(issueNumber);

          // Find trusted bot automated assignment records or intent records
          const botRecords = [];
          for (const comment of comments) {
            if (isTrustedBotComment(comment)) {
              const meta = parseAssignmentMetadata(comment.body);
              if (meta) {
                botRecords.push(meta);
                continue;
              }
              const intent = parseAssignmentIntentMetadata(comment.body);
              if (intent) {
                botRecords.push(intent);
              }
            }
          }
          if (botRecords.length === 0) {
            continue;
          }

          botRecords.sort((a, b) => b.assignedAt.getTime() - a.assignedAt.getTime());
          const latestBotRecord = botRecords[0];

          // Condition 1: Must be past deadline
          if (now.getTime() < latestBotRecord.expiresAt.getTime()) {
            continue;
          }

          // Condition 2: Must NOT have already been notified for this exact assignment
          const alreadyNotified = hasAssignmentExpiredNotification(comments, {
            issueNumber,
            assignee: latestBotRecord.assignee,
            assignedAt: latestBotRecord.assignedAt
          });
          if (alreadyNotified) {
            continue;
          }

          // Condition 3: A trusted expiry operation record MUST exist for that exact assignment
          const opRecord = comments.find(c => {
            if (!isTrustedBotComment(c)) return false;
            const op = parseExpiryOperationMetadata(c.body);
            return (
              op &&
              op.assignee === latestBotRecord.assignee &&
              Math.abs(op.assignedAt.getTime() - latestBotRecord.assignedAt.getTime()) < 2000
            );
          });
          if (!opRecord) {
            // No trusted expiry operation record exists -> was manual unassignment or voluntary unclaim!
            // Do NOT post expiry notification!
            continue;
          }

          // Condition 4: Retrieve and verify GitHub REST issue events
          let events;
          try {
            events = await client.listIssueEvents(issueNumber);
          } catch (err) {
            summary.errors.push(`Issue #${issueNumber}: Failed to retrieve issue events for notification recovery (${err.message})`);
            continue;
          }

          // Condition 5: The original assignment event matches the recorded assignee and timestamp
          const assignedEvents = events.filter(e => e.event === 'assigned' && e.assignee?.login === latestBotRecord.assignee);
          if (assignedEvents.length === 0) {
            summary.errors.push(`Issue #${issueNumber}: Recovery skipped - no matching assignment event found`);
            continue;
          }
          assignedEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
          const lastAssignedEvent = assignedEvents[assignedEvents.length - 1];
          const lastAssignedTime = new Date(lastAssignedEvent.created_at).getTime();

          if (Math.abs(lastAssignedTime - latestBotRecord.assignedAt.getTime()) > 120000) {
            // Event timestamp differs significantly from assignment record
            continue;
          }

          // Condition 6: The relevant unassignment event belongs to the trusted GitHub Actions bot identity
          const unassignedEvents = events.filter(e => e.event === 'unassigned' && e.assignee?.login === latestBotRecord.assignee);
          if (unassignedEvents.length === 0) {
            continue;
          }
          unassignedEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
          const lastUnassignedEvent = unassignedEvents[unassignedEvents.length - 1];
          const lastUnassignedTime = new Date(lastUnassignedEvent.created_at).getTime();

          // Unassignment must have happened at or after the assignment
          if (lastUnassignedTime < lastAssignedTime) {
            continue;
          }

          // Check event actor: must be trusted bot
          const actorLogin = lastUnassignedEvent.actor?.login;
          if (!actorLogin) {
            summary.errors.push(`Issue #${issueNumber}: Recovery skipped - unassignment event missing actor information`);
            continue;
          }
          const isBotActor = actorLogin === TRUSTED_BOT_LOGIN || (lastUnassignedEvent.actor?.type === 'Bot' && actorLogin.includes('github-actions'));
          if (!isBotActor) {
            // Unassigned by a human maintainer or contributor (e.g. manual unassignment or /unclaim)
            // Even if an expiry op record was posted earlier, a human performed the unassignment -> do NOT report as bot expiry!
            continue;
          }

          // Condition 7: No newer assignment superseded the original assignment
          const allAssignedEvents = events.filter(e => e.event === 'assigned');
          allAssignedEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
          const absoluteLastAssigned = allAssignedEvents[allAssignedEvents.length - 1];
          if (absoluteLastAssigned && absoluteLastAssigned !== lastAssignedEvent) {
            continue;
          }

          // Condition 8: No qualifying PR was submitted within the deadline
          let allPrs;
          try {
            allPrs = await getRepositoryPullRequests();
          } catch (err) {
            summary.errors.push(`Issue #${issueNumber}: Failed to list pull requests for notification recovery (${err.message})`);
            continue;
          }

          const hasQualifyingPr = allPrs.some(pr => {
            if (pr.user?.login !== latestBotRecord.assignee) return false;
            const linkedNumbers = extractAllLinkedIssueNumbers(pr.body);
            if (!linkedNumbers.includes(issueNumber)) return false;
            return new Date(pr.created_at).getTime() <= latestBotRecord.expiresAt.getTime();
          });

          if (hasQualifyingPr) {
            continue;
          }

          // All recovery conditions verified! Publish the assignment-specific expiry notification
          try {
            await client.createComment(
              issueNumber,
              templates.assignmentExpired(latestBotRecord.assignee, issueNumber, {
                assignedAt: latestBotRecord.assignedAt,
                expiresAt: latestBotRecord.expiresAt
              })
            );
            summary.expired++;
          } catch (err) {
            summary.errors.push(`Issue #${issueNumber}: Failed to post recovered expiry notification comment (${err.message})`);
          }
        } catch (recoverErr) {
          summary.errors.push(`Issue #${issueNumber}: Error during notification recovery check (${recoverErr.message})`);
        }
        continue;
      }

      // If multiple assignees exist, this is non-standard / manual maintainer assignment -> preserve it
      if (assignees.length > 1) {
        summary.skippedManual++;
        continue;
      }

      const currentAssignee = assignees[0];

      // Retrieve issue comments to inspect automated assignment metadata
      let comments;
      try {
        comments = await client.listIssueComments(issueNumber);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to retrieve comments (${err.message})`);
        continue;
      }

      // Collect all automated assignment metadata matching current assignee
      // ONLY accept metadata comments authored by the trusted GitHub Actions bot identity
      // Also reconciles durable assignment intent records if confirmation publication failed
      const assignmentRecords = [];
      for (const comment of comments) {
        if (!isTrustedBotComment(comment)) {
          continue;
        }
        const meta = parseAssignmentMetadata(comment.body);
        if (meta && meta.assignee === currentAssignee) {
          assignmentRecords.push(meta);
          continue;
        }
        const intent = parseAssignmentIntentMetadata(comment.body);
        if (intent && intent.assignee === currentAssignee) {
          assignmentRecords.push(intent);
        }
      }

      // If no automated assignment metadata exists from trusted bot, it was assigned manually by maintainer
      if (assignmentRecords.length === 0) {
        summary.skippedManual++;
        continue;
      }

      // Select the latest automated assignment record
      assignmentRecords.sort((a, b) => b.assignedAt.getTime() - a.assignedAt.getTime());
      const latestRecord = assignmentRecords[0];

      // Check if assignment deadline has been reached (144 hours)
      if (now.getTime() < latestRecord.expiresAt.getTime()) {
        summary.skippedNotExpired++;
        continue;
      }

      // Verify assignment history via REST issue-events API:
      // GET /repos/{owner}/{repo}/issues/{issue_number}/events
      let events;
      try {
        events = await client.listIssueEvents(issueNumber);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to retrieve issue events (${err.message})`);
        continue;
      }

      const assignedEvents = events.filter(e => e.event === 'assigned' && e.assignee?.login === currentAssignee);
      const unassignedEvents = events.filter(e => e.event === 'unassigned' && e.assignee?.login === currentAssignee);

      if (assignedEvents.length === 0) {
        summary.errors.push(`Issue #${issueNumber}: No assignment events found in event history for @${currentAssignee}`);
        continue;
      }

      // Find latest assigned event
      assignedEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
      const lastAssignedEvent = assignedEvents[assignedEvents.length - 1];
      const lastAssignedTime = new Date(lastAssignedEvent.created_at).getTime();

      // Check if there was an unassigned event AFTER the latest assigned event
      const subsequentUnassigned = unassignedEvents.some(u => new Date(u.created_at).getTime() > lastAssignedTime);
      if (subsequentUnassigned) {
        summary.errors.push(`Issue #${issueNumber}: Inconsistent unassigned event after latest assignment`);
        continue;
      }

      // Verify that the event timestamp aligns with the automated metadata record (within 120s tolerance)
      const timeDiff = Math.abs(lastAssignedTime - latestRecord.assignedAt.getTime());
      if (timeDiff > 120000) {
        // Event timestamp differs significantly -> manual reassignment occurred after automated claim
        summary.skippedManual++;
        continue;
      }

      // Check whether assigned contributor submitted a qualifying PR within 144 hours
      let allPrs;
      try {
        allPrs = await getRepositoryPullRequests();
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to list pull requests (${err.message})`);
        continue; // Preserves fail-safe behavior: do not unassign candidate whose PR protection cannot be verified
      }

      const qualifyingPr = allPrs.find(pr => {
        // Must be authored by the currently assigned contributor
        if (pr.user?.login !== currentAssignee) return false;

        // Must explicitly link this issue using standard repository keywords (supports multiple linked issues)
        const linkedNumbers = extractAllLinkedIssueNumbers(pr.body);
        if (!linkedNumbers.includes(issueNumber)) return false;

        // Must have been created at or before expiresAt
        const prCreatedTime = new Date(pr.created_at).getTime();
        return prCreatedTime <= latestRecord.expiresAt.getTime();
      });

      if (qualifyingPr) {
        summary.skippedProtectedByPr++;
        continue;
      }

      // SAFE EXPIRY SEQUENCE (Steps 4-10)
      // 4. Re-fetch fresh issue state
      let freshIssue;
      try {
        freshIssue = await client.getIssue(issueNumber);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to re-fetch issue during unassignment check (${err.message})`);
        continue;
      }

      // 5. Confirm that it is still open, still has wocs label, and still has same sole assignee
      if (freshIssue.state !== 'open') continue;
      const freshLabels = (freshIssue.labels || []).map(l => (typeof l === 'string' ? l : l.name));
      if (!freshLabels.includes('wocs')) continue;
      const freshAssignees = (freshIssue.assignees || []).map(a => a.login);
      if (freshAssignees.length !== 1 || freshAssignees[0] !== currentAssignee) continue;

      // 6. Persist the trusted, assignment-specific expiry operation record
      let freshComments = [];
      try {
        freshComments = await client.listIssueComments(issueNumber);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to list comments before expiry operation (${err.message})`);
        continue;
      }

      const existingOpRecord = freshComments.find(c => {
        if (!isTrustedBotComment(c)) return false;
        const op = parseExpiryOperationMetadata(c.body);
        return (
          op &&
          op.assignee === currentAssignee &&
          Math.abs(op.assignedAt.getTime() - latestRecord.assignedAt.getTime()) < 2000
        );
      });

      if (!existingOpRecord) {
        const opBody = `${formatExpiryOperationMetadata({
          issueNumber,
          assignee: currentAssignee,
          assignedAt: latestRecord.assignedAt,
          expiresAt: latestRecord.expiresAt
        })}\n<!-- wocs automated expiry operation initiated for @${currentAssignee} -->`;
        try {
          await client.createComment(issueNumber, opBody);
        } catch (opErr) {
          summary.errors.push(`Issue #${issueNumber}: Failed to persist expiry operation record (${opErr.message}). Unassignment aborted for safety.`);
          continue; // If operation record cannot be persisted, do NOT unassign!
        }
      }

      // 7. Re-fetch and verify issue state again before removal
      let preRemovalIssue;
      try {
        preRemovalIssue = await client.getIssue(issueNumber);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to re-verify issue state before removal (${err.message})`);
        continue;
      }
      if (preRemovalIssue.state !== 'open') continue;
      const preRemovalAssignees = (preRemovalIssue.assignees || []).map(a => a.login);
      if (preRemovalAssignees.length !== 1 || preRemovalAssignees[0] !== currentAssignee) continue;

      // 8. Remove assignee via GitHub API
      try {
        await client.removeAssignees(issueNumber, [currentAssignee]);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: GitHub API removeAssignees failed (${err.message})`);
        continue;
      }

      // 9. Confirm contributor is no longer assigned
      let verifiedIssue;
      try {
        verifiedIssue = await client.getIssue(issueNumber);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to re-verify issue state after unassignment (${err.message})`);
        continue;
      }

      const verifiedAssignees = (verifiedIssue.assignees || []).map(a => a.login);
      if (verifiedAssignees.includes(currentAssignee)) {
        summary.errors.push(`Issue #${issueNumber}: Contributor @${currentAssignee} is still assigned after removal attempt`);
        continue;
      }

      // 10. Post assignment-specific expiry notification comment
      let postComments = [];
      try {
        postComments = await client.listIssueComments(issueNumber);
      } catch {
        postComments = [];
      }

      const alreadyNotified = hasAssignmentExpiredNotification(postComments, {
        issueNumber,
        assignee: currentAssignee,
        assignedAt: latestRecord.assignedAt
      });

      if (!alreadyNotified) {
        try {
          await client.createComment(
            issueNumber,
            templates.assignmentExpired(currentAssignee, issueNumber, {
              assignedAt: latestRecord.assignedAt,
              expiresAt: latestRecord.expiresAt
            })
          );
        } catch (err) {
          summary.errors.push(`Issue #${issueNumber}: Failed to post expiry notification comment (${err.message})`);
        }
      }

      summary.expired++;
    } catch (issueErr) {
      summary.errors.push(`Issue #${issue.number}: Unexpected error (${issueErr.message})`);
    }
  }

  return summary;
}

// CLI runner for GitHub Actions workflow
if (process.env.GITHUB_REPOSITORY && process.argv[1]?.endsWith('issue-assignment-expiry.mjs')) {
  import('node:fs').then(async () => {
    try {
      const { createGitHubClient } = await import('./issue-command.mjs');
      const token = process.env.GITHUB_TOKEN;
      const repo = process.env.GITHUB_REPOSITORY;

      if (!token || !repo) {
        console.error('Missing GITHUB_TOKEN or GITHUB_REPOSITORY');
        process.exit(1);
      }

      const client = createGitHubClient(token, repo);
      console.log(`Starting automated assignment expiry scan for ${repo}...`);
      const summary = await scanAndExpireAssignments({ client });
      console.log('Assignment Expiry Summary:', JSON.stringify(summary, null, 2));

      if (summary.errors.length > 0) {
        console.error(`Errors encountered during scan (${summary.errors.length}):`, summary.errors);
        process.exit(1);
      }
    } catch (error) {
      console.error('Fatal error during assignment expiry execution:', error);
      process.exit(1);
    }
  });
}
