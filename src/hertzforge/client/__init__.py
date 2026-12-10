"""A command-line tool and a Python library on the sds/1 protocol.

The library speaks to the control service and to the analysis service as the shell does:
`Client` (asynchronous) and `SyncClient` (blocking) open a connection, check the `hello`, send
requests and return their results, raise an error response as `ServiceError`, and deliver
events. `run_module` drives a control module's run from its setup to its end, and
`run_approved` an agent client's run from the hand-off through a person's approval to its end.
The command line is ``hertzforge client ...`` (`hertzforge.client.__main__`). See
`docs/client.md`.
"""

from .approvals import (
    NotApproved,
    check_agent_listener,
    request_approval,
    run_approved,
    wait_for_seat,
)
from .core import (
    ANALYSIS_URL,
    CONTROL_URL,
    URLS,
    Client,
    ConnectionProblem,
    Event,
    EventStream,
    Hello,
    ServiceError,
    Subscription,
    certificate_sha256,
    tls_context,
)
from .runs import MODULES, Module, module, read_outcome, run_module
from .sync import SyncClient, SyncEvents, SyncSubscription

__all__ = ['ANALYSIS_URL', 'CONTROL_URL', 'MODULES', 'URLS', 'Client', 'ConnectionProblem',
           'Event', 'EventStream', 'Hello', 'Module', 'NotApproved', 'ServiceError',
           'Subscription', 'SyncClient', 'SyncEvents', 'SyncSubscription', 'certificate_sha256',
           'check_agent_listener', 'module', 'read_outcome', 'request_approval', 'run_approved',
           'run_module', 'tls_context', 'wait_for_seat']
