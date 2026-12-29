# Distribution & Store Channels Playbook

Every versioned tag (`vX.Y.Z`) runs [`.github/workflows/release.yml`](../.github/workflows/release.yml), which automatically:

1. Builds all Linux (`.deb`, `.rpm`, `.pkg.tar.zst`, `.AppImage`, `.flatpak`, `.snap`, `.tar.gz`), Windows (`.exe`, `.zip`), and macOS Universal (`.dmg`) artifacts.
2. Generates `SHA256SUMS.txt` and signs **cryptographic Sigstore build provenance attestations** (`actions/attest-build-provenance`) for every release artifact.
3. Generates SHA-256-verified **store manifests** (uploaded as the `store-manifests` workflow artifact):
   - `homebrew/Formula/llamapkg.rb`
   - `aur/llamapkg-bin/PKGBUILD` + `.SRCINFO`
   - `aur/llamapkg/PKGBUILD` + `.SRCINFO`
   - `flathub/io.github.toastloop.LlamaPkg.yml`

Below is the one-time setup for each external distribution channel.

---

## 1. PyPI (`pipx install llamapkg`) — Fully Automated via Trusted Publishing

1. On **pypi.org**, go to **Account Settings → Publishing → Add a new pending publisher**:
   - **PyPI Project Name:** `llamapkg`
   - **Owner:** `toastloop`
   - **Repository name:** `llamapkg`
   - **Workflow name:** `release.yml`
   - **Environment name:** `pypi`
2. In your GitHub repo **Settings → Environments**, create an environment named `pypi` (optional protection rules).
3. In **Settings → Secrets and variables → Actions → Variables**, add:
   - `ENABLE_PYPI_PUBLISH` = `true`

Every future `v*` tag will automatically build and publish to PyPI with zero stored API tokens!

---

## 2. Homebrew Tap (`brew install toastloop/tap/llamapkg`) — Fully Automated

1. Create a public GitHub repository named `toastloop/homebrew-tap` (with an initial `README.md`).
2. Create a fine-grained GitHub Personal Access Token scoped **only** to `toastloop/homebrew-tap` with **Contents: Read and write**, and save it as repository secret `HOMEBREW_TAP_TOKEN` in `toastloop/llamapkg`.
3. In **Settings → Secrets and variables → Actions → Variables**, add:
   - `ENABLE_HOMEBREW_TAP_PUBLISH` = `true`

Every future `v*` tag will automatically push the updated `Formula/llamapkg.rb` (with exact release URL + `sha256`) directly to `toastloop/homebrew-tap`!

---

## 3. Flathub (Steam Deck Discover & GNOME Software)

1. Fork [`flathub/flathub`](https://github.com/flathub/flathub) and create a branch from `new-pr`:
   ```bash
   git checkout -b io.github.toastloop.LlamaPkg origin/new-pr
   ```
2. Download the `store-manifests` artifact from your latest Release workflow run and copy `flathub/io.github.toastloop.LlamaPkg.yml` into the repo root (alongside a `flathub.json` if desired).
3. Validate locally (optional):
   ```bash
   flatpak run --command=flatpak-builder-lint org.flatpak.Builder manifest io.github.toastloop.LlamaPkg.yml
   ```
4. Open a Pull Request against `flathub/flathub` (`new-pr` branch). Once accepted, Flathub gives you a dedicated `flathub/io.github.toastloop.LlamaPkg` repo that updates automatically via PRs on new releases.

---

## 4. Arch User Repository (`llamapkg`)

> **AUR Naming Note:** Because LlamaPkg is a pure-Python (`arch=('any')`) application that builds a wheel in <1 second, AUR guidelines require submitting **`llamapkg`** (built from source via `python-build` + `python-installer`), rather than a redundant `-bin` package.

1. Register an account on [aur.archlinux.org](https://aur.archlinux.org/) and add your SSH public key.
2. Clone the empty AUR package repo:
   ```bash
   git clone ssh://aur@aur.archlinux.org/llamapkg.git
   cd llamapkg
   ```
3. Copy `aur/llamapkg/PKGBUILD` and `aur/llamapkg/.SRCINFO` from the release's `store-manifests` artifact into that directory, commit, and `git push`.

---

## 5. GitHub Wiki Auto-Sync

`.github/workflows/pages.yml` automatically syncs all `docs/content/*.md` guides (plus `Home.md` and `_Sidebar.md`) to your repository Wiki on every `main` docs push. If the Wiki has never been created yet, create one placeholder page in the GitHub **Wiki** tab once, then trigger the **Deploy Documentation** workflow (or push any docs edit).

---

## 6. Build Verification & Optional Code Signing

- **Free (Active Now):** Every GitHub Release attaches `SHA256SUMS.txt` and **Sigstore build provenance attestations**, verifiable with:
  ```bash
  gh attestation verify llamapkg-*.tar.gz --repo toastloop/llamapkg
  ```
- **Optional Paid Certificates (Later):** If user adoption grows, Windows Authenticode signing (`signtool` / Azure Trusted Signing) and Apple Developer ID notarization (`codesign` + `notarytool`) can be added to `.github/workflows/build-release-packages.yml` via GitHub Secrets.
