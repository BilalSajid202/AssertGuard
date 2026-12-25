# Implementation plan

Source of truth: [AssertGuard-SRS.md](../AssertGuard-SRS.md) (AG-SRS 1.0).

## Shape

A standard-library-only Python package. No runtime dependency means the offline
bundle is one wheel and the supply chain is reviewable.

| Module | Responsibility | Requirements |
| --- | --- | --- |
| `cli`, `report`, `contract`, `catalog` | Arguments, verdict precedence, output, summary validation | section 5, AGQ-04, AGQ-05 |
| `strictjson`, `profile`, `waivers`, `runner` | Trusted configuration outside the repository | AGQ-03, AG-06 |
| `process`, `gitio`, `snapshot` | Bounded children, hardened Git plumbing, frozen inputs | AG-01, AGQ-01, AGQ-07 |
| `pyindex`, `matching`, `evidence` | Test index, move matching, checks that moved to another test | AG-02, AG-05 |
| `compare`, `reuse` | Per-file comparison in isolated workers, reuse of unchanged syntax trees | AGQ-08, AGQ-07 |
| `assertions`, `rules`, `settings`, `scan` | The ten rules and scope protection | AG-03, AG-04, AG-09 |
| `replay`, `harness` | Three-suite replay in a network-less container | AG-07, AG-08 |

## Milestones

Each one ends with a green test run, a commit and a push to `main`.

1. **Foundation**: packaging, command contract, strict profile, result contract.
2. **Snapshots**: hardened Git access and a consistent base/candidate snapshot.
3. **Static pilot**: AG001-AG004 and AG010 (the pilot named in SRS section 9).
4. **Remaining rules**: AG005-AG009, waivers, coverage gaps.
5. **Replay**: isolated runner, harness, decision table.
6. **Distribution**: both skills, offline bundle, operator documentation.
7. **Evidence**: labeled sets, held-out precision, 500-file benchmark, Python 3.11-3.14 matrix.
8. **Adversarial audit**: look for ways a weakened suite could still pass; fix; record acceptance.

## Decisions where the SRS leaves room

| Topic | Decision | Reason |
| --- | --- | --- |
| Coverage gaps in the summary | A gap is a finding with disposition `incomplete` | `codes` and `finding_count` stay consistent within seven fixed keys |
| `block` omitted | Catalog defaults apply | Section 4: "use the profile's block list when provided" |
| Waiver and runner location | `waivers/<profile>.json` and `runners/<runner>.json` beside `profiles/` | Reviewer-owned, outside the candidate tree |
| Administrator directory | `<environment prefix>/etc/assertguard/site.json`, written at installation | An environment variable would let a caller swap the policy |
| Fixtures outside test roots | Optional profile key `fixtures` | AG-01 "when configured" |
| Pass / assertion failure / pass in replay | REVIEW | AG-08 "report a regression requiring review" |
| Tests that were split, merged or restructured | A removed test or check is not reported when the same file gained the same check with the same resolved inputs and setup | "Matched replacement" in the rule catalog. Anything uncertain is still reported. |
| Parallel workers | Fresh isolated interpreters (`-I`) started from the package directory | `multiprocessing` would put the repository on the import path |
| Persistent state | None is kept | Nothing to corrupt, lock or migrate |
| Isolation | Local Docker, image pinned by ID, no network, no mounts | Enforced by the OS and verified before target code starts |
