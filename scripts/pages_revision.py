#!/usr/bin/env python3
"""Record/resolve public build identity without credentials or content generation."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.request

FILENAME = 'publication-revision.json'
LEGACY_VERSION = 'public-pages/version.json'
LEGACY_FEEDS = ('presentations/api/daily-news.json', 'presentations/api/daily-news-latest.json')


def validate(payload):
    if not isinstance(payload, dict) or set(payload) != {'schema_version', 'revision', 'workflow_run_id', 'daily_date'}:
        raise ValueError('invalid public build identity fields')
    if type(payload['schema_version']) is not int or payload['schema_version'] != 1 or not re.fullmatch(r'[0-9a-f]{40}', str(payload['revision'])):
        raise ValueError('invalid public build revision')
    if type(payload['workflow_run_id']) is not int or payload['workflow_run_id'] <= 0:
        raise ValueError('invalid public workflow run')
    if date.fromisoformat(payload['daily_date']).isoformat() != payload['daily_date']:
        raise ValueError('invalid public edition date')
    return payload


def record(root, site, revision, run_id):
    root, site = Path(root).resolve(), Path(site).resolve()
    if site == root or root in site.parents or not site.is_dir():
        raise ValueError('build identity belongs only in the separate staged artifact')
    daily = json.loads((root/'daily-news/data.json').read_text(encoding='utf8'))
    payload = validate(dict(schema_version=1, revision=revision, workflow_run_id=run_id, daily_date=daily['date']))
    # The legacy list reads this cache key before fetching the latest report.
    # Stamp only the separate artifact, using the same revision as its identity.
    legacy = site / LEGACY_VERSION
    for path in (site / FILENAME, legacy):
        if path.is_symlink() or path.parent.is_symlink() or path.resolve() != path:
            raise ValueError('unexpected link in staged build identity')
    legacy.parent.mkdir(exist_ok=True)
    stamp = datetime.now(timezone(timedelta(hours=9))).strftime('%Y-%m-%dT%H:%M:%S%z')
    legacy.write_text(json.dumps({'sha': revision, 'ts': stamp})+'\n', encoding='utf8')
    (site/FILENAME).write_text(json.dumps(payload, sort_keys=True)+'\n', encoding='utf8')
    return payload


def _read_public(base_url, path, limit=8192):
    request=urllib.request.Request(base_url.rstrip('/')+'/'+path,
                                  headers={'Cache-Control':'no-cache', 'User-Agent':'VisionHub-build-identity/1'})
    with urllib.request.urlopen(request, timeout=20) as response:
        raw=response.read(limit+1)
    if len(raw)>limit:
        raise ValueError('oversized public file: '+path)
    return raw


def resolve(base_url):
    return validate(json.loads(_read_public(base_url, FILENAME)))


def check_compatibility(root, base_url, revision):
    legacy = json.loads(_read_public(base_url, LEGACY_VERSION))
    if not isinstance(legacy, dict) or legacy.get('sha') != revision or not legacy.get('ts'):
        raise ValueError('legacy report version differs from publication')
    datetime.strptime(legacy['ts'], '%Y-%m-%dT%H:%M:%S%z')
    for path in LEGACY_FEEDS:
        expected = (Path(root) / path).read_bytes()
        if not expected or _read_public(base_url, path, len(expected)) != expected:
            raise ValueError('published compatibility feed differs: '+path)


def matches(payload, revision=None, run_id=None):
    validate(payload)
    if revision is not None and payload['revision'] != revision:
        raise ValueError('published revision differs from actual Pages build')
    if run_id is not None and payload['workflow_run_id'] != run_id:
        raise ValueError('published workflow run differs from actual Pages build')
    return payload


def verify_stable_publication(base_url, verifier, *, reader=resolve, attempts=3):
    for _ in range(attempts):
        before=validate(reader(base_url))
        passed=verifier(before)
        after=validate(reader(base_url))
        if before!=after:
            print('Public deployment changed during verification; reselecting actual revision.')
            continue
        if not passed:
            raise ValueError('strict public verification failed for a stable revision')
        return after
    raise ValueError('public deployment changed during all attempts; no verification claimed')


def _publication_checks(checkout, base_url, day):
    return [
        [sys.executable,'scripts/check_homepage_sync.py','--base-url',base_url,'--attempts','1'],
        [sys.executable,'scripts/check_daily_publication.py','--root',str(checkout),'--base-url',base_url,
         '--date',day,'--require-quality','--require-archive','--check-urls','--attempts','1'],
    ]


def verify_current(root, base_url, revision):
    """Check the already-built checkout, never an older ancestor or a moving target."""
    root = Path(root).resolve()
    day = json.loads((root/'daily-news/data.json').read_bytes())['date']

    def verify(payload):
        matches(payload, revision)
        if payload['daily_date'] != day:
            raise ValueError('published date differs from checkout')
        check_compatibility(root, base_url, revision)
        for command in _publication_checks(root, base_url, day):
            subprocess.run(command, cwd=root, check=True, timeout=180)
        return True

    return verify_stable_publication(base_url, verify, reader=resolve, attempts=1)


def verify_revision(root, base_url, payload):
    root=Path(root).resolve()
    def run(command, cwd=root):
        result=subprocess.run(command,cwd=cwd,text=True,capture_output=True,timeout=180)
        if result.stdout:print(result.stdout,end='')
        if result.stderr:print(result.stderr,end='',file=sys.stderr)
        return result.returncode==0
    if not run(['git','fetch','origin','main']):return False
    if not run(['git','merge-base','--is-ancestor',payload['revision'],'origin/main']):return False
    # Use an isolated disposable clone: compilation must not alter the guard's
    # original checkout or block switching revisions after a concurrent deploy.
    with tempfile.TemporaryDirectory(prefix='visionhub-public-guard-') as temporary:
        checkout=Path(temporary)/'checkout'
        if not run(['git','clone','--shared','--no-checkout',str(root),str(checkout)]):return False
        if not run(['git','checkout','--detach',payload['revision']],checkout):return False
        commands=[
            ['node','scripts/build-homepage-latest.js','--strict'],
            *_publication_checks(checkout, base_url, payload['daily_date']),
        ]
        return all(run(command,checkout) for command in commands)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    write=sub.add_parser('record')
    write.add_argument('--root',type=Path,default=Path('.'))
    write.add_argument('--site',type=Path,required=True)
    write.add_argument('--revision',required=True)
    write.add_argument('--run-id',type=int,required=True)
    read=sub.add_parser('resolve')
    read.add_argument('--base-url',default='https://visionhub.jp')
    read.add_argument('--github-output',type=Path)
    read.add_argument('--expect-revision')
    read.add_argument('--expect-run-id',type=int)
    read.add_argument('--check-compatibility', action='store_true')
    current=sub.add_parser('verify-current')
    current.add_argument('--root', type=Path, default=Path('.'))
    current.add_argument('--base-url', default='https://visionhub.jp')
    current.add_argument('--expect-revision', required=True)
    check=sub.add_parser('verify-public')
    check.add_argument('--root',type=Path,default=Path('.'))
    check.add_argument('--base-url',default='https://visionhub.jp')
    args=parser.parse_args(argv)
    try:
        if args.command=='verify-public':
            payload=verify_stable_publication(args.base_url,lambda value:verify_revision(args.root,args.base_url,value))
            print('PASS: stable published revision, TOP and strict daily content verified')
        elif args.command=='verify-current':
            payload=verify_current(args.root,args.base_url,args.expect_revision)
        else:
            payload=record(args.root,args.site,args.revision,args.run_id) if args.command=='record' else resolve(args.base_url)
        if args.command=='resolve':
            matches(payload,args.expect_revision,args.expect_run_id)
            if args.check_compatibility:
                check_compatibility(Path('.'),args.base_url,payload['revision'])
        if args.command=='resolve' and args.github_output:
            with args.github_output.open('a',encoding='utf8') as output:
                output.write('revision='+payload['revision']+'\n')
        print(json.dumps(payload,sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        print('Build identity unavailable or invalid: '+type(error).__name__)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
