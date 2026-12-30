# Security policy

## Supported versions

Fixes go into the latest published release. 5.0.0rc2 is a release candidate, not a supported release.

## Reporting a vulnerability

Use **Security → Report a vulnerability** on GitHub (private advisory), if enabled for this repository. If it is not, open an
issue asking for a private channel, without any technical detail. Please include the version, your distribution and the
smallest synthetic file that reproduces the problem. Never attach personal media.

This is a volunteer project: there is no response-time guarantee and no bug bounty.

## Accepted advisories

| Advisory | Package | Why accepted | Owner | Review by |
|---|---|---|---|---|
| GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) | Pillow 13.0.0 | No fixed release on 2026-12-29. A crafted image can crash `ImageMath` divide or modulo, which OmniVision does not call | @JohnHunter3 | 2027-01-29 |

The dependency audit ignores only this ID. The audit is therefore **not** clean without reservation.

## What the server enforces

Path allow and deny lists, output only inside OmniVision folders, no shell, process timeouts and cancellation, loopback-only
HTTP with a bearer token. Local extensions are **not sandboxed**: once enabled, they run as your user with access to your
disk and network. Details and known limits, in Portuguese: [docs/SECURITY.md](docs/SECURITY.md).
There has been no independent security audit.
