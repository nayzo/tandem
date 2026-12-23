# Release checks

Run `python scripts/smoke_wheel.py dist/*.whl` after building the wheel.

Before release, also check the Claude Code plugin using an isolated Claude configuration:

1. Install the currently released plugin with `/plugin marketplace add nayzo/tandem` and
   `/plugin install tandem@tandem`, then restart Claude Code.
2. Run `/tandem:setup`, check that the tandem skill is available and run a small delegation with a test provider.
3. Update the marketplace to the candidate release, run `/plugin update tandem`, restart Claude Code and repeat the
   skill and delegation checks. If a tandem status line was configured, check it still works after the update.
