"""The service stopped by a signal, as a person at a terminal or a system stops it: every change it
answered is in the recovery copy, and a second signal ends it at once."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import subprocess
import sys

import pytest
from websockets.asyncio.client import connect

from hertzforge import Project

from .test_server import Client as Wire

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='signals are sent as POSIX sends them')

#: the service's own entry point on a disk that takes this long for each copy, in seconds; the
#: file is there once that time has passed, so a copy that is not there is still being written
SLOW = '''
import sys, time
from hertzforge.service import recovery
from hertzforge.service.__main__ import main
write = recovery.write_copy
def slowly(project, path):
    time.sleep(float(sys.argv[1]))
    write(project, path)
recovery.write_copy = slowly
sys.exit(main(['--port', '0']))
'''


@pytest.fixture(params=[1.0])
def serving(tmp_path, request):
    """The service in a process of its own on a data folder of the test's, and its port. A copy
    takes a second on its disk, or what the test asks for."""
    service = subprocess.Popen(
        [sys.executable, '-c', SLOW, str(request.param)],
        env={**os.environ, 'HERTZFORGE_DATA_ROOT': str(tmp_path)},
        stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    for line in service.stderr:
        if 'listening on ws' in line:
            break
    yield service, int(re.search(r':(\d+)/', line)[1]), tmp_path
    if service.poll() is None:
        service.kill()
    service.wait(10)
    service.stderr.close()


@pytest.mark.parametrize('number', ['SIGTERM', 'SIGINT'])
def test_what_was_answered_is_kept_when_it_is_stopped(serving, number):
    service, port, data = serving
    names = ['One', 'Two', 'Three']

    async def work():
        async with connect(f'ws://127.0.0.1:{port}', max_size=None) as socket:
            await socket.recv()
            page = Wire(socket)
            await page.call('project.claim', {'session': 'page'})
            for name in names:
                answer = await page.call('op.run', {'op': 'project.new_environment',
                                                    'params': {'name': name}})
                assert 'result' in answer, answer
            service.send_signal(getattr(signal, number))
            await asyncio.wait_for(socket.wait_closed(), 20)

    asyncio.run(work())
    assert service.wait(20) == 0
    assert 'cannot schedule new futures' not in service.stderr.read()
    (copy,) = (data / 'recovery').glob('*.recovery.hforge')
    assert sorted(Project.open(copy)) == sorted(names)


@pytest.mark.parametrize('serving', [60.0], indirect=True)
def test_a_second_signal_ends_it_while_it_is_still_writing_its_copies(serving):
    """A copy takes a minute on this disk, so the service is still stopping when the second
    signal comes, however busy the machine. Without one to write it ends by itself in a fifth
    of a second, also with a client that does not answer the close, and the second signal
    would have to arrive inside that. It says that it is stopping when the first signal comes,
    not when the copy is written."""
    service, port, data = serving

    async def work():
        async with connect(f'ws://127.0.0.1:{port}', max_size=None) as socket:
            await socket.recv()
            page = Wire(socket)
            await page.call('project.claim', {'session': 'page'})
            answer = await page.call('op.run', {'op': 'project.new_environment',
                                                'params': {'name': 'One'}})
            assert 'result' in answer, answer
            service.send_signal(signal.SIGINT)
            # the loop is held, so this client answers nothing
            assert any('stop it again' in line for line in service.stderr)
            assert not list(data.glob('recovery/*.recovery.hforge')), 'said once the copy was written'
            service.send_signal(signal.SIGINT)
            # well inside the minute the copy takes
            assert service.wait(30) == 128 + signal.SIGINT

    asyncio.run(work())
