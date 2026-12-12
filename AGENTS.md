# Tool Selection

Choose the simplest tool that provides sufficient context.
Avoid redundant lookups across tools.

## Codebase Exploration

- Prefer codebase-memory-mcp for architecture, dependencies, call chains, impact analysis, and discovering unfamiliar code.
- Prefer Serena for precise symbol navigation, references, implementations, and symbol-level refactoring.
- Use native file search and read tools for known file paths, exact text, error messages, configuration, non-code files, and when semantic tools are insufficient.

Treat the current source code as the source of truth when indexed results are stale or inconsistent.

## Documentation

Use the Context7 for library-specific APIs, configuration, integrations, version migrations, and library-specific debugging.
Prefer documentation matching the project's installed dependency versions over assumptions from training data.
Fall back to official documentation when Context7 provides insufficient results.
Skip documentation lookups for tasks that do not depend on external APIs.
