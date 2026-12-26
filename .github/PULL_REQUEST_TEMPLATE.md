<!--
Thanks for contributing to OpenSarix. 👑
One change, one reason. Keep this description honest: what works, what is
partial, and what you actually ran. See CONTRIBUTING.md for ground rules.
-->

## Summary

<!-- What does this PR change, and why? Two or three sentences. -->

## Linked issue

<!-- e.g. Closes #123. For anything beyond a small fix, an issue first is
     expected (see CONTRIBUTING.md). Write "None — small fix" if so. -->

## Type of change

- [ ] Bug fix (with a regression test that failed before the fix)
- [ ] New feature / capability
- [ ] Skill / playbook (`skills/<name>/SKILL.md`)
- [ ] Documentation
- [ ] Tests only
- [ ] Refactor (no behaviour change)
- [ ] Other (explain in Summary)

## What changed

<!-- Files/modules touched. Note any contract shapes you changed
     (Action, StepResult, Intent, Decision). -->

## Safety impact

<!-- The safety layer is never paywalled and never weakened silently.
     Answer every line; "none" is a valid answer. -->

- Policy tiers (T0–T5) touched or affected:
- Sandbox confinement affected:
- Audit log affected:
- Kill switch affected:
- New action kind, platform operator, or dependency added:
- If any of the above is "yes": which test proves the invariant still holds?

## Tests

<!-- Paste the real result. Tests must run offline; a test needing an
     optional tool must skip cleanly, never fake a pass. -->

```bash
python3 -m unittest discover -s tests -v
# Result: ___ pass / ___ fail / ___ skip
```

- [ ] Full test suite run; pass/fail/skip counts pasted above
- [ ] Benchmark run if behaviour changed (`python3 -m sarix.cli bench run`), result:
- [ ] New behaviour has a new test; bug fix has a regression test

## Documentation

- [ ] README / docs updated in this PR, and capability claims stay truthful
      (working vs partial vs stub labelled exactly)
- [ ] No documentation change needed (explain why):

## Checklist

- [ ] Every commit is signed off for the DCO (`git commit -s`)
- [ ] No secrets in code, tests, logs, or commits (keys come from environment variables)
- [ ] Honest claims only — no fake benchmarks, no "100% success", stubs labelled as stubs
- [ ] Name spelling is `Sarix` / `OpenSarix` (only the first letter capital) everywhere
- [ ] Stdlib-first respected; any new dependency was discussed in an issue first
- [ ] I read and followed [CONTRIBUTING.md](../CONTRIBUTING.md) and the
      [Code of Conduct](../CODE_OF_CONDUCT.md)
