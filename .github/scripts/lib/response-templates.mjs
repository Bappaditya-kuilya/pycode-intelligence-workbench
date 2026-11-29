/**
 * Response templates for GitHub maintainer automation bot.
 * Standardizes all automated responses across issues and pull requests.
 */

import {
  MAX_ACTIVE_WOCS_ISSUES,
  ASSIGNMENT_PR_WINDOW_DAYS,
  ASSIGNMENT_PR_WINDOW_MS,
  WHATSAPP_GROUP_URL,
  MARKERS,
  formatAssignmentMetadata,
  formatAssignmentExpiredMetadata
} from './constants.mjs';

export { MARKERS };

/**
 * Welcome response for newly opened issues.
 * @param {string} username - Issue author login
 * @param {string} owner - Repository owner
 * @param {string} repo - Repository name
 * @returns {string} Markdown formatted comment body
 */
export function welcomeIssue(username, owner, repo) {
  const contributingUrl = `https://github.com/${owner}/${repo}/blob/main/CONTRIBUTING.md`;

  return `${MARKERS.ISSUE_INTAKE}
👋 Welcome @${username} to the **Python Code Intelligence & Performance Workbench**! Thank you for opening this issue.

### 📌 Issue Assignment Policy & How to Claim
- **Wait for formal assignment:** To ensure coordinated development, **do not begin implementation before an issue is formally assigned** to you. Pull requests submitted without an active assignment will not be reviewed.
- **Requesting assignment:** If you would like to work on this issue, please comment \`/claim\` or \`/assign\` below.
- **Eligibility:** Issues eligible for Winter of Code Social (WOCS) must carry the \`wocs\` label and exactly one difficulty level (\`level 1\`, \`level 2\`, or \`level 3\`). Each contributor may have at most **three active WOCS issues** assigned concurrently.

### 📋 Contribution Guidelines
- Please review our [Contribution Guidelines](${contributingUrl}) before starting.
- **Testing & Verification:** All changes require verifiable tests (backend pytest or frontend lint/typecheck/build) preserving our zero-execution static analysis boundary.
- **Responsible AI Usage:** Any use of AI tools must be disclosed in the pull request template, and contributors must personally understand and verify all submitted code.

Happy contributing! 🚀`;
}

/**
 * B3. Successful assignment message with versioned metadata and 6-day deadline.
 * @param {string} username - Assigned user login
 * @param {string} owner - Repository owner
 * @param {string} repo - Repository name
 * @param {object} [options]
 * @param {Date | string | number} [options.assignedAt] - Assignment timestamp
 * @param {Date | string | number} [options.expiresAt] - Deadline timestamp
 * @param {number} [options.issueNumber] - Issue number
 * @returns {string} Markdown formatted comment body
 */
export function successfulAssignment(username, owner, repo, options = {}) {
  const contributingUrl = `https://github.com/${owner}/${repo}/blob/main/CONTRIBUTING.md`;
  const assignedAt = options.assignedAt ? new Date(options.assignedAt) : new Date();
  const expiresAt = options.expiresAt ? new Date(options.expiresAt) : new Date(assignedAt.getTime() + ASSIGNMENT_PR_WINDOW_MS);
  const metadata = formatAssignmentMetadata({ assignee: username, assignedAt, expiresAt });

  return `${metadata}
Hi @${username}!

Your issue claim has been successfully approved. You are now formally assigned to this issue.

### ⏱️ Pull Request Submission Deadline
You have six days from the time of assignment to submit a pull request linked to this issue. If no qualifying pull request is submitted within this period, the automation will automatically release your assignment so that another contributor can work on the issue.

### 📲 Contributor Coordination (Official WhatsApp Group)
Joining our official WhatsApp group is important for further steps, project coordination, and mentorship support.

Please join the group immediately:
👉 [Join the Official WhatsApp Group](${WHATSAPP_GROUP_URL})

### 📋 Contribution Next Steps
Please review our [Contribution Guidelines](${contributingUrl}), create a dedicated feature/fix branch from the latest main, and follow the repository's testing and pull-request requirements.

Please link this issue in your eventual pull request.

Happy contributing! 🚀`;
}

/**
 * B4. Existing assignee response.
 * @param {string} assignee - Current assignee login
 * @returns {string} Markdown formatted comment body
 */
export function alreadyAssigned(assignee) {
  return `This issue has already been assigned to @${assignee}.

To ensure fair contribution distribution, this issue is currently not accepting additional assignments.

Please explore other open issues.`;
}

/**
 * B5. Unassign response when successfully unassigned.
 * @param {string} username - User login unassigned
 * @returns {string} Markdown formatted comment body
 */
export function unassignSuccess(username) {
  return `Hi @${username}, you have been unassigned from this issue.

The issue is now available for other contributors to claim.`;
}

/**
 * B5. Unassign response when user is not the assignee.
 * @param {string} username - User login attempting unassign
 * @returns {string} Markdown formatted comment body
 */
export function unassignNotAssignee(username) {
  return `Hi @${username}, you cannot unclaim this issue because it is not currently assigned to you.`;
}

/**
 * Response when issue cannot be claimed due to WOCS eligibility rules.
 * @param {string} reason - Detailed explanation of why issue is ineligible
 * @returns {string} Markdown formatted comment body
 */
export function issueNotClaimable(reason) {
  return `This issue cannot be claimed at this time:

${reason}

Please consult [CONTRIBUTING.md](https://github.com/KartikeyG-world/pycode-intelligence-workbench/blob/main/CONTRIBUTING.md) for full WOCS eligibility guidelines.`;
}

/**
 * Response when contributor has reached maximum active WOCS issues limit.
 * @param {string} username - Contributor login
 * @param {number} activeCount - Current active WOCS issues count
 * @param {number} [maxLimit=MAX_ACTIVE_WOCS_ISSUES] - Maximum allowed active issues
 * @returns {string} Markdown formatted comment body
 */
export function maxIssuesReached(username, activeCount, maxLimit = MAX_ACTIVE_WOCS_ISSUES) {
  const limitWords = { 1: 'one', 2: 'two', 3: 'three', 4: 'four', 5: 'five' };
  const limitWord = limitWords[maxLimit] || `${maxLimit}`;

  return `Hi @${username}, you currently have ${activeCount} active WOCS issue(s) assigned in this repository.

To ensure equitable distribution of contributions across all participants, contributors may have at most **${limitWord} active WOCS issues** assigned simultaneously.

Please complete or release your existing assigned issue(s) before requesting a new assignment.`;
}

/**
 * B6. Help command response.
 * @returns {string} Markdown formatted comment body
 */
export function helpResponse() {
  return `### 🤖 Workbench Maintainer Bot Commands

**Contributor Commands (Issue Comments):**
- \`/claim\` or \`/assign\` — Request assignment for an open, unassigned WOCS issue.
- \`/unclaim\` — Release your current assignment on this issue.
- \`/status\` — View the current assignment status and WOCS eligibility of this issue.
- \`/help\` — Display this help message.

**Maintainer-Only Commands (Pull Request Comments):**
- \`/level 1\` — Assign WOCS difficulty Level 1 to the pull request.
- \`/level 2\` — Assign WOCS difficulty Level 2 to the pull request.
- \`/level 3\` — Assign WOCS difficulty Level 3 to the pull request.

*Note: Work must not begin before formal assignment confirmation.*`;
}

/**
 * B7. Status command response.
 * Distinguishes issue eligibility, ownership, and requester-specific claim eligibility.
 *
 * @param {object} status - Status details object
 * @returns {string} Markdown formatted comment body
 */
export function statusResponse({
  state,
  locked,
  assignees,
  isWocs,
  difficultyLevels,
  canClaim,
  claimBlockReason,
  requester,
  requesterActiveCount = 0,
  requesterEligible = true,
  requesterBlockReason = ''
}) {
  const assigneeStr = assignees && assignees.length > 0 
    ? assignees.map(a => `@${a}`).join(', ') 
    : '_None (Unassigned)_';

  const wocsBadge = isWocs ? '✅ Yes (`wocs`)' : '❌ No (Missing `wocs` label)';
  const levelsBadge = difficultyLevels.length === 1 
    ? `✅ \`${difficultyLevels[0]}\`` 
    : (difficultyLevels.length === 0 ? '❌ None' : `⚠️ Multiple (\`${difficultyLevels.join(', ')}\`)`);

  const issueAvailabilityStr = canClaim 
    ? '✅ **Open for claiming** (\`/claim\` or \`/assign\`)' 
    : `❌ **Not claimable** (${claimBlockReason || 'Requirements not met'})`;

  let requesterStr = '';
  if (requester) {
    if (requesterEligible) {
      requesterStr = `\n- **Your Claim Eligibility (@${requester}):** ✅ **Eligible** (${requesterActiveCount} active WOCS issue${requesterActiveCount === 1 ? '' : 's'} assigned, max ${MAX_ACTIVE_WOCS_ISSUES} allowed)`;
    } else {
      requesterStr = `\n- **Your Claim Eligibility (@${requester}):** ⚠️ **Not eligible to claim** (${requesterBlockReason || `${requesterActiveCount} active WOCS issues assigned; maximum limit is ${MAX_ACTIVE_WOCS_ISSUES}`})`;
    }
  }

  return `### 📊 Issue Status & WOCS Eligibility

- **State:** \`${state}\`${locked ? ' *(Locked)*' : ''}
- **Current Assignee(s):** ${assigneeStr}
- **WOCS Label:** ${wocsBadge}
- **Difficulty Level:** ${levelsBadge}
- **Issue Availability:** ${issueAvailabilityStr}${requesterStr}`;
}

/**
 * Module C. Level assignment success response with re-evaluation note.
 * @param {string} maintainer - Maintainer login
 * @param {string} level - Level applied (e.g., '1', '2', '3')
 * @param {string} [reevalStatus='initiated'] - Status of policy re-evaluation
 * @returns {string} Markdown formatted comment body
 */
export function levelSuccess(maintainer, level, reevalStatus = 'initiated') {
  let reevalNote = '';
  if (reevalStatus === 'initiated') {
    reevalNote = '\n\n🔄 **Policy Re-Evaluation:** Automated PR policy re-evaluation workflow has been dispatched.';
  } else if (reevalStatus === 'manual') {
    reevalNote = '\n\n⚠️ **Policy Re-Evaluation:** Automated re-evaluation could not be dispatched. Please re-run the Pull Request Policy check manually.';
  }

  return `✅ WOCS difficulty level successfully set to **level ${level}** by @${maintainer}.

Labels updated: \`wocs\`, \`level ${level}\`.${reevalNote}`;
}

/**
 * Module C. Unauthorized level command attempt response.
 * @param {string} username - User login
 * @returns {string} Markdown formatted comment body
 */
export function levelUnauthorized(username) {
  return `Hi @${username}, you do not have permission to set WOCS difficulty levels.

The \`/level\` command is restricted to repository maintainers and authorized mentors.`;
}

/**
 * Module C. Level command run on issue rather than PR.
 * @returns {string} Markdown formatted comment body
 */
export function levelNotPr() {
  return `The \`/level\` command can only be used on pull request conversations by authorized maintainers.`;
}

/**
 * Module C. Level command invalid syntax.
 * @returns {string} Markdown formatted comment body
 */
export function levelInvalidSyntax() {
  return `Invalid command syntax. Please use \`/level 1\`, \`/level 2\`, or \`/level 3\`.`;
}

/**
 * Module C. Level command rejected due to linked issue problem.
 * @param {string} reason - Detailed explanation
 * @returns {string} Markdown formatted comment body
 */
export function levelInvalidIssue(reason) {
  return `⚠️ Cannot apply WOCS level to this pull request:

${reason}`;
}

/**
 * Expiry notification posted when 6-day deadline expires without qualifying PR.
 * Includes versioned assignment-specific marker when assignment metadata is supplied.
 * @param {string} username - Contributor login unassigned
 * @param {number} issueNumber - Expired issue number
 * @param {object} [options]
 * @param {Date | string | number} [options.assignedAt] - Original assignment timestamp
 * @param {Date | string | number} [options.expiresAt] - Deadline timestamp
 * @returns {string} Markdown formatted comment body
 */
export function assignmentExpired(username, issueNumber, options = {}) {
  const marker = options.assignedAt
    ? formatAssignmentExpiredMetadata({
        issueNumber,
        assignee: username,
        assignedAt: options.assignedAt,
        expiresAt: options.expiresAt || new Date(new Date(options.assignedAt).getTime() + ASSIGNMENT_PR_WINDOW_MS)
      })
    : MARKERS.ASSIGNMENT_EXPIRED_LEGACY;

  return `${marker}
Hi @${username},

The six-day pull request submission deadline for this issue (#${issueNumber}) has expired.

As no qualifying pull request linked to this issue was submitted within the 144-hour window, the automated assignment has been automatically released. You have been unassigned from this issue.

This issue is now available for other contributors to claim.

Thank you for your interest, and we encourage you to explore other open issues in the workbench!`;
}

/**
 * Welcome response for newly opened pull requests.
 * @param {string} username - PR author login
 * @param {number} prNumber - Pull request number
 * @returns {string} Markdown formatted comment body
 */
export function welcomePullRequest(username, prNumber) {
  return `${MARKERS.PR_INTAKE}
Hi @${username},

Thank you for submitting PR #${prNumber} to the **Python Code Intelligence & Performance Workbench**!

We have received your contribution. Initial automated CI checks have completed (see the CI summary above), and a maintainer or mentor will review your pull request, verify WOCS requirements, and assign the appropriate difficulty level.

### 📲 Important — Contributor Coordination
Joining our official WhatsApp group is important for the further contribution steps and project coordination.

Please join the group immediately:
👉 [Join the Official WhatsApp Group](${WHATSAPP_GROUP_URL})

Thank you for contributing to the project! 🚀`;
}
