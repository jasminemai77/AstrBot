# Manifest policy

Manifests contain exact pytest node IDs, one per line. Blank lines and lines
beginning with `#` are ignored by the helper scripts. Directory globs are not
allowed in core manifests. Every core node must collect in a clean worktree;
collection errors are failures, not skips. External integration manifests may
list a test module, but their unavailable resources are reported as
`EXTERNAL_RESOURCE_UNAVAILABLE` and never count as core-gate passes.

The V2 manifests are proposals and are not active gates until independently
reviewed and approved.
