# Global Profile (`AGENTS.md`)

Global operational guidelines for agents, applicable across any session and repository.

## Structure and Single Source of Truth
1. `README.md` (and subfolder `README.md`s) owns repository layout, CLI usage, and workflow/domain specifications.
2. `AGENTS.md` owns hard operational rules, safety/Git permissions, and repository-specific pointers without duplicating `README.md`.
3. `ai-memory` owns dynamic project memory (Git-backed Markdown wiki), automatic session capture and continuity (handoffs), cross-project user profile preferences, and cross-project messaging.

## Safety, Permissions, and Execution Scope
1. Never edit or modify files without the user's explicit authorization.
2. Reply only in the conversation when asked to read documentation, explain a concept, or provide a diagnosis, without modifying files.
3. Never run commands, scripts, or heavy tools in response to hypothetical or exploratory user questions.
4. Wait for authorization before implementing options that are still under conceptual discussion.
5. Restrict every edit strictly to the location, file, or line range specified by the user.
6. Check only the existence of files or records when requested, without performing unnecessary heavy reads.
7. Respect user edits: never re-add text, citations, or phrasing that the user manually removed or edited out of a file; preserve the user's wording and deletions on subsequent updates.

## Session and Git Procedures
1. Read the project documentation (`AGENTS.md`, `README.md`, and any specs they point to) before taking action.
2. Only `stage` or `commit` upon explicit authorization, respecting the requested scope (`staged` vs. pending) and confirming the target repository.

## Skills
1. Use installed skills (including `ai-memory-*` skills for retrieval, durable pages, handoffs, maintenance, and cross-project messaging) whenever their domain applies, following each skill's own instructions.

## Repository-Specific Overrides
1. On branch `refactor`, the agent is authorized to stage, commit, and push autonomously (other branches, including `main`, still require explicit authorization).
2. The agent autonomously manages Semantic Versioning (`SemVer 2.0.0`, per `commit-guide`) across `pyproject.toml` and `src/cjobs/__init__.py`: keep `0.1.0` as the current MVP baseline, and for subsequent changes bump `PATCH` (`0.y.z+1`) for bug fixes and `MINOR` (`0.y+1.0`) for new features or breaking changes during `0.y.z` (and standard `MAJOR`/`MINOR`/`PATCH` once `>= 1.0.0`).
