# Security Policy

WorkspaceBridge can read files, modify source code, and execute processes. Treat it as privileged development infrastructure.

## Supported versions

Security fixes are provided for the latest released minor version.

## Deployment guidance

- Bind the local MCP server to `127.0.0.1` unless a reviewed network design requires otherwise.
- Use Secure MCP Tunnel or another authenticated private connection instead of exposing the MCP port publicly.
- Configure the narrowest possible workspace roots.
- Keep snapshots, recoverable deletion, audit logging, and process timeouts enabled.
- Do not place credentials or private keys inside readable workspace roots.
- Review changes before enabling a custom MCP app for other users.

## Reporting

Do not open a public issue containing secrets, credentials, private file contents, or exploitable deployment details. Contact the repository maintainer privately when a security reporting channel is available.
