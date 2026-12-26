# Agent Skills for Hertzforge

A playbook for an AI agent that works a Hertzforge station through its agent seat, in the
[Agent Skills](https://agentskills.io/specification) format. Each folder is one skill: a
`SKILL.md` and the reference files it points to.

| Skill | Use it to |
|---|---|
| `hertzforge-station-agent` | connect, wait for a person to hand over the seat, work within its level, read refusals and back off, stop or abort |
| `hertzforge-approved-run` | configure a test, ask a person to approve it, start it, decide at the review hold and read how it ended |
| `hertzforge-series` | run a series from a sequence file, with its person, confirm and instrument steps |
| `hertzforge-run-analysis` | judge a finished run with a recipe and report the verdict with its evidence |
| `hertzforge-specify` | derive a test specification from measured data, stage by stage, and hand it to a person to approve and issue |

The MCP adapter (`hertzforge client mcp`) serves these skills to an agent host that speaks the
MCP skills extension, read-only, with each file's size and SHA-256 digest. A host without the
extension can install them as plain skills: copy the folders into the host's skills folder.

The files under each skill's `references/` that begin with a "Generated" line are written from
the protocol description by `tools/make_skills.py`, and a test fails when they are stale. Edit
the generator, not those files.
