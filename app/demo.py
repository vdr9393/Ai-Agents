"""The company's first job: build an animated office for itself."""

OFFICE_GOAL_TITLE = "Build our animated virtual office"
OFFICE_GOAL_DESCRIPTION = """\
Build a browser-based, animated 2D office for our AI company. It is our own HQ and will later
become the live view of the company dashboard.

Must have:
- A single static web app (index.html + CSS + JS, no build step, no external CDNs) that opens
  directly in a browser.
- An office floor plan with desks for each role: CEO, CTO, PM, Engineer, QA, plus a meeting
  room and a "deploy" door that only opens after human approval.
- Each agent is an animated character at its desk (idle animation: typing, bobbing, blinking).
- Agents walk between desks to show hand-offs (CEO -> Engineer -> QA -> CEO), driven by a
  small, clearly separated simulation module that reads a list of events in the same shape as
  our task-board events: {actor, kind, message}. Ship a sample events.json so it runs offline.
- A speech bubble or side panel showing the latest event message for each agent.
- Pleasant, original visual style (flat/isometric-ish is fine) drawn with CSS/canvas/SVG only.
- Works at 1280x720 and scales down reasonably.
"""
