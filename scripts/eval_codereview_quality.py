#!/usr/bin/env python3
"""Opt-in live quality evaluation for Zivo live code-check generation.

Dry run validates the small evaluation fixture without calling Pi. Use --live
(or ZIVO_EVAL_LIVE=1) to generate the fixture cards through the real provider,
then print acceptance, verdict-match, trace, duplicate and latency metrics.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import code_verify  # noqa: E402

FIXTURE_PATH = ROOT / 'qa_fixtures' / 'codereview_quality_eval.json'


def load_fixture(path: Path = FIXTURE_PATH) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def validate_fixture(raw: Any) -> List[str]:
    errors: List[str] = []
    if not isinstance(raw, dict):
        return ['fixture must be a JSON object']
    specs = raw.get('specs')
    if not isinstance(specs, list) or not specs:
        errors.append('fixture needs a non-empty specs list')
        return errors
    seen_ids = set()
    seen_stretch = False
    seen_fix = False
    for idx, item in enumerate(specs):
        tag = 'spec %d' % (idx + 1)
        if not isinstance(item, dict):
            errors.append(tag + ': not an object')
            continue
        sid = str(item.get('id') or '').strip()
        if not sid:
            errors.append(tag + ': missing id')
        elif sid in seen_ids:
            errors.append(tag + ': duplicate id ' + sid)
        seen_ids.add(sid)
        lang = code_verify.canonical_language(item.get('language'))
        if not lang:
            errors.append(tag + ': unsupported language')
        task = str(item.get('task') or '').strip().lower()
        if task not in code_verify.TASKS:
            errors.append(tag + ': bad task')
        level = str(item.get('level') or '').strip().lower()
        if level not in code_verify.LEVELS:
            errors.append(tag + ': bad level')
        verdict = str(item.get('required_verdict') or '').strip().lower()
        if verdict not in ('sound', 'buggy', ''):
            errors.append(tag + ': bad required_verdict')
        if task == 'fix':
            seen_fix = True
            if verdict and verdict != 'buggy':
                errors.append(tag + ': fix task must require buggy')
        if level == 'stretch':
            seen_stretch = True
    if not seen_stretch:
        errors.append('fixture needs at least one stretch spec for best-of-two')
    if not seen_fix:
        errors.append('fixture needs at least one fix spec')
    thresholds = raw.get('thresholds')
    if not isinstance(thresholds, dict):
        errors.append('fixture needs thresholds')
    else:
        for key in ('min_accept_rate', 'min_verdict_match_rate', 'max_duplicate_rate'):
            try:
                float(thresholds.get(key))
            except (TypeError, ValueError):
                errors.append('threshold %s must be numeric' % key)
    return errors


def score_result(spec: Dict[str, Any], result: Optional[Dict[str, Any]], seconds: float) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        'id': str(spec.get('id') or ''),
        'ok': False,
        'seconds': round(max(0.0, float(seconds or 0.0)), 2),
        'language_ok': False,
        'task_ok': False,
        'verdict_ok': False,
        'trace': False,
        'checks': 0,
        'fp': '',
    }
    if not isinstance(result, dict) or not isinstance(result.get('block'), dict):
        return out
    block = result['block']
    task = str(spec.get('task') or 'check')
    expected_verdict = str(spec.get('required_verdict') or ('buggy' if task == 'fix' else '')).strip().lower()
    expected_lang = code_verify.canonical_language(spec.get('language'))
    out['ok'] = True
    out['language_ok'] = block.get('language') == expected_lang
    out['task_ok'] = (block.get('task') or 'check') == task
    out['verdict_ok'] = (not expected_verdict) or block.get('verdict') == expected_verdict
    out['trace'] = bool(block.get('trace_cases'))
    out['checks'] = len(block.get('checks') or [])
    out['fp'] = str(result.get('fp') or '')
    return out


def summarize(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(results)
    accepted = [r for r in results if r.get('ok')]
    n_ok = len(accepted)
    fp_counts: Dict[str, int] = {}
    for row in accepted:
        fp = str(row.get('fp') or '')
        if fp:
            fp_counts[fp] = fp_counts.get(fp, 0) + 1
    duplicates = sum(max(0, count - 1) for count in fp_counts.values())
    secs = sorted(float(r.get('seconds') or 0.0) for r in results)
    p95 = secs[min(len(secs) - 1, int(round(0.95 * (len(secs) - 1))))] if secs else 0.0
    def rate(field: str) -> float:
        return round((sum(1 for r in accepted if r.get(field)) / n_ok), 3) if n_ok else 0.0
    return {
        'total': total,
        'accepted': n_ok,
        'acceptance_rate': round((n_ok / total), 3) if total else 0.0,
        'language_match_rate': rate('language_ok'),
        'task_match_rate': rate('task_ok'),
        'verdict_match_rate': rate('verdict_ok'),
        'trace_rate': rate('trace'),
        'average_checks': round((sum(int(r.get('checks') or 0) for r in accepted) / n_ok), 2) if n_ok else 0.0,
        'duplicates': duplicates,
        'duplicate_rate': round((duplicates / n_ok), 3) if n_ok else 0.0,
        'average_seconds': round((sum(secs) / len(secs)), 2) if secs else 0.0,
        'p95_seconds': round(p95, 2),
        'failures': [r for r in results if not r.get('ok')],
        'results': results,
    }


def evaluate(runner: Any, fixture: Dict[str, Any], runs: int = 1) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    stamp = int(time.time())
    for spec in fixture.get('specs') or []:
        for run_idx in range(max(1, int(runs))):
            sid = 'eval-quality-%s-%d-%d-%d' % (str(spec.get('id') or 'spec'), run_idx + 1, stamp, len(results))
            payload = dict(spec)
            payload['session_id'] = sid
            started = time.time()
            try:
                result = runner(payload, {})
                error = ''
            except Exception as exc:
                result = None
                error = repr(exc)
            scored = score_result(spec, result, time.time() - started)
            if error:
                scored['error'] = error[:240]
            results.append(scored)
    return summarize(results)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='Evaluate live code-check quality on a small fixed set.')
    parser.add_argument('--live', action='store_true', help='Run real Pi generation calls.')
    parser.add_argument('--runs', type=int, default=1, help='Runs per fixture spec (default 1).')
    parser.add_argument('--fixture', default=str(FIXTURE_PATH), help='Path to the evaluation fixture JSON.')
    parser.add_argument('--min-accept', type=float, default=None, help='Override minimum acceptance rate.')
    parser.add_argument('--min-verdict-match', type=float, default=None, help='Override minimum verdict match rate.')
    parser.add_argument('--max-duplicate', type=float, default=None, help='Override maximum duplicate rate.')
    parser.add_argument('--out', default='', help='Optional path to write the JSON summary.')
    args = parser.parse_args(argv)
    fixture = load_fixture(Path(args.fixture))
    errors = validate_fixture(fixture)
    if errors:
        print(json.dumps({'ok': False, 'fixture_errors': errors}, indent=2))
        return 1
    live = bool(args.live or os.environ.get('ZIVO_EVAL_LIVE') == '1')
    if not live:
        print(json.dumps({
            'ok': True,
            'mode': 'dry-run',
            'fixture': str(args.fixture),
            'specs': len(fixture.get('specs') or []),
            'hint': 'Fixture is valid. Pass --live to run real Pi generation calls.',
        }, indent=2))
        return 0
    summary = evaluate(code_verify.generate_live_card, fixture, runs=args.runs)
    summary['fixture'] = str(args.fixture)
    summary['metrics'] = code_verify.live_quality_metrics()
    thresholds = fixture.get('thresholds') or {}
    min_accept = float(thresholds.get('min_accept_rate', 0.8)) if args.min_accept is None else float(args.min_accept)
    min_verdict = float(thresholds.get('min_verdict_match_rate', 1.0)) if args.min_verdict_match is None else float(args.min_verdict_match)
    max_dup = float(thresholds.get('max_duplicate_rate', 0.0)) if args.max_duplicate is None else float(args.max_duplicate)
    failures: List[str] = []
    if summary['acceptance_rate'] < min_accept:
        failures.append('acceptance_rate %.3f below %.3f' % (summary['acceptance_rate'], min_accept))
    if summary['verdict_match_rate'] < min_verdict:
        failures.append('verdict_match_rate %.3f below %.3f' % (summary['verdict_match_rate'], min_verdict))
    if summary['duplicate_rate'] > max_dup:
        failures.append('duplicate_rate %.3f above %.3f' % (summary['duplicate_rate'], max_dup))
    summary['ok'] = not failures
    summary['threshold_failures'] = failures
    text = json.dumps(summary, indent=2)
    if args.out:
        Path(args.out).write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0 if not failures else 1


if __name__ == '__main__':
    raise SystemExit(main())
