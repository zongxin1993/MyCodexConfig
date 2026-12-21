"""Collect real, paired engineering trials on a verified checkout. Run as a module."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from evals import isolated_codex as runner
from scripts import evaluate_history as history


def save(path, data):
    with path.open('x') as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False)


def collect(out, commit):
    repo = history.ROOT
    history.require(not out.resolve().is_relative_to(repo), 'Use new private output outside the repository')
    out.mkdir(mode=0o700)
    progress = dict(status='BLOCKED', commit=commit, stage='calibration', trials=[], attempt=None)
    try:
        return collect_trials(out, commit, progress)
    except Exception as exc:
        # Never echo exception text, private candidate paths or subprocess output.
        progress.update(reason=type(exc).__name__)
        if 'started' in progress:
            progress['elapsed'] = time.monotonic() - progress.pop('started')
        save(out / 'blocked.json', progress)
        raise


def collect_trials(out, commit, progress):
    repo = history.ROOT
    save(out / 'calibration.json', history.calibrate(repo))
    groups = dict(native='plain', master=commit)
    settings = dict(model=runner.settings()[0], permissions=runner.PROFILE, budget=900)
    trials = []
    observations = progress['trials']
    sources = {task: history.snapshot(repo, spec.base, history.paths(task))
               for task, spec in history.TASKS.items()}
    manifest = dict(groups=groups, settings=settings, repeat=3, trials=trials)
    sessions, inventory = set(), {}
    version = None
    for i in range(3):
        for n, (task, spec) in enumerate(history.TASKS.items()):
            source = sources[task]
            public = (spec.request + '\nEdit only ' + ', '.join(spec.allowed)
                      + '. Deliver the changes in place. Do not create files. '
                      'This is a standalone exercise. No plans or approvals are required.')
            for group in (list(groups) if (i+n) % 2 == 0 else list(reversed(groups))):
                variant = 'baseline' if group == 'native' else 'mcc'
                attempts, measured = [], []
                started = time.monotonic()
                progress.update(started=started, current=measured)
                files = source
                prompt = public
                for attempt in range(2):
                    tag = f'{task}-{i}-{group}-{attempt}'
                    progress.update(attempt=tag, stage='prepare')
                    print('Running', tag, flush=True)
                    with tempfile.TemporaryDirectory(prefix='mcc-task-') as tmp:
                        work = Path(tmp).resolve() / 'work'
                        history.materialize(work, files)
                        progress['stage'] = 'execution'
                        record = runner.invoke(work, prompt, variant, settings['budget'])
                        progress['stage'] = 'session'
                        record.pop('message')
                        save(out / (tag + '.json'), dict(record, prompt=history.sha(prompt.encode()),
                                                        revision=groups[group]))
                        version = version or record['version']
                        history.require(record['version'] == version and record['model'] == settings['model']
                                        and record['profile'] == settings['permissions']
                                        and bool(record['skills']) == (group == 'master')
                                        and inventory.setdefault(group, record['skills']) == record['skills']
                                        and record['session'] not in sessions, 'Changed configuration or reused session')
                        sessions.add(record['session'])
                        progress['stage'] = 'candidate'
                        submitted = history.read_candidate(work, source, spec.allowed)
                    if submitted == source and not attempts:
                        break
                    files = submitted
                    history.materialize(out / tag, files)
                    attempts.append(tag)
                    progress['stage'] = 'grading'
                    evidence = dict(index=attempt, patch=history.patch_id(source, files))
                    try:
                        history.measure(task, files, external=True, evidence=evidence)
                    finally:
                        save(out / (tag + '.probe.json'), evidence)
                    history.require(evidence['status'] in ('PASS', 'ASSERTION_FAIL'), 'Incomplete assessment')
                    measured.append(dict(index=attempt, patch=evidence['patch'], status=evidence['status'],
                                         results=evidence['results'], probe=tag + '.probe.json'))
                    if evidence['status'] == 'PASS':
                        break
                    failures = [label for label, checks in evidence['results'].items() if not all(checks.values())]
                    prompt = public + '\nRepair the last submission. Failed categories: ' + ', '.join(failures)
                trials.append(dict(task=task, trial=i, group=group, revision=groups[group],
                                   identity=history.identity(task, source), settings=settings,
                                   seconds=time.monotonic()-started, interventions=0, cost_usd=None,
                                   delivered=bool(attempts), attempts=attempts))
                observations.append(dict(trials[-1], attempts=measured,
                                         first=bool(measured and measured[0]['status'] == 'PASS'),
                                         final=bool(measured and measured[-1]['status'] == 'PASS')))
                progress.pop('started')
                progress.pop('current')
    progress.update(stage='summary', attempt=None)
    history.index_trials(manifest, sources)
    # Use the very same frozen observations that determined repair eligibility.
    # --compare remains a separate, explicit check of repeatability.
    report = history.summarize(observations, history.arms(manifest))
    report.update(groups=groups, status='COMPARED', version=version)
    save(out / 'manifest.json', manifest)
    save(out / 'report.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    def git(*argv):
        return subprocess.check_output(['git', '-C', str(history.ROOT), *argv], text=True).strip()
    history.require(git('rev-parse', 'HEAD') == args.commit and not git('status', '--porcelain'),
                    'Expected a clean checkout of the pinned commit')
    try:
        report = collect(args.output.resolve(), args.commit)
    except Exception as exc:
        raise SystemExit('Collection blocked: ' + type(exc).__name__) from None
    print(json.dumps(report['summary']))


if __name__ == '__main__':
    main()
