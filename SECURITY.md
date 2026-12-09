# Security Policy

## Supported Versions

Security fixes are released on the latest minor version of The Harness and Ghost Bot (`main` / latest GitHub Release).

| Version | Supported |
| --- | --- |
| Latest release (`0.x`) | Yes |
| Older releases | No |

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues, discussions, or pull requests.**

Instead, report them privately using GitHub Private Vulnerability Reporting:

- **Preferred channel**: [Report a vulnerability privately on GitHub](https://github.com/EvolvingLMMs-Lab/the-harness/security/advisories/new)

Please include:

- Affected component (`core`, `packages/agent`, `packages/app`, installer/updater, or a specific package) and version
- Minimal reproduction steps or proof of concept
- Potential security impact (for example: L4 boundary bypass, unauthorized write/send/publish/delete, indirect prompt injection reaching privileged actions, cross-environment secret leak, or updater signature bypass)
- Any suggested mitigation if known

## Response Process

- **Acknowledgment**: We aim to acknowledge receipt within **3 business days**.
- **Triage & fix**: Confirmed vulnerabilities are investigated privately, assigned a fix plan, and released with a security advisory once verified.
- **Disclosure**: Please allow maintainers reasonable time to patch and publish a release before public disclosure. Credit will be given to reporters unless anonymity is requested.

## Scope

Security-sensitive areas include:

- L4 safety, capability, approval, and scope enforcement (`packages/agent`, `src/harness`)
- Untrusted input isolation and cross-environment secret separation
- Desktop app HTTP/WebSocket host boundaries and Tauri updater signature verification
- Package installation, checksum validation, and worker process isolation
