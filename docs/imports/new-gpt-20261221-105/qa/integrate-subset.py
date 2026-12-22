"""GPT 105 explicit handoffs through the standard scope and pipeline."""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
module = importlib.util.spec_from_file_location('gpt105_verify', Path(__file__).with_name('verify-handoff.py'))
v = importlib.util.module_from_spec(module)
module.loader.exec_module(v)
sys.path.insert(0, str(v.ROOT))
from monitor import comic_execution as guard
from monitor import comic_pipeline as pipeline

REASON = '10 個原問已入庫為 9 個題面，4 項原題／解說確認已結案。四格圖解的正式驗版進度見監看頁。'
PARTITION = {
    'physical-science': v.IDS[4:],
    'biology-q-1619': v.IDS[:2],
    'biology-q-1621': v.IDS[2:4],
    'production': v.IDS,
}


def commit_json(root, rel, value):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    pipeline.save(path, value)
    return v.sha(path.read_bytes())


def update_source(root, ids, *, settle=False):
    path = v.BATCH.parent / 'more-gpt-progress.json'
    progress = v.load(root / path)
    source = next(x for x in progress['sources'] if x.get('sourceId') == v.SOURCE)
    source.update(state='complete' if settle else 'partial', sourceCurationComplete=settle,
                  awaitingConfirmationQuestionIds=[],
                  reason=('10 個原問、9 個題面、40 張四格圖解均完成正式驗版。4 項原題／解說確認已結案。'
                          if settle else REASON), requiredIllustrationCount=40,
                  illustratedOriginalQuestionIds=ids, integratedIllustrationCount=len(ids) * 4)
    if settle:
        source.setdefault('initialScope', source['scope'])
        source['scope'] = 'database_and_illustrations'
    commit_json(root, path, progress)


def verify_bundle(root, handoff, state):
    bundle = handoff.read_bytes()
    launch = json.loads(bundle)
    refs = launch['manifests']
    expected = {v.BATCH / 'four-panels/handoff' / f'{name}.json'
                for name in PARTITION if name != 'production'}
    v.require({Path(ref) for ref in refs} == expected and len(refs) == len(expected)
              and launch['sourceId'] == v.SOURCE and launch['status'] == 'ready_for_integration'
              and launch['taskId'] == 't_4f5a9df4017d48b8afd4'
              and launch['imageCount'] == 40, 'Unexpected source-level production manifest')
    verified = [v.verify_handoff(root, root / ref, state) for ref in refs]
    items = sorted((item for receipt in verified for item in receipt['questions']), key=lambda item: item['id'])
    hashes = [image['sha256'] for item in items for image in item['images']]
    ids = [item['id'] for item in items]
    v.require(ids == v.IDS and len(hashes) == len(set(hashes)) == 40, 'Bundle does not have 40 distinct images')
    v.require(handoff.read_bytes() == bundle, 'Production manifest changed during review')
    return dict(verifiedQuestionIds=ids, questions=items, manifestSha256=v.sha(bundle),
                subManifestSHA256={str(Path(r['manifest']).relative_to(root)): r['manifestSha256'] for r in verified})


def prepare(root, handoff, name, pre_intake):
    state = v.snapshot(root)
    verified = (verify_bundle(root, handoff, state) if name == 'production'
                else v.verify_handoff(root, handoff, state))
    ids = verified['verifiedQuestionIds']
    v.require(ids == PARTITION[name], 'Handoff is outside this subset allowlist')
    protected = root / 'monitor/new-source-authorization.json'
    previous = v.load(protected)
    if previous['state'] == 'active':
        v.require(previous.get('sourceId') == v.SOURCE
                  and previous.get('scopePath') == str(v.BATCH / f'execution-{name}-scope.json'),
                  'An independent source authorization is already active')
    pre_ids = {q['id'] for q in pre_intake['questions']}
    for q in pre_intake['questions']:
        pre_ids.update(child['id'] for child in q.get('groupQuestions', []))
    pre_sources = [s['id'] for s in pre_intake['sources']]
    v.require(v.SOURCE not in pre_sources and not pre_ids.intersection(v.IDS)
              and max(int(q[2:]) for q in pre_ids) < 1619, 'Expected the pre-GPT-105 dataset')

    originals = {c['id']: c for q in state['pages'].values() for c in q.get('groupQuestions', [q])}
    acquisition = v.load(root / v.BATCH / 'acquisition.json')
    sourced = {q['attachmentIndex'] for q in state['selected'] if q['questionId'] in ids} | {14, 16}
    acquired = [r for r in acquisition['downloadedImages'] if r['index'] in sourced]
    v.require({r['index'] for r in acquired} == sourced, 'Subset raw materials missing')
    url = acquisition['url']
    acquisition_rel = v.BATCH / f'execution-{name}-originals.json'
    progress_rel = v.BATCH / f'execution-{name}-progress.json'
    scope_rel = v.BATCH / f'execution-{name}-scope.json'
    now = pipeline.now()
    existing = v.load(root / progress_rel) if (root / progress_rel).exists() else {}
    v.require(not existing.get('completedQuestionIds'), 'This subset already has a completion receipt')
    required = {item['id']: item for item in verified['questions']}
    # The project permits an independently verified subset of a new source.
    # Keep the original acquisition and its unavailable attachment count intact.
    acquired_sha = commit_json(root, acquisition_rel, dict(
        state='acquired', sourceId=v.SOURCE, url=url, imagesExpected=len(acquired),
        downloadedImages=acquired, requiredAttachmentIndices=sorted(sourced),
        fullAcquisitionPath=str(v.BATCH / 'acquisition.json'),
        originalSourceAttachmentCount=acquisition['imagesExpected'],
        unusedMissingAttachmentIndices=acquisition['unusedMissingAttachmentIndices']))
    scope_sha = commit_json(root, scope_rel, dict(
        kind='explicit_new_source', authorizedBy='user_add', sourceId=v.SOURCE, url=url,
        newQuestionIds=ids, baselineQuestionIds=sorted(pre_ids), baselineSourceIds=pre_sources,
        originalsVisualChecked=True, crossSourceDuplicatesChecked=True,
        acquisitionPath=str(acquisition_rel), acquisitionSHA256=acquired_sha,
        handoffSha256=verified['manifestSha256'], subManifestSHA256=verified.get('subManifestSHA256', {})))
    commit_json(root, progress_rel, dict(
        state='active', sourceId=v.SOURCE, subset=name, completedQuestionIds=[],
        awaitingConfirmationQuestionIds=[], createdAt=existing.get('createdAt', now)))
    with pipeline.locked(root):
        progress_relpath = Path('docs/comics/progress.json')
        progress = v.load(root / progress_relpath)
        registered = {e['id']: e for e in progress['entries']}
        for qid in ids:
            original = originals[qid]
            if qid not in registered:
                progress['entries'].append(dict(
                    id=qid, title=original['title'], subject=original['subject'], date=original['date'],
                    state='queued', sourceId=v.SOURCE, freshFourPanelRequired=True))
            else:
                v.require(registered[qid]['state'] == 'queued', f'{qid}: existing progress conflict')
        commit_json(root, progress_relpath, progress)
        commit_json(root, 'monitor/new-source-authorization.json', dict(
            version=1, state='active', sourceId=v.SOURCE, url=url, scopePath=str(scope_rel),
            scopeSHA256=scope_sha, progressPath=str(progress_rel), activatedAt=now, owner='comic_lane_1'))
        v.require(guard.active_new_source_questions(root) == frozenset(ids), 'Subset guard failed')

    if v.ALIAS in ids:
        # The old generated heading reveals the curve while the solution is closed.
        title = '理化第48題｜加入清水後的浮力變化'
        alias_path = Path('docs/complete-questions') / f'{v.ALIAS}.json'
        parent_path = Path('docs/complete-questions') / f'{v.PARENT}.json'
        alias = v.load(root / alias_path)
        parent = v.load(root / parent_path)
        child = next(q for q in parent['groupQuestions'] if q['id'] == v.ALIAS)
        alias['title'] = child['title'] = title
        commit_json(root, alias_path, alias)
        commit_json(root, parent_path, parent)

    for qid in ids:
        spec_rel = Path('docs/comics') / f'{qid}.json'
        raw = v.checked_file(root, required[qid]['spec'], required[qid]['specSha256'])
        spec = json.loads(raw)
        spec['integrationHandoffSha256'] = verified['manifestSha256']
        commit_json(root, spec_rel, spec)
        job = pipeline.claim(root, 1, qid)
        v.require(job and job['id'] == qid and job.get('explicitNewSourceClaim'),
                  f'{qid}: claim did not match authorized handoff')
        pipeline.stage(root, qid, 'complete', 'GPT 105 手交已核對原卷與四張新圖，待正式題庫驗版。',
                       [str(spec_rel)])
        pipeline.begin(root, qid)
    update_source(root, state['availableComics'])
    commit_json(root, 'monitor/activity.json', {
        'title': 'GPT 第105來源四格圖解驗版中',
        'detail': f'已有 {len(state["availableComics"])}／10 原問完成。正在驗版 {len(ids)} 原問、{len(ids)*4} 張圖。'
                  '原題 10 問、9 題面，原有 4 項確認已結案。',
        'goalStatus': 'active', 'updatedAt': pipeline.now()})
    subprocess.run([sys.executable, 'site/scripts/attach-comic.py', *ids], cwd=root, check=True)
    subprocess.run([sys.executable, 'site/scripts/curate.py'], cwd=root, check=True)


def finish(root, name, evidence):
    ids = PARTITION[name]
    progress_rel = v.BATCH / f'execution-{name}-progress.json'
    subset = v.load(root / progress_rel)
    v.require(subset['state'] in {'active', 'complete'}, 'Subset execution has not started')
    bank = v.snapshot(root)
    for qid in ids:
        review = v.load(evidence / f'{qid}-validation.json')
        v.require(review['revision'] == bank['revision'] and all(r['id'] == qid for r in review['results']),
                  f'{qid}: stale or unrelated formal QA')
        validated_path = f'docs/comics/{qid}-validation.json'
        spec_rel = f'docs/comics/{qid}.json'
        commit_json(root, validated_path, review)
        pipeline.validate_new_source_comic(root, qid)
        if qid not in subset['completedQuestionIds']:
            spec = v.load(root / spec_rel)
            spec['rootReview'] = dict(visualChecked=True, originalVisualChecked=True,
                                      answerAndExplanationChecked=True, fourActualIndependentImages=True)
            commit_json(root, spec_rel, spec)
            with pipeline.locked(root):
                pipeline_path = root / 'docs/comics/pipeline.json'
                queue = v.load(pipeline_path)
                job = next(j for j in queue['jobs'] if j['id'] == qid)
                needs_integration = job['state'] != 'integrated'
                if needs_integration:
                    job.update(reason='GPT 105 原卷與四張新圖已通過桌機／手機 app 與單頁正式驗版。',
                               formalValidation=validated_path, formalValidationRevision=bank['revision'],
                               assignmentMethod='explicit GPT 105 stable producer manifest',
                               productionTimingIncomplete=True, excludeFromSpeedStatistics=True)
                    pipeline.save(pipeline_path, queue)
            if needs_integration:
                pipeline.integrated(root, qid)
            subset['completedQuestionIds'].append(qid)
            commit_json(root, progress_rel, subset)

    entries = v.load(root / 'docs/comics/progress.json')['entries']
    settled = [qid for qid in v.IDS if any(e['id'] == qid and e['state'] == 'complete'
                                          and e.get('visualChecked') for e in entries)]
    v.require(set(ids) <= set(settled) <= set(bank['availableComics']), 'Progress and published bank disagree')
    subset.update(state='complete', updatedAt=pipeline.now(), artifactRevision=bank['revision'],
                  verifiedImageCount=len(ids) * 4)
    commit_json(root, progress_rel, subset)
    authorization = v.load(root / 'monitor/new-source-authorization.json')
    v.require(authorization['progressPath'] == str(progress_rel), 'Cannot close another scope')
    authorization.update(state='closed', closedAt=pipeline.now())
    commit_json(root, 'monitor/new-source-authorization.json', authorization)
    update_source(root, settled, settle=(settled == v.IDS))
    commit_json(root, 'monitor/activity.json', {
        'title': f'GPT 第105來源四格圖解 {len(settled)}／10 原問已驗版',
        'detail': f'正式題庫已有 {4*len(settled)}／40 張圖通過桌機、手機 app／單頁驗版。' +
                  (f'其餘 {10-len(settled)} 原問、{40-4*len(settled)} 張圖待正式整合。'
                   if settled != v.IDS else '9 個題面與第 48 題舊網址都已核對。') +
                  '四項原有確認皆已結案。',
        'goalStatus': 'active', 'updatedAt': pipeline.now()})
    print(f'{len(settled)}/10 originals, {4*len(settled)}/40 images; source ' +
          ('complete' if settled == v.IDS else 'partial'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--formal', action='store_true')
    parser.add_argument('action', choices=['prepare', 'finish'])
    parser.add_argument('subset', choices=PARTITION)
    parser.add_argument('artifact', type=Path)
    parser.add_argument('--pre-intake', type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    v.require((args.formal and root == v.ROOT) or
              (not args.formal and root != v.ROOT and root.is_relative_to(Path('/tmp'))),
              'Use an isolated copy unless explicitly publishing to the project')
    if args.action == 'prepare':
        prepare(root, args.artifact, args.subset, v.load(args.pre_intake))
    else:
        finish(root, args.subset, args.artifact)


if __name__ == '__main__':
    main()
