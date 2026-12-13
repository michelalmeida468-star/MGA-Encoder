# Code signing policy

## Windows — SignPath Foundation application pending

The project is preparing to apply to the SignPath Foundation open-source code-signing program. **The application has not yet been submitted or approved.** Until approval and integration are complete, Windows installers and application binaries remain unsigned and Windows SmartScreen may display an unknown-publisher warning.

Planned attribution, to be used only after approval:

> Free code signing provided by SignPath.io, certificate by SignPath Foundation

Program information and application: https://signpath.org/apply

## What is intended to be signed

Only release artifacts built from this public repository by its GitHub Actions workflows will be submitted for signing, subject to the Foundation's approval and artifact policy. Third-party binaries will not be represented as MGA Encoder's own builds and will not be signed with the project's certificate.

The MGA Processador plugin is maintained in its own public repository and is distributed under AGPL-3.0-only: https://github.com/michelalmeida468-star/MGA-Processador. Its eligibility and signing must be assessed separately.

## Build provenance and approvals

- Source repository: https://github.com/michelalmeida468-star/MGA-Encoder
- Release downloads: https://github.com/michelalmeida468-star/MGA-Encoder/releases
- Build system: public GitHub Actions workflows in `.github/workflows/`.
- Authors and committers: GitHub account [michelalmeida468-star](https://github.com/michelalmeida468-star).
- Reviewers: the maintainer reviews and approves external pull requests before merging.
- Signing approver: the repository maintainer, who must manually approve each release-signing request if the project is accepted.
- Multi-factor authentication is required for all accounts used to access the repository and, if approved, SignPath.

Only artifacts built from reviewed source revisions in this repository will be submitted. Signing requests will not be automated to bypass the Foundation's required manual release approval.

## Privacy

This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it. MGA Encoder sends audio, metadata and notifications only to destinations explicitly configured by its operator. See the privacy description in [README.md](README.md) and [LEIA-ME.txt](LEIA-ME.txt).

## Reporting

Report suspected malicious or incorrectly signed MGA Encoder releases through the repository's GitHub Issues: https://github.com/michelalmeida468-star/MGA-Encoder/issues.
