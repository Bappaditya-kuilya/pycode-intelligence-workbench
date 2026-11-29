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
  parseVoluntaryUnclaimMetadata,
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
      // Safe Notification Recovery: Recovers all pending expiry operations independently.
      if (assignees.length === 0) {
        try {
          const comments = await client.listIssueComments(issueNumber);

          // Find ALL trusted bot expiry operation records on this issue
          const opRecords = [];
          for (const comment of comments) {
            if (isTrustedBotComment(comment)) {
              const op = parseExpiryOperationMetadata(comment.body);
              if (op && op.issueNumber === issueNumber) {
                opRecords.push({ comment, meta: op });
              }
            }
          }

          if (opRecords.length === 0) {
            // No trusted expiry operation records found (e.g. manual maintainer unassignment or voluntary unclaim without expiry)
            continue;
          }

          // Fetch repository events for this issue once for all recovery checks
          let events;
          try {
            events = await client.listIssueEvents(issueNumber);
          } catch (err) {
            summary.errors.push(`Issue #${issueNumber}: Failed to retrieve issue events for notification recovery (${err.message})`);
            continue;
          }

          // Process each pending expiry operation independently
          for (const opItem of opRecords) {
            const opMeta = opItem.meta;
            const opComment = opItem.comment;
            const opCreatedAtTime = new Date(opComment.created_at || opMeta.assignedAt).getTime();

            // Condition 1: Must be past deadline
            if (now.getTime() < opMeta.expiresAt.getTime()) {
              continue;
            }

            // Condition 2: Must NOT have already been notified for this exact assignment
            const alreadyNotified = hasAssignmentExpiredNotification(comments, {
              issueNumber,
              assignee: opMeta.assignee,
              assignedAt: opMeta.assignedAt
            });
            if (alreadyNotified) {
              continue;
            }

            // Condition 3: Find matching assignment event for this exact assignment
            const matchingAssignEvents = (events || []).filter(e =>
              e.event === 'assigned' &&
              e.assignee?.login === opMeta.assignee &&
              (e.actor?.login === TRUSTED_BOT_LOGIN || (e.actor?.type === 'Bot' && e.actor?.login?.includes('github-actions'))) &&
              Math.abs(new Date(e.created_at).getTime() - opMeta.assignedAt.getTime()) <= 2000
            );
            if (matchingAssignEvents.length === 0) {
              continue;
            }
            matchingAssignEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
            const assignEvent = matchingAssignEvents[matchingAssignEvents.length - 1];
            const assignEventTime = new Date(assignEvent.created_at).getTime();

            // Find any subsequent assignment event on this issue
            const allAssignEvents = (events || []).filter(e => e.event === 'assigned');
            const subsequentAssignEvents = allAssignEvents.filter(e =>
              new Date(e.created_at).getTime() > assignEventTime
            );
            subsequentAssignEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
            const nextAssignTime = subsequentAssignEvents.length > 0 ? new Date(subsequentAssignEvents[0].created_at).getTime() : Infinity;

            // Condition 4: Check if voluntary /unclaim marker exists for this assignment
            const voluntaryUnclaimComments = comments.filter(c => {
              if (!isTrustedBotComment(c)) return false;
              const unclaim = parseVoluntaryUnclaimMetadata(c.body);
              if (!unclaim || unclaim.issueNumber !== issueNumber || unclaim.assignee !== opMeta.assignee) return false;
              if (unclaim.assignedAt && Math.abs(unclaim.assignedAt.getTime() - opMeta.assignedAt.getTime()) > 2000) return false;
              return true;
            });

            // Find unassignment event for this assignee within this assignment window
            const unassignedEvents = (events || []).filter(e =>
              e.event === 'unassigned' &&
              e.assignee?.login === opMeta.assignee &&
              new Date(e.created_at).getTime() >= assignEventTime &&
              new Date(e.created_at).getTime() < nextAssignTime
            );

            if (unassignedEvents.length === 0) {
              continue;
            }
            unassignedEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
            const relevantUnassignEvent = unassignedEvents[unassignedEvents.length - 1];
            const unassignTime = new Date(relevantUnassignEvent.created_at).getTime();

            // Verify event actor: must be trusted bot
            if (!relevantUnassignEvent.actor) {
              summary.errors.push(`Issue #${issueNumber}: Unassignment event for @${opMeta.assignee} is missing actor information`);
              continue;
            }
            const actorLogin = relevantUnassignEvent.actor?.login;
            const isBotActor = actorLogin === TRUSTED_BOT_LOGIN || (relevantUnassignEvent.actor?.type === 'Bot' && actorLogin?.includes('github-actions'));
            if (!isBotActor) {
              // Human maintainer manually unassigned
              continue;
            }

            // Check if unassignment was caused by voluntary /unclaim
            const matchingUnclaim = voluntaryUnclaimComments.find(uc => {
              const ucMeta = parseVoluntaryUnclaimMetadata(uc.body);
              const ucTime = new Date(uc.created_at || ucMeta?.requestedAt || 0).getTime();
              return unassignTime >= ucTime - 2000 && unassignTime <= ucTime + 120000;
            });
            if (matchingUnclaim) {
              // Voluntary unclaim unassigned the issue -> do NOT report as automatic expiry!
              continue;
            }

            // Condition 5: Unassignment event MUST have occurred after the expiry-operation record was created
            if (unassignTime < opCreatedAtTime - 2000) {
              // Unassignment occurred before expiry operation
              continue;
            }

            // Condition 6: No qualifying PR was submitted within the deadline
            let allPrs;
            try {
              allPrs = await getRepositoryPullRequests();
            } catch (err) {
              summary.errors.push(`Issue #${issueNumber}: Failed to list pull requests for notification recovery (${err.message})`);
              continue;
            }

            const hasQualifyingPr = allPrs.some(pr => {
              if (pr.user?.login !== opMeta.assignee) return false;
              const linkedNumbers = extractAllLinkedIssueNumbers(pr.body);
              if (!linkedNumbers.includes(issueNumber)) return false;
              return new Date(pr.created_at).getTime() <= opMeta.expiresAt.getTime();
            });

            if (hasQualifyingPr) {
              continue;
            }

            // All recovery conditions verified! Publish the assignment-specific expiry notification
            try {
              await client.createComment(
                issueNumber,
                templates.assignmentExpired(opMeta.assignee, issueNumber, {
                  assignedAt: opMeta.assignedAt,
                  expiresAt: opMeta.expiresAt
                })
              );
              summary.expired++;
            } catch (err) {
              summary.errors.push(`Issue #${issueNumber}: Failed to post recovered expiry notification comment (${err.message})`);
            }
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

      // Recheck the wocs label immediately before removal (Objective 3)
      const preRemovalLabels = (preRemovalIssue.labels || []).map(l => (typeof l === 'string' ? l : l.name));
      if (!preRemovalLabels.includes('wocs')) {
        summary.errors.push(`Issue #${issueNumber}: WOCS label removed before assignee removal. Aborting removal for safety.`);
        continue;
      }

      const preRemovalAssignees = (preRemovalIssue.assignees || []).map(a => a.login);
      if (preRemovalAssignees.length !== 1 || preRemovalAssignees[0] !== currentAssignee) continue;

      // Recheck if a qualifying PR appeared
      const hasQualifyingPrNow = allPrs.some(pr => {
        if (pr.user?.login !== currentAssignee) return false;
        const linkedNumbers = extractAllLinkedIssueNumbers(pr.body);
        if (!linkedNumbers.includes(issueNumber)) return false;
        return new Date(pr.created_at).getTime() <= latestRecord.expiresAt.getTime();
      });
      if (hasQualifyingPrNow) {
        summary.skippedProtectedByPr++;
        continue;
      }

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
