# One-time publishing setup (complete)

This pack has been live in the Comfy Registry since July 2026. This file records
the setup that was done once, before the first release. To cut a new version,
follow [`docs/runbooks/comfy-registry-publish.md`](docs/runbooks/comfy-registry-publish.md).

| Setup step | State |
| --- | --- |
| Public product name: **Numonic Workflow Recovery** | Done |
| Public repository: `github.com/numonic-labs/comfyui-workflow-recovery` | Done |
| Icon and banner in `assets/`, linked from `pyproject.toml` | Done |
| Comfy Registry publisher: `numonic` (permanent, it cannot be changed) | Done |
| Repository secret `REGISTRY_ACCESS_TOKEN`: the Registry publisher token, not a Comfy account key. Never commit it | Done |
| First IP disclosure review | Done |

## Before every release

- All 7 checks in [`docs/oss-cleanliness-checklist.md`](docs/oss-cleanliness-checklist.md)
  must pass. `python docs/check_cleanliness.py` covers some of them. It does not
  replace check 5, the maintainer's IP disclosure review.
- Recovery must keep working with no account, no key and no network.

What the save nodes send, and where, is described in one place:
[`docs/CONTRACT-v0.md`](docs/CONTRACT-v0.md).

The project is MIT licensed and uses semantic versioning. Published Registry
versions cannot be changed.
