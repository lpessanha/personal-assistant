---
name: plan-and-implement
description: >-
  Use this skill when the user asks to plan and implement a coding feature, enhancement, or non-trivial change.
  
---

# Plan, Implement, and Verify Coding Features

Follow this three-phase workflow whenever designing and building a new feature. Do not skip Phase 1 or start writing code before the user approves the plan.

---

## Phase 1: Plan

### 1.1 Fact-Finding vs. Questions

- **Discover technical facts from the codebase**: Read existing code, schemas, tests, and configuration directly to learn how the system works. Never ask the user about technical details you can verify in the repository.
- **Ask the user only about product decisions**: Limit questions to scope, expected behavior, and product trade-offs.

### 1.2 Draft and Save the Plan

Save the plan to `.spec/<feature-name>/spec.md` (using a short, lowercase, hyphenated `<feature-name>`), and present it to the user with the following sections. **Defer code details**: leave folder paths, file names, class names, and method names out of the plan — those belong in Phase 2.

1. **Problem Statement**
   - State what hurts today, who pays the cost, and how much it costs.
   - Keep the solution out of this sentence.

2. **Vertical Slices**
   - Break the feature into ordered vertical slices.
   - Each slice must be a standalone, demonstrable outcome.
   - Slice 1 must be the minimum required for the feature to make sense.

3. **Acceptance Criteria (EARS)**
   - Write each criterion as a single EARS sentence describing one behavior with concrete, verifiable values (status code, field name, or numeric limit).
   - Use the standard EARS patterns:
     - Ubiquitous: `The <system> SHALL <response>.`
     - Event-driven: `WHEN <trigger>, the <system> SHALL <response>.`
     - State-driven: `WHILE <state>, the <system> SHALL <response>.`
     - Optional: `WHERE <feature>, the <system> SHALL <response>.`
     - Conditional / Unwanted: `IF <condition>, THEN the <system> SHALL <response>.`
   - Write failure modes and edge cases as explicit EARS criteria, never as footnotes.

4. **Technical Decisions**
   - Record only decisions that are expensive to reverse.
   - Format as one line each: `<literal approach chosen> — rejected <alternative> because <reason>`.

5. **Data & Contracts** *(when applicable)*
   - Include table/schema design (entities, columns, types, constraints, relationships).
   - Include API contracts (endpoints, request/response shapes, status codes, error formats).

6. **Out of Scope**
   - List everything intentionally left out, along with the reason.

### 1.3 Approval Gate

- Stop after saving `.spec/<feature-name>/spec.md` and presenting the plan, and ask the user to confirm it.
- Do **not** create task checklists, write migrations, or begin implementation until the user explicitly approves the plan.

---

## Phase 2: Implement

Begin Phase 2 only after the user confirms the plan. This phase has two sub-phases: extracting checks into `.spec/<feature-name>/implement.md`, and executing them.

### 2.1 Checks (in `.spec/<feature-name>/implement.md`)

- Copy from the approved plan; never invent new requirements.
- Format each check as an observable assertion with a concrete value, paired with the specific test ("proof") that decides it:
  `- [ ] <observable assertion with concrete value> | Proof: <specific test>`
- The proof must be a specific test the project already knows how to run. Running the full test suite does not count.
- If a check lacks a concrete value or a nameable proof, ask the user. Never guess.
- Every route, status, and hard-to-reverse decision from the plan must appear in a check.
- Finalize `implement.md` before writing the first line of code.

### 2.2 Execute Implementation

- Derive each test directly from its check, using the exact concrete value named in the check.
- Write the test with the check's value and the minimum code needed for that proof to pass. Only the post-edit test run counts as proof: if it stays red, stop that piece and report. Never weaken a test to make it pass.
- Do not touch anything that is not covered by a check.
- Make one coherent local commit per piece, marking the corresponding check(s) as done (`- [x]`) in `implement.md` in that same commit.
- An approved plan authorizes editing files and committing locally. Pushing and deploying require their own explicit "yes".

---

## Phase 3: Verify

- Immediately after feature implementation finishes, launch a **new verifier subagent** in the same turn without asking the user.
- Whoever implemented must not verify. The verifier starts fresh with no prior conversation history.
- Pass the verifier exactly three inputs:
  1. The approved plan (`.spec/<feature-name>/spec.md`)
  2. The checks (`.spec/<feature-name>/implement.md`)
  3. The diff of the entire feature

### Verifier Rules

- Read-only on code and tests: never edit or fix any implementation or test file.
- Re-run every proof fresh. "It already passed earlier" does not count.
- For each check, verify that the test assertion uses the exact concrete value named in the check and cite `file:line`. Without that `file:line` citation, the check is not proven (mark as `FAIL`).
- Write the per-check verdict (`PASS` or `FAIL`, with `file:line` citations and proof results) to `.spec/<feature-name>/result.md`.

### Failure Loop (Max 3 Attempts)

- If any check fails, return the failures from `result.md` to the implementing agent to fix — the verifier never implements fixes.
- After fixes, run a fresh verification cycle. Repeat at most **3 times**; if checks still fail after 3 attempts, stop and report the blockers to the user.
