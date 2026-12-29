# Security policy

## Supported versions

Fixes go into the latest minor release (1.1.x).

## Reporting a vulnerability

Use **Security → Report a vulnerability** on GitHub (private advisory), if enabled for this repository. If it is not, open an
issue asking for a private channel, without any technical detail. Please include the version, your distribution and the
smallest synthetic file that reproduces the problem. Never attach personal media.

This is a volunteer project: there is no response-time guarantee and no bug bounty.

## What the server enforces

Path allow and deny lists, output only inside OmniVision folders, no shell, process timeouts and cancellation, loopback-only
HTTP with a bearer token. Details and known limits, in Portuguese: [docs/SECURITY.md](docs/SECURITY.md).
There has been no independent security audit.
