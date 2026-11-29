/**
 * Pull request intake automation script.
 * Sends a welcoming contributor onboarding comment with official WhatsApp group invitation
 * when a human contributor opens a pull request, avoiding duplicate comments.
 */

import { MARKERS, isTrustedBotComment } from './lib/constants.mjs';
import * as templates from './lib/response-templates.mjs';

/**
 * Handles pull request intake event (supports direct pull_request events or workflow_run events).
 *
 * @param {object} params
 * @param {object} params.client - GitHub API client
 * @param {object} params.event - Webhook event payload
 * @returns {Promise<{ handled: boolean, action?: string, reason?: string }>}
 */
export async function handlePullRequestIntake({ client, event }) {
  let pr = event?.pull_request;

  // Support workflow_run event payload by querying the associated pull request
  if (!pr && event?.workflow_run?.pull_requests?.length > 0) {
    const prRef = event.workflow_run.pull_requests[0];
    try {
      pr = await client.getPullRequest(prRef.number);
    } catch (err) {
      return { handled: false, reason: `Failed to retrieve pull request details for PR #${prRef.number}: ${err.message}` };
    }
  }

  if (!pr) {
    return { handled: false, reason: 'No pull request found in event payload' };
  }

  // Filter: Ignore actions other than 'opened' for direct PR events
  if (event.action && !event.workflow_run && event.action !== 'opened') {
    return { handled: false, reason: `Ignored pull request action: ${event.action}` };
  }

  // Filter: Ignore bot authors
  const author = pr.user;
  if (!author || author.type === 'Bot' || author.login?.endsWith('[bot]')) {
    return { handled: false, reason: 'Ignored bot author' };
  }

  const prNumber = pr.number;

  // Paged search through existing comments to ensure idempotency and prevent duplicate comments
  let comments;
  try {
    comments = await client.listIssueComments(prNumber);
  } catch (err) {
    throw new Error(`Failed to check existing comments on PR #${prNumber}: ${err.message}`);
  }

  const alreadyWelcomed = comments.some(c => isTrustedBotComment(c) && c.body && c.body.includes(MARKERS.PR_INTAKE));
  if (alreadyWelcomed) {
    return { handled: false, reason: 'PR intake comment already posted' };
  }

  // Post onboarding welcome comment
  const welcomeBody = templates.welcomePullRequest(author.login, prNumber);
  await client.createComment(prNumber, welcomeBody);

  return { handled: true, action: 'pr_intake_welcome_posted' };
}

// CLI runner for GitHub Actions workflow
if (process.env.GITHUB_EVENT_PATH && process.argv[1]?.endsWith('pr-intake.mjs')) {
  import('node:fs').then(async fs => {
    try {
      const { createGitHubClient } = await import('./issue-command.mjs');
      const eventPath = process.env.GITHUB_EVENT_PATH;
      const event = JSON.parse(fs.readFileSync(eventPath, 'utf8'));
      const token = process.env.GITHUB_TOKEN;
      const repo = process.env.GITHUB_REPOSITORY;

      if (!token || !repo) {
        console.error('Missing GITHUB_TOKEN or GITHUB_REPOSITORY');
        process.exit(1);
      }

      const client = createGitHubClient(token, repo);
      const result = await handlePullRequestIntake({ client, event });
      console.log('PR Intake Result:', JSON.stringify(result));
    } catch (error) {
      console.error('Fatal error during pull request intake execution:', error);
      process.exit(1);
    }
  });
}
