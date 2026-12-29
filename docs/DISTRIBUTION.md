# Distribution

Checked on 2026-12-29 against each service's own pages. Nothing was signed up for, submitted or sent.
Server profile: local STDIO, Python 3.13+, Linux only, MIT, not on PyPI (`pypi.org/pypi/omnivision-mcp/json` returned 404).

## Do first

1. Add this line to `README.md` before building the release (the README becomes the PyPI description):
   `<!-- mcp-name: io.github.JohnHunter3/omnivision-mcp -->`
2. Add a script named `omnivision-mcp = "omnivision.cli:main"` under `[project.scripts]`. Today the only command is
   `omnivision`, so `uvx omnivision-mcp serve`, the usual launch for this `server.json`, would not find an executable
   ([uv docs](https://docs.astral.sh/uv/guides/tools/): differing names need `--from`).
3. Publish to PyPI, then to the MCP Registry, then Glama, then Awesome MCP Servers.

## PyPI (trusted publishing)

- Active. Accepts this package. No fee stated on the pages read.
- Needs a PyPI account. Account 2FA requirement: not confirmed here.
- For a new project, add a "pending publisher" (project name, GitHub owner, repository, workflow file, optional
  environment). It does not reserve the name until the first upload.
- Workflow: job permission `id-token: write`, step `pypa/gh-action-pypi-publish@release/v1`, environment such as `pypi`
  (optional, strongly recommended). No API token or GitHub App.
- Links: [new project](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/),
  [publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/)

## Official MCP Registry

- Active, **in preview** (breaking changes or data resets possible). Accepts PyPI + stdio. Stores metadata only.
- Requires the public PyPI package and the `mcp-name:` marker above in its README. File: [`../server.json`](../server.json),
  schema `2025-12-11`; description limit 100 characters.
- Procedure: install `mcp-publisher` ([releases](https://github.com/modelcontextprotocol/registry/releases)), then
  `mcp-publisher validate`, `mcp-publisher login github` (device code), `mcp-publisher publish`.
  In CI: `mcp-publisher login github-oidc` with `id-token: write`.
- Permissions: no repository scopes. Organization namespaces need `read:org`; a personal namespace does not.
- Cost: no fee mentioned. The namespace must match the GitHub login, `io.github.JohnHunter3/`.
- Links: [quickstart](https://modelcontextprotocol.io/registry/quickstart),
  [package types](https://modelcontextprotocol.io/registry/package-types),
  [authentication](https://modelcontextprotocol.io/registry/authentication)

## Glama

- Active. Accepts GitHub-hosted servers that run from source. No listing for this repository was found at
  `glama.ai/mcp/servers/JohnHunter3/OmniVision-MCP` (404).
- Procedure: [glama.ai/mcp/servers](https://glama.ai/mcp/servers), "Add Server", repository URL, name, short description;
  then claim the listing. Automated license, security and health checks follow.
- A recognized license is required for deployment. Release checks start the server and query its tools; the build
  spec or Dockerfile is edited in Glama's admin page. Linux-only is not mentioned as a problem.
- `glama.json` in the root names maintainers (the FAQ says to add it for organization repositories; the score
  criteria also list it). Not created here.
- Cost and sign-in OAuth scopes: not confirmed. Link: [FAQ](https://glama.ai/mcp/faq)

## Awesome MCP Servers (punkpeye)

- Active (last push 2026-12-23). Accepts installable servers with a public GitHub repository.
- Requires a Glama listing that passes checks and its score badge in the entry. A Glama backlink or badge in this
  project's `README.md` is also requested.
- Procedure: fork, add one line under "Multimedia Process" in alphabetical order, open a pull request. Mark it with the
  legend emojis for Python, local service and Linux. Free. Uses your normal GitHub account.
- Badge: `[![JohnHunter3/OmniVision-MCP MCP server](https://glama.ai/mcp/servers/JohnHunter3/OmniVision-MCP/badges/score.svg)](https://glama.ai/mcp/servers/JohnHunter3/OmniVision-MCP)`
- Link: [CONTRIBUTING.md](https://github.com/punkpeye/awesome-mcp-servers/blob/main/CONTRIBUTING.md)

## M8ven

- Active. **Already listed** and "Verified Publisher", grade C ([listing](https://m8ven.ai/mcp/johnhunter3/omnivision-mcp)).
- Nothing to submit. Claim by email; verify by the README badge (present). Optional "Live Monitored" installs the
  [M8ven Verify GitHub App](https://m8ven.ai/connect/data-handling), read-only: contents, metadata, Dependabot
  alerts, email addresses. Choose "Only select repositories".
- Cost: checks are free; a free publisher account watches three servers; larger monitoring and API access are paid.
- Links: [publishers](https://m8ven.ai/publishers), [pricing](https://m8ven.ai/pricing)

## PulseMCP

- Active. The [submit page](https://www.pulsemcp.com/submit) takes only an AI catalog URL, usually
  `https://<your-domain>/.well-known/ai-catalog.json`. No account needed.
- Needs hosting for that file. Whether GitHub Pages works, whether a catalog accepts a PyPI/stdio entry, the cost, and
  whether PulseMCP imports from the official registry: not confirmed.

## MCP.so

- Active. Accepts MCP servers by public GitHub URL; it reads the install config from the README.
- [Submit page](https://mcp.so/submit) shows only one-time paid plans: Standard USD 69, Launch Boost USD 99.
  A free route: not confirmed. Sign-in scopes: not confirmed. Recommendation: skip unless paying is wanted.

## Smithery

- **Not a submission target now.** The [site](https://smithery.ai) says it is now part of Arcade. Its notice says
  connection services, the API, accounts, API keys and the CLI shut down on October 31, 2026, and that it remains a
  public directory with "a curated set of verified servers".
- Former publish documentation URLs return 404. A current way to submit a local server: not confirmed.
