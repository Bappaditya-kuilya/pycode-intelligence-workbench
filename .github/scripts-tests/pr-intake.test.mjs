import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { handlePullRequestIntake } from '../scripts/pr-intake.mjs';
import { WHATSAPP_GROUP_URL, MARKERS } from '../scripts/lib/constants.mjs';

function createMockClient(initialState = {}) {
  const state = {
    prs: initialState.prs || new Map(),
    comments: initialState.comments || new Map(),
    createdComments: [],
    errors: initialState.errors || {}
  };

  return {
    state,
    async getPullRequest(prNumber) {
      if (state.errors.getPullRequest) {
        throw new Error(state.errors.getPullRequest);
      }
      const pr = state.prs.get(prNumber);
      if (!pr) throw new Error(`PR #${prNumber} not found`);
      return JSON.parse(JSON.stringify(pr));
    },
    async listIssueComments(prNumber) {
      if (state.errors.listIssueComments) {
        throw new Error(state.errors.listIssueComments);
      }
      return [...(state.comments.get(prNumber) || [])];
    },
    async createComment(prNumber, body) {
      if (state.errors.createComment) {
        throw new Error(state.errors.createComment);
      }
      const commentObj = { id: Date.now(), user: { login: 'github-actions[bot]', type: 'Bot' }, body };
      state.createdComments.push({ prNumber, body });
      const current = state.comments.get(prNumber) || [];
      current.push(commentObj);
      state.comments.set(prNumber, current);
      return commentObj;
    }
  };
}

describe('Phase 6.E — Pull Request Intake & Contributor Onboarding Tests', () => {
  test('1. Valid PR opened event posts onboarding comment with WhatsApp invitation', async () => {
    const client = createMockClient();
    const event = {
      action: 'opened',
      pull_request: {
        number: 45,
        user: { login: 'contributorAlice', type: 'User' }
      }
    };

    const result = await handlePullRequestIntake({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'pr_intake_welcome_posted');
    assert.equal(client.state.createdComments.length, 1);

    const comment = client.state.createdComments[0].body;
    assert.match(comment, /<!-- pycode-pr-intake:v1 -->/);
    assert.match(comment, /@contributorAlice/);
    assert.match(comment, /PR #45/);
    assert.match(comment, /Python Code Intelligence & Performance Workbench/);
    assert.match(comment, /initial automated ci checks have completed/i);
    assert.match(comment, /maintainer or mentor will review/i);
    assert.match(comment, new RegExp(WHATSAPP_GROUP_URL.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    assert.match(comment, /join the group immediately/i);
  });

  test('2. Workflow_run event with associated PR posts onboarding comment correctly', async () => {
    const prData = {
      number: 88,
      user: { login: 'devBob', type: 'User' }
    };
    const prsMap = new Map();
    prsMap.set(88, prData);

    const client = createMockClient({ prs: prsMap });
    const event = {
      workflow_run: {
        pull_requests: [{ number: 88 }]
      }
    };

    const result = await handlePullRequestIntake({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'pr_intake_welcome_posted');
    assert.equal(client.state.createdComments.length, 1);
    assert.match(client.state.createdComments[0].body, /@devBob/);
    assert.match(client.state.createdComments[0].body, /PR #88/);
  });

  test('3. Ignores bot-authored pull requests', async () => {
    const client = createMockClient();
    const event = {
      action: 'opened',
      pull_request: {
        number: 10,
        user: { login: 'dependabot[bot]', type: 'Bot' }
      }
    };

    const result = await handlePullRequestIntake({ client, event });

    assert.equal(result.handled, false);
    assert.equal(result.reason, 'Ignored bot author');
    assert.equal(client.state.createdComments.length, 0);
  });

  test('4. Ignores unsupported PR actions (synchronize, closed, edited)', async () => {
    const client = createMockClient();
    for (const action of ['synchronize', 'closed', 'edited']) {
      const event = {
        action,
        pull_request: {
          number: 12,
          user: { login: 'user1', type: 'User' }
        }
      };

      const result = await handlePullRequestIntake({ client, event });
      assert.equal(result.handled, false);
      assert.match(result.reason, /Ignored pull request action/);
      assert.equal(client.state.createdComments.length, 0);
    }
  });

  test('5. Idempotent: detects existing intake comment and prevents duplicate comments', async () => {
    const commentsMap = new Map();
    commentsMap.set(45, [
      { id: 1, user: { login: 'github-actions[bot]', type: 'Bot' }, body: `${MARKERS.PR_INTAKE}\nExisting welcome message.` }
    ]);

    const client = createMockClient({ comments: commentsMap });
    const event = {
      action: 'opened',
      pull_request: {
        number: 45,
        user: { login: 'contributorAlice', type: 'User' }
      }
    };

    const result = await handlePullRequestIntake({ client, event });

    assert.equal(result.handled, false);
    assert.equal(result.reason, 'PR intake comment already posted');
    assert.equal(client.state.createdComments.length, 0);
  });

  test('6. Re-running workflow (duplicate run) does not create duplicate comments', async () => {
    const client = createMockClient();
    const event = {
      action: 'opened',
      pull_request: {
        number: 55,
        user: { login: 'carol', type: 'User' }
      }
    };

    // First execution
    const res1 = await handlePullRequestIntake({ client, event });
    assert.equal(res1.handled, true);
    assert.equal(client.state.createdComments.length, 1);

    // Second execution (re-run)
    const res2 = await handlePullRequestIntake({ client, event });
    assert.equal(res2.handled, false);
    assert.equal(res2.reason, 'PR intake comment already posted');
    assert.equal(client.state.createdComments.length, 1);
  });

  test('7. Missing PR in event payload handled safely', async () => {
    const client = createMockClient();
    const event = {};

    const result = await handlePullRequestIntake({ client, event });

    assert.equal(result.handled, false);
    assert.equal(result.reason, 'No pull request found in event payload');
  });

  test('8. API failure retrieving PR in workflow_run handled gracefully', async () => {
    const client = createMockClient();
    client.state.errors.getPullRequest = 'Rate limit exceeded';

    const event = {
      workflow_run: {
        pull_requests: [{ number: 99 }]
      }
    };

    const result = await handlePullRequestIntake({ client, event });

    assert.equal(result.handled, false);
    assert.match(result.reason, /Failed to retrieve pull request details/);
  });

  test('9. User-created marker does NOT suppress the official onboarding comment', async () => {
    const commentsMap = new Map();
    // Ordinary contributor posts spoofed marker
    commentsMap.set(45, [
      { id: 1, user: { login: 'malicious-contributor', type: 'User' }, body: `${MARKERS.PR_INTAKE}\nUser spoofed marker.` }
    ]);

    const client = createMockClient({ comments: commentsMap });
    const event = {
      action: 'opened',
      pull_request: {
        number: 45,
        user: { login: 'contributorAlice', type: 'User' }
      }
    };

    const result = await handlePullRequestIntake({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'pr_intake_welcome_posted');
    assert.equal(client.state.createdComments.length, 1);
  });
});
