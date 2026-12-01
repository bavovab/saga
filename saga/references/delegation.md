# Delegation and integration

## Decide whether to delegate

- Delegate a verifiable work package when parallel execution, expertise, context savings, or an independent view of a material risk outweigh briefing, waiting, and integration costs. Usually handle a short local check yourself.
- Follow user and Codex limits. If the environment cannot start another subagent, take the next ready assignment or complete the available part yourself.
- Before another iteration, identify the new result it would produce. If the next step substantially increases agreed time, cost, or scope, show what is already verified, present options, and ask for a decision before expanding the work.

## Brief the assignee

Provide only the context needed for the result.

| Include | What to provide |
| --- | --- |
| Assignment | Graph ID if available, verifiable outcome, scope, and ready inputs from the plan or graph. |
| Inputs and permissions | Working copy or source version, relevant files, contracts, and decisions. Include the permitted write scope and any protected paths relevant to the assignment, including when reassigning it. |
| Skills | Exact skill names and the action each supports. Ask the assignee to read `SKILL.md` and provide an accessible path when known. Select available skills and follow project rules. The assignee reports an unavailable skill. If the skill is mandatory, agree on a substitute or record a blocker. Otherwise choose a workable approach within the assignment. |
| Return format | Artifact or changed files, checks actually run and their results, skills used, blockers, and material deviations. |

Share links or short excerpts from project memory. Include the full history if the assignee needs source information or constraints absent from the excerpts. Follow the [role boundaries](../SKILL.md#roles-and-safeguards).

**Example assignment.** `T-12` · Check the export of three items on snapshot `a4b19cc` without editing the project. Acceptance criterion `R-12` is in `REQUIREMENTS.md`; `docs/exports.md` defines the CSV format. Read the `playwright-cli` skill's `SKILL.md` and use it to verify the download. If the skill is unavailable, report it and use the built-in browser if available. Return the snapshot, steps, three-row result, and downloaded file path.

## Run assignments

- Start ready work with agreed contracts. Give each edit scope one active owner. Sequence changes to a shared file, or use separate working copies when integration justifies them.
- Advance independent work while assignments run. Wait for events when waiting is the only remaining action.
- When scope changes, use the available controls to pause affected assignments and tell assignees about the decision. Verify the snapshots of results already returned. Before changing owners, check active assignments and unfinished edits.

## Verify and integrate

1. Open the artifact. Compare changed paths with the permitted write scope and the result with the contract. Confirm the assignee's claims through direct inspection, test results, or a repeatable scenario.
2. Integrate compatible changes in dependency order. For a conflict, check the contract, assign an owner to resolve it, and recheck affected areas after integration.
3. Match mandatory criteria to existing evidence before running tests. Confirm that the criterion, relevant code, contract, test inputs, and material conditions still match. Reuse an observed result on an applicable snapshot. Run a check for an uncovered criterion, disputed result, or changed dependency.
4. Complete the required checks for security, the public contract, integration points, and write scope. For new evidence, record the criterion, command or steps, observed result, and link. A mandatory check that cannot run leaves its criterion unconfirmed.

### Record the verification snapshot

For a clean Git working copy, record its path and full commit hash. For a dirty copy or a project without Git:

1. Record the project root and base commit, if any.
2. List the relative paths the check depends on. Include relevant tests, inputs, and new or uncommitted files. Record deletions if the absence of a file matters.
3. Record the byte-level SHA-256 of each existing file and sort by path. Use `sha256sum -- "<path>"` on Linux. On macOS, use `shasum -a 256 -b -- "<path>"` or GNU `sha256sum` if available. In PowerShell, use `Get-FileHash -Algorithm SHA256 -LiteralPath "<path>"`.
4. Record material environment settings with the result. Compare paths, hashes, and settings before reusing a check.

## Independent review

Choose a reviewer who did not author the result when the project or user requires independence, or when a separate view can reduce a remaining material risk. Ask a specific question. Examples include a data migration, changed public contract, complex integration, conflicting evidence, and access conditions.

- Provide a fixed snapshot, the criteria, and existing valid results. Ask the reviewer to investigate the uncovered risk and check only the relevant inputs. For a shared working copy, agree on a pause in edits to that area. Keep review and checks within available permissions.
- Ask for each finding, its impact, and how to reproduce it. A separate reviewer using the same model can miss the same defect. Verify critical areas with tests or repeatable scenarios.

Check findings against artifacts, return confirmed issues for repair, and rerun affected checks. If an independent reviewer is unavailable, perform the checks you can and report the results. If independent review is mandatory, leave the task open and state what would close it.

## Report to the user

State what was delivered, which checks ran, and what remains for acceptance. For a blocker, give its cause and the action that could clear it. Disclose material decisions made within the assignment.

**Example report.** Warehouse export `T-12` is integrated into the target working copy. A browser download on snapshot `a4b19cc` produced three data rows in `exports/warehouse-3-items.csv` and preserved the Cyrillic text and embedded comma. The export contract and development journal are current. Criterion `R-13` remains open until the inventory system's test environment is available to verify import.
