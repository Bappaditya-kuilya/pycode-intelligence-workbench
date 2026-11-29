/**
 * Automated issue assignment expiry processor.
 * Scans open WOCS issues with automated assignments, checks the 144-hour (6-day) deadline,
 * verifies whether a qualifying linked PR was submitted by the deadline,
 * and safely releases expired assignments while protecting manual maintainer assignments.
 */

import { extractAllLinkedIssueNumbers } from './lib/command-parser.mjs';
import * as templates from './lib/response-templates.mjs';
import { MARKERS, parseAssignmentMetadata, isTrustedBotComment } from './lib/constants.mjs';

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
      // Check for unassigned issues where unassignment succeeded earlier but posting notification failed (recovery retry)
      if (assignees.length === 0) {
        try {
          const comments = await client.listIssueComments(issueNumber);
          const alreadyNotified = comments.some(
            c => isTrustedBotComment(c) && c.body?.includes(MARKERS.ASSIGNMENT_EXPIRED)
          );
          if (alreadyNotified) {
            continue;
          }

          // Check if voluntary unclaim occurred
          const wasUnclaimed = comments.some(
            c => c.body?.includes('You have unclaimed this issue') || c.body?.includes('/unclaim')
          );
          if (wasUnclaimed) {
            continue;
          }

          // Check for bot automated assignment records
          const botRecords = [];
          for (const comment of comments) {
            if (isTrustedBotComment(comment)) {
              const meta = parseAssignmentMetadata(comment.body);
              if (meta) botRecords.push(meta);
            }
          }
          if (botRecords.length === 0) {
            continue;
          }
          botRecords.sort((a, b) => b.assignedAt.getTime() - a.assignedAt.getTime());
          const latestBotRecord = botRecords[0];

          if (now.getTime() < latestBotRecord.expiresAt.getTime()) {
            continue;
          }

          // Verify with issue events that this contributor was assigned and then unassigned
          let events;
          try {
            events = await client.listIssueEvents(issueNumber);
          } catch (err) {
            summary.errors.push(`Issue #${issueNumber}: Failed to retrieve issue events for notification recovery (${err.message})`);
            continue;
          }

          const assignedEvents = events.filter(e => e.event === 'assigned' && e.assignee?.login === latestBotRecord.assignee);
          const unassignedEvents = events.filter(e => e.event === 'unassigned' && e.assignee?.login === latestBotRecord.assignee);
          if (assignedEvents.length === 0 || unassignedEvents.length === 0) {
            continue;
          }

          assignedEvents.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
          const lastAssignedEvent = assignedEvents[assignedEvents.length - 1];
          const lastAssignedTime = new Date(lastAssignedEvent.created_at).getTime();

          const unassignedAfter = unassignedEvents.some(u => new Date(u.created_at).getTime() >= lastAssignedTime);
          if (!unassignedAfter) {
            continue;
          }

          if (Math.abs(lastAssignedTime - latestBotRecord.assignedAt.getTime()) > 120000) {
            continue;
          }

          // Verify no qualifying PR existed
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

          if (!hasQualifyingPr) {
            try {
              await client.createComment(issueNumber, templates.assignmentExpired(latestBotRecord.assignee, issueNumber));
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
      const assignmentRecords = [];
      for (const comment of comments) {
        if (!isTrustedBotComment(comment)) {
          continue;
        }
        const meta = parseAssignmentMetadata(comment.body);
        if (meta && meta.assignee === currentAssignee) {
          assignmentRecords.push(meta);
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

      // SAFE UNASSIGNMENT SEQUENCE
      // 1. Re-fetch fresh issue state
      let freshIssue;
      try {
        freshIssue = await client.getIssue(issueNumber);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: Failed to re-fetch issue during unassignment check (${err.message})`);
        continue;
      }

      if (freshIssue.state !== 'open') continue;
      const freshLabels = (freshIssue.labels || []).map(l => (typeof l === 'string' ? l : l.name));
      if (!freshLabels.includes('wocs')) continue;
      const freshAssignees = (freshIssue.assignees || []).map(a => a.login);
      if (freshAssignees.length !== 1 || freshAssignees[0] !== currentAssignee) continue;

      // 2. Remove assignee via GitHub API
      try {
        await client.removeAssignees(issueNumber, [currentAssignee]);
      } catch (err) {
        summary.errors.push(`Issue #${issueNumber}: GitHub API removeAssignees failed (${err.message})`);
        continue;
      }

      // 3. Confirm contributor is no longer assigned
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

      // 4. Post expiry notification comment (idempotent, avoid duplicate comments)
      let freshComments = [];
      try {
        freshComments = await client.listIssueComments(issueNumber);
      } catch {
        freshComments = [];
      }

      const alreadyNotified = freshComments.some(
        c => isTrustedBotComment(c) && c.body?.includes(MARKERS.ASSIGNMENT_EXPIRED)
      );
      if (!alreadyNotified) {
        try {
          await client.createComment(issueNumber, templates.assignmentExpired(currentAssignee, issueNumber));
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
