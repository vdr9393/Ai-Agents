# Dashboard

React + TypeScript (Vite). Tabs:

- **Company:** the animated office driven by live task-board events, the goal and its task board
  (To do → Engineer → CTO review → QA → CEO → Done), token budgets per agent (click a number to
  change it), the activity feed, a form to start a goal, and **deploy approvals** with Approve /
  Reject buttons.
- **Assistant:** chat with your personal assistant.

The approval token (`APPROVAL_TOKEN` on the server) goes in **Settings**; it is stored only in
your browser and is needed for approvals, budget edits and the assistant.

```bash
npm install
npm run dev      # http://localhost:5173/dashboard/ (proxies the API on :8000; API_URL to change)
npm run build    # dist/, which FastAPI serves at http://localhost:8000/dashboard/
```

To watch the office move without spending tokens, run the API with
`LLM_PROVIDER=mock MOCK_STEP_DELAY=1.5`.
