# Security Policy

## Status

Velox is an early-stage experimental framework. It has not undergone an
independent security audit. Do not rely on it for production workloads without
your own review.

## Reporting a vulnerability

If you discover a security issue, please report it privately rather than
opening a public issue. Use GitHub's private vulnerability reporting
("Report a vulnerability" under the Security tab) so it can be triaged before
disclosure.

Please include reproduction steps and the affected version. We aim to
acknowledge reports within a few days.

## Hardening notes for users

- A request body size limit is enforced by default (`max_body_size`, 2 MB).
  Tune it to your needs, or set `None` to disable (not recommended on public
  endpoints).
- A small dependency tree reduces supply-chain surface but is not a guarantee.
  Pin versions, enable Dependabot, and run `pip-audit` in CI.
- Velox ships no authentication. Build it with the dependency-injection system.
- Run behind a hardened ASGI server (uvicorn/hypercorn) and a reverse proxy
  that enforces TLS, timeouts, and connection limits.
