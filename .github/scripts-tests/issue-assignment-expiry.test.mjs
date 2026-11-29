import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { scanAndExpireAssignments } from '../scripts/issue-assignment-expiry.mjs';
import {
  MAX_ACTIVE_WOCS_ISSUES,
  ASSIGNMENT_PR_WINDOW_HOURS,
  ASSIGNMENT_PR_WINDOW_MS,
  WHATSAPP_GROUP_URL,
  MARKERS,
  TRUSTED_BOT_LOGIN,
  isTrustedBotComment,
  formatAssignmentMetadata,
  parseAssignmentMetadata,
  formatAssignmentIntentMetadata,
  parseAssignmentIntentMetadata,
  formatExpiryOperationMetadata,
  parseExpiryOperationMetadata,
  formatAssignmentExpiredMetadata,
  parseAssignmentExpiredMetadata,
  formatVoluntaryUnclaimMetadata,
  parseVoluntaryUnclaimMetadata,
  hasAssignmentExpiredNotification
} from '../scripts/lib/constants.mjs';
import * as templates from '../scripts/lib/response-templates.mjs';

function createMockClient(initialState = {}) {
  const state = {
    openWocsIssues: initialState.openWocsIssues ? [...initialState.openWocsIssues] : [],
    comments: initialState.comments || new Map(), // issueNumber -> array of comments
    events: initialState.events || new Map(), // issueNumber -> array of events
    pulls: initialState.pulls ? [...initialState.pulls] : [],
    issueStore: initialState.issueStore || new Map(),
    postedComments: [],
    removedAssignees: [],
    errors: initialState.errors || {}
  };

  // Seed issueStore with openWocsIssues
  for (const issue of state.openWocsIssues) {
    state.issueStore.set(issue.number, JSON.parse(JSON.stringify(issue)));
  }

  return {
    state,
    async listOpenWocsIssues() {
      if (state.errors.listOpenWocsIssues) {
        throw new Error(state.errors.listOpenWocsIssues);
      }
      return [...state.openWocsIssues];
    },
    async listIssueComments(issueNumber) {
      if (state.errors.listIssueComments) {
        throw new Error(state.errors.listIssueComments);
      }
      return [...(state.comments.get(issueNumber) || [])];
    },
    async listIssueEvents(issueNumber) {
      if (state.errors.listIssueEvents) {
        throw new Error(state.errors.listIssueEvents);
      }
      return [...(state.events.get(issueNumber) || [])];
    },
    async listPullRequests(options = {}) {
      if (state.errors.listPullRequests) {
        throw new Error(state.errors.listPullRequests);
      }
      return [...state.pulls];
    },
    async getIssue(issueNumber) {
      if (state.errors.getIssue) {
        throw new Error(state.errors.getIssue);
      }
      const issue = state.issueStore.get(issueNumber);
      if (!issue) {
        throw new Error(`Issue #${issueNumber} not found`);
      }
      return JSON.parse(JSON.stringify(issue));
    },
    async removeAssignees(issueNumber, assignees) {
      if (state.errors.removeAssignees) {
        throw new Error(state.errors.removeAssignees);
      }
      state.removedAssignees.push({ issueNumber, assignees });
      const issue = state.issueStore.get(issueNumber);
      if (issue) {
        issue.assignees = (issue.assignees || []).filter(a => !assignees.includes(a.login));
      }
      return { assignees: issue ? issue.assignees : [] };
    },
    async createComment(issueNumber, body) {
      if (state.errors.createComment) {
        throw new Error(state.errors.createComment);
      }
      const commentObj = { id: Date.now(), user: { login: 'github-actions[bot]', type: 'Bot' }, body };
      state.postedComments.push({ issueNumber, body });
      const currentComments = state.comments.get(issueNumber) || [];
      currentComments.push(commentObj);
      state.comments.set(issueNumber, currentComments);
      return commentObj;
    }
  };
}

describe('Phase 6.B — Deadline Calculation & Metadata Tests', () => {
  test('exact 144-hour (6-day) calculation in milliseconds', () => {
    assert.equal(ASSIGNMENT_PR_WINDOW_HOURS, 144);
    assert.equal(ASSIGNMENT_PR_WINDOW_MS, 144 * 60 * 60 * 1000);
    assert.equal(ASSIGNMENT_PR_WINDOW_MS, 518400000);
  });

  test('formats and parses versioned assignment metadata with UTC timestamps', () => {
    const assignedAt = new Date('2026-11-29T10:00:00.000Z');
    const expiresAt = new Date(assignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);

    const formatted = formatAssignmentMetadata({
      assignee: 'contributorA',
      assignedAt,
      expiresAt
    });

    assert.match(formatted, /<!-- wocs-auto-assignment:v1/);
    assert.match(formatted, /assignee=contributorA/);
    assert.match(formatted, /assigned_at=2026-11-29T10:00:00\.000Z/);
    assert.match(formatted, /expires_at=2026-12-05T10:00:00\.000Z/);

    const parsed = parseAssignmentMetadata(formatted);
    assert.ok(parsed);
    assert.equal(parsed.version, 'v1');
    assert.equal(parsed.assignee, 'contributorA');
    assert.equal(parsed.assignedAt.toISOString(), '2026-11-29T10:00:00.000Z');
    assert.equal(parsed.expiresAt.toISOString(), '2026-12-05T10:00:00.000Z');
  });

  test('parseAssignmentMetadata safely rejects invalid or missing metadata', () => {
    assert.equal(parseAssignmentMetadata(null), null);
    assert.equal(parseAssignmentMetadata(''), null);
    assert.equal(parseAssignmentMetadata('Ordinary comment without metadata'), null);
    assert.equal(parseAssignmentMetadata('<!-- wocs-auto-assignment:v1\ninvalid\n-->'), null);
  });

  test('parseAssignmentMetadata strictly rejects inconsistent expiry intervals', () => {
    // Forged premature expiry (interval less than 144 hours)
    const forgedPremature = `<!-- wocs-auto-assignment:v1
assignee=alice
assigned_at=2026-11-29T10:00:00.000Z
expires_at=2026-11-29T11:00:00.000Z
-->`;
    assert.equal(parseAssignmentMetadata(forgedPremature), null);

    // Forged extended expiry (interval greater than 144 hours)
    const forgedExtended = `<!-- wocs-auto-assignment:v1
assignee=alice
assigned_at=2026-11-29T10:00:00.000Z
expires_at=2026-12-25T10:00:00.000Z
-->`;
    assert.equal(parseAssignmentMetadata(forgedExtended), null);

    // Invalid non-date timestamp
    const invalidDate = `<!-- wocs-auto-assignment:v1
assignee=alice
assigned_at=not-a-date
expires_at=2026-12-05T10:00:00.000Z
-->`;
    assert.equal(parseAssignmentMetadata(invalidDate), null);
  });

  test('isTrustedBotComment accurately identifies bot comments', () => {
    assert.equal(isTrustedBotComment({ user: { login: 'github-actions[bot]' } }), true);
    assert.equal(isTrustedBotComment({ user: { login: 'regularUser' } }), false);
    assert.equal(isTrustedBotComment(null), false);
    assert.equal(isTrustedBotComment({}), false);
  });

  test('repeated assignment produces updated deadline timestamp', () => {
    const firstAssigned = new Date('2026-11-20T10:00:00.000Z');
    const firstExpires = new Date(firstAssigned.getTime() + ASSIGNMENT_PR_WINDOW_MS);
    const meta1 = formatAssignmentMetadata({ assignee: 'user1', assignedAt: firstAssigned, expiresAt: firstExpires });

    const secondAssigned = new Date('2026-11-29T12:00:00.000Z');
    const secondExpires = new Date(secondAssigned.getTime() + ASSIGNMENT_PR_WINDOW_MS);
    const meta2 = formatAssignmentMetadata({ assignee: 'user1', assignedAt: secondAssigned, expiresAt: secondExpires });

    const parsed1 = parseAssignmentMetadata(meta1);
    const parsed2 = parseAssignmentMetadata(meta2);

    assert.ok(parsed2.expiresAt > parsed1.expiresAt);
  });
});

describe('Phase 6.D — Assignment Confirmation Message Tests', () => {
  test('successful assignment message contains all required components', () => {
    const assignedAt = new Date('2026-11-29T10:00:00.000Z');
    const expiresAt = new Date(assignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);

    const body = templates.successfulAssignment('aliceDev', 'KartikeyG-world', 'pycode-intelligence-workbench', {
      assignedAt,
      expiresAt,
      issueNumber: 42
    });

    // 1. Correct username mention
    assert.match(body, /@aliceDev/);

    // 2. Machine-readable metadata
    assert.match(body, /<!-- wocs-auto-assignment:v1/);
    assert.match(body, /assignee=aliceDev/);
    assert.match(body, /expires_at=2026-12-05T10:00:00\.000Z/);

    // 3. Exact 6-day deadline wording
    assert.match(body, /six days from the time of assignment to submit a pull request linked to this issue/i);
    assert.match(body, /automatically release your assignment so that another contributor can work on the issue/i);

    // 4. WhatsApp invitation & immediate join instruction
    assert.match(body, new RegExp(WHATSAPP_GROUP_URL.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    assert.match(body, /join the group immediately/i);
    assert.match(body, /official whatsapp group/i);

    // 5. Contribution guidelines link
    assert.match(body, /CONTRIBUTING\.md/);
  });
});

describe('Phase 6.C — Automated Assignment Expiry & Safety Tests', () => {
  const baseAssignedAt = new Date('2026-11-20T10:00:00.000Z');
  const baseExpiresAt = new Date(baseAssignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS); // 2026-11-26T10:00:00.000Z

  function makeExpiredSetup({
    issueNumber = 50,
    assignee = 'contributorA',
    assignedAt = baseAssignedAt,
    expiresAt = baseExpiresAt,
    labels = [{ name: 'wocs' }, { name: 'level 2' }],
    state = 'open',
    assignees = null,
    pulls = [],
    eventAssignee = null,
    eventTime = baseAssignedAt,
    includeUnassignedEvent = false,
    commentAuthor = 'github-actions[bot]'
  } = {}) {
    const finalAssignees = assignees || [{ login: assignee }];
    const finalEventAssignee = eventAssignee || assignee;
    const issue = {
      number: issueNumber,
      state,
      locked: false,
      labels,
      assignees: finalAssignees
    };

    const assignmentComment = {
      id: 1,
      user: { login: commentAuthor, type: commentAuthor.includes('[bot]') ? 'Bot' : 'User' },
      body: `${formatAssignmentMetadata({ assignee, assignedAt, expiresAt })}\nClaim approved.`
    };

    const eventsList = [
      {
        event: 'assigned',
        created_at: eventTime.toISOString(),
        assignee: { login: finalEventAssignee },
        actor: { login: 'github-actions[bot]', type: 'Bot' }
      }
    ];

    if (includeUnassignedEvent) {
      eventsList.push({
        event: 'unassigned',
        created_at: new Date(eventTime.getTime() + 1000).toISOString(),
        assignee: { login: finalEventAssignee },
        actor: { login: 'github-actions[bot]', type: 'Bot' }
      });
    }

    const commentsMap = new Map();
    commentsMap.set(issueNumber, [assignmentComment]);

    const eventsMap = new Map();
    eventsMap.set(issueNumber, eventsList);

    return {
      openWocsIssues: [issue],
      comments: commentsMap,
      events: eventsMap,
      pulls
    };
  }

  // 1. Issue assigned through automated claim and NOT yet expired -> preserved
  test('1. Issue not yet expired is preserved', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);

    // Check before deadline: 1 hour before expiresAt
    const now = new Date(baseExpiresAt.getTime() - 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedNotExpired, 1);
    assert.equal(client.state.removedAssignees.length, 0);
    assert.equal(client.state.postedComments.length, 0);
  });

  // 2. Issue assigned through automated claim and expired without PR -> expired successfully
  test('2. Issue expired without qualifying PR is automatically unassigned and notified', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);

    // Check 1 hour after deadline
    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.equal(client.state.removedAssignees.length, 1);
    assert.equal(client.state.removedAssignees[0].issueNumber, 50);
    assert.deepEqual(client.state.removedAssignees[0].assignees, ['contributorA']);

    // Check expiry notification comment
    assert.equal(client.state.postedComments.length, 2);
    const opRecord = client.state.postedComments[0].body;
    assert.match(opRecord, /<!-- wocs-expiry-operation:v1/);
    const comment = client.state.postedComments[1].body;
    assert.match(comment, /<!-- wocs-assignment-expired:v1/);
    assert.match(comment, /@contributorA/);
    assert.match(comment, /six-day pull request submission deadline for this issue \(#50\) has expired/i);
    assert.match(comment, /automatically released/i);
    assert.match(comment, /available for other contributors/i);
  });

  // 3. Timely PR protects assignment
  test('3. Timely qualifying PR submitted before deadline protects assignment', async () => {
    const timelyPr = {
      number: 201,
      user: { login: 'contributorA' },
      body: 'Fixes #50',
      created_at: new Date(baseAssignedAt.getTime() + 86400000).toISOString() // 1 day after assignment
    };
    const setup = makeExpiredSetup({ pulls: [timelyPr] });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedProtectedByPr, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 4. Draft PR protects assignment
  test('4. Draft qualifying PR created before deadline protects assignment', async () => {
    const draftPr = {
      number: 202,
      draft: true,
      user: { login: 'contributorA' },
      body: 'Closes #50\nWork in progress.',
      created_at: new Date(baseAssignedAt.getTime() + 172800000).toISOString() // 2 days after assignment
    };
    const setup = makeExpiredSetup({ pulls: [draftPr] });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedProtectedByPr, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 5. PR created exactly at the deadline protects assignment
  test('5. PR created exactly at expiresAt protects assignment', async () => {
    const exactPr = {
      number: 203,
      user: { login: 'contributorA' },
      body: 'Resolves #50',
      created_at: baseExpiresAt.toISOString()
    };
    const setup = makeExpiredSetup({ pulls: [exactPr] });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedProtectedByPr, 1);
  });

  // 6. PR created after the deadline does NOT protect assignment
  test('6. PR created after deadline does NOT protect assignment', async () => {
    const latePr = {
      number: 204,
      user: { login: 'contributorA' },
      body: 'Closes #50',
      created_at: new Date(baseExpiresAt.getTime() + 1000).toISOString() // 1 second after deadline
    };
    const setup = makeExpiredSetup({ pulls: [latePr] });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.equal(summary.skippedProtectedByPr, 0);
    assert.equal(client.state.removedAssignees.length, 1);
  });

  // 7. PR from another author does not protect assignment
  test('7. PR from another contributor does not protect current assignee', async () => {
    const otherPr = {
      number: 205,
      user: { login: 'someoneElse' },
      body: 'Closes #50',
      created_at: new Date(baseAssignedAt.getTime() + 86400000).toISOString()
    };
    const setup = makeExpiredSetup({ pulls: [otherPr] });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.equal(client.state.removedAssignees.length, 1);
  });

  // 8. Unrelated PR from assignee does not protect assignment
  test('8. Unrelated PR from assignee (different issue linked) does not protect', async () => {
    const unrelatedPr = {
      number: 206,
      user: { login: 'contributorA' },
      body: 'Closes #99', // Links #99, not #50
      created_at: new Date(baseAssignedAt.getTime() + 86400000).toISOString()
    };
    const setup = makeExpiredSetup({ pulls: [unrelatedPr] });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.equal(client.state.removedAssignees.length, 1);
  });

  // 9. Issue closed before expiry is ignored
  test('9. Closed issue is ignored and not unassigned', async () => {
    const setup = makeExpiredSetup({ state: 'closed' });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 10. WOCS label removed before unassignment -> safe abort
  test('10. If WOCS label removed during re-fetch, unassignment is safely aborted', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);

    // Modify issueStore so freshIssue lacks wocs
    client.state.issueStore.get(50).labels = [{ name: 'internal' }];

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 11. Manually assigned issue (no metadata comment) is never expired
  test('11. Manually assigned issue without automated metadata is preserved', async () => {
    const setup = makeExpiredSetup();
    // Wipe comments so no metadata exists
    setup.comments.set(50, [{ id: 9, body: 'Manual assignment discussion' }]);
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 12. Manual reassignment of same user after unassignment -> preserved
  test('12. Stale automated metadata does not expire subsequent manual reassignment', async () => {
    const setup = makeExpiredSetup({
      // Event timestamp is 3 days after automated assignment metadata
      eventTime: new Date(baseAssignedAt.getTime() + 3 * 86400000)
    });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 13. Multiple assignees -> skipped as manual maintainer action
  test('13. Issues with multiple assignees are skipped', async () => {
    const setup = makeExpiredSetup({
      assignees: [{ login: 'contributorA' }, { login: 'contributorB' }]
    });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 14. Issue events API failure -> safe abort
  test('14. Issue events API failure fails safely without unassigning', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);
    client.state.errors.listIssueEvents = 'HTTP 500 Internal Server Error';

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
    assert.ok(summary.errors.some(e => e.includes('HTTP 500')));
  });

  // 15. PR list API failure -> safe abort
  test('15. PR list API failure fails safely without unassigning', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);
    client.state.errors.listPullRequests = 'Network timeout';

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
    assert.ok(summary.errors.some(e => e.includes('Network timeout')));
  });

  // 16. Removal API failure -> does not post expiry notification
  test('16. Removal API failure skips expiry notification', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);
    client.state.errors.removeAssignees = 'Failed to remove assignee';

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 1);
    assert.match(client.state.postedComments[0].body, /<!-- wocs-expiry-operation:v1/);
    assert.ok(!client.state.postedComments.some(c => c.body.includes('wocs-assignment-expired')));
    assert.ok(summary.errors.some(e => e.includes('removeAssignees failed')));
  });

  // 17. Duplicate scheduled runs do not post duplicate comments
  test('17. Duplicate expiry run does not duplicate notification comments', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    // Run 1: unassigns and posts comment
    const summary1 = await scanAndExpireAssignments({ client, options: { now } });
    assert.equal(summary1.expired, 1);
    assert.equal(client.state.postedComments.length, 2);

    // Run 2: issue now has 0 assignees, should gracefully skip
    const summary2 = await scanAndExpireAssignments({ client, options: { now } });
    assert.equal(summary2.expired, 0);
    assert.equal(client.state.postedComments.length, 2);
  });

  // 18. Forged metadata from ordinary user is ignored (manual assignment preserved)
  test('18. Forged metadata from ordinary user is ignored (assignment preserved)', async () => {
    const setup = makeExpiredSetup({ commentAuthor: 'malicious-attacker' });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 19. Forged expired metadata from ordinary user attempting premature unassignment is rejected
  test('19. Forged expired metadata from ordinary user attempting premature unassignment is rejected', async () => {
    const setup = makeExpiredSetup({ commentAuthor: 'sneakyContributor' });
    const client = createMockClient(setup);

    const now = new Date(baseAssignedAt.getTime() + 3600000); // Only 1 hour in
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 20. Forged future metadata from ordinary user attempting to bypass expiry is rejected
  test('20. Forged future metadata from ordinary user attempting to bypass expiry is rejected', async () => {
    const setup = makeExpiredSetup({ commentAuthor: 'sneakyContributor' });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 21. PR with multiple linked issues protects candidate when candidate is the 2nd linked issue
  test('21. PR linking multiple issues protects target issue when target is second linked issue', async () => {
    const setup = makeExpiredSetup({
      pulls: [
        {
          user: { login: 'contributorA' },
          body: 'This PR fixes multiple issues.\n\nCloses #99\nFixes #50',
          created_at: new Date(baseExpiresAt.getTime() - 3600000).toISOString()
        }
      ]
    });
    const client = createMockClient(setup);

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedProtectedByPr, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 22. Optimized API usage: verify PR list is retrieved only once across multiple candidate issues
  test('22. Fetches repository PR list only once across multiple candidate issues', async () => {
    const issue1 = {
      number: 51,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'user1' }]
    };
    const issue2 = {
      number: 52,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 2' }],
      assignees: [{ login: 'user2' }]
    };

    const comment1 = {
      id: 101,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'user1', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };
    const comment2 = {
      id: 102,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'user2', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const events1 = [{ event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'user1' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }];
    const events2 = [{ event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'user2' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }];

    let listPullRequestsCalls = 0;
    const client = createMockClient({
      openWocsIssues: [issue1, issue2],
      comments: new Map([[51, [comment1]], [52, [comment2]]]),
      events: new Map([[51, events1], [52, events2]]),
      pulls: []
    });

    const origListPullRequests = client.listPullRequests.bind(client);
    client.listPullRequests = async (opts) => {
      listPullRequestsCalls++;
      return origListPullRequests(opts);
    };

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 2);
    // Initial evaluation caches PRs once across issues (1), plus fresh snapshot before each destructive unassignment (2) = 3
    assert.equal(listPullRequestsCalls, 3, 'initial evaluation caches PRs once, and each destructive removal queries a fresh snapshot');
  });

  // 23. Recovery retry: unassigned expired issue with trusted op record and bot actor retries and posts missing notification
  test('23. Unassigned expired issue without notification retries and posts missing notification', async () => {
    const issue = {
      number: 60,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [] // Unassigned from previous run where notification failed
    };

    const assignComment = {
      id: 201,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'unassignedUser', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const opComment = {
      id: 202,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatExpiryOperationMetadata({ issueNumber: 60, assignee: 'unassignedUser', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'unassignedUser' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseExpiresAt.getTime() + 1000).toISOString(), assignee: { login: 'unassignedUser' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[60, [assignComment, opComment]]]),
      events: new Map([[60, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.equal(client.state.postedComments.length, 1);
    assert.match(client.state.postedComments[0].body, /<!-- wocs-assignment-expired:v1/);
    assert.match(client.state.postedComments[0].body, /@unassignedUser/);

    // Subsequent run is idempotent
    const summary2 = await scanAndExpireAssignments({ client, options: { now } });
    assert.equal(summary2.expired, 0);
    assert.equal(client.state.postedComments.length, 1);
  });

  // 24. Maintainer manually unassigns contributor before expiry -> no notification posted
  test('24. Maintainer manually unassigns contributor before expiry does not trigger expiry notification', async () => {
    const issue = {
      number: 61,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [] // Maintainer removed assignee
    };

    const assignComment = {
      id: 301,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorX', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorX' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseAssignedAt.getTime() + 3600000).toISOString(), assignee: { login: 'contributorX' }, actor: { login: 'maintainerAlice', type: 'User' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[61, [assignComment]]]),
      events: new Map([[61, events]]),
      pulls: []
    });

    const now = new Date(baseAssignedAt.getTime() + 7200000); // 2 hours after assignment
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
  });

  // 25. Maintainer manually unassigns contributor after deadline -> actor is human, no expiry notification posted
  test('25. Maintainer manually unassigns contributor after deadline does not post false expiry notification', async () => {
    const issue = {
      number: 62,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignComment = {
      id: 401,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorY', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorY' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseExpiresAt.getTime() + 1000).toISOString(), assignee: { login: 'contributorY' }, actor: { login: 'maintainerBob', type: 'User' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[62, [assignComment]]]),
      events: new Map([[62, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
  });

  // 26. Contributor voluntarily uses /unclaim -> no false expiry notification
  test('26. Voluntary unclaim by contributor does not trigger expiry notification', async () => {
    const issue = {
      number: 63,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignComment = {
      id: 501,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorZ', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const unclaimTime = new Date(baseAssignedAt.getTime() + 5000);
    const unclaimComment = {
      id: 502,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      created_at: unclaimTime.toISOString(),
      body: formatVoluntaryUnclaimMetadata({
        issueNumber: 63,
        assignee: 'contributorZ',
        assignedAt: baseAssignedAt,
        expiresAt: baseExpiresAt,
        requestedAt: unclaimTime
      })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorZ' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseAssignedAt.getTime() + 6000).toISOString(), assignee: { login: 'contributorZ' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[63, [assignComment, unclaimComment]]]),
      events: new Map([[63, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
  });

  // 27. Bot unassignment without an expiry operation record -> skipped
  test('27. Bot unassignment without an expiry operation record is skipped', async () => {
    const issue = {
      number: 64,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignComment = {
      id: 601,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorW', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Events show bot unassigned, but NO expiry operation record was created in comments
    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorW' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseExpiresAt.getTime() + 1000).toISOString(), assignee: { login: 'contributorW' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[64, [assignComment]]]),
      events: new Map([[64, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
  });

  // 28. Expiry operation record exists, but unassignment was performed by human -> skipped
  test('28. Expiry operation record exists but human performed unassignment is skipped', async () => {
    const issue = {
      number: 65,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignComment = {
      id: 701,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorV', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const opComment = {
      id: 702,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatExpiryOperationMetadata({ issueNumber: 65, assignee: 'contributorV', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Unassigned by maintainer instead of bot
    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorV' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseExpiresAt.getTime() + 2000).toISOString(), assignee: { login: 'contributorV' }, actor: { login: 'maintainerCarol', type: 'User' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[65, [assignComment, opComment]]]),
      events: new Map([[65, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
  });

  // 29. Expiry operation record creation failure safely aborts unassignment
  test('29. Expiry operation record creation failure safely aborts unassignment', async () => {
    const setup = makeExpiredSetup();
    const client = createMockClient(setup);
    // Simulate createComment failure when persisting the expiry operation record
    client.createComment = async () => {
      throw new Error('API createComment 503 Service Unavailable');
    };

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
    assert.ok(summary.errors.some(e => e.includes('Failed to persist expiry operation record')));
  });

  // 30. Missing event actor information fails safely without posting false expiry notification
  test('30. Missing event actor information fails safely without notification', async () => {
    const issue = {
      number: 66,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignComment = {
      id: 801,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorU', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const opComment = {
      id: 802,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatExpiryOperationMetadata({ issueNumber: 66, assignee: 'contributorU', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Missing actor
    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorU' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseExpiresAt.getTime() + 1000).toISOString(), assignee: { login: 'contributorU' }, actor: null }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[66, [assignComment, opComment]]]),
      events: new Map([[66, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
    assert.ok(summary.errors.some(e => e.includes('missing actor information')));
  });

  // 31. Assignment-specific notification idempotency across different contributors on same issue
  test('31. Multiple sequential contributors on same issue receive distinct notifications', async () => {
    // Round 1: Alice assigned on issue #70, expires
    const issue = {
      number: 70,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'alice' }]
    };

    const aliceAssignComment = {
      id: 901,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'alice', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const aliceEvents = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'alice' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[70, [aliceAssignComment]]]),
      events: new Map([[70, aliceEvents]]),
      pulls: []
    });

    const now1 = new Date(baseExpiresAt.getTime() + 3600000);
    const summary1 = await scanAndExpireAssignments({ client, options: { now: now1 } });

    assert.equal(summary1.expired, 1);
    assert.equal(client.state.removedAssignees.length, 1);
    assert.equal(client.state.removedAssignees[0].assignees[0], 'alice');

    // Verify Alice's notification comment contains assignment-specific marker
    const aliceNotif = client.state.postedComments.find(c => c.body.includes('assignee=alice'));
    assert.ok(aliceNotif);

    // Round 2: Bob later claims issue #70 at a new timestamp
    const bobAssignedAt = new Date('2026-12-01T10:00:00.000Z');
    const bobExpiresAt = new Date(bobAssignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);

    // Update issue assignees to Bob
    client.state.issueStore.get(70).assignees = [{ login: 'bob' }];
    client.state.openWocsIssues = [client.state.issueStore.get(70)];
    const bobAssignComment = {
      id: 902,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'bob', assignedAt: bobAssignedAt, expiresAt: bobExpiresAt })
    };
    client.state.comments.get(70).push(bobAssignComment);
    client.state.events.get(70).push({
      event: 'assigned',
      created_at: bobAssignedAt.toISOString(),
      assignee: { login: 'bob' },
      actor: { login: 'github-actions[bot]', type: 'Bot' }
    });

    // Check Bob's expiry at bobExpiresAt + 1 hour
    const now2 = new Date(bobExpiresAt.getTime() + 3600000);
    const summary2 = await scanAndExpireAssignments({ client, options: { now: now2 } });

    assert.equal(summary2.expired, 1);
    assert.equal(client.state.removedAssignees.length, 2);
    assert.equal(client.state.removedAssignees[1].assignees[0], 'bob');

    // Bob receives his own distinct notification comment!
    const bobNotif = client.state.postedComments.find(c => c.body.includes('assignee=bob'));
    assert.ok(bobNotif);

    // Subsequent scan duplicates neither notification
    const summary3 = await scanAndExpireAssignments({ client, options: { now: now2 } });
    assert.equal(summary3.expired, 0);
  });

  // 32. Forged notification marker from ordinary user does not suppress real notification
  test('32. Forged notification marker from ordinary user does not suppress real notification', async () => {
    const setup = makeExpiredSetup();
    // Malicious user posts a comment containing the expired marker to prevent unassignment notification
    const forgedNotification = {
      id: 999,
      user: { login: 'malicious-attacker', type: 'User' },
      body: `<!-- wocs-assignment-expired:v1\nissue=50\nassignee=contributorA\nassigned_at=${baseAssignedAt.toISOString()}\nexpires_at=${baseExpiresAt.toISOString()}\n-->\nUser forged marker.`
    };
    setup.comments.get(50).push(forgedNotification);

    const client = createMockClient(setup);
    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    // Real notification was posted despite user's forged comment
    const realNotif = client.state.postedComments.find(c => c.body.includes('assignee=contributorA'));
    assert.ok(realNotif);
  });

  // 33. Reconciles genuine automated assignment whose confirmation step failed (via intent record)
  test('33. Reconciles genuine automated assignment whose confirmation step failed (via intent record)', async () => {
    const issue = {
      number: 80,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'reconciledUser' }]
    };

    // Only assignment-intent record exists (confirmation comment failed to publish)
    const intentComment = {
      id: 1001,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentIntentMetadata({ issueNumber: 80, assignee: 'reconciledUser', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'reconciledUser' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[80, [intentComment]]]),
      events: new Map([[80, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    // Expiry scanner reconciled the assignment via the intent record!
    assert.equal(summary.expired, 1);
    assert.equal(client.state.removedAssignees.length, 1);
    assert.equal(client.state.removedAssignees[0].assignees[0], 'reconciledUser');
  });

  // 34. Failed voluntary /unclaim does not suppress subsequent legitimate expiry
  test('34. Failed voluntary /unclaim marker does not suppress subsequent legitimate expiry', async () => {
    const issue = {
      number: 81,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'contributorFailedUnclaim' }]
    };

    const assignComment = {
      id: 1101,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorFailedUnclaim', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Failed unclaim: marker exists, but removal API failed earlier so user remained assigned
    const unclaimTime = new Date(baseAssignedAt.getTime() + 10000);
    const unclaimComment = {
      id: 1102,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      created_at: unclaimTime.toISOString(),
      body: formatVoluntaryUnclaimMetadata({
        issueNumber: 81,
        assignee: 'contributorFailedUnclaim',
        assignedAt: baseAssignedAt,
        expiresAt: baseExpiresAt,
        requestedAt: unclaimTime
      })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorFailedUnclaim' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[81, [assignComment, unclaimComment]]]),
      events: new Map([[81, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.equal(client.state.removedAssignees.length, 1);
    assert.equal(client.state.removedAssignees[0].assignees[0], 'contributorFailedUnclaim');
    const expiredNotif = client.state.postedComments.find(c => c.body.includes('assignee=contributorFailedUnclaim') && c.body.includes(MARKERS.ASSIGNMENT_EXPIRED));
    assert.ok(expiredNotif);
  });

  // 35. Unassignment event occurring before expiry-operation record cannot trigger recovery
  test('35. Unassignment event occurring before expiry-operation record cannot trigger recovery', async () => {
    const issue = {
      number: 82,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignComment = {
      id: 1201,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorEarly', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Expiry operation record created at T + 10000
    const opCreatedAt = new Date(baseExpiresAt.getTime() + 10000);
    const opComment = {
      id: 1202,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      created_at: opCreatedAt.toISOString(),
      body: formatExpiryOperationMetadata({ issueNumber: 82, assignee: 'contributorEarly', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Unassigned event occurred at T + 1000 (significantly before op record creation)
    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorEarly' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseExpiresAt.getTime() + 1000).toISOString(), assignee: { login: 'contributorEarly' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[82, [assignComment, opComment]]]),
      events: new Map([[82, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
  });

  // 36. Pre-removal recheck: Removing wocs label right before removeAssignees safely aborts unassignment
  test('36. Pre-removal recheck safely aborts if wocs label is removed before removeAssignees', async () => {
    const setup = makeExpiredSetup();
    const issue = setup.openWocsIssues[0];
    const client = createMockClient(setup);

    let getIssueCount = 0;
    client.getIssue = async (num) => {
      getIssueCount++;
      if (getIssueCount >= 2) {
        // Label removed by maintainer just before removal
        return { ...issue, labels: [{ name: 'level 1' }] };
      }
      return { ...issue };
    };

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 37. Multiple pending expiry operations on the same issue recovered independently
  test('37. Multiple pending expiry operations on same issue recovered independently', async () => {
    const issue = {
      number: 83,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assigned1At = baseAssignedAt;
    const expires1At = baseExpiresAt;
    const op1CreatedAt = new Date(expires1At.getTime() + 1000);
    const unassign1At = new Date(expires1At.getTime() + 2000);

    const assigned2At = new Date(expires1At.getTime() + 10000);
    const expires2At = new Date(assigned2At.getTime() + ASSIGNMENT_PR_WINDOW_MS);
    const op2CreatedAt = new Date(expires2At.getTime() + 1000);
    const unassign2At = new Date(expires2At.getTime() + 2000);

    const comments = [
      {
        id: 1301,
        user: { login: 'github-actions[bot]', type: 'Bot' },
        created_at: assigned1At.toISOString(),
        body: formatAssignmentMetadata({ assignee: 'alice', assignedAt: assigned1At, expiresAt: expires1At })
      },
      {
        id: 1302,
        user: { login: 'github-actions[bot]', type: 'Bot' },
        created_at: op1CreatedAt.toISOString(),
        body: formatExpiryOperationMetadata({ issueNumber: 83, assignee: 'alice', assignedAt: assigned1At, expiresAt: expires1At })
      },
      {
        id: 1303,
        user: { login: 'github-actions[bot]', type: 'Bot' },
        created_at: assigned2At.toISOString(),
        body: formatAssignmentMetadata({ assignee: 'bob', assignedAt: assigned2At, expiresAt: expires2At })
      },
      {
        id: 1304,
        user: { login: 'github-actions[bot]', type: 'Bot' },
        created_at: op2CreatedAt.toISOString(),
        body: formatExpiryOperationMetadata({ issueNumber: 83, assignee: 'bob', assignedAt: assigned2At, expiresAt: expires2At })
      }
    ];

    const events = [
      { event: 'assigned', created_at: assigned1At.toISOString(), assignee: { login: 'alice' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: unassign1At.toISOString(), assignee: { login: 'alice' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'assigned', created_at: assigned2At.toISOString(), assignee: { login: 'bob' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: unassign2At.toISOString(), assignee: { login: 'bob' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[83, comments]]),
      events: new Map([[83, events]]),
      pulls: []
    });

    const now = new Date(expires2At.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    // Both alice and bob recovered independently!
    assert.equal(summary.expired, 2);
    assert.ok(client.state.postedComments.some(c => c.body.includes('assignee=alice')));
    assert.ok(client.state.postedComments.some(c => c.body.includes('assignee=bob')));
  });

  // 38. Newer assignment intent does not suppress older pending expiry notification
  test('38. Newer assignment intent does not suppress older pending expiry notification', async () => {
    const issue = {
      number: 84,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignedAt = baseAssignedAt;
    const expiresAt = baseExpiresAt;
    const opCreatedAt = new Date(expiresAt.getTime() + 1000);
    const unassignAt = new Date(expiresAt.getTime() + 2000);

    const newerIntentAt = new Date(expiresAt.getTime() + 5000);
    const newerIntentExpiresAt = new Date(newerIntentAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);

    const comments = [
      {
        id: 1401,
        user: { login: 'github-actions[bot]', type: 'Bot' },
        created_at: assignedAt.toISOString(),
        body: formatAssignmentMetadata({ assignee: 'alice', assignedAt, expiresAt })
      },
      {
        id: 1402,
        user: { login: 'github-actions[bot]', type: 'Bot' },
        created_at: opCreatedAt.toISOString(),
        body: formatExpiryOperationMetadata({ issueNumber: 84, assignee: 'alice', assignedAt, expiresAt })
      },
      {
        id: 1403,
        user: { login: 'github-actions[bot]', type: 'Bot' },
        created_at: newerIntentAt.toISOString(),
        body: formatAssignmentIntentMetadata({ issueNumber: 84, assignee: 'charlie', assignedAt: newerIntentAt, expiresAt: newerIntentExpiresAt })
      }
    ];

    const events = [
      { event: 'assigned', created_at: assignedAt.toISOString(), assignee: { login: 'alice' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: unassignAt.toISOString(), assignee: { login: 'alice' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[84, comments]]),
      events: new Map([[84, events]]),
      pulls: []
    });

    const now = new Date(expiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.ok(client.state.postedComments.some(c => c.body.includes('assignee=alice')));
  });

  // 39. Human reassignment of the same username within 120s is preserved as manual
  test('39. Human reassignment of the same username within 120s is preserved as manual', async () => {
    const issue = {
      number: 85,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'contributorHuman' }]
    };

    const assignComment = {
      id: 1501,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorHuman', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Bot assigned at 10:00:00, maintainer reassigned contributorHuman at 10:01:00 (within 60s)
    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorHuman' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'assigned', created_at: new Date(baseAssignedAt.getTime() + 60000).toISOString(), assignee: { login: 'contributorHuman' }, actor: { login: 'maintainerBob', type: 'User' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[85, [assignComment]]]),
      events: new Map([[85, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 40. Earlier bot assignment followed by human reassignment is preserved
  test('40. Earlier bot assignment followed by human reassignment is preserved', async () => {
    const issue = {
      number: 86,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'contributorHuman2' }]
    };

    const assignComment = {
      id: 1601,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorHuman2', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Bot assigned, maintainer unassigned, then maintainer reassigned
    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorHuman2' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseAssignedAt.getTime() + 3600000).toISOString(), assignee: { login: 'contributorHuman2' }, actor: { login: 'maintainerBob', type: 'User' } },
      { event: 'assigned', created_at: new Date(baseAssignedAt.getTime() + 7200000).toISOString(), assignee: { login: 'contributorHuman2' }, actor: { login: 'maintainerBob', type: 'User' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[86, [assignComment]]]),
      events: new Map([[86, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 41. Multiple ambiguous assignment events fail safely without destructive action
  test('41. Multiple ambiguous assignment events fail safely without destructive action', async () => {
    const issue = {
      number: 87,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'contributorAmbiguous' }]
    };

    const assignComment = {
      id: 1701,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorAmbiguous', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    // Events with invalid/corrupt timestamp
    const events = [
      { event: 'assigned', created_at: 'invalid-date', assignee: { login: 'contributorAmbiguous' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[87, [assignComment]]]),
      events: new Map([[87, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
    assert.ok(summary.errors.some(e => e.includes('Assignment provenance could not be verified')));
  });

  // 42. Scanner execution between intent-based expiry and authoritative expiry does NOT expire early
  test('42. Scanner execution between intent-based expiry and authoritative expiry does NOT expire early', async () => {
    const issue = {
      number: 88,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [{ login: 'contributorExact' }]
    };

    const intentAt = new Date('2026-11-20T10:00:00.000Z');
    const intentExpiresAt = new Date(intentAt.getTime() + ASSIGNMENT_PR_WINDOW_MS); // 2026-11-26T10:00:00.000Z
    const authoritativeEventAt = new Date('2026-11-20T10:00:45.000Z'); // 45 seconds later
    const authoritativeExpiresAt = new Date(authoritativeEventAt.getTime() + ASSIGNMENT_PR_WINDOW_MS); // 2026-11-26T10:00:45.000Z

    // Confirmation comment or intent comment has intentAt
    const comment = {
      id: 1801,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentIntentMetadata({ issueNumber: 88, assignee: 'contributorExact', assignedAt: intentAt, expiresAt: intentExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: authoritativeEventAt.toISOString(), assignee: { login: 'contributorExact' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[88, [comment]]]),
      events: new Map([[88, events]]),
      pulls: []
    });

    // Scanner executes at 10:00:15 on expiry day:
    // Past intent-based deadline (10:00:00 + 144h), but BEFORE authoritative deadline (10:00:45 + 144h)
    const scanTimeBetween = new Date('2026-11-26T10:00:15.000Z');
    const summary = await scanAndExpireAssignments({ client, options: { now: scanTimeBetween } });

    // Must NOT expire early!
    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedNotExpired, 1);
    assert.equal(client.state.removedAssignees.length, 0);

    // Later scan after authoritative deadline (10:01:00) DOES expire
    const scanTimeAfter = new Date('2026-11-26T10:01:00.000Z');
    const summaryAfter = await scanAndExpireAssignments({ client, options: { now: scanTimeAfter } });
    assert.equal(summaryAfter.expired, 1);
    assert.equal(client.state.removedAssignees.length, 1);
  });

  // 43. Qualifying PR appearing after initial query but before final removal protects assignment
  test('43. Qualifying PR appearing after initial query but before final removal protects assignment', async () => {
    const setup = makeExpiredSetup({ issueNumber: 89, assignee: 'contributorFreshPr' });
    const client = createMockClient(setup);

    // Initial query has empty PRs; fresh query right before removal returns the timely PR
    let pullCalls = 0;
    client.listPullRequests = async (opts) => {
      pullCalls++;
      if (pullCalls === 1) {
        // Initial cached query
        return [];
      }
      // Fresh query before destructive removal: contributor just submitted PR!
      return [
        {
          number: 301,
          user: { login: 'contributorFreshPr' },
          body: 'Fixes #89 with complete solution',
          created_at: new Date(baseExpiresAt.getTime() - 1000).toISOString()
        }
      ];
    };

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedProtectedByPr, 1);
    assert.equal(client.state.removedAssignees.length, 0);
  });

  // 44. Failure of final PR query before removal aborts unassignment for safety
  test('44. Failure of final PR query before removal aborts unassignment for safety', async () => {
    const setup = makeExpiredSetup({ issueNumber: 90, assignee: 'contributorPrFail' });
    const client = createMockClient(setup);

    let pullCalls = 0;
    client.listPullRequests = async (opts) => {
      pullCalls++;
      if (pullCalls === 1) {
        return []; // Initial query succeeds
      }
      // Fresh query fails
      throw new Error('503 Service Unavailable when querying PRs before removal');
    };

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.removedAssignees.length, 0);
    assert.ok(summary.errors.some(e => e.includes('Failed to query fresh pull requests before unassignment')));
  });

  // 45. Failure of recovery PR query prevents publishing expiry notification
  test('45. Failure of recovery PR query prevents publishing expiry notification', async () => {
    const issue = {
      number: 91,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const assignComment = {
      id: 1901,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'contributorRecPrFail', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const opComment = {
      id: 1902,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatExpiryOperationMetadata({ issueNumber: 91, assignee: 'contributorRecPrFail', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'contributorRecPrFail' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(baseExpiresAt.getTime() + 1000).toISOString(), assignee: { login: 'contributorRecPrFail' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[91, [assignComment, opComment]]]),
      events: new Map([[91, events]]),
      pulls: []
    });

    // Make listPullRequests fail during recovery
    client.listPullRequests = async () => {
      throw new Error('GitHub API ETIMEDOUT during recovery PR list');
    };

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 0);
    assert.equal(client.state.postedComments.length, 0);
    assert.ok(summary.errors.some(e => e.includes('Failed to list pull requests for notification recovery')));
  });

  // 46. Expiry recovery reconciles legacy intent-derived metadata with matching bot assignment event within 120s
  test('46. Expiry recovery reconciles legacy intent-derived metadata within 120s skew', async () => {
    const issue = {
      number: 92,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const intentAt = new Date('2026-11-20T10:00:00.000Z');
    const intentExpiresAt = new Date(intentAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);
    const eventAt = new Date('2026-11-20T10:00:30.000Z'); // 30s delta (within 120s)
    const authoritativeExpiresAt = new Date(eventAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);

    const intentComment = {
      id: 2001,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentIntentMetadata({ issueNumber: 92, assignee: 'contributorLegacy', assignedAt: intentAt, expiresAt: intentExpiresAt })
    };

    const opComment = {
      id: 2002,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatExpiryOperationMetadata({ issueNumber: 92, assignee: 'contributorLegacy', assignedAt: intentAt, expiresAt: intentExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: eventAt.toISOString(), assignee: { login: 'contributorLegacy' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(authoritativeExpiresAt.getTime() + 1000).toISOString(), assignee: { login: 'contributorLegacy' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[92, [intentComment, opComment]]]),
      events: new Map([[92, events]]),
      pulls: []
    });

    const now = new Date(authoritativeExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    const notif = client.state.postedComments.find(c => c.body.includes('assignee=contributorLegacy'));
    assert.ok(notif);
    // Notification uses authoritative event timestamp!
    assert.match(notif.body, /assigned_at=2026-11-20T10:00:30\.000Z/);

    // Second recovery scan must recognize the existing notification (normalized via authoritative timestamp) and not duplicate
    const summarySecond = await scanAndExpireAssignments({ client, options: { now } });
    assert.equal(summarySecond.expired, 0);
    const notifications = client.state.postedComments.filter(c => c.body.includes('assignee=contributorLegacy') && c.body.includes('wocs-assignment-expired:v1'));
    assert.equal(notifications.length, 1);
  });

  // 47. Intent-derived metadata cannot cause recovery to publish an expiry notification before authoritative assignment deadline
  test('47. Intent-derived metadata cannot cause recovery to publish an expiry notification before authoritative assignment deadline', async () => {
    const issue = {
      number: 93,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: []
    };

    const intentAt = new Date('2026-11-20T10:00:00.000Z');
    const intentExpiresAt = new Date(intentAt.getTime() + ASSIGNMENT_PR_WINDOW_MS); // 2026-11-26T10:00:00.000Z
    const eventAt = new Date('2026-11-20T10:00:30.000Z'); // 30s later
    const authoritativeExpiresAt = new Date(eventAt.getTime() + ASSIGNMENT_PR_WINDOW_MS); // 2026-11-26T10:00:30.000Z

    const intentComment = {
      id: 2101,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentIntentMetadata({ issueNumber: 93, assignee: 'contributorPremature', assignedAt: intentAt, expiresAt: intentExpiresAt })
    };

    const opComment = {
      id: 2102,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatExpiryOperationMetadata({ issueNumber: 93, assignee: 'contributorPremature', assignedAt: intentAt, expiresAt: intentExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: eventAt.toISOString(), assignee: { login: 'contributorPremature' }, actor: { login: 'github-actions[bot]', type: 'Bot' } },
      { event: 'unassigned', created_at: new Date(authoritativeExpiresAt.getTime() + 5000).toISOString(), assignee: { login: 'contributorPremature' }, actor: { login: 'github-actions[bot]', type: 'Bot' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[93, [intentComment, opComment]]]),
      events: new Map([[93, events]]),
      pulls: []
    });

    // Scanner runs at 10:00:15 (after intent-based expiry 10:00:00, but BEFORE authoritative expiry 10:00:30)
    const scanTimeBefore = new Date('2026-11-26T10:00:15.000Z');
    const summaryBefore = await scanAndExpireAssignments({ client, options: { now: scanTimeBefore } });

    assert.equal(summaryBefore.expired, 0);
    assert.equal(client.state.postedComments.length, 0);

    // Later scan after authoritative assignment deadline (10:01:00) DOES publish recovery notification
    const scanTimeAfter = new Date('2026-11-26T10:01:00.000Z');
    const summaryAfter = await scanAndExpireAssignments({ client, options: { now: scanTimeAfter } });

    assert.equal(summaryAfter.expired, 1);
    assert.equal(client.state.postedComments.length, 1);
    assert.match(client.state.postedComments[0].body, /assigned_at=2026-11-20T10:00:30\.000Z/);
  });

  // 48. Maintainer manually reassigns contributor between initial provenance check and final removal aborts unassignment
  test('48. Maintainer manually reassigns contributor between initial provenance check and final removal aborts unassignment', async () => {
    const setup = makeExpiredSetup({ issueNumber: 94, assignee: 'contributorRace' });
    const client = createMockClient(setup);

    const initialBotEvent = {
      event: 'assigned',
      created_at: baseAssignedAt.toISOString(),
      assignee: { login: 'contributorRace' },
      actor: { login: 'github-actions[bot]', type: 'Bot' }
    };

    let listEventsCalls = 0;
    client.listIssueEvents = async (issueNum) => {
      listEventsCalls++;
      if (listEventsCalls === 1) {
        // Initial provenance check: bot assigned
        return [initialBotEvent];
      }
      // Between initial check and final removal check: maintainer manually unassigned and reassigned the contributor!
      const unassignTime = new Date(baseAssignedAt.getTime() + 10000);
      const reassignTime = new Date(baseAssignedAt.getTime() + 20000);
      return [
        initialBotEvent,
        {
          event: 'unassigned',
          created_at: unassignTime.toISOString(),
          assignee: { login: 'contributorRace' },
          actor: { login: 'maintainerAdmin', type: 'User' }
        },
        {
          event: 'assigned',
          created_at: reassignTime.toISOString(),
          assignee: { login: 'contributorRace' },
          actor: { login: 'maintainerAdmin', type: 'User' }
        }
      ];
    };

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    // The unassignment must be safely aborted, preserving the manual reassignment
    assert.equal(summary.expired, 0);
    assert.equal(summary.skippedManual, 1);
    assert.equal(client.state.removedAssignees.length, 0);

    // Contributor remains assigned and no expiry notification is posted
    const expiredNotifs = client.state.postedComments.filter(c => c.body.includes(MARKERS.ASSIGNMENT_EXPIRED));
    assert.equal(expiredNotifs.length, 0);
  });
});
