"""Read-only GPT 105 baseline, handoff verification and post-curate comparison."""
import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
BATCH = Path('docs/imports/new-gpt-20261221-105')
SOURCE = 'src-more-105'
IDS = [f'q-{number}' for number in range(1619, 1629)]
PAGES = IDS[:-1]
PARENT = 'q-1627'
ALIAS = 'q-1628'
DIST = Path('site/dist')


def load(path):
    return json.loads(path.read_bytes())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return sha(json.dumps(value, ensure_ascii=False, sort_keys=True).encode())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def snapshot(root):
    data = load(root / DIST / 'data.json')
    pages = {q['id']: q for q in data['questions'] if q['sourceId'] == SOURCE}
    originals = {child['id']: child for q in pages.values() for child in q.get('groupQuestions', [q])}
    require(list(pages) == PAGES and list(originals) == IDS, 'GPT 105 page/original inventory drift')
    scope = load(root / BATCH / 'database-scope.json')
    selection = load(root / BATCH / 'wrong-question-selection.json')
    groups = load(root / 'docs/question-groups.json')
    require(groups[PARENT]['displayOrder'] == IDS[-2:], 'Group order drift')
    require(ALIAS not in load(root / 'docs/question-aliases.json'), 'Group child must stay an atomic ID')
    require((root / DIST / f'{ALIAS}.html').is_file(),
            'Standalone alias redirect missing')
    confirmation_db = load(root / 'monitor/confirmations.json')
    pending_ids = {r['id'] for r in confirmation_db['requests']}
    closed = {r['id']: r for r in confirmation_db['resolved'] if r['id'] in scope['confirmationIds']}
    require(set(closed) == set(scope['confirmationIds']) and not pending_ids.intersection(closed),
            'Expected four closed confirmation cards')
    require(len(closed) == 4 and all(row['state'] == 'resolved' and row['resolvedAt']
                                    for row in closed.values()), 'Resolution metadata missing')
    acquisition = load(root / BATCH / 'acquisition.json')
    archived = {r['index']: r for r in acquisition['downloadedImages']}
    required = {q['attachmentIndex'] for q in selection['questions']} | {14, 16}
    for idx, record in archived.items():
        path = root / record['path']
        require(path.stat().st_size == record['bytes'] and sha(path.read_bytes()) == record['sha256'],
                f'Archive attachment {idx} size/hash drift')
    require(required <= archived.keys(), 'Selected original materials incomplete')
    require([q['questionId'] for q in selection['questions']] == IDS, 'Wrong-question selection drift')
    images = {}
    for row in selection['questions']:
        q = originals[row['questionId']]
        require(q['contentStatus'] == '完整原題' and q['correctOption'] == row['scoredAnswer']
                and re.findall(r'\(([A-D])\)', q['studentAnswer']) == [row['student'], row['scoredAnswer']], f"{q['id']} answer or content drift")
        for asset in q['images'] + [f['src'] for f in q.get('questionFigures', [])]:
            images[asset] = sha((root / DIST / asset).read_bytes())
    row = next(x for x in load(root / 'docs/imports/more-gpt-progress.json')['sources']
               if x.get('sourceId') == SOURCE)
    files = [root / DIST / f'{qid}.html' for qid in IDS]
    resolutions = {key: dict(questionId=row['questionId'], resolvedAt=row['resolvedAt'],
                             snapshotSha256=canonical(row)) for key, row in closed.items()}
    return dict(revision=data['revision'], pageIds=PAGES, originalIds=IDS, group=groups[PARENT],
                otherPages=canonical([q for q in data['questions'] if q['sourceId'] != SOURCE]),
                otherSources=canonical([s for s in data['sources'] if s['id'] != SOURCE]),
                sourceStatus=row['state'], sourceCurationComplete=row['sourceCurationComplete'],
                selected=selection['questions'], resolved=resolutions, assetHashes=images,
                archiveAttachments=sorted(archived), requiredAttachments=sorted(required),
                unavailableUnused=acquisition['unusedMissingAttachmentIndices'],
                assembledPages={p.name: sha(p.read_bytes()) for p in files}, pages=pages,
                availableComics=[qid for qid, item in originals.items() if item.get('teachingComic')])


def checked_file(root, relative, expected, folder=BATCH / 'four-panels'):
    path = Path(relative)
    allowed = (root / folder).resolve()
    actual = (root / path).resolve()
    require(not path.is_absolute() and '..' not in path.parts and actual.is_relative_to(allowed),
            f'Outside GPT 105 handoff folder: {relative}')
    require(actual.is_file() and not (root / path).is_symlink(), f'Missing or symlink: {relative}')
    data = actual.read_bytes()
    require(data and sha(data) == expected, f'Empty file or SHA-256 mismatch: {relative}')
    return data


def verify_handoff(root, manifest, state):
    manifest_data = manifest.read_bytes()
    plan = json.loads(manifest_data)
    require(plan['sourceId'] == SOURCE, 'Only src-more-105 is accepted')
    require(plan['status'] == 'ready_for_integration'
            and plan['taskId'] == 't_4f5a9df4017d48b8afd4', 'No ready handoff for this task')
    ids = plan['questionIds']
    require(set(plan['specs']) == set(ids) and plan['originalQuestionCount'] == len(ids)
            and plan['expectedImageCount'] == len(ids) * 4, 'Inconsistent manifest counts')
    items = [dict(plan['specs'][qid], id=qid) for qid in ids]
    evidence = plan['isolatedEvidence']['results']
    require(len(evidence) >= 2 * len(ids)
            and {(e['id'], e['width']) for e in evidence} >=
                {(qid, width) for qid in ids for width in (1440, 390)}, 'Missing producer QA coverage')
    for row in evidence:
        require(row['visuallyInspected'] and not row['documentOverflow']
                and not row['wrapErrors'] and not row['textOverflow'], 'Producer QA has an unresolved finding')
        checked_file(root, row['screenshot'], row['screenshotSha256'], Path('.cache/gpt105-four-panels'))
    require(ids and len(set(ids)) == len(ids) and set(ids) <= set(IDS), 'Invalid GPT 105 question set')
    published = {c['id']: c for q in state['pages'].values() for c in q.get('groupQuestions', [q])}
    art_hashes = {}
    for item in items:
        qid = item['id']
        spec = json.loads(checked_file(root, item['spec'], item['specSha256']))
        require(spec['id'] == qid and len(spec['panels']) == 3
                and isinstance(spec['title'], str) and spec['title'].strip(), f'{qid}: invalid spec')
        for panel in spec['panels']:
            require(all(isinstance(panel[k], str) and panel[k].strip() for k in ('heading', 'text', 'alt')),
                    f'{qid}: missing panel copy/alt')
        fourth = spec['fourth']
        require(isinstance(fourth['alt'], str) and fourth['alt'].strip()
                and isinstance(fourth['points'], list) and fourth['points']
                and all(isinstance(point, str) and point.strip() for point in fourth['points'])
                and isinstance(fourth['answer'], str)
                and fourth['answer'].lstrip().startswith(f"({published[qid]['correctOption']})"),
                f'{qid}: fourth-image text or answer option disagrees with official bank')
        paths = [p['image'] for p in spec['panels']] + [fourth['image']]
        require(len(set(paths)) == 4 and spec['art'] == paths[0],
                f'{qid}: use four independent images and set art to the first panel')
        require([record['path'] for record in item['images']] == paths,
                f'{qid}: manifest images must match spec in panel order')
        for record in item['images']:
            relative = record['path']
            suffix = Path(relative).suffix.lower()
            require(suffix in {'.svg', '.png', '.webp', '.jpg', '.jpeg'}, f'Unsupported asset: {relative}')
            data = checked_file(root, relative, record['sha256'])
            require(len(data) == record.get('bytes', len(data)), f'File size mismatch: {relative}')
            require(record['sha256'] not in art_hashes,
                    f'Duplicate file content: {relative} and {art_hashes.get(record["sha256"])}')
            art_hashes[record['sha256']] = relative
        for original in item.get('originals', []):
            checked_file(root, original['path'], original['sha256'], BATCH)
            asset = 'assets/originals/' + Path(original['path']).name
            require(state['assetHashes'].get(asset) == original['sha256'],
                    f'{qid}: handed-off original differs from the published original: {asset}')
    require(sha(manifest.read_bytes()) == sha(manifest_data), 'Manifest changed during verification')
    return dict(sourceId=SOURCE, manifest=str(manifest), manifestSha256=sha(manifest_data),
                datasetsRevision=state['revision'], verifiedQuestionIds=ids,
                checksumVerifiedImages=len(art_hashes), questions=items)


def without_comics(value):
    if isinstance(value, dict):
        return {k: without_comics(v) for k, v in value.items() if k != 'teachingComic'}
    if isinstance(value, list):
        return [without_comics(item) for item in value]
    return value


def compare(before, after, ids):
    for key in ('pageIds', 'originalIds', 'group', 'otherPages', 'otherSources', 'selected',
                'resolved', 'assetHashes', 'archiveAttachments', 'requiredAttachments'):
        require(before[key] == after[key], f'Unexpected change: {key}')
    permitted = without_comics(before['pages'])
    if ALIAS in ids:
        child = next(q for q in permitted[PARENT]['groupQuestions'] if q['id'] == ALIAS)
        if child['title'] == '理化第48題｜淡化鹽水後浮力先不變再下降':
            child['title'] = '理化第48題｜加入清水後的浮力變化'
    require(permitted == without_comics(after['pages']), 'Original question content or metadata drift')
    require(set(ids) <= set(IDS), 'Unexpected comparison IDs')
    require(set(after['availableComics']) == set(before['availableComics']) | set(ids),
            'Unexpected publication scope')
    require(not ids or before['revision'] != after['revision'], 'Dataset revision should advance')
    old = {c['id']:c.get('teachingComic') for q in before['pages'].values()
           for c in q.get('groupQuestions', [q])}
    new = {c['id']:c.get('teachingComic') for q in after['pages'].values()
           for c in q.get('groupQuestions', [q])}
    require({qid for qid in IDS if old[qid] != new[qid]} == set(ids), 'Comic publication set drift')
    require({name for name, digest in before['assembledPages'].items()
             if after['assembledPages'][name] != digest} ==
            {f'{PARENT if qid == ALIAS else qid}.html' for qid in ids},
            'Unexpected compiled page or alias changes')
    return dict(revisionBefore=before['revision'], revisionAfter=after['revision'],
                publishedIds=after['availableComics'], imagesPublished=4 * len(after['availableComics']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('baseline')
    handoff = sub.add_parser('handoff')
    handoff.add_argument('manifest', type=Path)
    comparison = sub.add_parser('compare')
    comparison.add_argument('baseline', type=Path)
    comparison.add_argument('ids', nargs='*')
    args = parser.parse_args()
    root = args.root.resolve()
    state = snapshot(root)
    if args.command == 'handoff':
        state = verify_handoff(root, args.manifest, state)
    elif args.command == 'compare':
        state = compare(load(args.baseline), state, args.ids)
    print(json.dumps(state, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
