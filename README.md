# Saga — Instruction-Based Agent Orchestration Skill

> [!CAUTION]
> **Invoke `$saga` in a separate target project that you want Saga to coordinate.**
>
> When enrolling a project, Saga shows the exact proposed diff for the root `AGENTS.md`. It **creates or updates the file only after you explicitly approve that diff** and it has write permission. It preserves existing instructions.

Saga gives Codex an orchestration workflow for project development. The orchestrator clarifies the goal, plans the work, assigns independent tasks, and uses artifacts and check results to decide what is ready to accept.

Saga uses Codex's built-in capabilities. Invoke it with `$saga` or set a project rule for ongoing use. Codex can also select Saga when a request calls for coordinating or resuming multi-stage work. [Download the stable release](https://github.com/bavovab/saga/releases/tag/v0.5.0)

The skill instructions are in English. Use whichever language suits your conversation with the agent. The templates retain the literal v1 labels and markers that the graph validator expects.

Use light mode for a local change with a clear outcome and a straightforward check. Full mode covers dependencies, useful parallel work, material contract decisions, and recovery of missing context. Saga opens the references relevant to the work at hand.

## How Saga coordinates work

1. **Clarify the goal and acceptance criteria.** On a new project, start by researching the problem and clarifying the user's goal. On an existing project, review the active requirements, code, and tests. A complete specification is enough to begin. While a material decision is pending, continue independent tasks with ready inputs.
2. **Plan tasks and dependencies.** A plan is sufficient for a manageable chain. Use a graph when it helps track the readiness of dependent branches, hand off work, or recover state. When a contract changes or evidence stops applying, reassess the affected tasks.
3. **Execute and delegate.** Give subagents bounded assignments with an expected outcome and any relevant skills. Run independent tasks in parallel when the tools are available. The orchestrator owns integration.
4. **Verify and accept.** Base acceptance on observed evidence for the relevant snapshot. Check affected or uncovered criteria. When independent review is required, resolve its blocking findings before closing the task.

## How Saga preserves context

Use `AGENTS.md` for persistent project instructions. Keep requirements, architecture, tasks, decisions, and journal entries in project documentation.

Saga uses existing sources and adds files under `.saga/` as needed. When information is spread across several sources, `.saga/INDEX.md` links to the relevant documents and describes their purpose. Small projects can omit the index. On resumption, the orchestrator reads the relevant records and checks them against the working copy, artifacts, and verification results.

## Graph validation

With Python 3.9 or later, the bundled validator checks states, dependencies, ownership, local evidence links, and links to acceptance criteria.

~~~text
python3 "<Saga directory>/scripts/check_graph.py" ".saga/GRAPH.md"
python3 "<Saga directory>/scripts/check_graph.py" ".saga/GRAPH.md" --strict --matrix
~~~

With `--strict`, warnings also produce exit code 1. `--matrix` shows requirements linked to task nodes and evidence, uncovered requirements, and technical tasks. The orchestrator checks whether the evidence applies to the result. The guide covers compatibility with older graphs and migration from `planned`. [Graph validation and migration](saga/references/planning-and-graph.md#validate-the-graph)

## Example prompt

If Saga is available in Codex, give it the expected outcome and the constraints that matter.

> Use $saga to add a CSV export for orders. Preserve the existing API. To verify the change, check that Cyrillic text and commas inside fields survive the export. Ask me before changing the data format.

## Repository guide

| File | Contents |
| --- | --- |
| [SKILL.md](saga/SKILL.md) | Entry point, Quick Start, workflow, and definition of done. |
| [Project state](saga/references/project-state.md) | Write scope, project memory, and recovery. |
| [Planning and task graph](saga/references/planning-and-graph.md) | Research, requirements, architecture, and task states. |
| [Delegation and integration](saga/references/delegation.md) | Assignments, evidence checks, integration, and reporting. |
| [Project enrollment](saga/references/project-enrollment.md) | The `AGENTS.md` diff, approval, and rereading procedure. |
| [Templates](saga/assets) | Markdown starting points for project records. |
| [Graph validator](saga/scripts/check_graph.py) | Checks for dependencies, states, and local links. |
| [Verification scenarios](tests/scenarios.md) | Test prompts and expected behavior. |
| [v0.4 protocol](tests/v0.4-protocol.md) | Test conditions, criteria, and budget. |
| [v0.4 results](tests/v0.4-results.md) | Component checks, observations, and release candidate status. |
| [v0.4 stabilization](tests/v0.4-stabilization-results.md) | M3 confirmation, the M5 test series, and the warehouse comparison. |
| [Final v0.4 stabilization](tests/v0.4-final-results.md) | Protected files, regression checks, and comparison conditions. |
| [v0.5 study plan](tests/v0.5-plan.md) | Trace observations and criteria for measuring overhead. |
| [v0.5 study results](tests/v0.5-results.md) | External acceptance checks, costs for three profiles, and the candidate selection rationale. |
| [v0.5 editorial review](tests/v0.5-rc.3-editorial.md) | English revision, equivalence checks, and instruction size. |
| [Earlier trials](tests/demo.md) | Results from previous versions in isolated Codex sessions. |

## License

[Apache-2.0](LICENSE).
