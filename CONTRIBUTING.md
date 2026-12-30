# Contributing to OpenGS Map Tool

Thank you for your interest in contributing to OpenGS Map Tool! Every contribution, big or small, helps make this project better, and we truly appreciate the time you put in.

## Getting Started

1. Fork the repository
2. Create a feature branch from `dev`
3. Make your changes
4. Open a pull request targeting the **`dev`** branch

All pull requests should be aimed at `dev` — not `main`. The `main` branch is reserved for stable releases.

## Keep It Small

Smaller, focused contributions are much easier to review, test, and merge. A PR that fixes one bug or adds one feature will almost always move faster than a large refactor or rewrite. If you have a bigger idea in mind, consider breaking it into smaller steps or opening an issue first so we can discuss the approach together.

## Development Setup

This project uses [uv](https://docs.astral.sh/uv/) to manage Python and its dependencies. [Install uv](https://docs.astral.sh/uv/getting-started/installation/), then run all commands below from the project directory. `uv run` creates the virtual environment and keeps the dependencies up to date automatically, so there is no separate install step.

## Running the App

```bash
uv run -m opengs_maptool.main
```

## Testing Your Changes

### Automated Tests

Run the test suite before opening a pull request:

```bash
uv run pytest
```

To run a single file or folder, pass its path, for example `uv run pytest tests/logic`.

On a machine without a display, set `QT_QPA_PLATFORM=offscreen` so the UI tests can run.

The suite is limited and does not cover everything. If you fix a bug or add a feature, please add a test for it in `tests/` where practical.

### Manual Testing

Please also confirm that the application can successfully complete the full generation pipeline:

1. Import a **land image**
2. Import a **boundary image**
3. Generate **territories**
4. Generate **provinces**
5. Export **territory image**, **definitions**, and **history**
6. Export **province image**

Test with both land-only (no boundary image) and land + boundary image inputs to make sure nothing breaks.

Example images are available in the `examples/input/` folder.

## Questions or Ideas?

Feel free to open an issue if you have questions, suggestions, or want to discuss a change before starting work. We're happy to help point you in the right direction.

Thanks again for contributing!
