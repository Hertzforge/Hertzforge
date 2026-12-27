"""The keys a derivation's record holds what a report reads of it under, where a record made before
the key was written has none. The report then says what it can work out without it."""

from __future__ import annotations

#: of a step's quality entry: the seconds of service its time on test stands for, by the damage
#: of the events or by the exponent rule
SERVICE_DURATION = 'service_duration'
#: of a record's `issued`: everything open or accepted when it was issued, a mapping each
#: (`core.derivation.findings_at_issue`)
OPEN_FINDINGS = 'findings'
#: of a record's `issued`: what was made after the specification, for one issued by choice before
#: the end of its chain, a `name`, a `step` from 0 and a `sha256` each
EARLIER, MADE_AFTER = 'earlier', 'made_after'
#: of a step's quality entry: the margin it added, by its `name` and by the words the form showed
MARGIN = 'margin'
PRESET_LABEL = 'label'
#: of a record's `issued`: every other derivation the specification rests on, back to the field
#: records (`core.derivation_inputs.chain_of`)
CHAIN = 'chain'
#: of a record's `issued`: each sentence the sheet lists under Assumptions and Known Differences,
#: as a finding says it (`core.assumptions.at_issue`); absent where none had one
ASSUMPTIONS = 'assumptions'
#: of a record's `issued`: what a component's specification came from the system by
#: (`core.system_data.at_issue`); absent for one that rests on no map
SYSTEM_DATA = 'system_data'
#: of a step's quality entry: each event combined, with its `seconds` of service and its `share`
EVENTS_COUNTED = 'events_counted'
