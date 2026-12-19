import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location('publication', Path(__file__).resolve().parents[1] / 'scripts/publish_container.py')
publication = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publication)
SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/publish_container.py'
REVISION = 'a' * 40
IMAGE = 'sha256:' + 'b' * 64


def _raw_image_manifest(config_digest):
    return json.dumps({
        'schemaVersion': 2,
        'mediaType': 'application/vnd.docker.distribution.manifest.v2+json',
        'config': {
            'mediaType': 'application/vnd.docker.container.image.v1+json',
            'size': 8426,
            'digest': config_digest,
        },
        'layers': [{
            'mediaType': 'application/vnd.docker.image.rootfs.diff.tar.gzip',
            'size': 3910579,
            'digest': 'sha256:' + 'e' * 64,
        }],
    })


def test_latest_channel_includes_immutable_sha_tag():
    plan = publication.publication_plan(REVISION, IMAGE, 'latest')
    assert plan['targets'] == [
        'ghcr.io/hyperme-sh/controlplane-db/runtime:latest',
        f'ghcr.io/hyperme-sh/controlplane-db/runtime:sha-{REVISION}',
    ]


@pytest.mark.parametrize('channel,version', [('test', None), ('test', '0.1.0'), ('latest', '0.1.0'),
    ('release', None), ('release', '0.24.0'), ('release', '../escape'), ('release', '$(command)'), ('release', 'main')])
def test_unsafe_or_unauthorized_tag_forms_fail(channel, version):
    with pytest.raises(ValueError): publication.publication_plan(REVISION, IMAGE, channel, version)


def _inspect_local(image_ref, change):
    if change == 'id' and image_ref == IMAGE:
        image_id = 'wrong'
    elif change == 'remote' and image_ref != IMAGE:
        image_id = 'wrong'
    else:
        image_id = IMAGE
    revision = REVISION if change != 'revision' else 'wrong'
    return SimpleNamespace(stdout=json.dumps([{'Id': image_id,
        'Config': {'Labels': {'org.opencontainers.image.revision': revision}}}]))


def _missing_registry(*_args, **_kwargs):
    return SimpleNamespace(returncode=1, stdout='', stderr='manifest unknown')


def _raw_registry_manifest(config_digest):
    return SimpleNamespace(returncode=0, stdout=_raw_image_manifest(config_digest), stderr='')


def test_existing_registry_config_digest_parses_raw_manifest_config_digest():
    reference = 'ghcr.io/hyperme-sh/controlplane-db/runtime:sha-' + REVISION
    digest = 'sha256:' + 'd' * 64

    def run(args, **kwargs):
        assert args == ['docker', 'buildx', 'imagetools', 'inspect', reference, '--raw']
        return _raw_registry_manifest(digest)

    assert publication.existing_registry_config_digest(reference, run) == digest


def test_existing_registry_config_digest_rejects_manifest_without_config_digest():
    with pytest.raises(ValueError, match='no digest'):
        publication._config_digest_from_raw_manifest(json.dumps({'schemaVersion': 2, 'config': {}}))


def test_existing_registry_config_digest_missing_reference_returns_none():
    result = SimpleNamespace(returncode=1, stdout='', stderr='name unknown: manifest unknown')
    assert publication._registry_reference_missing(result)
    assert publication.existing_registry_config_digest('ghcr.io/example:missing', lambda *a, **k: result) is None


def test_existing_registry_config_digest_transient_error_raises():
    result = SimpleNamespace(returncode=1, stdout='', stderr='tls: handshake failure')
    with pytest.raises(RuntimeError, match='Registry inspect failed'):
        publication.existing_registry_config_digest('ghcr.io/example:sha-' + REVISION, lambda *a, **k: result)


@pytest.mark.parametrize('change', [None, 'id', 'revision', 'push', 'remote'])
def test_publish_checks_identity_and_cleans_local_tag(change):
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        if args[:4] == ['docker', 'buildx', 'imagetools', 'inspect']:
            return _missing_registry()
        if args[1:3] == ['image', 'inspect']:
            return _inspect_local(args[-1], change)
        if args[1] == 'push' and change == 'push':
            raise RuntimeError('push refused')
    plan = publication.publication_plan(REVISION, IMAGE, 'latest')
    if change:
        with pytest.raises((ValueError, RuntimeError)):
            publication.publish(plan, run)
    else:
        publication.publish(plan, run)
    if change in ('id', 'revision'):
        assert len(calls) == 1
    else:
        push_idx = next(i for i, args in enumerate(calls) if args[1:2] == ['push'])
        tag_idx = next(i for i, args in enumerate(calls) if args[1:3] == ['tag', IMAGE])
        imagetools_idx = next(i for i, args in enumerate(calls) if args[:4] == ['docker', 'buildx', 'imagetools', 'inspect'])
        assert imagetools_idx < tag_idx < push_idx
        cleaned = plan['targets'][0] if change in ('push', 'remote') else plan['targets'][-1]
        assert calls[-1] == ['docker', 'image', 'rm', cleaned]


def test_rerun_reuses_existing_immutable_sha_tag_without_republishing():
    plan = publication.publication_plan(REVISION, IMAGE, 'latest')
    sha_target, latest_target = plan['targets'][1], plan['targets'][0]
    pushes = []
    def run(args, **kwargs):
        if args[:4] == ['docker', 'buildx', 'imagetools', 'inspect']:
            assert args == ['docker', 'buildx', 'imagetools', 'inspect', sha_target, '--raw']
            return _raw_registry_manifest(IMAGE)
        if args[1:3] == ['image', 'inspect']:
            return _inspect_local(args[-1], None)
        if args[1] == 'push':
            pushes.append(args[-1])
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    publication.publish(plan, run)
    assert pushes == [latest_target]


def test_rerun_refuses_to_overwrite_immutable_sha_tag_with_different_bytes():
    plan = publication.publication_plan(REVISION, IMAGE, 'latest')
    sha_target = plan['targets'][1]
    different = 'sha256:' + 'c' * 64
    pushes = []
    def run(args, **kwargs):
        if args[:4] == ['docker', 'buildx', 'imagetools', 'inspect']:
            assert args[4] == sha_target
            return _raw_registry_manifest(different)
        if args[1:3] == ['image', 'inspect']:
            return _inspect_local(IMAGE, None)
        if args[1] == 'push':
            pushes.append(args[-1])
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    with pytest.raises(ValueError, match='different image bytes'):
        publication.publish(plan, run)
    assert pushes == []


def test_transient_registry_lookup_aborts_without_pushing_latest():
    plan = publication.publication_plan(REVISION, IMAGE, 'latest')
    sha_target = plan['targets'][1]
    pushes = []
    def run(args, **kwargs):
        if args[:4] == ['docker', 'buildx', 'imagetools', 'inspect']:
            assert args[4] == sha_target
            return SimpleNamespace(returncode=1, stdout='', stderr='i/o timeout')
        if args[1:3] == ['image', 'inspect']:
            return _inspect_local(IMAGE, None)
        if args[1] == 'push':
            pushes.append(args[-1])
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    with pytest.raises(RuntimeError, match='Registry inspect failed'):
        publication.publish(plan, run)
    assert pushes == []


def test_active_publication_is_main_only_and_latest_only():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / '.github/workflows/ghcr-test.yml').read_text()
    triggers = workflow.split('\non:\n', 1)[1].split('\npermissions:', 1)[0]
    assert triggers == '  push:\n    branches: [main]'
    assert "github.ref == 'refs/heads/main'" in workflow
    assert '--channel latest --publish' in workflow
    assert '--channel test' not in workflow
    assert '--channel release' not in workflow
    assert "|| 'ubuntu-24.04'" in workflow
    assert 'cancel-in-progress: false' in workflow
    assert workflow.index('bash scripts/check-container.sh') < workflow.index('docker login')
    assert 'upload-artifact' not in workflow


def test_cli_prints_plan_via_subprocess():
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), '--revision', REVISION, '--image-id', IMAGE, '--channel', 'latest'],
        capture_output=True, text=True, check=True,
    )
    plan = json.loads(completed.stdout)
    assert plan['revision'] == REVISION
    assert plan['image_id'] == IMAGE


def test_cli_publish_invokes_publish():
    invoked = []
    def capture(plan):
        invoked.append(plan)
    with patch.object(publication, 'publish', capture):
        publication.main([
            '--revision', REVISION, '--image-id', IMAGE, '--channel', 'latest', '--publish',
        ])
    assert len(invoked) == 1
    assert invoked[0]['revision'] == REVISION


def test_stale_main_lookup_uses_scoped_authentication():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / '.github/workflows/ghcr-test.yml').read_text()
    assert 'git ls-remote' not in workflow
    assert 'https://api.github.com/repos/hyperme-sh/controlplane-db/git/ref/heads/main' in workflow
    assert "'Authorization': 'Bearer ' + os.environ['GHCR_TOKEN']" in workflow
    assert 'build_opener(NoRedirects())' in workflow
    assert '"$current" != "$GITHUB_SHA"' in workflow