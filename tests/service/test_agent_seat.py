"""The analysis service's agent listener: the station's seat setting read with the control
service's rules, TLS 1.3 with the client pinned by its certificate's fingerprint, each request
checked against the client's level, and agent connections dropped when the setting changes.

The setting folder is a test's own, owned by the account running the tests (as `SeatPaths`
allows a test to name); the certificates are made for the test with `openssl`."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys

import pytest

from hertzforge.client import Client, ConnectionProblem, ServiceError, certificate_sha256
from hertzforge.service import agent_levels, agent_listener, seat_setting
from hertzforge.service.agent_listener import for_service
from hertzforge.service.seat_setting import SeatPaths
from hertzforge.service.server import Service

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from recipe_runs import table_run

pytestmark = [
    pytest.mark.skipif(shutil.which('openssl') is None,
                       reason='openssl is needed to make the test certificates'),
    pytest.mark.skipif(sys.platform == 'win32',
                       reason='the analysis service honours no seat setting on Windows'),
]


def _certificate(folder, name):
    key, cert = folder / f'{name}.key', folder / f'{name}.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt',
                    'ec_paramgen_curve:prime256v1', '-nodes', '-days', '2', '-subj',
                    f'/CN={name}', '-keyout', str(key), '-out', str(cert)],
                   check=True, capture_output=True)
    return cert, key


@pytest.fixture(scope='module')
def certificates(tmp_path_factory):
    folder = tmp_path_factory.mktemp('tls')
    return {name: _certificate(folder, name)
            for name in ('station', 'planner', 'preparer', 'stranger')}


def _write(path, text, mode):
    path.write_text(text, encoding='utf-8')
    os.chmod(path, mode)


def setting(certificates, *, enabled=True, site_ceiling=3, clients=None, port=0):
    if clients is None:
        clients = [('planner', 1), ('preparer', 2)]
    return {'version': 1, 'enabled': enabled, 'site_ceiling': site_ceiling,
            'listen': f'127.0.0.1:{port}',
            'clients': [{'name': name, 'sha256': certificate_sha256(certificates[name][0]),
                         'ceiling': ceiling} for name, ceiling in clients]}


@pytest.fixture
def seat(tmp_path, certificates):
    """A seat folder as the admin command leaves one: 0755, the setting 0644, the password
    file 0600, the station's certificate and key."""
    folder = tmp_path / 'seat'
    folder.mkdir()
    os.chmod(folder, 0o755)
    _write(folder / 'seat.json', json.dumps(setting(certificates)), 0o644)
    _write(folder / 'seat_admin_password', '$argon2id$v=19$m=19456,t=2,p=1$x$y\n', 0o600)
    shutil.copy(certificates['station'][0], folder / 'seat_cert.pem')
    shutil.copy(certificates['station'][1], folder / 'seat_key.pem')
    os.chmod(folder / 'seat_key.pem', 0o600)
    return SeatPaths(folder, owners=(0, os.getuid()))


def go(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 60))


# ---- the setting ---------------------------------------------------------------------------

def test_no_setting_file_is_off(tmp_path):
    folder = tmp_path / 'none'
    folder.mkdir()
    summary = seat_setting.summary(SeatPaths(folder, owners=(os.getuid(),)))
    assert not summary.enabled and summary.problem is None and not summary.present


def test_a_good_setting_is_on(seat, certificates):
    summary = seat_setting.summary(seat)
    assert summary.enabled and summary.site_ceiling == 3
    assert summary.client(certificate_sha256(certificates['planner'][0])).ceiling == 1
    assert summary.client(certificate_sha256(certificates['stranger'][0])) is None


@pytest.mark.parametrize('fault, said', [
    ('file_group_writable', 'can be written by its group or by others'),
    ('folder_writable', 'can be written by its group or by others'),
    ('owner', 'not by root'),
    ('link', 'is not a plain file'),
    ('unknown_member', 'does not read: "analysis_port"'),
    ('no_password', 'has no admin password'),
    ('password_readable', 'can be read by its group or by others'),
    ('bad_fingerprint', 'not 64 lowercase hex digits'),
])
def test_a_setting_that_breaks_the_rules_is_not_honoured(seat, certificates, fault, said):
    paths = seat
    if fault == 'file_group_writable':
        os.chmod(seat.file, 0o664)
    elif fault == 'folder_writable':
        os.chmod(seat.folder, 0o777)
    elif fault == 'owner':
        paths = SeatPaths(seat.folder, owners=(0,))
    elif fault == 'link':
        os.rename(seat.file, seat.folder / 'real.json')
        os.symlink(seat.folder / 'real.json', seat.file)
    elif fault == 'unknown_member':
        _write(seat.file, json.dumps({**setting(certificates), 'analysis_port': 1}), 0o644)
    elif fault == 'no_password':
        os.remove(seat.password)
    elif fault == 'password_readable':
        os.chmod(seat.password, 0o644)
    elif fault == 'bad_fingerprint':
        bad = setting(certificates)
        bad['clients'][0]['sha256'] = bad['clients'][0]['sha256'].upper()
        _write(seat.file, json.dumps(bad), 0o644)
    summary = seat_setting.summary(paths)
    assert not summary.enabled and summary.present
    assert said in summary.problem, summary.problem


def test_the_service_never_writes_the_setting(seat):
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in seat.folder.iterdir()}

    async def check():
        agent = for_service(Service(workers=1), seat)
        await agent.refresh()
        await agent._unbind()

    go(check())
    assert {p.name: (p.stat().st_mtime_ns, p.read_bytes())
            for p in seat.folder.iterdir()} == before


def test_the_analysis_port_is_the_one_after_the_controls():
    assert seat_setting.analysis_address(('127.0.0.1', 8794)) == ('127.0.0.1', 8795)
    with pytest.raises(ValueError):
        seat_setting.analysis_address(('127.0.0.1', 65535))


# ---- the listener --------------------------------------------------------------------------

async def _open(seat_paths, service=None):
    agent = for_service(service or Service(workers=1), seat_paths)
    await agent.refresh()
    assert agent.address is not None, agent.last_error
    return agent, f'wss://127.0.0.1:{agent.address[1]}/'


def _client(url, certificates, who):
    cert, key = certificates[who]
    return Client(url, cert=cert, key=key, server_cert=certificates['station'][0],
                  service='analysis', open_timeout=5)


def test_an_agent_over_tls_runs_a_recipe_and_gets_a_verdict_with_evidence(seat, certificates,
                                                                          tmp_path):
    run = table_run(str(tmp_path / 'run'))

    async def check():
        agent, url = await _open(seat)
        try:
            async with _client(url, certificates, 'planner') as client:
                return await client.call('recipe.run', {
                    'id': 'setup.in_axis_polarity', 'version': 1, 'run': run})
        finally:
            await agent._unbind()

    verdict = go(check())
    assert verdict['verdict'] == 'pass' and verdict['judged_by'].endswith('(code)')
    assert verdict['data']['run_folder'] == os.path.abspath(run)
    assert len(verdict['data']['stream_sha256']) == 64
    first = verdict['checks'][0]
    assert {'criterion', 'measured', 'test', 'limit', 'result', 'channel'} <= set(first)


def test_a_plan_level_agent_is_refused_a_write(seat, certificates, tmp_path):
    recipe = json.loads((seat_setting.Path(__file__).resolve().parents[2] / 'src' / 'hertzforge'
                         / 'recipes' / 'builtin' / 'setup.in_axis_polarity.json').read_text())
    recipe['id'] = 'lab.in_axis_polarity'
    os.environ['HERTZFORGE_DATA_ROOT'] = str(tmp_path / 'data')

    async def check():
        agent, url = await _open(seat)
        out = {}
        try:
            async with _client(url, certificates, 'planner') as client:
                for method, params in (('recipe.save', {'recipe': recipe}),
                                       ('tables.save', {'path': str(tmp_path / 't.csv')}),
                                       ('runs.delete', {'folder': str(tmp_path)}),
                                       ('files.choose', {'purpose': 'open'}),
                                       ('op.run', {'op': 'project.save_as', 'params': {}})):
                    with pytest.raises(ServiceError) as refused:
                        await client.call(method, params)
                    out[method] = (refused.value.code, refused.value.message)
                out['list'] = await client.call('recipe.list')
            async with _client(url, certificates, 'preparer') as client:
                out['saved'] = await client.call('recipe.save', {'recipe': recipe})
        finally:
            await agent._unbind()
        return out

    try:
        out = go(check())
    finally:
        os.environ.pop('HERTZFORGE_DATA_ROOT', None)
    assert out['recipe.save'] == ('refused', ('recipe.save needs level 2 (prepare); agent '
                                              '"planner" holds level 1 (plan)'))
    assert out['tables.save'][0] == 'refused' and 'level 2' in out['tables.save'][1]
    assert "a person's alone" in out['runs.delete'][1]
    assert "a person's alone" in out['files.choose'][1]
    assert 'op.run needs level 2' in out['op.run'][1]
    assert any(r['id'] == 'setup.signature' for r in out['list']['recipes'])
    # the write itself is refused, not the recipe: a Prepare agent keeps it
    assert out['saved']['id'] == 'lab.in_axis_polarity'
    assert (tmp_path / 'data' / 'recipes' / 'lab.in_axis_polarity' / 'v1.json').is_file()


def test_the_site_ceiling_caps_a_clients_own(seat, certificates):
    _write(seat.file, json.dumps(setting(certificates, site_ceiling=0)), 0o644)

    async def check():
        agent, url = await _open(seat)
        try:
            async with _client(url, certificates, 'preparer') as client:
                with pytest.raises(ServiceError, match='holds level 0'):
                    await client.call('recipe.run', {'id': 'setup.signature', 'version': 1,
                                                     'run': '/nowhere'})
                return await client.call('catalog.list')
        finally:
            await agent._unbind()

    assert go(check())['operations']


@pytest.mark.parametrize('who', ['stranger', 'none'])
def test_a_client_not_installed_is_refused_at_the_handshake(seat, certificates, who):
    async def check():
        agent, url = await _open(seat)
        try:
            if who == 'none':
                client = Client(url, server_cert=certificates['station'][0], open_timeout=5)
            else:
                client = _client(url, certificates, who)
            with pytest.raises(ConnectionProblem):
                await client.open()
                await client.call('catalog.list')
        finally:
            await agent._unbind()

    go(check())



def _handshake(server_context, cert, key, highest=None):
    """A TLS handshake in memory between the listener's context and a client presenting
    `cert` (and offering TLS no higher than `highest`); True when both ends finish it, the
    server's error otherwise."""
    from OpenSSL import SSL
    client_context = SSL.Context(SSL.TLS_METHOD)
    if highest is not None:
        client_context.set_max_proto_version(highest)
    client_context.use_certificate_file(str(cert))
    client_context.use_privatekey_file(str(key))
    server = SSL.Connection(server_context, None)
    server.set_accept_state()
    client = SSL.Connection(client_context, None)
    client.set_connect_state()
    done = {'server': False, 'client': False}
    for _ in range(20):
        for name, end, other in (('client', client, server), ('server', server, client)):
            if not done[name]:
                try:
                    end.do_handshake()
                    done[name] = True
                except SSL.WantReadError:
                    pass
                except SSL.Error as error:
                    if name == 'server':
                        return error
                    raise
            try:
                other.bio_write(end.bio_read(65536))
            except SSL.WantReadError:
                pass
        if all(done.values()):
            # a TLS 1.3 server checks the client's certificate as its last handshake step
            return True
    raise AssertionError('the handshake neither finished nor failed')


def test_the_handshake_itself_refuses_a_certificate_not_installed(seat, certificates):
    """The verify callback alone: the listener's context, with the station's key, fails the
    handshake for a certificate whose fingerprint is not installed."""
    installed = {certificate_sha256(certificates['planner'][0])}
    context = agent_listener.tls_context(seat, lambda fp: fp in installed)
    assert _handshake(context, *certificates['planner']) is True
    refused = _handshake(context, *certificates['stranger'])
    assert refused is not True and 'certificate' in str(refused).lower()



def test_the_handshake_itself_refuses_tls_below_1_3(seat, certificates):
    from OpenSSL import SSL
    context = agent_listener.tls_context(seat, lambda _fp: True)
    assert _handshake(context, *certificates['planner'], SSL.TLS1_3_VERSION) is True
    assert _handshake(context, *certificates['planner'], SSL.TLS1_2_VERSION) is not True

def test_a_client_past_the_handshake_is_still_checked_against_the_setting(
        seat, certificates, monkeypatch):
    """The check after the handshake alone: with the handshake letting any certificate
    through, a client the setting does not install is still refused."""
    made = agent_listener.tls_context
    monkeypatch.setattr(agent_listener, 'tls_context', lambda paths, _installed: made(
        paths, lambda _fp: True))

    async def check():
        agent, url = await _open(seat)
        try:
            with pytest.raises(ConnectionProblem):
                client = _client(url, certificates, 'stranger')
                await client.open()
                await client.call('catalog.list', timeout=5)
            planner = _client(url, certificates, 'planner')
            await planner.open()
            assert (await planner.call('catalog.list'))['operations']
            await planner.close()
        finally:
            await agent._unbind()

    go(check())

def test_a_client_removed_while_connected_is_dropped_and_seat_off_closes_the_listener(
        seat, certificates):
    async def check():
        agent, url = await _open(seat)
        try:
            planner = _client(url, certificates, 'planner')
            preparer = _client(url, certificates, 'preparer')
            await planner.open()
            await preparer.open()
            await planner.call('catalog.list')
            # the planner is removed: it is dropped, the preparer stays
            _write(seat.file, json.dumps(setting(certificates, clients=[('preparer', 2)])),
                   0o644)
            await agent.refresh()
            with pytest.raises(ConnectionProblem):
                await planner.call('catalog.list', timeout=5)
            assert (await preparer.call('catalog.list'))['operations']
            # the seat off: the preparer is dropped and the listener closes
            _write(seat.file, json.dumps(setting(certificates, enabled=False)), 0o644)
            await agent.refresh()
            with pytest.raises(ConnectionProblem):
                await preparer.call('catalog.list', timeout=5)
            assert agent.address is None
            with pytest.raises(ConnectionProblem):
                await _client(url, certificates, 'preparer').open()
            await planner.close()
            await preparer.close()
        finally:
            await agent._unbind()

    go(check())


def test_a_setting_that_breaks_the_rules_opens_no_listener(seat):
    os.chmod(seat.file, 0o666)

    async def check():
        agent = for_service(Service(workers=1), seat)
        await agent.refresh()
        return agent.address, agent.summary

    address, summary = go(check())
    assert address is None and not summary.enabled


@pytest.mark.parametrize('handshake_allows_1_2', [False, True])
def test_tls_below_1_3_is_refused(seat, certificates, monkeypatch, handshake_allows_1_2):
    """Refused at the handshake; and, were the handshake to allow it, by the check after."""
    import ssl
    if handshake_allows_1_2:
        from OpenSSL import SSL
        made = agent_listener.tls_context

        def relaxed(paths, installed):
            context = made(paths, installed)
            context.set_min_proto_version(SSL.TLS1_2_VERSION)
            return context

        monkeypatch.setattr(agent_listener, 'tls_context', relaxed)

    async def check():
        agent, url = await _open(seat)
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.load_verify_locations(cafile=str(certificates['station'][0]))
            context.maximum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(*map(str, certificates['preparer']))
            with pytest.raises(ConnectionProblem):
                await Client(url, ssl=context, open_timeout=5).open()
        finally:
            await agent._unbind()

    go(check())


def test_a_persons_connection_is_not_checked(tmp_path):
    """People's loopback listener is unchanged: a connection with no agent is not checked by
    level, so a person may still call what no agent may."""
    from hertzforge.service.server import start

    async def check():
        service = Service(workers=1)
        server = await start(service, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        try:
            async with Client(f'ws://127.0.0.1:{port}/', service='analysis') as client:
                with pytest.raises(ServiceError) as error:
                    await client.call('runs.delete', {'folder': str(tmp_path / 'no_run'),
                                                      'dry_run': True})
                return error.value.code, error.value.message
        finally:
            server.close()
            await server.wait_closed()
            service.close()

    code, message = go(check())
    # the request reached the method (which found no run there), not a level check
    assert agent_levels.METHODS['runs.delete'] is agent_levels.PERSON_ONLY
    assert "a person's alone" not in message and code in ('not_found', 'refused'), message


def test_an_agent_may_not_name_the_seat_folder(seat, certificates, tmp_path):
    link = tmp_path / 'innocent.pem'
    os.symlink(seat.key, link)
    hard = tmp_path / 'hard.pem'
    os.link(seat.cert, hard)

    async def check():
        agent, url = await _open(seat)
        said = []
        try:
            async with _client(url, certificates, 'preparer') as client:
                for path in (str(seat.key), str(link), str(hard), str(seat.folder),
                             str(seat.folder / '..' / seat.folder.name / 'seat.json'),
                             '/dev/fd/3'):
                    with pytest.raises(ServiceError) as refused:
                        await client.call('tables.load', {'path': path, 'kind': 'table'})
                    said.append(refused.value.message)
                # nested in a recipe's inputs too
                with pytest.raises(ServiceError, match='seat setting folder'):
                    await client.call('recipe.run', {'id': 'setup.signature', 'version': 1,
                                                     'run': str(tmp_path),
                                                     'inputs': {'reference_run': str(link)}})
        finally:
            await agent._unbind()
        return said

    said = go(check())
    assert all('seat setting folder' in one for one in said), said
