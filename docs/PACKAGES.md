# Packages — PyPI, npm, and GitHub Packages

How OpenSarix will be distributed through package registries, what is
already prepared, and the exact steps a maintainer follows to publish.
Nothing in this document publishes anything by itself: every publish is a
manual, maintainer-approved action (see "Safety rules" at the end).

Status snapshot: 26 December 2026. Product name: **Sarix**.
Open-source brand / distribution name: **OpenSarix**.

## Current status

| Registry | Package name | Prepared | Published |
| --- | --- | --- | --- |
| PyPI | `opensarix` | `pyproject.toml` complete (version `0.1.0`, Apache-2.0, zero runtime dependencies, `sarix` console script) | No |
| npm | `opensarix` | `packages/typescript/` in the repository (version `0.1.0`, Apache-2.0, zero npm dependencies, `node --test` test script) | No |
| GitHub Packages | `@hexray1/opensarix` (scoped mirror only, see below) | Route documented here | No |

Until the first release is published, installation is from this
repository (see the README). In particular:

> **Do not `pip install sarix`** — that PyPI name belongs to an unrelated
> project. The official Python distribution name is `opensarix`.

A name check on 26 December 2026 suggested `opensarix` was still free on
PyPI and npm. That is not a reservation and not a trademark clearance:
re-check availability immediately before the first publish, and complete
the project's trademark review before announcing the names publicly.

## Names and versions

- One version everywhere. The Python version lives in `pyproject.toml`
  (`project.version`) and `sarix/__init__.py` (`__version__`); the npm
  version will live in `packages/typescript/package.json`. All three must
  agree before a release.
- Releases are tagged `vX.Y.Z` (for example `v0.1.0`). The publish
  workflow refuses to run if the tag does not match the versions in the
  tree it checks out.
- Registry versions are immutable. A broken release is never overwritten
  or re-uploaded under the same number; fix forward with a new patch
  version (and yank/deprecate the broken one, see "If a release is bad").
- The desktop shell (`desktop/`, package name `sarix-desktop`) is
  `"private": true` and is never published to npm.

## What is ready, and what needs maintainer approval

Ready now:

- `pyproject.toml` packaging metadata for PyPI (name, description,
  keywords, classifiers, project URLs, console entry point).
- `MANIFEST.in` so the source distribution is a complete, buildable
  source tree; the wheel contains only the `sarix` package.
- `packages/typescript/` — the TypeScript SDK + CLI package
  (`opensarix`, version `0.1.0`, zero npm dependencies).
- `.github/workflows/publish.yml` — a manual-only publish workflow for
  PyPI (trusted publishing), TestPyPI rehearsal, and npm. It has no
  push, tag, release, or schedule trigger.

Needs a maintainer decision/action before any publish:

1. Trademark/name review sign-off for the public `opensarix` names.
2. Creating the PyPI and npm accounts (with two-factor authentication)
   and registering the trusted publishers described below.
3. Creating the GitHub environments `pypi`, `testpypi`, and `npm` with
   required-reviewer protection (see "One-time GitHub setup").
4. The npm pre-publish checks listed under "npm — `opensarix`"
   (LICENSE file inside `packages/typescript/`, `npm pack --dry-run`
   inspection) before the first npm publish.
5. The publish itself: pushing a version tag, manually dispatching the
   workflow, and approving the environment deployments. Each registry
   is a separate, explicit choice in the workflow inputs.

## One-time GitHub setup

In the repository settings, create three environments —
**Settings → Environments → New environment**:

- `pypi`, `testpypi`, `npm`
- For each: enable **Required reviewers** and add the maintainer. The
  publish jobs pause until a reviewer approves, so dispatching the
  workflow alone never publishes.
- Do **not** restrict these environments to deployment tags only: the
  workflow is dispatched manually from a branch and checks out the
  release tag itself, so a tag-only deployment rule would block it.
  The workflow verifies the tag/version match in its first job.

No registry tokens are stored as repository secrets for PyPI or npm.
Both use OIDC trusted publishing: GitHub mints a short-lived identity
token for the specific workflow + environment, and the registry checks
it against the trusted-publisher record.

## PyPI — `opensarix`

### One-time setup (before the first upload)

1. Create a PyPI account and enable two-factor authentication
   (mandatory for publishing). Create a separate TestPyPI account the
   same way if rehearsals are wanted; the two sites do not share
   accounts.
2. On PyPI, open **Your account → Publishing → Add a new pending
   publisher**. A pending publisher reserves the project name before it
   exists and creates the project on first upload. Fill in exactly:

   | Field | Value |
   | --- | --- |
   | PyPI project name | `opensarix` |
   | Owner | `hexray1` |
   | Repository name | `opensarix` |
   | Workflow name | `publish.yml` |
   | Environment name | `pypi` |

3. Repeat on TestPyPI with environment name `testpypi` (same owner,
   repository, and workflow) if rehearsals are wanted.

### Rehearse on TestPyPI (recommended before the first real publish)

1. Make sure the release commit is tagged (see "Release checklist").
2. **Actions → Publish packages (manual only) → Run workflow**, enter
   the tag (for example `v0.1.0`), tick only **publish_testpypi**, run.
3. Approve the `testpypi` environment deployment when prompted.
4. Verify the rehearsal installs cleanly in a throwaway environment:

   ```bash
   python3 -m venv /tmp/opensarix-check
   /tmp/opensarix-check/bin/pip install \
     --index-url https://test.pypi.org/simple/ opensarix
   /tmp/opensarix-check/bin/sarix --help
   ```

   Note: a version number can be uploaded to TestPyPI only once, just
   like PyPI. Rehearsing `0.1.0` there means the next rehearsal needs a
   new version number (for example `0.1.1.dev0`-style pre-releases) or
   is skipped.

### Publish to PyPI

1. Same workflow, same tag, tick only **publish_pypi** (or tick npm as
   well if both are approved for the same release).
2. Approve the `pypi` environment deployment.
3. The workflow builds the sdist + wheel from the tag, checks them, and
   uploads via `pypa/gh-action-pypi-publish` using trusted publishing —
   no API token exists anywhere in the process.
4. Verify from a clean environment, then announce:

   ```bash
   python3 -m venv /tmp/opensarix-check
   /tmp/opensarix-check/bin/pip install opensarix
   /tmp/opensarix-check/bin/sarix --help
   ```

### Building locally (inspection only)

```bash
python3 -m venv /tmp/opensarix-build
/tmp/opensarix-build/bin/pip install build twine
/tmp/opensarix-build/bin/python -m build
/tmp/opensarix-build/bin/twine check dist/*
```

Inspect `dist/` contents before any manual upload. Manual `twine
upload` with a personal token is a fallback only; the workflow route is
the standard path.

## npm — `opensarix`

The TypeScript package lives in `packages/typescript/` (SDK + CLI that
talks to the Sarix MCP server, zero npm dependencies, ships its
TypeScript source for Node ≥ 22.18). The publish workflow targets that
folder: if its `package.json` is missing, or the name / version do not
match the release tag, or the package is marked private, the workflow
fails before publishing anything.

### Pre-publish checks for `packages/typescript/`

Already in place: `name: opensarix`, `version: 0.1.0`,
`license: Apache-2.0`, `repository` (with `directory`), `homepage`,
`files: ["src", "README.md"]`, entry points (`main` / `types` /
`exports`), a package README, and a `test` script the workflow runs
(`npm run build --if-present` and `npm test --if-present` are wired
in; there is no build step and no lockfile because there are no
dependencies, so the workflow skips `npm ci`).

Before the first publish, confirm:

- A `LICENSE` file inside `packages/typescript/` itself. npm packs
  from that folder, so the repository-root LICENSE is not included
  automatically; the published tarball should carry the license text.
- `npm pack --dry-run` output lists exactly the intended files.
- Optionally add `"publishConfig": { "access": "public" }` to
  `package.json`. The workflow already passes `--access public`, so
  this is belt-and-braces for manual publishes, not a blocker.

### First publish is a manual bootstrap

Unlike PyPI, npm has no pending-publisher reservation: a trusted
publisher can only be attached to a package that already exists on
npmjs.com. So the very first npm publish is done by the maintainer,
once, by hand:

1. Create the npm account, enable two-factor authentication.
2. From `packages/typescript/` on the release tag, after a local build
   and `npm pack --dry-run` inspection:

   ```bash
   npm login
   npm publish --access public
   ```

3. Immediately afterwards, on npmjs.com open the package →
   **Settings → Trusted Publisher → GitHub Actions** and register:

   | Field | Value |
   | --- | --- |
   | Organization or user | `hexray1` |
   | Repository | `opensarix` |
   | Workflow filename | `publish.yml` |
   | Environment name | `npm` |

   Allow direct `npm publish` for this trusted publisher.
4. A newly created trusted-publisher configuration must complete its
   first successful publish within 2 days or it expires (delete and
   recreate it if that happens). Plan the bootstrap and the next
   workflow publish together, or accept recreating the configuration.
5. After trusted publishing works, harden the package:
   **Settings → Publishing access → "Require two-factor authentication
   and disallow tokens"**, and revoke any temporary automation token
   used during bootstrap.

### Subsequent npm publishes (workflow)

Dispatch **Publish packages (manual only)** with the release tag and
**publish_npm** ticked, then approve the `npm` environment. The job
runs on a GitHub-hosted runner with Node 24 (trusted publishing needs
npm CLI ≥ 11.5.1 and Node ≥ 22.14.0), `id-token: write` permission, and
no `NODE_AUTH_TOKEN` — a leftover token in the environment would take
precedence over OIDC, so none is ever set. Provenance attestations are
generated automatically for a public package published from a public
repository via trusted publishing; no `--provenance` flag is needed.

Verify afterwards:

```bash
npm view opensarix version
mkdir /tmp/opensarix-npm-check && cd /tmp/opensarix-npm-check
npm init -y >/dev/null && npm install opensarix
```

## GitHub Packages — optional scoped mirror

GitHub Packages is a secondary route, not the primary registry for
either language:

- Its npm registry (`https://npm.pkg.github.com`) only accepts
  **scoped** package names matching the owner, so the unscoped
  `opensarix` cannot be published there. The mirror name would be
  `@hexray1/opensarix` — a different package identity for consumers,
  who must also authenticate and add a scope mapping to `.npmrc`
  (`@hexray1:registry=https://npm.pkg.github.com`) even for public
  packages. There is no anonymous install.
- GitHub Packages has no PyPI registry; the Python package cannot be
  mirrored there. (A container image on `ghcr.io/hexray1/opensarix`
  would be the GitHub-native option for the Python side, if a
  container distribution is ever approved — that needs a Dockerfile
  decision first and is out of scope here.)

If a scoped mirror is approved later, the publish step is a workflow
job with `permissions: packages: write`, `actions/setup-node` pointed
at `https://npm.pkg.github.com` with scope `@hexray1`, the package
name temporarily set to `@hexray1/opensarix`, and
`NODE_AUTH_TOKEN: ${{ secrets.GITHUB_TOKEN }}` (in Actions; a classic
personal access token with `write:packages` for local publishes). The
current `publish.yml` deliberately contains no GitHub Packages job:
adding one is a separate maintainer decision, because a mirror that
drifts from the npm release is worse than no mirror.

Recommendation: PyPI + npm are the public registries. Add the GitHub
Packages mirror only if a concrete consumer needs it.

## Release checklist

1. Bump the version in `pyproject.toml`, `sarix/__init__.py`, and (once
   it exists) `packages/typescript/package.json`; update `CHANGELOG.md`.
2. Run the full test suite and benchmark gate locally; CI must be green
   on the release commit.
3. Tag and push the tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.
   **Pushing a tag publishes nothing** — the publish workflow has no
   tag trigger.
4. Rehearse on TestPyPI if the packaging changed.
5. Dispatch **Publish packages (manual only)** with the tag, ticking
   only the registries approved for this release.
6. Approve each environment deployment (`pypi` / `npm`) after checking
   the workflow's verify job output (tag, versions, package names).
7. Verify clean installs from the real registries (commands above).
8. Create the GitHub release notes for the tag and announce. Creating a
   GitHub release also publishes nothing by itself.

## If a release is bad

- **PyPI:** yank the release (project → Manage → Releases → Yank).
  Yanked versions stay installable only when pinned exactly; publish a
  fixed patch version. Deleting files is a last resort and the version
  number can never be reused.
- **npm:** `npm deprecate opensarix@X.Y.Z "reason — use X.Y.Z+1"`.
  Unpublishing is heavily restricted once a version has been public;
  deprecate + fix forward is the standard path.
- **GitHub Packages:** delete the package version from the repository's
  Packages settings if a mirror ever exists.
- In all cases: fix, bump patch version, re-run the checklist. Never
  try to replace artifacts under an existing version number.

## Safety rules

- **Manual only.** `publish.yml` runs exclusively via
  `workflow_dispatch`. No push, tag, release, or schedule event can
  publish. Auto-publish is never enabled.
- **Approval-gated.** Every publish job sits behind a GitHub
  environment with required reviewers; dispatch + approval are two
  separate maintainer actions.
- **Tag-verified.** The workflow checks out the exact tag given and
  fails if tag, Python version, and (for npm) package name/version do
  not all agree, or if no registry was selected.
- **No long-lived registry tokens.** PyPI and npm publish via OIDC
  trusted publishing bound to this repository, `publish.yml`, and the
  named environments. Forks cannot publish. Tokens are never committed
  to the repository or pasted into issues/chat.
- **Two-factor authentication** on the PyPI, TestPyPI, npm, and GitHub
  accounts is a precondition for the first publish.
