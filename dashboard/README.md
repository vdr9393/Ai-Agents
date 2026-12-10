# Dashboard (next pass)

React app that reads the API: task board (`GET /tasks`), live feed (`GET /goals/{id}/events?after_id=`),
budgets (`GET /goals/{id}/agents`), and the deploy approval queue (`GET /deploys?status=pending`,
`POST /deploys/{id}/approve|reject`). The animated office the company builds for itself is meant to
be embedded here, fed by the same events.
