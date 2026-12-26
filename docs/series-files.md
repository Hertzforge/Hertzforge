# The Test Series and Tailoring Policy Files

Two JSON files that Specify writes for a runner: a test series, `hertzforge-test-series/2`, and the
tailoring policy it is held to, `hertzforge-tailoring-policy/3`. This page gives every field, who writes it, and
which signature covers it. Frequencies are in Hz, times in seconds, levels in dB of spectral density.

**Today's runner does not read them.** It refuses both formats by name and reads its own, `hertzforge-series-run/1`
([Test Series](series.md#what-a-series-holds)). Until it reads these, a series Specify writes is a record and a plan,
and not something the runner plays. Where this page says what a runner does, it is what one that reads these files is
to do. Two differences between the formats are easy to trip on:

- **The key of the revision tailored from.** It is `issued` here
  ([What Is Given of a Tailored Revision](#what-is-given-of-a-tailored-revision)) and `issued_sha256` in the
  runner's format.
- **The envelope.** A series here may hold one in `envelope`. The runner refuses a series that states one
  (`envelope_not_held`), since it does not hold its tests to an envelope yet.

## Hashes and Signatures

`TestSeries.sha256` and `TailoringPolicy.sha256` are SHA-256, as 64 hex digits, of the canonical form an article
model's header is hashed in: members sorted by name, no spaces, and each number as `#` and the 16 hex digits of its
big-endian float64, so `5` and `5.0` are one. There is one writer of it, `hertzforge.io.article_model.canonical`.
A name of the hash, such as `sha256:`, is not part of either.

- The policy's hash is over the whole file.
- The series' hash is over the whole file but `content` of each `setup`, which its own `sha256` names.

The hashes of a specification, a derivation and an issued revision are Specify's own, made another way
(`hertzforge.core.canonical.digest`). Both files carry them as text, to be compared and not worked out again. So what
a derivation holds can grow without a new form of the series file. An issued derivation now keeps the findings that
stood at the issue, and who accepted each: one issued again from the same data has another `sha256` than before, and with it
the `setup` whose `content` names it, `said`, `envelope` and the series. One issued before keeps its hash.

A series is signed twice, by a person. The first signature, `before_measuring`, is on what tailoring leaves
alone. The second, `tailored_setups`, is on the exact revisions and setups to be run. A signature holds the hash of
each part it covers, so a part changed later is found by comparing.

## The Test Series, `hertzforge-test-series/2`

| Field | What it holds | Who writes it | Signature |
|---|---|---|---|
| `format` | `hertzforge-test-series/2` | Specify | |
| `title`, `notes` | Texts | A person or an agent | |
| `environment` | The service life, by name | Specify | |
| `created`, `software` | When it was made, and by which release | Specify | |
| `on_drifted` | After a check of the article that reads Drifted: `step`, go on in steps, or `person`, stop for one | A person or an agent | Both, as `terms` |
| `on_compared` | The same, after a check that reads Compared Only | A person or an agent | Both, as `terms` |
| `run_by` | `person` or `runner` | A person or an agent | Both, as `terms` |
| `tests` | The tests, in the order they are run (below) | A person or an agent. While the series is not signed only a person takes one out | |
| `policy` | The tailoring policy: `name` and `sha256`. The policy itself only a person signs | A person, as they sign, or whoever asks for the envelope, a person or an agent | Both, by `sha256` |
| `envelope` | The highest reference any revision may have | Specify, when a person or an agent asks | Both, by hash |
| `signatures` | The signatures (below) | A person | |
| `earlier_signatures` | Those given in an earlier form of the file: `format`, `phase`, `by`, `at` and `text`. They cover nothing | Specify, on reading it | |
| `chosen` | Every change made to the series: `operation`, `test`, `at` and, in `chosen`, who chose each value (below) | Specify | |

`policy`, `envelope`, `signatures`, `earlier_signatures` and `chosen` are absent when there is none. Make Test
Series fills the terms with `step`, `step` and `person`, and records each one nobody changed as a default. A file
without a term reads as `person`, for each of the three: silence never lets a runner go on by itself.

What the table gives to an agent, an agent writes at the level *Plan* or above. A change that would leave
a signature not standing, because the hashes would no longer agree, is refused to an agent. A person is asked first,
and can go on. Only a person signs.

Who chose a value is `by`, which is `person`, `agent` with its `name`, or `default`. The Test Series board and the
preview of Sign Test Series say it, in words, beside each term and each field of a test, so whoever signs sees which of
them an agent or a default chose. It is not part of a signature, which is on the values.

Sign Test Series, previewed or applied, ends with Hashes Covered: each hash the signature covers, all 64
characters of it. The other views of a series name each setup and give no hash.

Each of `tests` has all of these fields. What nobody has said is blank.

| Field | What it holds | Who writes it | Signature |
|---|---|---|---|
| `name` | The test's name in this series | Specify, or a person or an agent who gives it another | Both |
| `event`, `kind`, `required_s` | The event of the service life, its kind, and how long it lasts | Specify | Both, in `said` |
| `specification` | The issued revision: `name`, `object`, `revision`, `sha256` | Specify, of the one a person or an agent adds | Both, by `sha256` |
| `derivation` | The derivation it was issued from: `name`, `sha256` | Specify | Both, by `sha256` |
| `controls` | The gauges it is controlled at | Specify | Second |
| `article_model` | Null, or `name`, `model_hash` and `level` | Specify from the tailoring, or a person or an agent who adds the test | Second |
| `axis`, `control_law`, `levels`, `pass_conditions` | What is said of the test. `levels` is a list of `db`, never above 0, and `duration_s`, in order | A person or an agent | Both, in `said` |
| `module` | The test module that runs it, by its id, such as `random` or `mimo_random` | Specify where one module alone can take the specification at these controls; else a person or an agent chooses | Both, in `said` |
| `start_mode` | How the test is started. A text Specify keeps and does not read | A person or an agent | Both, in `said` |
| `setup` | Null, or the part of the module's setup that the **untailored** specification fills: `object`, `sha256` and, in the file, `content` | Specify | Both, in `said`, by `sha256` |
| `recipes` | What judges the run by code: each `name`, `version` and `digest` | A person or an agent | Both, in `said` |
| `source` | `SIM`, `HARDWARE` or null, as the specification is labelled | Specify | |
| `note` | A text | A person or an agent | |

`content` is `module`, `sets`, `protective`, `imports` and `origin`, as an issue to that module fills them:
`sets` is a list of `path` and `value`. A name the project gave an object is not in it, so a rename changes no
hash. A project keeps the hash alone, and a file is refused whose `content` does not have it.

**What is left out.** A seed writes a large reference, or one to be imported, as a file in a folder among the
computer's temporary files. The path of that folder is left out of `content`. It is at one of two keys, and at each the
`sha256` of the file that was in the folder stays. The seed's `notes` are left out too, and need no writing again.

| Left out | What stays | The file the `sha256` is of |
|---|---|---|
| `path` in a `value` of `sets` whose `kind` is `file` | `sha256` in the same `value` | The binary file of the reference spectrum |
| `path` in the `params` of one of `imports` | `sha256` in the same entry of `imports`, beside `params` | `drive.bin`, the samples with the text that starts the file |

The `path` beside a `value` in `sets` says where the value goes, and stays.

**How a runner writes the file again.** It runs `project.seed` with `module` as `content` has it and `name` the
specification whose checksum is `origin.checksum`, and no other option. For the `setup` of a test in the series, that is
the untailored specification. For the `setup` of a [tailored revision](#what-is-given-of-a-tailored-revision), it is
the revision in `specification_sha256`. Where a tailoring chose some of its gauges, `controls` lists them, and the
specification at those gauges alone is what is seeded. A runner takes the specification by its hash and not by its name.
The seed gives the `path` of a new folder, and the runner puts it back where it was left out.

A runner compares the SHA-256 of the new file with the `sha256` that stayed. Where they differ, or the
project has no specification with that checksum, the runner refuses to run the test. This is a refusal, not a warning.

Each of `signatures` has these fields.

| Field | What it holds |
|---|---|
| `phase` | `before_measuring` or `tailored_setups` |
| `by`, `at`, `text` | Who signed, when, and in what words |
| `policy` | The `sha256` of the policy |
| `envelope` | The hash of `envelope` in the canonical form; null for none |
| `terms` | `on_drifted`, `on_compared` and `run_by`, as they were |
| `tests` | For each test `name`, `said`, `specification` and `derivation`; in the second signature also `controls`, `article_model` (its hash), `level` and `setup` |

`said` is the hash, in the canonical form, of an object of `event`, `kind`, `axis`, `control_law`, `levels`,
`required_s`, `pass_conditions`, `module`, `start_mode`, `recipes` and `setup`, the last as its `sha256` or null.
`setup` of the second signature is the hash of the **tailored** setup: what the revision signed fills, in the
same form as `content`.

A signature in a file is a name and the hashes it covers. A reader can check that the hashes agree with the content
beside them. It cannot check who signed: nothing in the file proves it. Specify says so when a person reads a signed
series, and counts it as signed on that person's word. Where an agent reads one, the signatures wait, and hold
nothing, until a person runs Confirm Import at the station.

A series is refused a signature while a module is blank, a recipe is not one there is or has another digest, a
setup is not what its specification fills, or the policy was signed in an earlier form. Only a series run by a
`runner` must name recipes, a start mode and a setup for each test.

## The Tailoring Policy, `hertzforge-tailoring-policy/3`

A person writes all of it, by signing it. The series' two signatures cover it by its `sha256`.

| Field | What it holds |
|---|---|
| `format` | `hertzforge-tailoring-policy/3` |
| `by`, `at` | Who signed it, and when |
| `basis` | What it rests on |
| `two_people` | Who may give the two signatures of a series under it (below): `required` or `not_required`. One that does not say is read as `required` |
| `classes.*.state` | `not_allowed`, `with_person` or `without_person`; `reshape` is never the last. A class that does not say it is refused |
| `classes.feasibility` | `gauges` a control set may be chosen from; `response_share` and `drive_share`, the most of a gauge's limit and of the station's that may be predicted |
| `classes.notches` | `bands`, each `low`, `high` (null for every frequency above), `owner`, `limit_channel` (or null), `deepest_db`, `widest_octaves` and `basis`; `most`, how many, or null; `never`, bands no notch may reach into |
| `classes.reference` | `bands`, each `low`, `high`, `coherence` and `phase_deg`, the least and the most of each |
| `classes.reshape` | `gauges` to be matched; `bands`, each `low`, `high`, `up_db` and `down_db` |

Whoever signs a policy chooses one of the two values of `two_people`, and signs these words:

- `required`: "The two signatures are given by two people. A second signature under the name of the first is refused.
  Names are compared as they are typed, without regard to capitals or spaces around them; a typed name is a person's
  statement and no proof of who typed it."
- `not_required`: "One person may give both signatures. When the names are the same, the record, the board and the report
  say that both signatures are by the same person."

A policy without `two_people` is read as `required`, and keeps the hash it was signed with. Under `required`, a first
signature given again under the name of a second that stands is refused too. Characters nobody sees in a name are left
out of the comparison.

A file can hold a series with both signatures under one name, whatever its policy says. Such a series is not signed
unless the policy it names is in the project, stands, and says `not_required`. An agent does not tailor for it, none of
its tests is covered, and each place that says so says why. Another person gives the second signature.

A policy with a member that is not in this table is refused, and the member is named. Nothing a person signed is dropped.

## What Is Given of a Tailored Revision

`hertzforge.service.tailored_revision.tailored_revision` gives, for a test whose specification was tailored, these ten
keys and `reasons`, every one each time.

| Key | What it holds |
|---|---|
| `revision` | The revision, as issued |
| `issued` | The `sha256` of the specification it was tailored from |
| `specification_sha256`, `derivation_sha256` | The tailored revision, and the derivation it was issued from |
| `article_model` | `name`, `model_hash` and `level` of the model it was tailored to |
| `controls`, `control_law` | The gauges it is controlled at, and how they are made one level |
| `declared_changes` | Each change the tailoring made: `class`, `low` and `high` in Hz, `db` (below 0 is down), `gauge` and `reason` |
| `outside_policy` | A list of what of the tailoring is outside its policy (below) |
| `setup` | The setup the tailored revision fills, in the form of `content` above |
| `reasons` | For each key above that is null, by its name, why, in words. A key that is not null has no entry |

A null with no reason is a defect, and is refused where the contract is made. In one of `declared_changes`, `low`,
`high`, `db` or `gauge` may be null; its own `reason` says why.

Each of `outside_policy` is `class`, the class of tailoring; `from`; and `reason`, what is outside, in words. `from` is
`recipe` for a notch, which the recipe `specify.tailored_in_policy` judges again from what the step read, and `finding`
for the other classes, whose steps recorded it as they were made. An empty list means that it was judged and nothing was
found. Where a step was tailored under no policy it is null, and its entry in `reasons` is `no policy named`. Where
the policy's signature did not stand it is null too, and the entry begins `no standing policy`.

## What an Agent May Do Before the Series Is Signed

While the signature `before_measuring` of a series does not stand, an agent is refused each act that changes the
specification of an event the series tests, or what that specification rests on. An act that only reads it runs. Its
result says, by the name of the series, that the series is not signed and nothing in the result is agreed.

| Operation | Title | Kind |
|---|---|---|
| `project.tailor_specification` | Tailor to Article | Change |
| `project.attach_article_model` | Attach Article Model | Change |
| `project.tailor_controls` | Choose Control Set | Change |
| `project.tailor_reference` | Fill Cross Terms | Change |
| `project.tailor_levels` | Match Field Response | Change |
| `project.tailor_notches` | Notch at Resonances | Change |
| `project.tailor_feasibility` | Check Station | Check |
| `project.tailor_response` | Predict Gauges | Check |

Attach Article Model is a change for a measured model alone. An agent may attach a model that is a prediction, and that
result says the same. A person may do any of these. The control law is not among them: it is said of the test in the
series, and the signature covers it.

An agent makes a change of the table only where a series a person signed before measuring holds the specification,
whatever the project. With no series, with one that is not signed, or with one that tests other specifications, it is
refused: *no signed test series holds this specification*. A series holds a specification by its content: the one a
test runs, the one a person signed, or the one that was tailored to give it. A copy or a new name is held as the first
was, and one with another level is not. A person is not held to this.

An agent takes nothing out of the hold of a series that is not signed either. A person may do each of these, and it is
recorded as the person's.

- An agent removes no test from it, and does not remove it.
- Any request of an agent that leaves it without a test, its service life, an event it tests or a derivation of one is
  refused, and the project stays as it was. A new name takes nothing away: the series follows it.
- An agent brings no signed series into a project from a file.
- An agent writes no service life, derivation, tailoring policy or specification under test to a file by itself, from
  which it would come back without the series. The whole project it may save.

## Earlier Forms

A series `/1` still loads. It gains blank `module`, `start_mode`, `setup` and `recipes`, its terms read
as `person`, and its signatures move to `earlier_signatures`. A policy `/2` or `/1` still loads, and keeps its form and
its hash. Neither's signature carries over, since each was given on another hash. Specify says *signed
under an earlier format; sign again*. Until then the policy holds nothing: no agent tailors under it, nothing a person
tailors is judged by it, and no series is signed on it.

## Golden Files

`schema/golden/test_series/series.json` and `schema/golden/tailoring_policy/policy.json` are one of each, with the
hash beside each in `series.sha256` and `policy.sha256`. The policy says
`not_required`, and one person gives both signatures. `series_two_people.json` and `policy_two_people.json`, with
their hashes, are the same under `required`, signed by two. `python schema/make_golden_series.py` writes them.
