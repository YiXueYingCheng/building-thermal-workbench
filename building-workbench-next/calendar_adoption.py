"""Read a scoped calendar decision without promoting annual demand or changing the queue."""
import re

from calendar_warmup_review import SCOPE, current_report, location
from foundation import read_json, sha
from history_locations import workspace_path


def receipt_for(root, job):
    if job['status'] not in ('failed', 'review', 'passed') or not re.fullmatch(
            r'attempt_[a-f0-9]{32}', job.get('attempt') or ''):
        return None
    path = location(root, job) / 'accepted.json'
    if not path.is_file():
        return None
    try:
        receipt = read_json(path)
        bound = receipt['binding']
        if (receipt['status'] != 'calendar_only' or receipt['scope'] != SCOPE
                or bound['status'] not in ('failed','review') or any(bound[k] != job[k]
                for k in ('batch', 'idx', 'identity', 'attempt'))):
            return None
        if bound['status']=='review' and job['status']=='failed':
            return None
        if job['status'] == bound['status']:
            if any(bound[k] != job[k] for k in ('updated', 'result_sha256', 'error')):
                return None
            if bound['result'] != job['result']:
                if not bound['result'] or not job['result']:
                    return None
                restored = workspace_path(root, bound['result'])
                if restored != workspace_path(root, job['result']) or sha(restored) != bound['result_sha256']:
                    return None
        if bound['status'] == 'review' and job['status'] == 'passed':
            accepted = workspace_path(root, job['result'])
            if sha(accepted) != job['result_sha256']:
                return None
            decision = read_json(accepted).get('scientific_review', {})
            if decision.get('original_result_sha256') != bound['result_sha256']:
                return None
        from result_review import folder
        review = folder(root, receipt['id'])
        result = review / 'calendar-result.json'
        if (workspace_path(root, receipt['result']) != result or sha(result) != receipt['result_sha256']
                or not current_report(review, root) or sha(review/'report.json') != receipt['report_sha256']):
            return None
        return dict(receipt, result=str(result))
    except (OSError, ValueError, TypeError, KeyError):
        return None


def label(root, job):
    receipt = receipt_for(root, job)
    if receipt:
        return dict(id=receipt['id'], created=receipt['created'], scope=receipt['scope'],
                    label='当地日历已附说明采用')


def calendar_reference(root, job):
    # An annual candidate may now be under review for this same, unchanged attempt.
    # Prefer the independently confirmed daily source when looking up a calendar.
    receipt = receipt_for(root, job)
    if receipt:
        return dict(job, calendar_only=True, result=receipt['result'], result_sha256=receipt['result_sha256'],
                    calendar_report_sha256=receipt['report_sha256'])
    return job
