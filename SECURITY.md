# Security policy

MCP-PEL is pre-release software under active development. It has not been independently reviewed.
Do not use it with real confidential data.

## Reporting a vulnerability

Please do not open a public issue for a security problem. A private reporting channel will be
published here before the first public release. Until then the repository is private and reports
go directly to the project owner.

## What counts as a vulnerability here

Anything that lets a caller do or learn something the policy did not permit, including:

- running or discovering a capability without authorization;
- obtaining private records, intermediate values, prompts, embeddings or artifacts through any
  channel — results, errors, progress messages, logs, metadata or timing of a kind we claim to
  control;
- supplying identity, role, purpose or destination and having the server believe it;
- reaching a backend service, the filesystem, a shell or the container runtime;
- resetting or bypassing the cumulative disclosure ledger;
- forging, replaying or altering a receipt or audit record without detection.

## Handling secrets in this repository

No tokens, keys, certificates, passwords, real datasets or model weights are committed.
`.gitignore`, a repository test and `make secrets-scan` enforce this. If a secret is committed by
mistake, treat it as compromised: rotate it first, then remove it.

## Known limits

See [THREAT_MODEL.md](THREAT_MODEL.md). Signed receipts attest recorded decisions and digests; they
do not prove that nothing leaked.
