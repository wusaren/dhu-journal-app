"""A single, short-lived approval for an attachment and a paper task."""

from pathlib import Path
from time import time
from uuid import uuid4

from agent.dynamic_access import CHECK_TOOLS
from agent.format_profiles import validate_profile
from agent.role_policy import allowed_intents


SCOPE_PROPOSAL = 'agent_scope_proposal'
SCOPE_PREFIX = 'scope-'
SCOPE_ID_PATTERN = SCOPE_PREFIX + r'[a-f0-9]{32}'
SCOPE_LABELS = {'accept': '按新范围继续', 'withdraw': '撤回范围变更'}


def attachment_identity(record):
    if not record or not record.temp_file_path:
        return None
    path = Path(record.temp_file_path)
    try:
        stat = path.stat()
        if path.is_file():
            return [str(path.resolve()), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]
    except OSError:
        pass
    return None


def make_scope_proposal(role, paper_task_id, task, file, record, checks):
    identity = attachment_identity(record)
    if (not identity or task.get('file') or task.get('unfinished_id')
            or task.get('status') != 'awaiting_input' or len(checks) != len(set(checks))
            or not set(checks) <= (CHECK_TOOLS & allowed_intents(role))):
        return None
    profile = validate_profile(task['pending']['format_profile'])
    return {'id': SCOPE_PREFIX + uuid4().hex, 'expires_at': time() + 1800,
            'paper_task_id': paper_task_id, 'original_task': task, 'file': file,
            'attachment_identity': identity, 'checks': sorted(checks), 'format_profile': profile}


def current_scope_proposal(state, tasks):
    proposal = state.get(SCOPE_PROPOSAL)
    if (proposal and proposal['expires_at'] > time()
            and tasks.get(proposal['paper_task_id']) == proposal['original_task']):
        return proposal
    return None
