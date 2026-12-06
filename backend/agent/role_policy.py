"""Role mapping and permission checks for the Agent entrypoint."""

from typing import Iterable, Set


STUDENT_ROLE = "student"
SECRETARY_ROLE = "secretary"
ADMIN_ROLE = "admin"

ROLE_ALIASES = {
    "admin": ADMIN_ROLE,
    "student": STUDENT_ROLE,
    "editor": STUDENT_ROLE,
    "user": STUDENT_ROLE,
    "secretary": SECRETARY_ROLE,
    "teaching_secretary": SECRETARY_ROLE,
    "managing_editor": SECRETARY_ROLE,
}

ROLE_INTENTS = {
    ADMIN_ROLE: set(),
    STUDENT_ROLE: {"format_check", "term_check", "structure_check", "numeric_check", "paper_check", "general_chat", "result_followup"},
    SECRETARY_ROLE: {
        "format_check",
        "term_check",
        "structure_check",
        "numeric_check",
        "paper_check",
        "batch_check",
        "mineru_extract",
        "statistics",
        "general_chat",
        "result_followup",
    },
}


def normalize_role(raw_roles: Iterable[str]) -> str:
    """Map existing system roles to the Agent business roles."""
    roles: Set[str] = {str(role).strip() for role in raw_roles if role}
    if any(ROLE_ALIASES.get(role) == ADMIN_ROLE for role in roles):
        return ADMIN_ROLE
    if any(ROLE_ALIASES.get(role) == SECRETARY_ROLE for role in roles):
        return SECRETARY_ROLE
    if any(ROLE_ALIASES.get(role) == STUDENT_ROLE for role in roles):
        return STUDENT_ROLE
    return STUDENT_ROLE


def display_role(role: str) -> str:
    if role == SECRETARY_ROLE:
        return "教务秘书"
    if role == ADMIN_ROLE:
        return "管理员"
    return "学生用户"


def can_use_intent(role: str, intent: str) -> bool:
    return intent in ROLE_INTENTS.get(role, set())


def allowed_intents(role: str) -> Set[str]:
    return ROLE_INTENTS.get(role, set())
