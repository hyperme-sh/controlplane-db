"""Publish a previously qualified image; authentication is supplied only by CI."""
import argparse
import json
import re
import subprocess

REGISTRY_IMAGE = 'ghcr.io/hyperme-sh/controlplane-db/runtime'
_REGISTRY_MISSING_MARKERS = ('manifest unknown', 'no such manifest', 'not found')


def publication_plan(revision, image_id, channel, version=None):
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Expected full qualified source revision')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
        raise ValueError('Expected qualified local image ID')
    if channel == 'latest' and version is None:
        tags = ['latest', f'sha-{revision}']
    else:
        raise ValueError('Only the moving latest channel is authorized')
    return {'image_id': image_id, 'revision': revision,
            'targets': [REGISTRY_IMAGE + ':' + tag for tag in tags]}


def _normalize_digest(digest):
    if digest.startswith('sha256:'):
        return digest
    return 'sha256:' + digest


def _immutable_sha_reference(target):
    tag = target.rsplit(':', 1)[-1]
    if tag.startswith('sha-') and re.fullmatch(r'sha-[0-9a-f]{40}', tag):
        return target
    return None


def _registry_reference_missing(result):
    combined = f'{result.stderr or ""}\n{result.stdout or ""}'.lower()
    return any(marker in combined for marker in _REGISTRY_MISSING_MARKERS)


def _config_digest_from_raw_manifest(stdout):
    try:
        manifest = json.loads(stdout)
    except json.JSONDecodeError as error:
        raise ValueError('Registry inspect returned invalid manifest JSON') from error
    config = manifest.get('config')
    if not isinstance(config, dict):
        raise ValueError('Registry manifest has no config descriptor')
    digest = config.get('digest')
    if not digest:
        raise ValueError('Registry manifest config has no digest')
    return _normalize_digest(digest)


def existing_registry_config_digest(reference, run=subprocess.run):
    result = run(['docker', 'buildx', 'imagetools', 'inspect', reference, '--raw'],
                 capture_output=True, text=True, check=False)
    if result.returncode != 0:
        if _registry_reference_missing(result):
            return None
        detail = (result.stderr or result.stdout or 'registry inspect failed').strip()
        raise RuntimeError(f'Registry inspect failed for {reference}: {detail}')
    return _config_digest_from_raw_manifest(result.stdout)


def _publish_tag(plan, target, run):
    try:
        run(['docker', 'tag', plan['image_id'], target], check=True)
        run(['docker', 'push', target], check=True)
        # Fetch the registry tag without running it, then compare qualified bytes.
        run(['docker', 'pull', target], check=True)
        remote = run(['docker', 'image', 'inspect', target],
                     check=True, capture_output=True, text=True)
        published, = json.loads(remote.stdout)
        if published['Id'] != plan['image_id']:
            raise ValueError('Published tag differs from qualified image')
        print(json.dumps({'published': target, 'image_id': published['Id'],
                          'registry_digests': published.get('RepoDigests', []),
                          'revision': plan['revision']}))
    finally:
        run(['docker', 'image', 'rm', target], check=False)


def _preflight_immutable_tags(plan, qualified, run):
    reused = set()
    for target in plan['targets']:
        immutable = _immutable_sha_reference(target)
        if immutable is None:
            continue
        existing = existing_registry_config_digest(immutable, run)
        if existing is None:
            continue
        if existing != qualified:
            raise ValueError('Immutable revision tag already references different image bytes')
        print(json.dumps({'reused': immutable, 'image_id': plan['image_id'],
                          'revision': plan['revision']}))
        reused.add(immutable)
    return reused


def publish(plan, run=subprocess.run):
    result = run(['docker', 'image', 'inspect', plan['image_id']],
                 check=True, capture_output=True, text=True)
    inspected, = json.loads(result.stdout)
    if (inspected['Id'] != plan['image_id'] or
            inspected['Config'].get('Labels', {}).get('org.opencontainers.image.revision') != plan['revision']):
        raise ValueError('Qualified image identity or revision changed')
    qualified = _normalize_digest(plan['image_id'])
    reused = _preflight_immutable_tags(plan, qualified, run)
    for target in plan['targets']:
        if target in reused:
            continue
        _publish_tag(plan, target, run)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--revision', required=True)
    parser.add_argument('--image-id', required=True)
    parser.add_argument('--channel', choices=['latest'], required=True)
    parser.add_argument('--version')
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args(argv)
    plan = publication_plan(args.revision, args.image_id, args.channel, args.version)
    print(json.dumps(plan, indent=2))
    if args.publish:
        publish(plan)


if __name__ == '__main__':
    main()