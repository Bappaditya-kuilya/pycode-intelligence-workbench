import fs from 'node:fs';
import path from 'node:path';
import { execSync } from 'node:child_process';

const WORKFLOWS_DIR = '.github/workflows';

/**
 * Explicit allowlist of workflows permitted to use `pull_request_target`.
 * Every allowlisted workflow must strictly run trusted base-branch code only,
 * declare least-privilege permissions, and never check out or execute untrusted PR code.
 */
export const ALLOWED_PULL_REQUEST_TARGET_WORKFLOWS = new Set([
  'pull-request-policy.yml',
  'pull-request-intake.yml'
]);

function validateWorkflows() {
  const files = fs.readdirSync(WORKFLOWS_DIR).filter(f => f.endsWith('.yml') || f.endsWith('.yaml'));
  console.log(`Validating ${files.length} workflow files in ${WORKFLOWS_DIR}...`);

  let hasErrors = false;

  for (const file of files) {
    const filePath = path.join(WORKFLOWS_DIR, file);
    const content = fs.readFileSync(filePath, 'utf8');

    console.log(`\nChecking ${filePath}:`);

    // 1. Check for pull_request_target using strict allowlist and security invariants
    if (ALLOWED_PULL_REQUEST_TARGET_WORKFLOWS.has(file)) {
      if (content.includes('pull_request_target')) {
        const hasBaseRefCheckout = content.includes('ref: ${{ github.base_ref || github.event.repository.default_branch }}');
        const hasHeadShaCheckout = /ref:\s*.*\bhead\.sha\b/.test(content) || /\bgithub\.event\.pull_request\.head\b/.test(content);
        const executesUntrustedBuild = /\b(npm\s+ci|npm\s+install|uv\s+sync|pytest|next\s+build)\b/.test(content);

        if (hasBaseRefCheckout && !hasHeadShaCheckout && !executesUntrustedBuild) {
          console.log(`  ✔ Hardened pull_request_target used (allowlisted; executes only trusted base ref, no PR code checkout or build)`);
        } else {
          console.error(`  ❌ Insecure pull_request_target in ${file}: must checkout base_ref only, never untrusted head SHA or execute PR code!`);
          hasErrors = true;
        }
      } else {
        console.error(`  ❌ ${file} expected to use hardened pull_request_target!`);
        hasErrors = true;
      }
    } else if (content.includes('pull_request_target')) {
      console.error(`  ❌ Forbidden trigger: pull_request_target detected in non-allowlisted workflow ${file}!`);
      hasErrors = true;
    } else {
      console.log(`  ✔ No pull_request_target used`);
    }

    // 1b. Check repository-wide concurrency queue for issue-commands.yml
    if (file === 'issue-commands.yml') {
      const hasRepoConcurrency = content.includes('group: issue-commands-${{ github.repository }}');
      const hasQueueMax = content.includes('queue: max');
      const hasCancelFalse = content.includes('cancel-in-progress: false');
      if (hasRepoConcurrency && hasQueueMax && hasCancelFalse) {
        console.log(`  ✔ Repository-wide concurrency queue (group: issue-commands-\${{ github.repository }}, queue: max, cancel-in-progress: false) verified`);
      } else {
        console.error(`  ❌ issue-commands.yml must specify repository-wide concurrency group (issue-commands-\${{ github.repository }}), queue: max, and cancel-in-progress: false!`);
        hasErrors = true;
      }
    }

    // 1c. Check CI workflow defines Maintainer Automation Tests job
    if (file === 'pull-request-ci.yml') {
      if (content.includes('name: Maintainer Automation Tests')) {
        console.log(`  ✔ Dedicated Maintainer Automation Tests job verified`);
      } else {
        console.error(`  ❌ pull-request-ci.yml must define Maintainer Automation Tests job!`);
        hasErrors = true;
      }
    }

    // 1d. Check shared repository-wide concurrency queue and triggers for issue-assignment-expiry.yml
    if (file === 'issue-assignment-expiry.yml') {
      const hasRepoConcurrency = content.includes('group: issue-commands-${{ github.repository }}');
      const hasQueueMax = content.includes('queue: max');
      const hasCancelFalse = content.includes('cancel-in-progress: false');
      const hasSchedule = content.includes('schedule:') && content.includes('cron:');
      const hasDispatch = content.includes('workflow_dispatch:');

      if (hasRepoConcurrency && hasQueueMax && hasCancelFalse && hasSchedule && hasDispatch) {
        console.log(`  ✔ Shared repository-wide concurrency queue and schedule/dispatch triggers verified`);
      } else {
        console.error(`  ❌ issue-assignment-expiry.yml must specify shared concurrency (issue-commands-\${{ github.repository }}), queue: max, cancel-in-progress: false, schedule, and workflow_dispatch!`);
        hasErrors = true;
      }
    }

    // 1e. Check PR summary workflow is isolated from PR intake and retains required permissions
    if (file === 'pull-request-summary.yml') {
      const hasPullRequestsRead = /pull-requests:\s*read/.test(content);
      const hasIssuesWrite = /issues:\s*write/.test(content);
      const hasActionsRead = /actions:\s*read/.test(content);
      const runsSummaryScript = content.includes('node .github/scripts/pr-summary.mjs');
      const coupledToIntake = content.includes('pr-intake.mjs');

      if (hasPullRequestsRead && hasIssuesWrite && hasActionsRead && runsSummaryScript && !coupledToIntake) {
        console.log(`  ✔ Isolated CI summary contract verified (decoupled from pr-intake.mjs, least-privilege permissions)`);
      } else {
        console.error(`  ❌ pull-request-summary.yml must run pr-summary.mjs independently of pr-intake.mjs with actions: read, issues: write, and pull-requests: read!`);
        hasErrors = true;
      }
    }

    // 1f. Check PR intake workflow triggers, permissions, and isolation
    if (file === 'pull-request-intake.yml') {
      const hasOpened = /\-\s*opened\b/.test(content);
      const hasReopened = /\-\s*reopened\b/.test(content);
      const hasDispatch = content.includes('workflow_dispatch:');
      const hasIssuesWrite = /issues:\s*write/.test(content);
      const hasPullRequestsRead = /pull-requests:\s*read/.test(content);
      const runsIntakeScript = content.includes('node .github/scripts/pr-intake.mjs');

      if (hasOpened && hasReopened && hasDispatch && hasIssuesWrite && hasPullRequestsRead && runsIntakeScript) {
        console.log(`  ✔ Independent PR intake workflow (opened/reopened/dispatch, pr-intake.mjs) verified`);
      } else {
        console.error(`  ❌ pull-request-intake.yml must trigger on opened/reopened/workflow_dispatch, declare issues: write & pull-requests: read, and execute pr-intake.mjs!`);
        hasErrors = true;
      }
    }

    // 1g. Check PR labeler workflow triggers, trusted checkout, and permissions
    if (file === 'pull-request-labeler.yml') {
      const hasWorkflowCall = content.includes('workflow_call:');
      const hasDispatch = content.includes('workflow_dispatch:');
      const hasBaseCheckout = content.includes('ref: ${{ github.base_ref || github.event.repository.default_branch }}');
      const hasIssuesWrite = /issues:\s*write/.test(content);
      const hasPullRequestsWrite = /pull-requests:\s*write/.test(content);
      const runsLabelerScript = content.includes('node .github/scripts/pr-labeler.mjs');

      if (hasWorkflowCall && hasDispatch && hasBaseCheckout && hasIssuesWrite && hasPullRequestsWrite && runsLabelerScript) {
        console.log(`  ✔ Reusable PR labeler workflow (workflow_call/dispatch, base checkout, pr-labeler.mjs) verified`);
      } else {
        console.error(`  ❌ pull-request-labeler.yml must support workflow_call & workflow_dispatch, check out trusted base ref, declare issues: write & pull-requests: write, and run pr-labeler.mjs!`);
        hasErrors = true;
      }
    }

    // 1h. Check PR policy workflow deterministic sequencing, label triggers, and fail-closed dependency handling
    if (file === 'pull-request-policy.yml') {
      const hasLabeled = /\-\s*labeled\b/.test(content);
      const hasUnlabeled = /\-\s*unlabeled\b/.test(content);
      const usesLabeler = content.includes('uses: ./.github/workflows/pull-request-labeler.yml');
      const hasPolicyNeeds = /needs:\s*\[?\s*label-pr\b/.test(content);
      const runsPolicyScript = content.includes('node .github/scripts/pr-policy.mjs');
      const hasCancelFalse = content.includes('cancel-in-progress: false');
      const jobSkipsOnDependencyFailure = /needs\.label-pr\.result\s*==\s*['"]skipped['"]\s*\)\s*\}\}/.test(
        content.split('\n').find(l => /^\s*if:/.test(l) && l.includes('needs.label-pr.result')) || ''
      );
      const hasNotCancelledJobIf = /validate-policy:[\s\S]*?\bif:\s*\$\{\{\s*!cancelled\(\)\s*\}\}/.test(content);
      const hasDependencyGateStep = /needs\.label-pr\.result\s*!=\s*['"]success['"]\s*&&\s*needs\.label-pr\.result\s*!=\s*['"]skipped['"]/.test(content);

      if (
        hasLabeled &&
        hasUnlabeled &&
        usesLabeler &&
        hasPolicyNeeds &&
        runsPolicyScript &&
        hasCancelFalse &&
        !jobSkipsOnDependencyFailure &&
        hasNotCancelledJobIf &&
        hasDependencyGateStep
      ) {
        console.log(`  ✔ Sequenced labeler -> fail-closed policy validation architecture, labeled/unlabeled triggers, and non-cancelling concurrency verified`);
      } else {
        console.error(`  ❌ pull-request-policy.yml must subscribe to labeled/unlabeled, preserve cancel-in-progress: false, use if: \${{ !cancelled() }} with an explicit dependency failure gate on validate-policy, and sequence label-pr before validate-policy!`);
        hasErrors = true;
      }
    }

    // 2. Check permissions block
    if (!content.includes('permissions:')) {
      console.error(`  ❌ Missing top-level permissions block!`);
      hasErrors = true;
    } else {
      console.log(`  ✔ Explicit permissions defined`);
    }

    // 3. Check action pinning (must be 40-character commit SHA; local './' workflow calls permitted)
    const usesMatches = content.matchAll(/uses:\s*([^\s#]+)(?:\s*#\s*([^\s\r\n]+))?/g);
    for (const match of usesMatches) {
      const actionRef = match[1];
      const commentTag = match[2];

      if (actionRef.startsWith('./')) {
        console.log(`  ✔ Local reusable workflow call: ${actionRef}`);
        continue;
      }

      const parts = actionRef.split('@');
      if (parts.length === 2) {
        const [actionName, ref] = parts;
        const isSha = /^[0-9a-f]{40}$/i.test(ref);
        if (!isSha) {
          console.error(`  ❌ Unpinned action: ${actionRef}. Must use 40-character full commit SHA.`);
          hasErrors = true;
        } else {
          console.log(`  ✔ Pinned action: ${actionName}@${ref.substring(0, 7)} (${commentTag || 'no tag comment'})`);
        }
      }
    }

    // 4. Check for dangerous shell interpolation
    const lines = content.split(/\r?\n/);
    let inRun = false;
    let fileShellErrors = false;
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (/^\s*run:\s*/.test(line)) {
        inRun = true;
      } else if (/^\s*[a-zA-Z0-9_-]+:/.test(line)) {
        inRun = false;
      }

      if (inRun && /\${{\s*github\.event\.(comment|issue|pull_request)\./i.test(line)) {
        console.error(`  ❌ Dangerous inline expression in shell run block at line ${i + 1}: ${line}`);
        hasErrors = true;
        fileShellErrors = true;
      }
    }
    if (!fileShellErrors) {
      console.log(`  ✔ Safe shell execution (zero untrusted event interpolations)`);
    }
  }

  // 5. Run external workflow syntax linter (actionlint) if available on PATH
  console.log('\nChecking workflow syntax with actionlint (if available)...');
  try {
    execSync('actionlint', { stdio: ['ignore', 'pipe', 'pipe'], encoding: 'utf8' });
    console.log('  ✔ actionlint validation PASSED with 0 syntax or schema errors.');
  } catch (err) {
    const errorText = `${err.stderr || ''} ${err.stdout || ''} ${err.message || ''}`;
    if (err.code === 'ENOENT' || errorText.includes('is not recognized') || errorText.includes('not found')) {
      console.log('  ℹ actionlint is not installed in this environment; structural validation handled via Node.js rules.');
    } else {
      console.error('  ❌ actionlint detected workflow syntax errors:');
      console.error(err.stdout || err.stderr || err.message);
      hasErrors = true;
    }
  }

  if (hasErrors) {
    console.error('\nWorkflow validation FAILED.');
    process.exit(1);
  } else {
    console.log('\nAll workflow files PASSED security and pinning validation.');
  }
}

if (process.argv[1]?.endsWith('validate-workflows.mjs')) {
  validateWorkflows();
}
