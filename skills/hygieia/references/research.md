# Research review

Answers one question: has anything changed that makes this setup worse than it could be? Finding nothing
is a good result. In a scheduled run, only report. Such a run also sees its own previous report: don't
repeat items from it unless something about them changed.

1. **Get the setup.** Run `audit --json`. Note the Hermes version (`hermes --version`), and each
   profile's provider and model. Read each profile's `SOUL.md` and project context files (in the
   folder from `hermes -p NAME config get terminal.cwd`), because the audit output doesn't include their text.
2. **Read primary sources**, only for what is in use:
   - Hermes: https://hermes-agent.nousresearch.com/docs/llms.txt, then the pages it links, and
     https://github.com/NousResearch/hermes-agent/releases
   - The model vendor's own prompting and migration guide for each model in use. For Claude, start
     from the links in `claude-code.md`.
   - Agent Skills format: https://agentskills.io/specification

   Use posts and benchmarks by others only as leads. If a page can't be fetched, say so.
3. **Compare.** Look for: a native feature that replaces a custom skill or instruction, a changed
   default or renamed setting, a retired model, guidance that contradicts a current instruction, and
   newer requirements than the "checked" dates in this skill's references.
4. **Filter.** Keep an item only if it applies to a profile here, a primary source supports it, and the
   expected gain is worth a change. New is not a reason.
5. **Report**, at most five items, best first. For each: the profile, what to change, the source link
   with its date, the expected effect, and how to check it. Say what you could not verify.

If the user wants an item, continue with step 3 of the skill's procedure.
