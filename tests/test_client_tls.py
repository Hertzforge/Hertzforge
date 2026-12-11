"""The client over TLS (`wss://`), as an agent computer reaches a station's agent listener: the
client presents its certificate, trusts only the listener's pinned certificate, and is refused
without either. The listener here is a test server in this process that requires a client
certificate; the certificates are made for the test with `openssl`."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import ssl
import subprocess

import pytest
from websockets.asyncio.server import serve

from hertzforge.client import Client, ConnectionProblem, certificate_sha256
from hertzforge.client.__main__ import main
from hertzforge.service import frames

pytestmark = pytest.mark.skipif(shutil.which('openssl') is None,
                                reason='openssl is needed to make the test certificates')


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
            for name in ('station', 'agent', 'stranger', 'impostor')}


@contextlib.asynccontextmanager
async def listener(certificates):
    """A TLS 1.3 listener with the station's certificate, accepting only the agent's."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(*map(str, certificates['station']))
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=str(certificates['agent'][0]))
    peers = []

    async def handler(socket):
        der = socket.transport.get_extra_info('ssl_object').getpeercert(binary_form=True)
        peers.append(der)
        await socket.send(frames.encode_text({'type': 'hello', 'protocol': 'sds/1',
                                              'service': 'control', 'version': '0',
                                              'interface': '1.0'}))
        async for frame in socket:
            request = frames.decode(frame)
            await socket.send(frames.encode_text({'type': 'response', 'id': request['id'],
                                                  'result': {'tls': True}}))

    async with serve(handler, '127.0.0.1', 0, ssl=context) as server:
        port = server.sockets[0].getsockname()[1]
        yield f'wss://127.0.0.1:{port}/', peers


def go(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 30))


def test_a_client_certificate_and_a_pinned_listener_connect(certificates):
    cert, key = certificates['agent']

    async def check():
        async with listener(certificates) as (url, peers), Client(url, cert=cert, key=key,
                          server_cert=certificates['station'][0]) as client:
            return client.hello, await client.call('session.state'), peers

    hello, result, peers = go(check())
    assert hello.interface == '1.0' and result == {'tls': True}
    import hashlib
    assert hashlib.sha256(peers[0]).hexdigest() == certificate_sha256(cert)


@pytest.mark.parametrize('who', ['none', 'stranger'])
def test_the_listener_refuses_a_client_without_an_installed_certificate(certificates, who):
    cert, key = certificates[who] if who != 'none' else (None, None)

    async def check():
        async with listener(certificates) as (url, _):
            client = Client(url, cert=cert, key=key, server_cert=certificates['station'][0],
                            open_timeout=5)
            with pytest.raises(ConnectionProblem):
                await client.open()

    go(check())


def test_a_listener_that_is_not_the_pinned_one_is_refused(certificates):
    cert, key = certificates['agent']

    async def check():
        async with listener(certificates) as (url, _):
            with pytest.raises(ConnectionProblem, match='could not connect'):
                await Client(url, cert=cert, key=key,
                             server_cert=certificates['impostor'][0]).open()
            # the pin itself, past a handshake the trust store let through
            client = Client(url, cert=cert, key=key, server_cert=certificates['station'][0])
            client.pin = certificate_sha256(certificates['impostor'][0])
            with pytest.raises(ConnectionProblem, match='not the pinned one'):
                await client.open()

    go(check())


def test_a_tls_context_needs_a_wss_address(certificates):
    with pytest.raises(ValueError, match='wss://'):
        Client('ws://127.0.0.1:8792/', server_cert=certificates['station'][0])


def test_the_command_line_connects_with_its_certificate_options(certificates, capsys):
    cert, key = certificates['agent']
    codes = []

    async def check():
        async with listener(certificates) as (url, _):
            args = ['--url', url, '--cert', str(cert), '--key', str(key),
                    '--server-cert', str(certificates['station'][0])]
            codes.append(await asyncio.to_thread(main, [*args, '--text', 'state']))
            codes.append(await asyncio.to_thread(
                main, ['--url', url, '--server-cert', str(certificates['station'][0]),
                       'state']))

    go(check())
    out = capsys.readouterr().out
    assert codes == [0, 3]
    assert 'control service 0 at wss://' in out and 'interface 1.0' in out
    with pytest.raises(SystemExit) as usage:
        main(['--cert', str(cert), 'state'])
    assert usage.value.code == 2


def test_tls_options_that_cannot_make_a_context_are_a_usage_error(certificates, tmp_path):
    cert, key = certificates['agent']
    url = 'wss://127.0.0.1:9/'
    for argv in (['--url', url, '--key', str(key), 'state'],
                 ['--url', url, '--server-cert', str(tmp_path / 'missing.pem'), 'state'],
                 ['--url', url, '--cert', str(key), 'state'],
                 ['--url', 'ws://127.0.0.1:9/', '--cert', str(cert), '--key', str(key),
                  'state']):
        with pytest.raises(SystemExit) as usage:
            main(argv)
        assert usage.value.code == 2, argv
