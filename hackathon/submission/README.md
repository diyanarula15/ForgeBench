# ForgeBench Official Submission Package (Innodata AI Hackathon, Track 1)

- **Competition**: Innodata AI Hackathon, Track 1 (Coding Task Factory)
- **Team Name**: PunjabiAgye oye
- **Team Leader**: Diya Narula
- **Starter Repository**: `https://github.com/pallets/click`
- **Pinned Base Commit**: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (Release `8.5.1`, `BSD-3-Clause`)
- **Harbor Version**: `harbor==0.25.0`

## Contents (Compulsory Submission Artifacts Only)

| Path | Description |
|---|---|
| `tasks/` | The 5 final Harbor v0.25.0 Docker-validated task packages (`2` unchanged v1 + `3` hardened v2). Contains zero rejected proposals. |
| `pipeline/` | Clean runnable ForgeBench Harbor task factory (`forgebench/`, `runner/`, `policies/`, `pyproject.toml`, `requirements.lock`, `setup.sh`, `start.sh`). |
| `validation_evidence/` | Raw Harbor Docker `nop` and `oracle` trial logs (`harbor_runs/` for the 5 final packages only), `factory_report.json`, `validation_summary.csv`, `llm_telemetry.jsonl`, and `package_hashes.json`. |
| `TECHNICAL_EXPLANATION.md` | Full design rationale, Docker VM isolation architecture, Harbor compliance verification, original v1 vs hardened v2 metrics, and honest caveats. |
| `ForgeBench_Innodata_Hackathon_Deck.pdf` | Final 10-slide presentation satisfying all official Innodata template requirements. |
| `deck/` | Reproducible slide source and rendering scripts (`capture_ui_shots.py`, `build_deck_pdf.py`, and captured live UI screenshots). |
| `VIDEO_DEMO_STORYBOARD.md` | Camera-choreographed walkthrough demo blueprint. |

*(Historical superseded v1 task packages, v1 Docker trial logs, v1 reports, and rejected proposal `click-formatting-dl-custom-indent` are preserved separately outside this directory under `../audit_evidence/` so rejected or superseded artifacts can never be mistaken for final submitted tasks.)*

## Verify Package Hashes

```bash
python3 -c '
import hashlib, json
from pathlib import Path

recorded = json.loads(Path("validation_evidence/package_hashes.json").read_text())
for slug, info in recorded.items():
    root = Path("tasks") / slug
    actual = {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*")) if p.is_file()
    }
    assert actual == info["files"], f"Hash mismatch in {slug}"
print(f"Verified {len(recorded)}/5 Harbor task packages (50 files) match recorded SHA-256 hashes.")
'
```

## Reproduce Official Harbor v0.25.0 Docker Validation

```bash
# Baseline check (expected reward: 0.0)
harbor run -p tasks/click-group-command-alias-support -a nop -k 1 -o /tmp/harbor-nop --no-delete -y

# Oracle check (expected reward: 1.0)
harbor run -p tasks/click-group-command-alias-support -a oracle -k 1 -o /tmp/harbor-oracle --no-delete -y
```

## Reproduce Pipeline & Docker VM Mutation Audit

```bash
# Build hardened ForgeBench runner image (used by default docker_vm_isolated mode)
docker build -t forgebench-runner:py312 pipeline/runner/

# Clone pinned starter repository
git clone https://github.com/pallets/click.git /tmp/pallets-click
git -C /tmp/pallets-click checkout cf19179e8e2fd54c601378cec9e0d21bb12b6fb1

# Validate + Docker VM AST mutation & CQ01-CQ32 audit
forge harbor validate tasks/click-group-command-alias-support --out-dir /tmp/harbor-val --repo-dir /tmp/pallets-click

# Generate a fresh 5-task Harbor suite (requires FORGEBENCH_MODEL_BASE_URL and FORGEBENCH_MODEL_API_KEY env vars)
forge harbor generate --repo-dir /tmp/pallets-click --out-dir /tmp/harbor-repro --count 5 --model gemini-3.1-flash-lite
```
