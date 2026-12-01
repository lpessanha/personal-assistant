# Agent Guidelines

## Vertical Slice Workflow

This project is built in end-to-end vertical slices. For **every slice**:

1. **Automated Tests Required:** Every slice must be verified with automated tests (`pytest`) covering its backend logic, endpoints, and database state before being considered complete.
2. **Playwright UI Verification:** Whenever a slice includes UI changes, those UI flows and rendered states must be verified end-to-end using **Playwright** against the running server.
3. **Git Commit Per Slice:** Once a slice is completed and all tests (including Playwright checks for UI changes) pass, commit the slice's changes with a clear, descriptive commit message before moving on to the next slice.
