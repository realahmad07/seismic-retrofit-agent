# Contributing Guidelines

Thank you for considering contributing to **SeismicGuard**!

## How to Contribute

1. **Fork the repository** and clone your fork locally.
2. **Create a feature branch** off `main` (e.g., `feature/awesome-change`).
3. Make your changes, ensuring that:
   - Code follows the existing style (run `black .` before committing).
   - All tests pass (`.venv\Scripts\python.exe -m pytest`).
4. **Commit** with a clear, conventional commit message (use tags like `[DOC]`, `[FIX]`, `[STYLE]`).
5. **Push** the branch to your fork.
6. Open a **Pull Request** targeting `main`.
   - Reference related issues (e.g., `Fixes #12`).
   - Provide a concise description of the changes.

## Development Setup

```powershell
# Clone your fork
git clone https://github.com/<your-username>/seismic-retrofit-agent.git
cd seismic-retrofit-agent

# Create virtual environment
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Run tests
.\.venv\Scripts\python.exe -m pytest
```

## Code of Conduct

Please follow the [Contributor Covenant Code of Conduct](https://www.contributor-covenant.org/version/2/0/code_of_conduct/).
