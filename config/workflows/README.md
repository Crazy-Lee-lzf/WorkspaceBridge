# Configured workflows

Place enabled workflow definitions in this directory as UTF-8 JSON files ending in `.json`.
WorkspaceBridge reloads changed definitions before listing or running workflows. Invalid files do not disable valid peers and are reported by `wb_list_workflows`.

Keep this directory outside every configured `read-write` workspace Root. It may be covered by a read-only overview Root. WorkspaceBridge refuses to start when configured workflows are enabled and this directory is inside a writable Root.

Use `.json.example` for examples that should not be loaded automatically.
