# Security Policy

## Supported Versions

Security fixes are applied to `main` and released in the next Stable Release and Nightly build.

| Version | Supported |
| :--- | :--- |
| Latest Stable (`v0.1.x`) | Yes |
| `nightly` (`main`) | Yes |

## Security Model Notes

LlamaPkg handles two sensitive areas:

1. **API Credentials:** CurseForge and Patreon API keys in `config.toml` are saved with owner-only permissions (`chmod 600` on POSIX) and masked in CLI diagnostics and logs.
2. **Untrusted Mod Archives & Symlinks:** Archive extraction rejects Zip Slip path traversal (`..` / absolute paths), and undeploy/remove operations verify symlink ownership or SHA-256 hashes before deleting files in `Mods/` or `Tray/`.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report vulnerabilities privately using **GitHub Security Advisories** (**Security → Advisories → Report a vulnerability** on https://github.com/toastloop/llamapkg/security). Include:

- Affected LlamaPkg version and operating system
- Steps to reproduce or proof-of-concept archive/config
- Impact assessment (e.g., path traversal, credential leak, arbitrary command execution)

We aim to acknowledge reports within 72 hours and coordinate a fix before public disclosure.
