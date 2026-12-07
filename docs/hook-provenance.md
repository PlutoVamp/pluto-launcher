# Hook provenance checklist

Use this before adding or reviewing a hook in our layer. It keeps the hook
private, testable and clean-room. It does not authorise publishing title-derived
data.

## Before the hook

- [ ] The behaviour is described in `docs/behaviour-map.md` without a binary
      symbol name.
- [ ] A black-box test or counter can fail if the hook is wrong.
- [ ] The build identity is recorded privately (hash/version), never in a
      commit, log, prompt, report or public note.
- [ ] The hook name is one we chose; it is not a name copied from a binary
      annotation project.
- [ ] The hook point is selected by behaviour/signature, not by a public
      function-name map.
- [ ] No original title bytes, assets, dumps or SDK text enter the patch,
      test fixture or commit message (nor decompiled title code); offsets and
      constants we author follow `docs/asset-policy.md`.

## In the code

- [ ] Per-build data is in a private, untracked config or a code table under a
      name we chose; it is never quoted to a model.
- [ ] The hook can be disabled and falls back safely.
- [ ] The hook does not depend on a name that an annotation project guessed.
- [ ] The change is default-OFF until a pre-registered A/B says otherwise.

## Review

- [ ] The behaviour test passes with the hook on and the control is unchanged.
- [ ] A counted counter moves in the predicted direction and by the predicted
      amount.
- [ ] No crash, Xid, `NV_ERR`, stand-in or save drift.
- [ ] The provenance statement is true: we wrote the code, the hook name and
      the test; nothing came from the title or a third-party annotation repo.
- [ ] The user has seen the diff and the gate; the user pushes.

## Never

- publish a function/data name map, address, offset or call graph from the
  title;
- add a binary-annotation repository as a remote, submodule, vendor directory
  or reference;
- send title-derived names/offsets to a model, log, issue, chat or report;
- copy third-party code or trampolines into the Xbox layer.

If a task needs one of these, stop and report; do not route around the policy.
