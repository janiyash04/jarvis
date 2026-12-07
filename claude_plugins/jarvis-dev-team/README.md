# jarvis-dev-team

The four Claude Code helpers Jarvis loads for every coding job (`claude --plugin-dir`):

| Agent | Job |
|---|---|
| `planner` | Plans bigger changes before any code is written (read-only). |
| `tdd-guide` | The tester: writes or updates tests and runs them. |
| `code-reviewer` | Reviews the change and only reports issues it's sure about. |
| `security-reviewer` | Checks for leaked keys, injection, unsafe file/network use. |

Taken from [Everything Claude Code](https://github.com/affaan-m/everything-claude-code)
(MIT, commit d2ef268, see LICENSE-ECC). Changes: the planner runs on Sonnet instead of
Opus to save plan usage; the tester also knows `python -m pytest`.
Nothing else from that pack (hooks, MCP servers, install scripts) is used.
