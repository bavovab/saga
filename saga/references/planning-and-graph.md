# Planning and task graph

## Research and requirements

1. Start a new project with research. In an existing project, review the affected requirements, code, and tests. Investigate technologies and comparable solutions when they affect the choice. Verify changeable information against primary sources.
2. Establish who will use the result, what they will be able to do, and which constraints matter. Use the request and active requirements to answer these questions.
3. Tie each acceptance criterion to an observable outcome and a verification method. Retain only information needed to deliver the result or continue work.

### Clarify and work without an answer

Ask when the user has retained a decision and the answer changes the product goal, observable acceptance, a material public contract, agreed scope, or consequences that are hard to reverse. Make reversible technical decisions within scope.

| Gap | Example |
| --- | --- |
| Material | The API format for an external client is unsettled and the choice changes its integration. |
| Minor | A private function name can be chosen and checked with existing tests. |
| Borderline | Tests normally establish an internal report's encoding. If an external import requires it and the encoding is unknown, clarify it before changing the contract. |

Read the request and relevant code, tests, and documents before asking. Group up to five questions per round about the decisions that remain. Recommend an option and state its consequences when justified. A complete specification supports starting work. If material uncertainty remains or scope expands, summarize the goal, scenarios, constraints, criteria, and open decisions. Ask for approval only for the changes that need it. Record the date, explicit approval, and agreed scope. Label your own assumptions.

While awaiting an answer, continue research, reversible experiments, and ready independent tasks within the agreed limits. A significant noncritical assumption can be recorded in prose. Accept independent results based on actual checks. A material question remains open while the user is silent.

In a plan, record an open decision beside the work it delays. If using a graph and the optional [assumptions table](../assets/REQUIREMENTS.md), list the existing, directly affected task IDs in `Затронутые узлы`, separated by commas. For an `open` assumption, mark those tasks `blocked`. Keep cancelled tasks `cancelled` with their reason. Consumers wait for accepted inputs. Put the unblock condition in the task node.

| ID | Вопрос | Статус | Затронутые узлы |
| --- | --- | --- | --- |
| A-1 | Does the external importer accept CSV or JSON? | open | T-04, T-06 |

For `T-04`, record `Причина: The format is unsettled; Условие снятия: The user selects a format`. Dependent `T-08` waits for `T-04`. Independent check `T-11` proceeds and is accepted against its own criterion.

## Architecture and plan

- Review affected components, contracts, and their consumers. For a material change, specify compatibility and any needed migration and rollback conditions.
- Distinguish an agreed contract from one confirmed by the implementation. Record material decisions with rationale and consequences.
- Identify the next verifiable outcome and the integration sequence. Put checks for material assumptions before dependent tasks. Start ready work after planning.

**Example decision in `DECISIONS.md`.** `D-04` · Use UTF-8 CSV with columns `id,name,quantity` for the warehouse export. Criterion `R-13` requires import into an inventory system that accepts CSV. This format is sufficient for the first version. Export and import use the same column order. The active contract is in `docs/exports.md`.

## Task graph

### When to use a graph

A normal plan with explicit blockers is enough for manageable work. Create a graph when consumer readiness depends on tracking several assignees' results, when changes require reopening chains of work, or when unfinished branches need a handoff between sessions. If the project already relies on an active graph, verify and update affected nodes.

Record material state transitions, new dependencies, and changes to criteria, blockers, or acceptance evidence before relying on them for dependent work or a handoff. Group related edits if appropriate. Keep intermediate actions in working context while readiness, ownership, and evidence stay the same.

### Define nodes and states

A node represents a verifiable result under a stable ID. Preserve the fields of an existing `GRAPH.md`. For a new graph, copy the [template](../assets/GRAPH.md) and add rows immediately after the separator. Copy the v1 column labels and order verbatim. Separate blocking dependencies with commas.

Before assigning a node, check its outcome, scope, observable acceptance criterion, verification method, applicable constraints, and acceptance of blocking inputs. Start ready nodes while unrelated questions remain open.

| State | Condition |
| --- | --- |
| `needs_clarification` | Define the outcome, scope, or verification method. Research or work within existing authorization can advance clarification. |
| `waiting_dependencies` | The outcome, scope, and verification method are defined. A blocking dependency's result still needs acceptance. |
| `ready` | The outcome, scope, and verification method are defined, all blocking dependencies are accepted, and no direct blocker remains. |
| `in_progress` | The assigned owner has started work and the blocking inputs are accepted. |
| `review` | The assigned owner has delivered a result, blocking inputs are accepted, and verification is under way. |
| `done` | The [definition of done](../SKILL.md#definition-of-done) is met. |
| `blocked` | The node has a direct blocker. Use `Причина: …; Условие снятия: …`. The unblock condition describes an observable change. |
| `cancelled` | The task is outside the current scope. Record the reason and any replacement. |

For a node that has not started, use the first matching condition.

1. Direct blocker → `blocked`. Record the unblock condition.
2. Outcome, scope, or verification still needs clarification → `needs_clarification`.
3. A blocking dependency has an unaccepted result → `waiting_dependencies`. Record the reason for the delay on that dependency.
4. Outcome, scope, and verification are defined and dependencies are accepted → `ready`.

Migrate `planned` using the same order. An independent node with a defined check becomes `ready`. A consumer of an unaccepted input becomes `waiting_dependencies`. Preserve the node's outcome, dependencies, and history. Read an old graph without a marker in compatibility mode. After checking it, add `<!-- saga-graph: 1 -->` on a separate line outside the table. Identify an unknown format before proceeding.

### Validate the graph

Check structure and links on first use and after material changes, before relying on a new status or handing off state. Check node readiness when assigning it. One final validation can cover related changes. Reuse a passing result only for the same graph, requirements, links, and evidence files that the check depended on.

Run the bundled [validator](../scripts/check_graph.py) if Python 3.9 or later is available and the graph uses the Saga template. Pass the graph path. On Windows, use `python` or `py -3` as appropriate.

~~~text
python3 "<Saga directory>/scripts/check_graph.py" ".saga/GRAPH.md"
python3 "<Saga directory>/scripts/check_graph.py" ".saga/GRAPH.md" --strict --matrix
~~~

| Exit code | Meaning |
| --- | --- |
| `0` | No errors. With `--strict`, no warnings either. |
| `1` | A format violation, or a warning in strict mode. |
| `2` | A read or argument error. |

A missing owner for `in_progress` is an error. An unresolved local link in `INDEX.md` is a warning. Anchor checks recognize ordinary Markdown headings, `{#id}`, and HTML `id` or `name`. For complex markup, compare warnings with the rendered document.

If Python is unavailable or the project uses another format, check the same invariants manually.

1. Check unique IDs, format version, existing inputs, absence of cycles, and state consistency. For `ready`, `in_progress`, `review`, and `done`, all blocking dependencies are accepted. A `waiting_dependencies` node has an unaccepted input. For a cancelled dependency, find a replacement or reconsider its consumer.
2. For tasks with a defined outcome, check scope and the criterion. `in_progress` and `review` require an owner. `blocked` requires a reason and unblock condition. `cancelled` requires a reason and any replacement.
3. For `done`, require a Markdown link to an existing, nonempty file within the project, including after resolving symlinks. Record an external result locally with its link, snapshot, and observed outcome. Check index links, `R-n` criteria, and the states of nodes tied directly to open assumptions.
4. Match the evidence to the criterion, accepted snapshot, and observed result using the [acceptance procedure](delegation.md#verify-and-integrate). The validator checks form and links. The orchestrator accepts state, with independent review as required by the active rules, including when a public contract changes materially.

### Trace requirements

Use a stable `R-n` from the criteria table in [REQUIREMENTS.md](../assets/REQUIREMENTS.md). In `Критерий приёмки или ссылка`, specify related IDs and the node's check when needed. For technical work without a direct requirement, use `Техническая задача: …` with a verifiable goal. Begin the result for a deferred or excluded criterion with `[отложено]` or `[исключено]`.

The validator searches for `REQUIREMENTS.md` beside the graph and then at the project root. It checks formal traceability using the template's tables and suggests migration for incompatible records. `--matrix` uses the same data and lists links, uncovered requirements, and technical tasks without writing files.

An example matrix would show `R-12` covered by `T-04` in `done` with test output in `JOURNAL.md#t-04`, `R-15` uncovered, and technical task `T-06` ready for a lint check. Use the criterion-to-node link to trace the result and an actual check to confirm it meets the requirement.

### Handle changed requirements

Update the affected criterion and date the change at its source or in an existing journal. Follow actual consumers and active graph links to check contracts and previous evidence. Reopen affected tasks as soon as their evidence ceases to apply.

### Reopen a node

1. Identify what changed. Compare the artifact, criterion, contract, and material verification conditions with the old evidence.
2. If the evidence no longer applies, move the node to `review` when its inputs are accepted and the artifact can be rechecked. Reassess readiness when it needs rework or a blocker must be cleared.
3. Follow blocking edges to consumers, including further levels. Until the input is accepted, a consumer stays in `waiting_dependencies` or becomes `blocked` for its own direct blocker. When the input is restored, reassess previous evidence. Retain acceptance of independent results.
4. Record the reason for reopening and the next check. Keep valid evidence for other nodes.

**Example node.** `T-12` · Warehouse export · `review` · Owner: export assignee · Dependency: `T-11`, with the contract agreed · Criterion `R-12`: the downloaded CSV preserves the three expected data rows · Artifact: `src/export.ts` at `a4b19cc` · Evidence: entry `T-12` in `JOURNAL.md`.
