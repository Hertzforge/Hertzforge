# The Reference Client

A scripted agent client with no model. It shows, in one short file, how a program works a
Hertzforge station through the agent seat, and the repository's tests run it against the
simulator.

It runs one Random test from start to end on one connection:

1. Connects to the station's agent listener with its own certificate (TLS 1.3, the station
   checked by its pinned certificate).
2. Waits for a person to hand it the seat.
3. Asks for a run of the setup it was given (`seat.request`) and waits for a person to set
   "Setup is ready" and approve it.
4. Configures and starts the run. At the review hold after system identification it reads the
   identification's coherence and proceeds only when its mean over the band reaches the
   threshold; otherwise it stops the run there, before anything drives at test level.
5. Reads the run's outcome and writes a summary.

## Running It

It needs the `hertzforge` Python package (its client library) and nothing else.

```
python reference_client.py --setup random.json --coherence 0.9 \
    --url wss://<station address>:8794/ --cert agent_cert.pem --key agent_key.pem \
    --server-cert station_cert.pem
```

The address and the certificates may come from the environment instead: `HERTZFORGE_URL`,
`HERTZFORGE_CLIENT_CERT`, `HERTZFORGE_CLIENT_KEY` and `HERTZFORGE_SERVER_CERT`. The station's
administrator installs this client's certificate and turns the agent seat on first
(`docs/agent-seat.md`, "The Agent Box").

It writes one JSON document to the standard output (the request, the coherence it read, whether
it proceeded, how the run ended, its record and its outcome summary) and its progress to the
standard error.

| Exit | Meaning |
|---|---|
| 0 | The run completed |
| 1 | The service answered with an error |
| 2 | The command line was wrong |
| 3 | The station could not be reached, or the connection was lost |
| 4 | The run ended other than completed |
| 5 | The coherence was under the threshold: the run was stopped at the review hold |
| 6 | No answer in time (the seat, the approval or the run) |
| 7 | The request was declined, or voided before the run started |

## Where It Ships

The reference client is a separate optional download, packaged as an archive of its own. It is
not part of the station installer: a station needs no agent client, and an agent client runs on
a computer of its own, never on the station.
