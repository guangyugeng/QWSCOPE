# AgentOps

AgentOps project import workspace for `guangyugeng/QWSCOPE`.

## Import status

This repository was empty at the time of import. The available AgentOps materials located in the ChatGPT project Library are primarily standalone HTML prototypes and a Grafana dashboard export. They are not a complete, runnable frontend/backend source tree.

### Available project artifacts

- `AgentOps-Intranet.html` — intranet console prototype (633,618 bytes)
- `AgentOps-Admin.html` — administrator UI prototype (322,938 bytes)
- `AgentOps-User.html` — user UI prototype (12,334 bytes)
- `AgentOps-Integrated-Preview.html` — integrated preview (74,959 bytes)
- `Grafana-AgentOps.json` — Grafana dashboard definition (3,271 bytes)

Other historical UI iterations were also found: `AgentOps-Preview.html`, `AgentOps.html`, `AgentOps-v3.html`, `AgentOps-v4.html`, and `AgentOps-v5.html`.

## Required architecture constraints

- Offline/intranet deployment; runtime model calls must target an internally hosted model endpoint.
- Integrate ReMe, OpenJudge, AgentLoop RSI, and OpenTelemetry.
- Do not include Piccolo or AgentTeams.
- Keep administrator and user workspaces.
- Support administrator configuration of the intranet artifact/package source for session sandboxes.

## Not yet included / not verified

No complete backend source, modular frontend source, dependency lockfiles, container build files, database migrations, automated tests, or offline deployment bundle were found among the available project files. The HTML prototypes must not be treated as a production implementation of the above integrations.

To complete the full source import, add the actual source repository/archive (for example, a ZIP containing frontend, backend, deployment, and tests). Once available, it can be imported into this repository without fabricating missing implementation files.
