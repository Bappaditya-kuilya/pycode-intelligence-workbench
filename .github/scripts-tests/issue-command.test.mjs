import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { parseCommand, extractLinkedIssueNumber, extractAllLinkedIssueNumbers } from '../scripts/lib/command-parser.mjs';
import {
  handleIssueComment,
  createGitHubClient,
  isAuthorizedMaintainerRole,
  DEFAULT_AUTHORIZED_ROLES
} from '../scripts/issue-command.mjs';

function createMockClient(initialState = {}) {
  const issuesMap = new Map();
  if (initialState.issues && Array.isArray(initialState.issues)) {
    for (const iss of initialState.issues) {
      issuesMap.set(iss.number, { ...iss });
    }
  }

  const defaultIssue = {
    number: 101,
    state: 'open',
    locked: false,
    assignees: [],
    labels: [{ name: 'wocs' }, { name: 'level 2' }],
    ...(initialState.issue || {})
  };
  if (!issuesMap.has(defaultIssue.number)) {
    issuesMap.set(defaultIssue.number, defaultIssue);
  }

  const state = {
    issues: issuesMap,
    issue: defaultIssue,
    pr: {
      number: 202,
      body: 'Closes #101\nFixes complexity bug',
      user: { login: 'contributorA' },
      labels: [{ name: 'wocs' }],
      ...(initialState.pr || {})
    },
    collaboratorPermission: initialState.collaboratorPermission || 'write',
    activeWocsIssues: initialState.activeWocsIssues || [],
    autoTrackActiveWocs: Boolean(initialState.autoTrackActiveWocs),
    comments: [],
    events: initialState.events ? [...initialState.events] : [],
    labelsAdded: [],
    labelsRemoved: [],
    workflowDispatches: [],
    now: initialState.now || null,
    dispatchWorkflowError: initialState.dispatchWorkflowError || null,
    listIssuesError: initialState.listIssuesError || null,
    addAssigneesError: initialState.addAssigneesError || null,
    assigneesRaceWinner: initialState.assigneesRaceWinner || null
  };

  const client = {
    owner: 'KartikeyG-world',
    repo: 'pycode-intelligence-workbench',
    state,
    async getIssue(issueNumber) {
      if (initialState.issueNotFound) {
        const err = new Error('Not found');
        err.status = 404;
        throw err;
      }
      if (state.issues.has(issueNumber)) {
        return { ...state.issues.get(issueNumber) };
      }
      return { ...state.issue, number: issueNumber };
    },
    async createComment(issueNumber, body) {
      const getNow = () => (typeof state.now === 'function' ? state.now() : (state.now ? new Date(state.now).toISOString() : new Date().toISOString()));
      const commentObj = {
        id: state.comments.length + 1,
        issueNumber,
        body,
        created_at: getNow(),
        user: { login: 'github-actions[bot]', type: 'Bot' }
      };
      state.comments.push(commentObj);
      return commentObj;
    },
    async addAssignees(issueNumber, assignees) {
      const getNow = () => (typeof state.now === 'function' ? state.now() : (state.now ? new Date(state.now).toISOString() : new Date().toISOString()));
      if (state.addAssigneesError) {
        throw new Error(state.addAssigneesError);
      }
      const target = state.issues.get(issueNumber) || state.issue;
      if (state.assigneesRaceWinner) {
        target.assignees = [{ login: state.assigneesRaceWinner }];
        state.events.push({
          event: 'assigned',
          created_at: getNow(),
          actor: { login: state.assigneesRaceWinner, type: 'User' },
          assignee: { login: state.assigneesRaceWinner }
        });
      } else {
        target.assignees = assignees.map(login => ({ login }));
        for (const login of assignees) {
          state.events.push({
            event: 'assigned',
            created_at: getNow(),
            actor: { login: 'github-actions[bot]', type: 'Bot' },
            assignee: { login }
          });
        }
      }
      state.issues.set(issueNumber, target);
      state.issue = target;

      if (state.autoTrackActiveWocs) {
        for (const login of assignees) {
          if (!state.activeWocsIssues.some(i => i.number === issueNumber)) {
            state.activeWocsIssues.push({ number: issueNumber, title: target.title || `Issue ${issueNumber}` });
          }
        }
      }
      return target;
    },
    async removeAssignees(issueNumber, assignees) {
      const getNow = () => (typeof state.now === 'function' ? state.now() : (state.now ? new Date(state.now).toISOString() : new Date().toISOString()));
      const target = state.issues.get(issueNumber) || state.issue;
      const loginsToRemove = new Set(assignees);
      target.assignees = (target.assignees || []).filter(a => !loginsToRemove.has(a.login));
      for (const login of assignees) {
        state.events.push({
          event: 'unassigned',
          created_at: getNow(),
          actor: { login: 'github-actions[bot]', type: 'Bot' },
          assignee: { login }
        });
      }
      state.issues.set(issueNumber, target);
      state.issue = target;

      if (state.autoTrackActiveWocs) {
        state.activeWocsIssues = state.activeWocsIssues.filter(i => i.number !== issueNumber);
      }
      return target;
    },
    async listIssueComments(issueNumber) {
      return state.comments.filter(c => c.issueNumber === issueNumber);
    },
    async listIssueEvents(issueNumber) {
      return [...state.events];
    },
    async listOpenWocsIssuesForAssignee(username) {
      if (state.listIssuesError) {
        throw new Error(state.listIssuesError);
      }
      if (state.autoTrackActiveWocs) {
        return [...state.activeWocsIssues];
      }
      return state.activeWocsIssues;
    },
    async getCollaboratorPermission(username) {
      return state.collaboratorPermission;
    },
    async getPullRequest(prNumber) {
      return { ...state.pr, number: prNumber };
    },
    async addLabels(issueNumber, labels) {
      state.labelsAdded.push(...labels);
      state.pr.labels.push(...labels.map(l => ({ name: l })));
      return state.pr.labels;
    },
    async removeLabel(issueNumber, labelName) {
      state.labelsRemoved.push(labelName);
      state.pr.labels = state.pr.labels.filter(l => l.name !== labelName);
      return null;
    },
    async dispatchWorkflow(workflowId, ref, inputs = {}) {
      if (state.dispatchWorkflowError) {
        throw new Error(state.dispatchWorkflowError);
      }
      state.workflowDispatches.push({ workflowId, ref, inputs });
      return null;
    }
  };

  return client;
}

function makeEvent({ body, author = 'contributorA', action = 'created', isPr = false, isBot = false }) {
  return {
    action,
    issue: {
      number: isPr ? 202 : 101,
      pull_request: isPr ? { url: 'https://api.github.com/repos/test/pulls/202' } : undefined
    },
    comment: {
      id: 555,
      body,
      user: {
        login: author,
        type: isBot ? 'Bot' : 'User'
      }
    }
  };
}

describe('Command Parser Tests', () => {
  test('parses standalone /claim', () => {
    const res = parseCommand('/claim');
    assert.deepEqual(res, { command: 'claim', args: [], rawLine: '/claim' });
  });

  test('parses /assign with leading/trailing whitespace', () => {
    const res = parseCommand('   /assign   ');
    assert.deepEqual(res, { command: 'assign', args: [], rawLine: '/assign' });
  });

  test('parses /level with argument', () => {
    const res = parseCommand('/level 2');
    assert.deepEqual(res, { command: 'level', args: ['2'], rawLine: '/level 2' });
  });

  test('parses command when followed by contributor explanation lines', () => {
    const body = '/claim\nI would like to resolve this with AST visitor.';
    const res = parseCommand(body);
    assert.deepEqual(res, { command: 'claim', args: [], rawLine: '/claim' });
  });

  test('ignores commands embedded inside ordinary discussion text', () => {
    const body = 'I think we should not /claim this yet until reviewed.';
    const res = parseCommand(body);
    assert.equal(res, null);
  });

  test('ignores commands inside blockquotes', () => {
    const body = '> /claim this issue\nI agree with the quote above.';
    const res = parseCommand(body);
    assert.equal(res, null);
  });

  test('ignores commands inside markdown code blocks', () => {
    const body = '```bash\n/claim\n```\nHere is some code.';
    const res = parseCommand(body);
    assert.equal(res, null);
  });

  test('extracts linked issue from PR body', () => {
    assert.equal(extractLinkedIssueNumber('Closes #101'), 101);
    assert.equal(extractLinkedIssueNumber('Fixes: #42'), 42);
    assert.equal(extractLinkedIssueNumber('Resolves #789\nSome notes'), 789);
    assert.equal(extractLinkedIssueNumber('No linked issue here'), null);
  });

  test('extracts all linked issue numbers from PR body', () => {
    assert.deepEqual(extractAllLinkedIssueNumbers('Closes #101, Fixes #42 and Resolves #789'), [101, 42, 789]);
    assert.deepEqual(extractAllLinkedIssueNumbers('Fixes: #42\nClosed #99\nCloses #42'), [42, 99]);
    assert.deepEqual(extractAllLinkedIssueNumbers('No linked issues here'), []);
  });
});

describe('Issue Command Bot Tests', () => {
  test('/claim on an unassigned eligible issue succeeds', async () => {
    const client = createMockClient();
    const event = makeEvent({ body: '/claim', author: 'newContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_approved');
    assert.equal(client.state.comments.length, 2);
    assert.match(client.state.comments[0].body, /wocs-assignment-intent:v1/);
    assert.match(client.state.comments[1].body, /claim has been successfully approved/i);
    assert.deepEqual(client.state.issue.assignees, [{ login: 'newContributor' }]);
  });

  test('/assign acts as an exact alias for /claim', async () => {
    const client = createMockClient();
    const event = makeEvent({ body: '/assign', author: 'newContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_approved');
    assert.equal(client.state.comments.length, 2);
    assert.match(client.state.comments[1].body, /claim has been successfully approved/i);
  });

  test('race condition: two contributors requesting same issue (loser rejected)', async () => {
    const client = createMockClient({ assigneesRaceWinner: 'competitorBob' });
    const event = makeEvent({ body: '/claim', author: 'slowAlice' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_lost_race');
    assert.match(client.state.comments[1].body, /already been assigned to @competitorBob/i);
  });

  test('already assigned issue rejects new claim', async () => {
    const client = createMockClient({
      issue: { assignees: [{ login: 'existingUser' }] }
    });
    const event = makeEvent({ body: '/claim', author: 'anotherUser' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_already_assigned');
    assert.match(client.state.comments[0].body, /already been assigned to @existingUser/i);
  });

  test('closed issue rejects claim', async () => {
    const client = createMockClient({
      issue: { state: 'closed' }
    });
    const event = makeEvent({ body: '/claim', author: 'someone' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_closed');
    assert.match(client.state.comments[0].body, /issue is closed/i);
  });

  test('locked issue rejects claim', async () => {
    const client = createMockClient({
      issue: { locked: true }
    });
    const event = makeEvent({ body: '/claim', author: 'someone' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_locked');
    assert.match(client.state.comments[0].body, /issue is locked/i);
  });

  test('missing wocs label rejects claim', async () => {
    const client = createMockClient({
      issue: { labels: [{ name: 'enhancement' }, { name: 'level 1' }] }
    });
    const event = makeEvent({ body: '/claim', author: 'someone' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_missing_wocs');
    assert.match(client.state.comments[0].body, /mandatory `wocs` label/i);
  });

  test('missing difficulty label rejects claim', async () => {
    const client = createMockClient({
      issue: { labels: [{ name: 'wocs' }] }
    });
    const event = makeEvent({ body: '/claim', author: 'someone' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_missing_level');
    assert.match(client.state.comments[0].body, /approved difficulty label/i);
  });

  test('multiple difficulty labels reject claim', async () => {
    const client = createMockClient({
      issue: { labels: [{ name: 'wocs' }, { name: 'level 1' }, { name: 'level 2' }] }
    });
    const event = makeEvent({ body: '/claim', author: 'someone' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_conflicting_levels');
    assert.match(client.state.comments[0].body, /multiple conflicting difficulty labels/i);
  });

  test('maximum active issue limit (>= 3 active WOCS issues) rejects claim', async () => {
    const client = createMockClient({
      activeWocsIssues: [
        { number: 10, title: 'Issue 10' },
        { number: 11, title: 'Issue 11' },
        { number: 12, title: 'Issue 12' }
      ]
    });
    const event = makeEvent({ body: '/claim', author: 'busyContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_max_issues');
    assert.match(client.state.comments[0].body, /at most \*\*three active WOCS issues\*\*/i);
  });

  test('contributor with 2 active issues can claim third issue successfully', async () => {
    const client = createMockClient({
      activeWocsIssues: [
        { number: 10, title: 'Issue 10' },
        { number: 11, title: 'Issue 11' }
      ]
    });
    const event = makeEvent({ body: '/claim', author: 'activeContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_approved');
    assert.equal(client.state.comments.length, 2);
    const commentBody = client.state.comments[1].body;
    assert.match(commentBody, /<!--\s*wocs-auto-assignment:v1/);
    assert.match(commentBody, /assignee=activeContributor/);
    assert.match(commentBody, /expires_at=/);
    assert.match(commentBody, /six days/i);
    assert.match(commentBody, /https:\/\/chat\.whatsapp\.com\/GZC6R5GKCpWDbr8ozYPp5q\?s=cl&p=a&iam=2/);
  });

  test('ineligible GitHub user API failure handled gracefully', async () => {
    const client = createMockClient({
      addAssigneesError: 'User is not eligible to be assigned'
    });
    const event = makeEvent({ body: '/claim', author: 'ineligibleUser' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_failed_api_error');
    assert.match(client.state.comments[1].body, /assignment could not be completed via GitHub API/i);
  });

  test('comment API failure after successful assignment rolls back untracked assignment and surfaces error', async () => {
    const client = createMockClient();
    let commentCalls = 0;
    // Allow intent comment to succeed, fail only on confirmation comment
    client.createComment = async (issueNumber, body) => {
      commentCalls++;
      if (commentCalls === 1) {
        client.state.comments.push({ issueNumber, body });
        return { id: 1, body };
      }
      throw new Error('GitHub API 500 createComment internal error');
    };
    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });

    await assert.rejects(
      async () => {
        await handleIssueComment({ client, event });
      },
      /Assignment confirmation comment failed to publish on issue #\d+.*was safely rolled back and verified/
    );

    // Verify contributor was safely rolled back and is no longer assigned
    assert.deepEqual(client.state.issue.assignees, []);
  });

  test('getIssue failure immediately after assignment rolls back assignment and surfaces error', async () => {
    const client = createMockClient();
    let getIssueCalls = 0;
    const origGetIssue = client.getIssue.bind(client);
    client.getIssue = async (num) => {
      getIssueCalls++;
      // Call 1: initial eligibility check (succeeds)
      if (getIssueCalls === 1) {
        return origGetIssue(num);
      }
      // Call 2: post-assignment verification fails
      if (getIssueCalls === 2) {
        throw new Error('ETIMEDOUT on post-assignment fetch');
      }
      // Subsequent calls (during rollback) succeed
      return origGetIssue(num);
    };
    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });

    await assert.rejects(
      async () => {
        await handleIssueComment({ client, event });
      },
      /Post-assignment verification failed on issue #\d+.*was safely rolled back and verified/
    );

    // Verified rolled back
    assert.deepEqual(client.state.issue.assignees, []);
  });

  test('rollback API failure clearly reports failure and that assignment may still be active', async () => {
    const client = createMockClient();
    let commentCalls = 0;
    client.createComment = async (issueNumber, body) => {
      commentCalls++;
      if (commentCalls === 1) return { id: 1, body };
      throw new Error('Confirmation API error');
    };
    // Simulate rollback removeAssignees failure
    client.removeAssignees = async () => {
      throw new Error('API removeAssignees 502 Bad Gateway');
    };
    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });

    await assert.rejects(
      async () => {
        await handleIssueComment({ client, event });
      },
      /Rollback failed or could not be verified.*may still be active on GitHub/
    );

    // Contributor remains assigned because removal failed
    assert.deepEqual(client.state.issue.assignees, [{ login: 'aliceContributor' }]);
  });

  test('rollback re-fetch failure clearly reports that assignment may still be active', async () => {
    const client = createMockClient();
    let commentCalls = 0;
    client.createComment = async (issueNumber, body) => {
      commentCalls++;
      if (commentCalls === 1) return { id: 1, body };
      throw new Error('Confirmation API error');
    };
    let getIssueCalls = 0;
    const origGetIssue = client.getIssue.bind(client);
    client.getIssue = async (num) => {
      getIssueCalls++;
      // Calls 1 (initial check) and 2 (post-assign verification) succeed
      if (getIssueCalls <= 2) return origGetIssue(num);
      // Call 3 (during rollback) fails
      throw new Error('Service Unavailable on rollback re-fetch');
    };
    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });

    await assert.rejects(
      async () => {
        await handleIssueComment({ client, event });
      },
      /Rollback failed or could not be verified.*Failed to re-fetch issue.*may still be active on GitHub/
    );
  });

  test('comment API failure skips rollback if sole assignee changed to another contributor', async () => {
    const client = createMockClient();
    let commentCalls = 0;
    client.createComment = async (issueNumber, body) => {
      commentCalls++;
      if (commentCalls === 1) return { id: 1, body };
      // Simulate that by the time rollback checks, another maintainer assigned bob
      client.state.issue.assignees = [{ login: 'bobMaintainer' }];
      throw new Error('Network timeout');
    };
    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });

    await assert.rejects(
      async () => {
        await handleIssueComment({ client, event });
      },
      /Rollback failed or could not be verified.*not the sole assignee.*may still be active on GitHub/
    );

    // Verify bob was not removed
    assert.deepEqual(client.state.issue.assignees, [{ login: 'bobMaintainer' }]);
  });

  test('successful /unclaim by assigned contributor creates durable marker and records bot event', async () => {
    const assignedAt = new Date('2026-11-20T10:00:00.000Z');
    const expiresAt = new Date(assignedAt.getTime() + 144 * 3600 * 1000);
    const client = createMockClient({
      issue: { assignees: [{ login: 'currentAssignee' }] }
    });
    // Seed initial assignment comment
    client.state.comments.push({
      id: 1,
      issueNumber: 101,
      user: { login: 'github-actions[bot]', type: 'Bot' },
      body: `<!-- wocs-auto-assignment:v1\nissue=101\nassignee=currentAssignee\nassigned_at=${assignedAt.toISOString()}\nexpires_at=${expiresAt.toISOString()}\n-->`,
      created_at: assignedAt.toISOString()
    });

    const event = makeEvent({ body: '/unclaim', author: 'currentAssignee' });
    const result = await handleIssueComment({ client, event, options: { now: '2026-11-22T10:00:00.000Z' } });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'unclaim_success');
    assert.equal(client.state.issue.assignees.length, 0);

    // Comments: 0: initial assignment, 1: voluntary unclaim marker, 2: unassign success response
    assert.equal(client.state.comments.length, 3);
    const unclaimMarker = client.state.comments[1].body;
    assert.match(unclaimMarker, /<!--\s*wocs-voluntary-unclaim:v1/);
    assert.match(unclaimMarker, /issue=101/);
    assert.match(unclaimMarker, /assignee=currentAssignee/);
    assert.match(unclaimMarker, /assigned_at=2026-11-20T10:00:00\.000Z/);
    assert.match(unclaimMarker, /expires_at=2026-11-26T10:00:00\.000Z/);
    assert.match(unclaimMarker, /operation_id=unclaim-101-currentAssignee-/);

    assert.match(client.state.comments[2].body, /unassigned from this issue/i);

    // Verify unassignment event actor in production modeling
    const unassignedEvent = client.state.events.find(e => e.event === 'unassigned');
    assert.ok(unassignedEvent);
    assert.equal(unassignedEvent.actor.login, 'github-actions[bot]');
    assert.equal(unassignedEvent.assignee.login, 'currentAssignee');
  });

  test('failed voluntary /unclaim marker creation aborts unassignment', async () => {
    const client = createMockClient({
      issue: { assignees: [{ login: 'currentAssignee' }] }
    });
    // Simulate createComment failure when persisting unclaim marker
    let createCount = 0;
    client.createComment = async (issueNumber, body) => {
      createCount++;
      if (createCount === 1) {
        throw new Error('500 Internal Server Error when posting unclaim marker');
      }
      client.state.comments.push({ issueNumber, body });
      return { id: 2, body };
    };

    const event = makeEvent({ body: '/unclaim', author: 'currentAssignee' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'unclaim_failed_marker_error');
    // Contributor MUST remain assigned because marker failed
    assert.deepEqual(client.state.issue.assignees, [{ login: 'currentAssignee' }]);
    assert.match(client.state.comments[0].body, /unassignment could not be initiated due to a GitHub API error/i);
  });

  test('actual assignment event timestamp anchors 144-hour deadline', async () => {
    const fixedNow = '2026-11-29T12:00:00.000Z';
    const eventTime = '2026-11-29T12:05:30.000Z';
    const client = createMockClient({ now: fixedNow });
    const origAddAssignees = client.addAssignees.bind(client);
    client.addAssignees = async (num, assignees) => {
      const res = await origAddAssignees(num, assignees);
      const ev = client.state.events.find(e => e.event === 'assigned' && e.assignee.login === assignees[0]);
      if (ev) ev.created_at = eventTime;
      return res;
    };

    const event = makeEvent({ body: '/claim', author: 'newContributor' });
    const result = await handleIssueComment({ client, event, options: { now: fixedNow } });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_approved');
    assert.equal(client.state.comments.length, 2);

    const confirmationComment = client.state.comments[1].body;
    assert.match(confirmationComment, /assigned_at=2026-11-29T12:05:30\.000Z/);
    assert.match(confirmationComment, /expires_at=2026-12-05T12:05:30\.000Z/); // exactly 144 hours later
  });

  test('missing assignment event history aborts rollback to protect manual assignment', async () => {
    const client = createMockClient();
    // Clear events so assignment event cannot be established
    client.listIssueEvents = async () => [];

    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });
    await assert.rejects(
      async () => {
        await handleIssueComment({ client, event });
      },
      /Assignment event could not be verified on issue #101.*Rollback failed or could not be verified.*No issue events found.*may still be active on GitHub/
    );

    // Contributor remains assigned because rollback aborted without verified provenance
    assert.deepEqual(client.state.issue.assignees, [{ login: 'aliceContributor' }]);
  });

  test('human reassignment of same contributor before rollback aborts rollback to preserve manual assignment', async () => {
    const client = createMockClient();
    let commentCalls = 0;
    client.createComment = async (num, body) => {
      commentCalls++;
      if (commentCalls === 1) return { id: 1, body };
      // Before confirmation comment fails, maintainer manually reassigns aliceContributor
      client.state.events.push({
        event: 'assigned',
        created_at: new Date().toISOString(),
        actor: { login: 'maintainerBob', type: 'User' },
        assignee: { login: 'aliceContributor' }
      });
      throw new Error('Confirmation API error');
    };

    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });
    await assert.rejects(
      async () => {
        await handleIssueComment({ client, event });
      },
      /Rollback failed or could not be verified.*created or modified by a human maintainer.*may still be active on GitHub/
    );

    // Contributor was preserved because human reassignment occurred
    assert.deepEqual(client.state.issue.assignees, [{ login: 'aliceContributor' }]);
  });

  test('manual assignment race: maintainer assigns Charlie, bot rolls back only Alice', async () => {
    const client = createMockClient();
    const origAddAssignees = client.addAssignees.bind(client);
    client.addAssignees = async (num, assignees) => {
      // Simulate maintainer assigning charlieMaintainer concurrently
      client.state.events.push({
        event: 'assigned',
        created_at: new Date('2026-11-29T12:00:01.000Z').toISOString(),
        actor: { login: 'projectOwner', type: 'User' },
        assignee: { login: 'charlieMaintainer' }
      });
      const res = await origAddAssignees(num, assignees);
      // Both charlie and alice now assigned
      client.state.issue.assignees = [{ login: 'charlieMaintainer' }, { login: assignees[0] }];
      return client.state.issue;
    };

    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_rejected_manual_assignment_race');
    // Charlie is PRESERVED, Alice is REMOVED
    assert.deepEqual(client.state.issue.assignees, [{ login: 'charlieMaintainer' }]);
    // Informs Alice that issue was assigned to charlieMaintainer
    assert.match(client.state.comments[1].body, /already been assigned to @charlieMaintainer/i);
  });

  test('ambiguous assignment provenance aborts without destructive rollback', async () => {
    const client = createMockClient();
    client.addAssignees = async (num, assignees) => {
      // Issue ends up with multiple assignees, but listIssueEvents fails
      client.state.issue.assignees = [{ login: 'charlieMaintainer' }, { login: assignees[0] }];
      return client.state.issue;
    };
    client.listIssueEvents = async () => {
      throw new Error('Events API 500 error');
    };

    const event = makeEvent({ body: '/claim', author: 'aliceContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'claim_ambiguous_race_error');
    // Both remain assigned - bot does NOT guess or destructively remove maintainer's assignee
    assert.deepEqual(client.state.issue.assignees, [{ login: 'charlieMaintainer' }, { login: 'aliceContributor' }]);
    assert.match(client.state.comments[1].body, /ambiguous concurrent assignment was detected/i);
  });

  test('attempted /unclaim by another user is rejected', async () => {
    const client = createMockClient({
      issue: { assignees: [{ login: 'currentAssignee' }] }
    });
    const event = makeEvent({ body: '/unclaim', author: 'intruder' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'unclaim_not_assignee');
    assert.match(client.state.comments[0].body, /cannot unclaim this issue because it is not currently assigned to you/i);
  });

  test('/help returns documentation', async () => {
    const client = createMockClient();
    const event = makeEvent({ body: '/help' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'help');
    assert.match(client.state.comments[0].body, /Workbench Maintainer Bot Commands/i);
  });

  test('/status shows available and requester eligible when requester has < 3 active issues', async () => {
    const client = createMockClient({
      activeWocsIssues: [{ number: 99, title: 'Existing Task' }]
    });
    const event = makeEvent({ body: '/status', author: 'eligibleContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'status');
    const commentBody = client.state.comments[0].body;
    assert.match(commentBody, /Issue Status & WOCS Eligibility/i);
    assert.match(commentBody, /Open for claiming/i);
    assert.match(commentBody, /\*\*Eligible\*\*/i);
    assert.match(commentBody, /1 active WOCS issue/i);
    assert.match(commentBody, /max 3 allowed/i);
  });

  test('/status shows available and requester eligible when requester has 2 active issues', async () => {
    const client = createMockClient({
      activeWocsIssues: [
        { number: 98, title: 'Task 1' },
        { number: 99, title: 'Task 2' }
      ]
    });
    const event = makeEvent({ body: '/status', author: 'eligibleContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'status');
    const commentBody = client.state.comments[0].body;
    assert.match(commentBody, /\*\*Eligible\*\*/i);
    assert.match(commentBody, /2 active WOCS issues/i);
    assert.match(commentBody, /max 3 allowed/i);
  });

  test('/status shows available but requester NOT eligible when requester has >= 3 active issues', async () => {
    const client = createMockClient({
      activeWocsIssues: [
        { number: 88, title: 'Task 1' },
        { number: 89, title: 'Task 2' },
        { number: 90, title: 'Task 3' }
      ]
    });
    const event = makeEvent({ body: '/status', author: 'cappedContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'status');
    const commentBody = client.state.comments[0].body;
    assert.match(commentBody, /Open for claiming/i);
    assert.match(commentBody, /Not eligible to claim/i);
    assert.match(commentBody, /maximum limit: 3/i);
  });

  test('/status distinguishes issue unavailability from requester eligibility', async () => {
    const client = createMockClient({
      issue: { assignees: [{ login: 'otherAssignee' }] },
      activeWocsIssues: []
    });
    const event = makeEvent({ body: '/status', author: 'freeContributor' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'status');
    const commentBody = client.state.comments[0].body;
    assert.match(commentBody, /Already assigned to @otherAssignee/i);
    assert.match(commentBody, /\*\*Eligible\*\*/i);
  });

  test('/status handles error during active-issue query gracefully', async () => {
    const client = createMockClient({
      listIssuesError: 'Rate limit exceeded'
    });
    const event = makeEvent({ body: '/status', author: 'rateLimitedUser' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'status');
    const commentBody = client.state.comments[0].body;
    assert.match(commentBody, /Could not verify your active issue count/i);
  });

  test('bot comments are ignored', async () => {
    const client = createMockClient();
    const event = makeEvent({ body: '/claim', isBot: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, false);
    assert.match(result.reason, /bot/i);
    assert.equal(client.state.comments.length, 0);
  });

  test('malformed/unknown commands are ignored', async () => {
    const client = createMockClient();
    const event = makeEvent({ body: 'Just a regular comment' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, false);
    assert.equal(client.state.comments.length, 0);
  });

  test('non-created actions (e.g. edited) are ignored', async () => {
    const client = createMockClient();
    const event = makeEvent({ body: '/claim', action: 'edited' });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, false);
    assert.equal(client.state.comments.length, 0);
  });
});

describe('Maintainer PR /level Command Tests', () => {
  test('/level 2 by maintainer applies label and removes conflicting levels', async () => {
    const client = createMockClient({
      collaboratorPermission: 'maintain',
      issue: {
        number: 101,
        assignees: [{ login: 'prAuthor' }],
        labels: [{ name: 'wocs' }]
      },
      pr: {
        number: 202,
        body: 'Closes #101\nSome description',
        user: { login: 'prAuthor' },
        labels: [{ name: 'level 1' }]
      }
    });

    const event = makeEvent({ body: '/level 2', author: 'maintainerAlice', isPr: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_2_applied');
    assert.ok(client.state.labelsRemoved.includes('level 1'));
    assert.ok(client.state.labelsAdded.includes('level 2'));
    assert.match(client.state.comments[0].body, /level successfully set to \*\*level 2\*\*/i);
  });

  test('/level rejected when executed by non-maintainer', async () => {
    const client = createMockClient({
      collaboratorPermission: 'read'
    });

    const event = makeEvent({ body: '/level 2', author: 'regularUser', isPr: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_unauthorized');
    assert.match(client.state.comments[0].body, /do not have permission/i);
  });

  test('/level rejected when executed on issue instead of PR', async () => {
    const client = createMockClient({ collaboratorPermission: 'admin' });
    const event = makeEvent({ body: '/level 2', author: 'maintainerAlice', isPr: false });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_on_issue_rejected');
    assert.match(client.state.comments[0].body, /can only be used on pull request/i);
  });

  test('/level rejected when linked issue is missing', async () => {
    const client = createMockClient({
      collaboratorPermission: 'write',
      pr: { body: 'No link here' }
    });

    const event = makeEvent({ body: '/level 2', author: 'maintainerAlice', isPr: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_missing_linked_issue');
    assert.match(client.state.comments[0].body, /No linked issue/i);
  });

  test('/level rejected when PR author is not assigned to linked issue', async () => {
    const client = createMockClient({
      collaboratorPermission: 'write',
      issue: {
        number: 101,
        assignees: [{ login: 'differentPerson' }],
        labels: [{ name: 'wocs' }]
      },
      pr: {
        number: 202,
        body: 'Closes #101',
        user: { login: 'prAuthor' }
      }
    });

    const event = makeEvent({ body: '/level 2', author: 'maintainerAlice', isPr: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_author_not_assigned');
    assert.match(client.state.comments[0].body, /not an assigned contributor/i);
  });

  test('/level 2 triggers workflow dispatch for pull-request-policy.yml', async () => {
    const client = createMockClient({
      collaboratorPermission: 'maintain',
      issue: {
        number: 101,
        assignees: [{ login: 'prAuthor' }],
        labels: [{ name: 'wocs' }]
      },
      pr: {
        number: 202,
        body: 'Closes #101\nSome description',
        user: { login: 'prAuthor' },
        labels: [{ name: 'level 1' }],
        base: { ref: 'main' }
      }
    });

    const event = makeEvent({ body: '/level 2', author: 'maintainerAlice', isPr: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_2_applied');
    assert.equal(client.state.workflowDispatches.length, 1);
    assert.deepEqual(client.state.workflowDispatches[0], {
      workflowId: 'pull-request-policy.yml',
      ref: 'main',
      inputs: { pr_number: 202 }
    });
    assert.match(client.state.comments[0].body, /Automated PR policy re-evaluation workflow has been dispatched/i);
  });

  test('/level handles workflow dispatch failure gracefully without failing label update', async () => {
    const client = createMockClient({
      collaboratorPermission: 'maintain',
      dispatchWorkflowError: 'Workflow dispatch failed due to permissions',
      issue: {
        number: 101,
        assignees: [{ login: 'prAuthor' }],
        labels: [{ name: 'wocs' }]
      },
      pr: {
        number: 202,
        body: 'Closes #101\nSome description',
        user: { login: 'prAuthor' },
        labels: [{ name: 'level 1' }]
      }
    });

    const event = makeEvent({ body: '/level 2', author: 'maintainerAlice', isPr: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_2_applied');
    assert.ok(client.state.labelsAdded.includes('level 2'));
    assert.match(client.state.comments[0].body, /please re-run the Pull Request Policy check manually/i);
  });

  test('/level rejected when executed by triage role by default', async () => {
    const client = createMockClient({
      collaboratorPermission: 'triage',
      issue: {
        number: 101,
        assignees: [{ login: 'prAuthor' }],
        labels: [{ name: 'wocs' }]
      },
      pr: {
        number: 202,
        body: 'Closes #101',
        user: { login: 'prAuthor' }
      }
    });

    const event = makeEvent({ body: '/level 2', author: 'triageUser', isPr: true });
    const result = await handleIssueComment({ client, event });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_unauthorized');
    assert.match(client.state.comments[0].body, /do not have permission/i);
  });

  test('/level accepted when executed by triage role if explicitly authorized via options', async () => {
    const client = createMockClient({
      collaboratorPermission: 'triage',
      issue: {
        number: 101,
        assignees: [{ login: 'prAuthor' }],
        labels: [{ name: 'wocs' }]
      },
      pr: {
        number: 202,
        body: 'Closes #101',
        user: { login: 'prAuthor' }
      }
    });

    const event = makeEvent({ body: '/level 2', author: 'authorizedTriage', isPr: true });
    const result = await handleIssueComment({ client, event, options: { allowTriageRole: true } });

    assert.equal(result.handled, true);
    assert.equal(result.action, 'level_2_applied');
    assert.match(client.state.comments[0].body, /level successfully set to \*\*level 2\*\*/i);
  });

  test('/level accepted when executed by admin or write roles by default', async () => {
    for (const role of ['admin', 'write']) {
      const client = createMockClient({
        collaboratorPermission: role,
        issue: {
          number: 101,
          assignees: [{ login: 'prAuthor' }],
          labels: [{ name: 'wocs' }]
        },
        pr: {
          number: 202,
          body: 'Closes #101',
          user: { login: 'prAuthor' }
        }
      });

      const event = makeEvent({ body: '/level 1', author: `${role}User`, isPr: true });
      const result = await handleIssueComment({ client, event });

      assert.equal(result.handled, true);
      assert.equal(result.action, 'level_1_applied');
    }
  });
});

describe('Repository-Wide Concurrency & Multi-Issue Quota Serialization Tests', () => {
  test('1. One contributor claiming two different issues simultaneously in serialized queue', async () => {
    const client = createMockClient({
      autoTrackActiveWocs: true,
      activeWocsIssues: [
        { number: 10, title: 'Existing Task 10' },
        { number: 20, title: 'Existing Task 20' }
      ], // already has 2 active issues
      issues: [
        {
          number: 40,
          state: 'open',
          locked: false,
          assignees: [],
          labels: [{ name: 'wocs' }, { name: 'level 2' }]
        },
        {
          number: 41,
          state: 'open',
          locked: false,
          assignees: [],
          labels: [{ name: 'wocs' }, { name: 'level 2' }]
        }
      ]
    });

    // Event 1: Contributor claims issue 40 (becomes 3rd active issue -> approved)
    const event1 = {
      action: 'created',
      issue: { number: 40 },
      comment: { user: { login: 'contributorA', type: 'User' }, body: '/claim' }
    };
    // Event 2: Contributor claims issue 41 (attempted 4th active issue -> rejected)
    const event2 = {
      action: 'created',
      issue: { number: 41 },
      comment: { user: { login: 'contributorA', type: 'User' }, body: '/claim' }
    };

    // Sequential execution representing repository-wide FIFO queue:
    const res1 = await handleIssueComment({ client, event: event1 });
    assert.equal(res1.handled, true);
    assert.equal(res1.action, 'claim_approved');
    assert.deepEqual(client.state.issues.get(40).assignees, [{ login: 'contributorA' }]);

    // When event2 is processed, contributor now has 3 active issues (10, 20, and 40)
    const res2 = await handleIssueComment({ client, event: event2 });
    assert.equal(res2.handled, true);
    assert.equal(res2.action, 'claim_rejected_max_issues');
    assert.equal(client.state.issues.get(41).assignees.length, 0, 'Issue 41 must remain unassigned');
  });

  test('2. Contributor already having one active WOCS issue claims second issue successfully', async () => {
    const client = createMockClient({
      activeWocsIssues: [{ number: 10, title: 'Task 10' }]
    });
    const event = makeEvent({ body: '/claim', author: 'contributorA' });
    const res = await handleIssueComment({ client, event });

    assert.equal(res.handled, true);
    assert.equal(res.action, 'claim_approved');
  });

  test('2b. Contributor already having two active WOCS issues claims third issue successfully', async () => {
    const client = createMockClient({
      activeWocsIssues: [
        { number: 10, title: 'Task 10' },
        { number: 20, title: 'Task 20' }
      ]
    });
    const event = makeEvent({ body: '/claim', author: 'contributorA' });
    const res = await handleIssueComment({ client, event });

    assert.equal(res.handled, true);
    assert.equal(res.action, 'claim_approved');
  });

  test('3. Contributor already having three active WOCS issues is rejected on new claim', async () => {
    const client = createMockClient({
      activeWocsIssues: [
        { number: 10, title: 'Task 10' },
        { number: 20, title: 'Task 20' },
        { number: 30, title: 'Task 30' }
      ]
    });
    const event = makeEvent({ body: '/claim', author: 'busyContributor' });
    const res = await handleIssueComment({ client, event });

    assert.equal(res.handled, true);
    assert.equal(res.action, 'claim_rejected_max_issues');
  });

  test('4. Simultaneous /claim and /unclaim serialized in FIFO order', async () => {
    // Scenario 4A: unclaim on #99 arrives first, claim on #101 arrives second
    const clientA = createMockClient({
      autoTrackActiveWocs: true,
      activeWocsIssues: [
        { number: 98, title: 'Task 98' },
        { number: 99, title: 'Task 99' },
        { number: 100, title: 'Task 100' }
      ],
      issues: [
        {
          number: 99,
          state: 'open',
          locked: false,
          assignees: [{ login: 'contributorA' }],
          labels: [{ name: 'wocs' }, { name: 'level 1' }]
        },
        {
          number: 101,
          state: 'open',
          locked: false,
          assignees: [],
          labels: [{ name: 'wocs' }, { name: 'level 2' }]
        }
      ]
    });

    const unclaimEvent = {
      action: 'created',
      issue: { number: 99 },
      comment: { user: { login: 'contributorA', type: 'User' }, body: '/unclaim' }
    };
    const claimEvent = {
      action: 'created',
      issue: { number: 101 },
      comment: { user: { login: 'contributorA', type: 'User' }, body: '/claim' }
    };

    // Unclaim executes first
    const unclaimRes = await handleIssueComment({ client: clientA, event: unclaimEvent });
    assert.equal(unclaimRes.action, 'unclaim_success');

    // Claim on #101 executes second: active count is now 2, so claim succeeds
    const claimRes = await handleIssueComment({ client: clientA, event: claimEvent });
    assert.equal(claimRes.action, 'claim_approved');

    // Scenario 4B: claim on #101 arrives first, unclaim on #99 arrives second
    const clientB = createMockClient({
      autoTrackActiveWocs: true,
      activeWocsIssues: [
        { number: 98, title: 'Task 98' },
        { number: 99, title: 'Task 99' },
        { number: 100, title: 'Task 100' }
      ],
      issues: [
        {
          number: 99,
          state: 'open',
          locked: false,
          assignees: [{ login: 'contributorA' }],
          labels: [{ name: 'wocs' }, { name: 'level 1' }]
        },
        {
          number: 101,
          state: 'open',
          locked: false,
          assignees: [],
          labels: [{ name: 'wocs' }, { name: 'level 2' }]
        }
      ]
    });

    // Claim executes first: finds 3 active issues, rejected
    const claimResB = await handleIssueComment({ client: clientB, event: claimEvent });
    assert.equal(claimResB.action, 'claim_rejected_max_issues');

    // Unclaim executes second: succeeds
    const unclaimResB = await handleIssueComment({ client: clientB, event: unclaimEvent });
    assert.equal(unclaimResB.action, 'unclaim_success');
  });

  test('5. Two different contributors claiming the same issue serialized in FIFO order', async () => {
    const client = createMockClient({
      issue: {
        number: 101,
        state: 'open',
        locked: false,
        assignees: [],
        labels: [{ name: 'wocs' }, { name: 'level 2' }]
      }
    });

    const eventUser1 = makeEvent({ body: '/claim', author: 'contributorFast' });
    const eventUser2 = makeEvent({ body: '/claim', author: 'contributorSecond' });

    // Contributor 1 executes first
    const res1 = await handleIssueComment({ client, event: eventUser1 });
    assert.equal(res1.action, 'claim_approved');
    assert.deepEqual(client.state.issue.assignees, [{ login: 'contributorFast' }]);

    // Contributor 2 executes second: re-fetches issue, detects already assigned
    const res2 = await handleIssueComment({ client, event: eventUser2 });
    assert.equal(res2.action, 'claim_rejected_already_assigned');
    assert.deepEqual(client.state.issue.assignees, [{ login: 'contributorFast' }]);
  });

  test('6. Queue processing with current issue state changing while queued', async () => {
    const client = createMockClient({
      issue: {
        number: 101,
        state: 'open',
        locked: false,
        assignees: [],
        labels: [{ name: 'wocs' }, { name: 'level 2' }]
      }
    });

    const queuedEvent = makeEvent({ body: '/claim', author: 'contributorA' });

    // Maintainer closes issue while the request was waiting in queue
    client.state.issue.state = 'closed';

    // Queued request executes and re-fetches fresh issue state from API
    const res = await handleIssueComment({ client, event: queuedEvent });
    assert.equal(res.action, 'claim_rejected_closed');
    assert.equal(client.state.issue.assignees.length, 0);

    // Maintainer locks issue
    client.state.issue.state = 'open';
    client.state.issue.locked = true;

    const resLocked = await handleIssueComment({ client, event: queuedEvent });
    assert.equal(resLocked.action, 'claim_rejected_locked');
  });
});

describe('listOpenWocsIssuesForAssignee Client Method Tests', () => {
  test('returns empty array when contributor has 0 active issues', async () => {
    const mockFetch = async () => ({
      ok: true,
      status: 200,
      json: async () => []
    });
    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    const issues = await client.listOpenWocsIssuesForAssignee('contributorZero');
    assert.deepEqual(issues, []);
  });

  test('returns 1 active issue when contributor has 1 active issue', async () => {
    const mockFetch = async () => ({
      ok: true,
      status: 200,
      json: async () => [
        { number: 10, title: 'Issue 10', labels: [{ name: 'wocs' }] }
      ]
    });
    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    const issues = await client.listOpenWocsIssuesForAssignee('contributorOne');
    assert.equal(issues.length, 1);
    assert.equal(issues[0].number, 10);
  });

  test('returns exactly 2 active issues when contributor has 2 active issues', async () => {
    const mockFetch = async () => ({
      ok: true,
      status: 200,
      json: async () => [
        { number: 10, labels: [{ name: 'wocs' }] },
        { number: 11, labels: [{ name: 'wocs' }] }
      ]
    });
    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    const issues = await client.listOpenWocsIssuesForAssignee('contributorTwo');
    assert.equal(issues.length, 2);
  });

  test('returns > 2 active issues when contributor has 3 active issues', async () => {
    const mockFetch = async () => ({
      ok: true,
      status: 200,
      json: async () => [
        { number: 10, labels: [{ name: 'wocs' }] },
        { number: 11, labels: [{ name: 'wocs' }] },
        { number: 12, labels: [{ name: 'wocs' }] }
      ]
    });
    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    const issues = await client.listOpenWocsIssuesForAssignee('busyUser');
    assert.equal(issues.length, 3);
  });

  test('paginates correctly when assignee has > 100 open issues in repo', async () => {
    const requestedPages = [];
    const mockFetch = async (url) => {
      const parsedUrl = new URL(url);
      const page = parseInt(parsedUrl.searchParams.get('page'), 10);
      requestedPages.push(page);

      if (page === 1) {
        // Return 100 issues on page 1
        const page1Issues = Array.from({ length: 100 }, (_, i) => ({
          number: i + 1,
          labels: [{ name: 'wocs' }]
        }));
        return { ok: true, status: 200, json: async () => page1Issues };
      } else if (page === 2) {
        // Return 25 issues on page 2
        const page2Issues = Array.from({ length: 25 }, (_, i) => ({
          number: 100 + i + 1,
          labels: [{ name: 'wocs' }]
        }));
        return { ok: true, status: 200, json: async () => page2Issues };
      }
      return { ok: true, status: 200, json: async () => [] };
    };

    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    const issues = await client.listOpenWocsIssuesForAssignee('prolificUser');
    assert.deepEqual(requestedPages, [1, 2]);
    assert.equal(issues.length, 125);
  });

  test('filters out non-WOCS issues in mixed issue lists', async () => {
    const mockFetch = async () => ({
      ok: true,
      status: 200,
      json: async () => [
        { number: 1, labels: [{ name: 'wocs' }] },
        { number: 2, labels: [{ name: 'bug' }, { name: 'documentation' }] },
        { number: 3, labels: ['wocs'] },
        { number: 4, labels: [] },
        { number: 5, labels: [{ name: 'enhancement' }] }
      ]
    });
    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    const issues = await client.listOpenWocsIssuesForAssignee('mixedUser');
    assert.equal(issues.length, 2);
    assert.deepEqual(issues.map(i => i.number), [1, 3]);
  });

  test('strictly excludes pull requests from active issue count', async () => {
    const mockFetch = async () => ({
      ok: true,
      status: 200,
      json: async () => [
        { number: 10, labels: [{ name: 'wocs' }] },
        { number: 20, pull_request: { url: 'https://api.github.com/pulls/20' }, labels: [{ name: 'wocs' }] },
        { number: 30, pull_request: { html_url: 'https://github.com/pull/30' }, labels: [{ name: 'wocs' }] }
      ]
    });
    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    const issues = await client.listOpenWocsIssuesForAssignee('prAuthor');
    assert.equal(issues.length, 1);
    assert.equal(issues[0].number, 10);
  });

  test('handles API errors during active-issue query', async () => {
    const mockFetch = async () => ({
      ok: false,
      status: 500,
      json: async () => ({ message: 'Internal Server Error' })
    });
    const client = createGitHubClient('fake-token', 'KartikeyG-world/pycode-intelligence-workbench', mockFetch);
    await assert.rejects(
      async () => client.listOpenWocsIssuesForAssignee('errorUser'),
      /Failed to query open issues/
    );
  });
});
