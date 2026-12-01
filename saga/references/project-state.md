# Project state

## Where to store information

Update the existing source within the permitted write scope. Choose one primary source for each criterion, decision, task state, and piece of evidence. Link to it from other records. Use a user-designated handoff document as the source for the information it is meant to carry. Create an authorized file from a template only when necessary information has no suitable home.

| Template | Use when |
| --- | --- |
| [REQUIREMENTS.md](../assets/REQUIREMENTS.md) | The goal, constraints, or acceptance criteria need a record. |
| [ARCHITECTURE.md](../assets/ARCHITECTURE.md) | Component boundaries, contracts, and invariants matter. |
| [PLAN.md](../assets/PLAN.md) | Work has stages or an integration sequence. |
| [GRAPH.md](../assets/GRAPH.md) | Dependent branches, assignees, or handoffs need tracking. |
| [MEMORY.md](../assets/MEMORY.md) | A verified fact will help in later sessions. |
| [DECISIONS.md](../assets/DECISIONS.md) | The chosen approach and its rationale need a record. |
| [JOURNAL.md](../assets/JOURNAL.md) | The project needs a history of checks, blockers, or recovery. |

### Project documentation index

Maintain an [index](../assets/INDEX.md) with links and short descriptions when several sources make the right record hard to find. Include active documents outside `.saga/`. Use obvious paths directly. Update an existing index when a source is added, moved, removed, or repurposed.

## Maintain project memory

- **Read selectively.** Find the record by task node, path, or link. Reuse material already read from the same snapshot. Broaden the search if a gap affects a decision, continuation, or acceptance.
- **Consolidate.** Combine duplicate facts at their source. Keep a history of decisions and significant checks. Link from other documents.
- **Verify.** Check facts against working files and observed results. Compare criteria with confirmed requirements and retain a source link.
- **Resolve stale records.** Correct the record from a confirmed source. While a discrepancy is open, mark the information unconfirmed and pause dependent actions.
- **Checkpoint.** Before a handoff or pause, update only changed information needed for the next step. Keep the blocker, working snapshot, applicable restrictions, and links to valid evidence.
- **Share.** Send subagents the links or excerpts they need. The orchestrator checks proposed updates and assigns an owner to edit shared records.

A journal entry usually needs a date, task node, observation, and link to the check. Keep detail at its source. Exclude secrets from excerpts of execution logs.

**Example memory entry.** Use `tests/fixtures/items-csv.json` to test Cyrillic text and a comma inside a CSV field. Both cases were verified on snapshot `a4b19cc`. If the fixture changes, confirm that it still covers both cases.

**Example journal entry.** 2026-11-28 · `T-12` · snapshot `a4b19cc` · Ran the three-item export in the built-in browser. The downloaded CSV has three data rows and preserves the Cyrillic value containing a comma. Artifact `exports/warehouse-3-items.csv`.

## Write scope

1. Before editing, identify authorized documents and the exact paths of explicitly protected files, including files the user identifies by purpose. Record decisions and evidence in an authorized document. If no such location exists, preserve the protected source and clarify only where to record the decision.
2. Capture the original working bytes of explicitly protected files before edits. Use SHA-256 for the exact readable paths or an existing snapshot of the same original bytes. For a general instruction to leave other files alone, check the write scope without traversing unrelated files.
3. If work will continue in another session, save the scope and original snapshot in an authorized handoff. Recover both before editing on resumption. Before acceptance, compare protected files against the original snapshot. If bytes differ or the snapshot is missing, identify the path and leave preservation unconfirmed.

## Resume work

1. Find the working copy and active instructions. Start with `.saga/INDEX.md` if it exists. Use each source's stated purpose to select the record needed for the current task node or check, then open it. Read another module's archive only if it bears on the current result. Without an index, start with the task's known records.
2. Verify the snapshot, verification conditions, and unfinished edits. Recompute any evidence hash using the exact path named in the evidence. Exclude out-of-scope directories and archives from batch hashing. Check target paths and, if available, Git's list of changes to verify write scope. Protect other files by respecting that scope. If records and files disagree, [verify the evidence](delegation.md#verify-and-integrate) and [reopen affected nodes](planning-and-graph.md#reopen-a-node).
3. Preserve changes made by others and usable artifacts. Check which prior assignments are still available. Before assigning missing work, confirm nobody is editing the same area.
4. Update affected records and choose the next step. If information is missing, name the gap and the check that can recover the state.
