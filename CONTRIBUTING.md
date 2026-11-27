# Contributing

Issues and pull requests are welcome, especially:

- New job sources (see [docs/adding-a-source.md](docs/adding-a-source.md))
- Better filters or config options that help other job seekers
- Bug fixes with a short description of how to reproduce them

## Workflow

1. Fork the repo and create a branch.
2. Keep personal data out of commits: `config/config.yaml`, `config/candidate_profile.txt` and `.env` are git-ignored, so keep it that way.
3. Run the tests:
   ```bash
   pip install -r requirements-dev.txt
   pytest -q
   ```
4. Open a pull request explaining what changed and why.

## Guidelines

- Settings that differ per person belong in `config/config.example.yaml` and `src/settings.py`, not hard-coded in scripts.
- If you change the scoring prompt, mention it in the PR so users know to bump `scoring.prompt_version`.
- Keep steps idempotent: each script should be safe to run twice.
