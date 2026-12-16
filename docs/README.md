[Cubeon](../README.md) / Documentation

# Cubeon documentation

Installation and development guides, followed by the architecture and
protocol references. Choose a starting point below; the remaining sections
provide the implementation details.

## Getting started

- [User guide](user-guide.md): install, launch, update, and troubleshoot.
- [Development setup](development/setup.md): run the source and configure tools.
- [Contributing](development/development-workflow.md): make and verify changes.
- [Testing](development/testing.md): smoke checks, regression suites, and UI checks.
- [Instance migration](development/instance-storage-redesign.md): content isolation, recovery and folder layout.
- [Security reporting](../SECURITY.md): report a vulnerability privately.

## Architecture

- [Overview](architecture/overview.md): components, boundaries, and launch flow.
- [Launcher](architecture/launcher.md): modules and entry points.
- [Content storage](architecture/content-storage.md): shared storage and instance isolation.
- [Mod management](architecture/mod-management.md): installation and dependencies.
- [Friends](architecture/friends.md): service ownership and chat integration.
- [Networking](architecture/p2p.md): sessions, tunnels, and world sharing.
- [Data flow](architecture/data-flow.md) and [diagrams](architecture/diagrams-flows.md).

## Related repositories

Hosted services, the website, the in-game client, and Cubeon Bench live in
their own repositories under the [cubeon-dev](https://github.com/cubeon-dev)
organization. The launcher still talks to those services; protocol and
deployment documentation lives alongside the code that implements them.

## Builds and releases

- [Changelog](release/changelog.md)
- [Build guide](release/build.md)
- [Release checklist](release/release-checklist.md)
- [Windows smoke test](release/windows-smoke-test.md)

## Technical records

The [decision records](decisions/) and [performance reports](performance/)
document investigations and earlier design choices. They are historical
records, not a guarantee of current behavior or deployment status.

Other dated reports:

- [September 17 bug report](reports/2026-09-17-bug-report.md)
- [September 18 CI investigation](reports/2026-09-18-ci-investigation.md)

When behavior changes, update its guide and relevant protocol reference.
Keep dated investigations intact rather than rewriting their conclusions.

[Project README](../README.md) · [Contribution guide](../CONTRIBUTING.md) ·
[Tool reference](../tools/README.md)
