# Project enrollment

Offer a persistent rule when the user asks to enroll the project or explicitly plans to use Saga in later sessions. Follow any rule already in effect.

1. Locate and read the root `AGENTS.md` if it exists. Identify the instruction file that governs the project. Preserve the user's text and the precedence of `AGENTS.override.md` and more specific instructions.
2. Show the exact diff and file path. For a new file, show the full text as an addition. Wait for explicit approval of that change. Continue authorized work in the meantime.
3. Check write permission and compare the current file with the version shown in the diff. If the source changed and a different diff is needed, show it and obtain approval again.
4. Apply the approved change. Reread the file in the current session and follow compatible instructions. When enrolling again, update the existing section.

If a new `AGENTS.md` replaces a fallback file in the instruction-loading chain, include a direction to read and follow the previous rules in the proposed diff. If the root `AGENTS.override.md` will hide `AGENTS.md` in later sessions, say so when presenting the diff.

Use the persistent section for skill use and documentation upkeep. Store tasks, architecture, and project state in project records.

## Example section

```markdown
## Saga

- Use Saga for project development when the skill is available in Codex. If Saga is unavailable, follow the active project instructions. An assignee with a bounded task works within the assigned role.
- On resumption, start project-memory recovery with `.saga/INDEX.md` if it exists. Check the relevant records against the working copy and verification results.
- Update affected project documentation at acceptance.
```
