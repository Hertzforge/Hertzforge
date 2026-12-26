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
from hertzforge.service import agent_levels, agent_listener, agent_paths, seat_setting
from hertzforge.service.agent_listener import for_service
from hertzforge.service.seat_lease import SeatLease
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


@pytest.fixture(autouse=True)
def data_root(tmp_path, monkeypatch):
    """The service's data folder, the one place an agent may name files."""
    root = tmp_path / 'data'
    root.mkdir()
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(root))
    return root


class Held:
    """The station's seat as the control service would tell it, without one: held by every
    agent at `level` (or by none when `level` is None)."""

    def __init__(self, level=3):
        self.level = level
        self.asked = []

    async def standing(self, name):
        self.asked.append(name)
        return (False, None) if self.level is None else (True, self.level)

    async def close(self):
        pass


class Control:
    """A control service on loopback that answers `session.state` with `state`, as the real
    one does: who holds the seat and, for an agent, at what level."""

    def __init__(self):
        self.state = {'role': 'observer', 'controller': None}
        self.server = None
        self.url = None

    def held_by(self, name, level):
        self.state = {'role': 'observer', 'controller': {'name': name, 'present': True},
                      'holder_kind': 'agent', 'level': level, 'scope': 'run',
                      'handed_by': 'Shell'}

    def person(self, name='Shell'):
        self.state = {'role': 'observer', 'controller': {'name': name, 'present': True}}

    async def __aenter__(self):
        from websockets.asyncio.server import serve

        async def handler(socket):
            await socket.send(json.dumps({'type': 'hello', 'protocol': 'sds/1',
                                          'service': 'control', 'version': '0',
                                          'interface': '1.1'}))
            async for frame in socket:
                message = json.loads(frame)
                await socket.send(json.dumps({'type': 'response', 'id': message['id'],
                                              'result': self.state}))

        self.server = await serve(handler, '127.0.0.1', 0)
        self.url = f'ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/'
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()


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

async def _open(seat_paths, service=None, lease=None):
    agent = for_service(service or Service(workers=1), seat_paths,
                        lease if lease is not None else Held())
    await agent.refresh()
    assert agent.address is not None, agent.last_error
    return agent, f'wss://127.0.0.1:{agent.address[1]}/'


def _client(url, certificates, who):
    cert, key = certificates[who]
    return Client(url, cert=cert, key=key, server_cert=certificates['station'][0],
                  service='analysis', open_timeout=5)


def test_an_agent_over_tls_runs_a_recipe_and_gets_a_verdict_with_evidence(seat, certificates,
                                                                          data_root):
    run = table_run(str(data_root / 'run'))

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

    out = go(check())
    assert out['recipe.save'][0] == 'refused'
    assert out['recipe.save'][1].startswith('recipe.save needs level 2 (prepare); agent '
                                            '"planner" holds level 1 (plan). You may ')
    assert out['tables.save'][0] == 'refused' and 'level 2' in out['tables.save'][1]
    assert "a person's alone" in out['runs.delete'][1]
    assert "a person's alone" in out['files.choose'][1]
    assert 'op.run needs level 2' in out['op.run'][1]
    assert any(r['id'] == 'setup.signature' for r in out['list']['recipes'])
    # the write itself is refused, not the recipe: a Prepare agent keeps it
    assert out['saved']['id'] == 'lab.in_axis_polarity'
    assert (tmp_path / 'data' / 'recipes' / 'lab.in_axis_polarity' / 'v1.json').is_file()


def test_what_an_agent_derives_is_recorded_as_its_own_and_not_issued(seat, certificates):
    steps = (('project.new_environment', {}),
             ('project.add_environment_event', {'event': 'Cruise', 'kind': 'random',
                                                'duration_s': 60.0}),
             ('project.start_derivation', {'event': 'Cruise', 'name': 'Record'}),
             ('project.add_derivation_step', {'stage': 'screen', 'operation': 'a.b',
                                      'params': '{"x": 1}'}))

    async def check():
        agent, url = await _open(seat)
        try:
            async with _client(url, certificates, 'planner') as client:
                for op, params in steps:
                    out = await client.call('op.run', {'op': op, 'params': params})
            async with _client(url, certificates, 'preparer') as client:
                with pytest.raises(ServiceError) as refused:
                    await client.call('op.run', {'op': 'project.issue_derivation',
                                                 'params': {'by': 'A. Person'}})
            return out['views'][0], refused.value
        finally:
            await agent._unbind()

    view, refused = go(check())
    assert view['rows'][0][view['columns'].index('Chosen')] == 'x (agent planner)'
    assert "project.issue_derivation is a person's alone" in refused.message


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


def _dated(folder, begins, ends):
    """A certificate of a client's own that holds between these days from now, and its key."""
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key, now = ec.generate_private_key(ec.SECP256R1()), dt.datetime.now(dt.UTC)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'planner')])
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now + dt.timedelta(days=begins))
            .not_valid_after(now + dt.timedelta(days=ends)).sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    cert, held = folder / 'c.pem', folder / 'c.key'
    cert.write_bytes(made.public_bytes(pem))
    held.write_bytes(key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cert, held


@pytest.mark.parametrize(('begins', 'ends', 'taken'), [(-1, 5, True), (-30, -2, False),
                                                       (5, 9, False)])
def test_the_handshake_itself_refuses_a_certificate_out_of_its_dates(seat, tmp_path, begins, ends,
                                                                     taken, caplog):
    """An installed one, by days from now."""
    made = _dated(tmp_path, begins, ends)
    context = agent_listener.tls_context(seat, lambda _fp: True)
    said = _handshake(context, *made)
    assert (said is True) == taken, said
    # the service's log says how it is renewed
    assert ('add-client' in caplog.text) != taken


def test_a_client_whose_certificate_has_expired_is_told_how_to_renew_it(seat, certificates,
                                                                        tmp_path):
    cert, key = _dated(tmp_path, -30, -2)
    held = {**certificates, 'planner': (cert, key)}
    _write(seat.file, json.dumps(setting(held)), 0o644)

    async def check():
        agent, url = await _open(seat)
        try:
            client = _client(url, held, 'planner')
            with pytest.raises(ConnectionProblem, match='outside its dates.*seat add-client'):
                await client.open()
            stranger = _client(url, held, 'stranger')
            with pytest.raises(ConnectionProblem) as refused:
                await stranger.open()
            assert 'dates' not in str(refused.value)
        finally:
            await agent._unbind()

    go(check())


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


# ---- files only inside the data folder -----------------------------------------------------

def _refusal(client, method, params):
    async def call():
        with pytest.raises(ServiceError) as refused:
            await client.call(method, params)
        return refused.value
    return call()


def test_an_agent_names_files_only_inside_the_data_folder(seat, certificates, data_root,
                                                           tmp_path):
    """Reads and writes alike, whatever the request calls its path, links followed."""
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'notes.txt').write_text('t,x\n0,1\n')
    run = table_run(str(data_root / 'run'))
    os.symlink(outside, data_root / 'way_out')
    os.symlink(outside / 'not_yet.csv', data_root / 'dangling.csv')

    async def check():
        agent, url = await _open(seat)
        said = {}
        try:
            async with _client(url, certificates, 'preparer') as client:
                for name, method, params in (
                        # reads
                        ('recipe run', 'recipe.run', {'id': 'setup.in_axis_polarity',
                                                      'version': 1, 'run': str(outside)}),
                        ('recipe input', 'recipe.run', {
                            'id': 'setup.signature', 'version': 1, 'run': run,
                            'inputs': {'reference_run': str(outside)}}),
                        ('text preview', 'op.run', {'op': 'project.text_preview', 'params': {
                            'path': str(outside / 'notes.txt')}}),
                        ('drive inspect', 'drive.inspect', {'path': str(outside / 'notes.txt')}),
                        ('import', 'project.import', {'path': str(outside / 'notes.txt')}),
                        ('through a link', 'tables.load', {
                            'path': str(data_root / 'way_out' / 'notes.txt'), 'kind': 'table'}),
                        ('dot dot', 'tables.load', {
                            'path': str(data_root / '..' / 'outside' / 'notes.txt'),
                            'kind': 'table'}),
                        ('home', 'tables.load', {'path': '~/notes.txt', 'kind': 'table'}),
                        # writes
                        ('save as', 'op.run', {'op': 'project.save_as', 'params': {
                            'path': str(outside / 'p.hforge')}}),
                        ('table', 'tables.save', {'kind': 'table', 'columns': ['x'],
                                                  'rows': [[1]], 'path': str(outside / 't.csv')}),
                        ('dangling link', 'tables.save', {
                            'kind': 'table', 'columns': ['x'], 'rows': [[1]],
                            'path': str(data_root / 'dangling.csv')}),
                        ('report export', 'report.export', {'path': str(outside / 'r.pdf')}),
                        ('drive convert', 'drive.convert', {'path': run, 'out': str(outside)}),
                        ('reports from runs', 'op.run', {
                            'op': 'project.reports_from_runs',
                            'params': {'runs': f'{run}\n{outside}'}})):
                    said[name] = await _refusal(client, method, params)
                inside = await client.call('recipe.run', {'id': 'setup.in_axis_polarity',
                                                          'version': 1, 'run': run})
        finally:
            await agent._unbind()
        return said, inside

    said, inside = go(check())
    assert inside['verdict'] == 'pass'
    wrong = {n: (e.reason, e.message) for n, e in said.items()
             if e.reason != 'path_outside_data_root'}
    assert not wrong, wrong
    assert said['recipe input'].detail['param'] == 'inputs.reference_run'
    assert said['text preview'].detail['param'] == 'params.path'
    assert said['reports from runs'].detail['path'] == str(outside)
    assert not any(outside.glob('*.csv')) and not (outside / 'p.hforge').exists()
    assert not (outside / 'not_yet.csv').exists()


def test_a_path_is_found_wherever_it_is_and_whatever_it_is_called(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'here.csv').write_text('x')
    found = agent_paths.named_paths({
        'op': 'project.plot', 'params': {
            'geometry': '/etc/hosts', 'records': ['a', 'b'], 'units': 'm/s^2',
            'search': '/one;/two', 'title': 'Run 3/4', 'file': 'here.csv',
            'nested': [{'pair_path': 'relative.csv'}], 'text': 'two words', 'drive': 'C:\\x'}})
    assert sorted(found) == sorted([
        ('params.geometry', '/etc/hosts'), ('params.search', '/one'), ('params.search', '/two'),
        ('params.file', 'here.csv'), ('params.nested[0].pair_path', 'relative.csv'),
        ('params.drive', 'C:\\x')])
    root = tmp_path / 'root'
    root.mkdir()
    assert agent_paths.inside_roots(str(root / 'new' / 'file.csv'), [str(root)])
    assert not agent_paths.inside_roots('root/file.csv', [str(root)])
    assert not agent_paths.inside_roots(str(root / '..' / 'root' / 'f'), [str(root)])
    assert not agent_paths.inside_roots(str(tmp_path / 'rootless'), [str(root)])
    assert not agent_paths.inside_roots(str(root / 'f'), [str(tmp_path / 'missing')])


# ---- the station's seat --------------------------------------------------------------------

def test_an_agent_without_the_seat_may_only_read(seat, certificates, data_root):
    run = table_run(str(data_root / 'run'))
    recipe_run = {'id': 'setup.in_axis_polarity', 'version': 1, 'run': run}

    async def check():
        async with Control() as control:
            agent, url = await _open(seat, lease=SeatLease(control.url, retry_s=0))
            said = {}
            try:
                async with _client(url, certificates, 'preparer') as client:
                    # held by another agent: reads only
                    control.held_by('planner', 1)
                    said['listed'] = await client.call('recipe.list')
                    said['other'] = await _refusal(client, 'recipe.run', recipe_run)
                    # held by a person: the same, even a person who took the agent's name
                    control.person()
                    said['person'] = await _refusal(client, 'recipe.run', recipe_run)
                    control.person('preparer')
                    said['namesake'] = await _refusal(client, 'recipe.run', recipe_run)
                    # handed to it at Plan: it plans, and may not write above what it holds
                    control.held_by('preparer', 1)
                    said['held'] = (await client.call('recipe.run', recipe_run))['verdict']
                    said['above'] = await _refusal(client, 'recipe.save', {'recipe': {}})
                    # taken back: the next request is refused
                    control.person()
                    said['taken'] = await _refusal(client, 'recipe.run', recipe_run)
            finally:
                await agent._unbind()
            return said

    said = go(check())
    assert said['listed']['recipes']
    for name in ('other', 'person', 'namesake', 'taken'):
        assert said[name].reason == 'not_controller', (name, said[name].message)
        assert 'does not hold the station\'s seat' in said[name].message
    assert said['held'] == 'pass'
    assert said['above'].reason == 'level_too_low' and 'holds level 1' in said['above'].message


def test_a_write_that_waited_while_the_seat_was_taken_back_is_not_done(seat, certificates,
                                                                       data_root, monkeypatch):
    """The seat is asked for again at the write: a request admitted before a person took the seat
    back waits for the project, and one whose file is finished has not put it in place."""
    from hertzforge.io import atomic
    from hertzforge.service import server

    made, held = [], Held(2)
    begin = server.Connection.__init__

    def kept(self, *args, **kwargs):
        begin(self, *args, **kwargs)
        made.append(self)

    monkeypatch.setattr(server.Connection, '__init__', kept)
    flushed = atomic._flushed

    async def check():
        agent, url = await _open(seat, Service(workers=1), held)
        try:
            async with _client(url, certificates, 'preparer') as client:
                await client.call('op.run', {'op': 'project.new_environment',
                                             'params': {'name': 'Life'}})
                lock = made[-1].project_lock
                await lock.acquire()
                asked = len(held.asked)
                saving = asyncio.create_task(client.call(
                    'project.save', {'path': str(data_root / 'late.hforge')}))
                while len(held.asked) == asked:
                    await asyncio.sleep(0.01)
                held.level = None
                lock.release()
                with pytest.raises(ServiceError, match='nothing was written') as refusal:
                    await saving
                assert refusal.value.reason == 'not_controller'
                # taken back while the file is being written
                held.level = 2

                def taken_back(path):
                    flushed(path)
                    held.level = None

                monkeypatch.setattr(atomic, '_flushed', taken_back)
                for method, params in (
                        ('project.save', {'path': str(data_root / 'late.hforge')}),
                        ('tables.save', {'path': str(data_root / 'late.csv'),
                                         'kind': 'breakpoints', 'table_kind': 'random_profile',
                                         'columns': ['freq_hz', 'psd_g2_hz'],
                                         'rows': [[20.0, 0.01], [2000.0, 0.01]]})):
                    held.level = 2
                    with pytest.raises(ServiceError, match='nothing was written'):
                        await client.call(method, params)
                monkeypatch.setattr(atomic, '_flushed', flushed)
                assert os.listdir(data_root) in ([], ['recovery'])
                # and with the seat in hand it is written
                held.level = 2
                await client.call('project.save', {'path': str(data_root / 'late.hforge')})
                assert (data_root / 'late.hforge').exists()
        finally:
            await agent._unbind()

    go(check())


def test_whatever_a_request_runs_is_run_for_who_asked(data_root, monkeypatch):
    """Files of runs, tables and drives too, whose modules ask nobody who it was."""
    from hertzforge import Project
    from hertzforge.service import acting, drive_files, fitting, run_files, table_files

    from .specify_clients import Client as Asking

    seen = {}
    for module, method in ((run_files, 'runs.data_folder'), (table_files, 'tables.load'),
                           (drive_files, 'drive.inspect'), (fitting, 'fit.start')):
        name = 'start' if module is fitting else 'request'

        def told(*_args, method=method, **_kwargs):
            seen[method] = acting.agent()
            raise ValueError('seen')

        monkeypatch.setattr(module, name, told)
        for agent in ('Helper', None):
            Asking(Project('T'), agent).ask(method)
            assert seen.pop(method) == agent, method


def test_with_no_control_service_an_agent_plans_but_does_not_write(seat, certificates,
                                                                   data_root):
    import socket as sockets
    with sockets.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    run = table_run(str(data_root / 'run'))

    async def check():
        agent, url = await _open(seat, lease=SeatLease(f'ws://127.0.0.1:{port}/', timeout=1))
        try:
            async with _client(url, certificates, 'preparer') as client:
                planned = await client.call('recipe.run', {'id': 'setup.in_axis_polarity',
                                                           'version': 1, 'run': run})
                refused = await _refusal(client, 'recipe.save', {'recipe': {}})
        finally:
            await agent._unbind()
        return planned, refused

    planned, refused = go(check())
    assert planned['verdict'] == 'pass'
    assert refused.reason == 'not_controller' and 'cannot be reached' in refused.message


def test_refusals_name_their_reason_as_the_control_service_does():
    from hertzforge.service.protocol import ProtocolError
    cases = (((1, 'a', 'files.choose', {}), 'person_only'),
             ((1, 'a', 'recipe.save', {}), 'level_too_low'),
             ((1, 'a', 'project.brand_new', {}), 'unclassified'),
             ((3, 'a', 'recipe.run', {}, False), 'not_controller'),
             ((3, 'a', 'recipe.save', {}, None), 'not_controller'))
    for args, reason in cases:
        with pytest.raises(ProtocolError) as error:
            agent_levels.admit(*args)
        assert error.value.reason == reason, args
    agent_levels.admit(0, 'a', 'recipe.list', {}, False)
    agent_levels.admit(1, 'a', 'recipe.run', {}, None)
