# The Sequence File

A sequence file (`*.hfseq.json`, format `hertzforge-sequence/1`) holds the steps of one series
on one setup. Its digest covers the file and every setup file it names, so any edit gives a new
digest, and an approval bound to the old one no longer covers it.

```
{"format":"hertzforge-sequence/1","name":"two lengths","note":"...",
 "steps":[{"step":"person","say":"Check the fixture bolts"},
          {"step":"run","module":"random","setup_file":"setups/short.json"},
          {"step":"confirm","name":"setup.truth_gauge","version":1,"parameters":{"gauge":3}},
          {"step":"wait_for","instrument":"chamber",
           "condition":{"reading":"temperature_c","target":40,"band":2,"hold_s":60},
           "timeout_s":600},
          {"step":"action","instrument":"chamber","command":"set_temperature","args":{"c":40}}]}
```

## Steps

| Step | What it does | What you do |
|---|---|---|
| `person` | Clears "Setup is ready" with `say` as the reason, and waits for a person to set it again | Wait. Never end the wait yourself |
| `run` | Configures the module's setup (`setup` inline, or `setup_file` inside the data folder), starts it, proceeds from its review hold when nothing warns, and waits for its end | Watch. Send no module verbs |
| `confirm` | Runs a recipe, by `name` and a pinned `version`, on an earlier run of the series; passes only on a genuine `pass` | Report the verdict as the step's log gives it |
| `wait_for` | Waits until an instrument's reading holds inside its `condition`, at most `timeout_s` | Watch. A timeout fails the step |
| `action` | Sends an instrument a command, inside the station's bounds | Watch |

Hooks add a note or an instrument command at a point: `series_start` and `abort` for the
sequence; `test_start`, `schedule`, `run_end` and `abort` for a run step.

After a person step that follows a run, only person steps may come. Another setup is another
sequence.

## Why a Sequence Is Refused

Each problem is `{"step","reason","message"}`, `step` null for the file as a whole. Report it
as it is; change the file only if the person asks.

- The file: `bad_format`, `no_name`, `no_steps`, `bad_step`, `unknown_member`,
  `after_end_of_setup`, `no_run_step`.
- A run step: `unknown_module`, `no_setup`, `setup_file_unreadable`, `module_not_carried_out`
  (Model Finder is not run by a sequence; run it by itself).
- Hooks and instruments: `bad_hook`, `no_instrument_provider`, `unknown_instrument`,
  `bad_condition`, `bad_action`.
- A confirm step: `no_confirm_provider`, `unknown_confirmation`, `confirm_unpinned`,
  `no_run_to_confirm`, `confirm_folder_outside`, `confirm_criteria_unused`,
  `confirm_provider_unreachable`, `confirmation_unavailable`, `confirm_digest_mismatch`,
  `confirm_parameter_unknown`, `station_folder` (a folder in what a person keeps
  at the station: use another).

## When the Series Stops on Its Own

- A run's pre-run checks warn when it is configured (it is not started).
- At a review hold the checks warn, or the hand-off's stop conditions refuse the proceed. The
  run is left at its hold for a person.
- A run ends other than `completed`.
- A step fails.
- The seat is lost: a take-back, the seat's return, the end of the hand-off's scope, the
  connection closing, or a stop condition.
- `sequence.stop`.

`sequence.status` then answers `state` `stopped` and the `stop_reason`.
