"""Validated final decisions, independent of user wording and business routing."""

import json
from typing import Literal, get_args


MissingSlot = Literal["file", "files", "external_processing", "task_type", "target_journal", "submission_rules", "check_result", "file_selection", "statistics_scope", "batch_id"]
CheckAction = Literal["format_check", "term_check", "structure_check", "numeric_check"]
CHECK_ACTIONS = get_args(CheckAction)

DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["reply", "clarify", "cancel"]},
        "answer": {"type": "string", "minLength": 1, "maxLength": 8000},
        "reply_kind": {"type": "string", "enum": ["conversation", "tool_result"]},
        "evidence_tools": {"type": "array", "uniqueItems": True, "items": {"type": "string", "enum": [
            *CHECK_ACTIONS, "statistics", "get_last_result", "get_paper_guidance",
            "get_result_details", "get_format_rules", "search_paper_knowledge", "list_batches", "get_batch_analysis", "export_batch_report",
            "start_batch_format", "start_pdf_extract", "get_work_status", "cancel_work"]}},
        "missing_slots": {"type": "array", "uniqueItems": True, "items": {"type": "string", "enum": [
            "file", "files", "external_processing", "task_type", "target_journal", "submission_rules", "check_result", "file_selection", "statistics_scope", "batch_id"]}},
        "requested_checks": {"type": "array", "uniqueItems": True,
                             "items": {"type": "string", "enum": list(CHECK_ACTIONS)}},
    },
    "required": ["action", "answer", "reply_kind", "evidence_tools", "missing_slots", "requested_checks"],
    "additionalProperties": False,
    "allOf": [{
        "if": {"properties": {"action": {"const": "clarify"}}},
        "then": {"properties": {"missing_slots": {"minItems": 1}}},
        "else": {"properties": {"missing_slots": {"maxItems": 0}}},
    }, {
        "if": {"properties": {"action": {"const": "cancel"}}},
        "then": {"properties": {"requested_checks": {"maxItems": 0}}},
    }, {
        "if": {"properties": {"requested_checks": {"minItems": 1}}},
        "then": {"properties": {"missing_slots": {"not": {"contains": {"const": "task_type"}}}}},
    }, {
        "if": {"properties": {"reply_kind": {"const": "tool_result"}}},
        "then": {"properties": {"evidence_tools": {"minItems": 1}}},
        "else": {"properties": {"evidence_tools": {"maxItems": 0}}},
    }],
}


class InvalidAgentDecision(ValueError):
    pass


def parse_agent_decision(output):
    from jsonschema import Draft202012Validator

    try:
        decision = json.loads(output) if isinstance(output, str) else output
    except (ValueError, TypeError) as exc:
        raise InvalidAgentDecision("Final output must be a JSON object.") from exc
    errors = list(Draft202012Validator(DECISION_SCHEMA).iter_errors(decision))
    if errors:
        fields = sorted({".".join(str(part) for part in item.path) or "root" for item in errors})
        raise InvalidAgentDecision("Invalid decision fields: " + ", ".join(fields))
    if not decision["answer"].strip():
        raise InvalidAgentDecision("Answer cannot be blank.")
    return decision
