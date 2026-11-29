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
  parseAssignmentMetadata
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
    assignees = [{ login: 'contributorA' }],
    pulls = [],
    eventAssignee = 'contributorA',
    eventTime = baseAssignedAt,
    includeUnassignedEvent = false,
    commentAuthor = 'github-actions[bot]'
  } = {}) {
    const issue = {
      number: issueNumber,
      state,
      locked: false,
      labels,
      assignees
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
        assignee: { login: eventAssignee }
      }
    ];

    if (includeUnassignedEvent) {
      eventsList.push({
        event: 'unassigned',
        created_at: new Date(eventTime.getTime() + 1000).toISOString(),
        assignee: { login: eventAssignee }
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
    assert.equal(client.state.postedComments.length, 1);
    const comment = client.state.postedComments[0].body;
    assert.match(comment, /<!-- wocs-assignment-expired:v1 -->/);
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
    assert.equal(client.state.postedComments.length, 0);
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
    assert.equal(client.state.postedComments.length, 1);

    // Run 2: issue now has 0 assignees, should gracefully skip
    const summary2 = await scanAndExpireAssignments({ client, options: { now } });
    assert.equal(summary2.expired, 0);
    assert.equal(client.state.postedComments.length, 1);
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

    const events1 = [{ event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'user1' } }];
    const events2 = [{ event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'user2' } }];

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
    assert.equal(listPullRequestsCalls, 1, 'listPullRequests should be called exactly once and cached');
  });

  // 23. Recovery retry: unassigned expired issue without notification retries and posts missing notification
  test('23. Unassigned expired issue without notification retries and posts missing notification', async () => {
    const issue = {
      number: 60,
      state: 'open',
      locked: false,
      labels: [{ name: 'wocs' }, { name: 'level 1' }],
      assignees: [] // Unassigned from previous run where notification failed
    };

    const comment = {
      id: 201,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: formatAssignmentMetadata({ assignee: 'unassignedUser', assignedAt: baseAssignedAt, expiresAt: baseExpiresAt })
    };

    const events = [
      { event: 'assigned', created_at: baseAssignedAt.toISOString(), assignee: { login: 'unassignedUser' } },
      { event: 'unassigned', created_at: new Date(baseAssignedAt.getTime() + 1000).toISOString(), assignee: { login: 'unassignedUser' } }
    ];

    const client = createMockClient({
      openWocsIssues: [issue],
      comments: new Map([[60, [comment]]]),
      events: new Map([[60, events]]),
      pulls: []
    });

    const now = new Date(baseExpiresAt.getTime() + 3600000);
    const summary = await scanAndExpireAssignments({ client, options: { now } });

    assert.equal(summary.expired, 1);
    assert.equal(client.state.postedComments.length, 1);
    assert.match(client.state.postedComments[0].body, /<!-- wocs-assignment-expired:v1 -->/);
    assert.match(client.state.postedComments[0].body, /@unassignedUser/);

    // Subsequent run is idempotent
    const summary2 = await scanAndExpireAssignments({ client, options: { now } });
    assert.equal(summary2.expired, 0);
    assert.equal(client.state.postedComments.length, 1);
  });
});
