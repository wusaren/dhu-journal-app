"""Check state and recommended actions when tool outcomes are not yet known."""

import asyncio
from threading import Event
import unittest

from agent.dynamic_core import DynamicRun
from agent.execution_diagnostics import execution_diagnostic


class ExecutionDiagnosticTests(unittest.TestCase):
    def test_configuration_and_input_diagnostics_are_not_execution_claims(self):
        self.assertEqual(execution_diagnostic({"status": "unavailable", "error_code": "missing_model_key"}),
                         {"code": "model_setup", "next_action": "check_service"})
        self.assertEqual(execution_diagnostic({"status": "awaiting_input",
                                               "clarification": {"missing_slots": ["task_selection"]}}),
                         {"code": "needs_task_selection", "next_action": "provide_input"})

    def test_unknown_execution_takes_priority_over_service_error(self):
        self.assertEqual(execution_diagnostic({"status": "uncertain", "error_code": "agent_timeout"}),
                         {"code": "execution_unconfirmed", "next_action": "check_progress"})
        self.assertEqual(execution_diagnostic({"status": "unavailable", "error_code": "agent_timeout"}),
                         {"code": "agent_timeout", "next_action": "check_service"})


class UnconfirmedCheckTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def run_with(caller):
        run = DynamicRun({"message": "Check both", "role": "student", "available_files": [{"file_id": 1}],
                          "allowed_checks": ["format_check", "term_check"]}, tool_caller=caller)
        run.apply_turn_state({"kind": "check", "goal": "Check both", "scope_source": "current_message",
                              "requested_checks": ["format_check", "term_check"]})
        return run

    async def test_uncertain_tool_response_stops_the_next_check(self):
        called = []

        def no_reply(action, file_id):
            called.append((action, file_id))
            raise TimeoutError("synthetic")

        run = self.run_with(no_reply)
        await run.check("format_check", 1)
        next_check = await run.check("term_check", 1)
        self.assertEqual(next_check["status"], "uncertain")
        self.assertEqual(called, [("format_check", 1)])
        self.assertEqual(run.response(error="agent_timeout")["status"], "uncertain")

    async def test_timeout_during_in_flight_check_does_not_claim_no_execution(self):
        started, release = Event(), Event()

        def delayed_tool(*args):
            started.set()
            release.wait(5)
            return {"success": True}

        run = self.run_with(delayed_tool)
        check = asyncio.create_task(run.check("format_check", 1))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 4))
            check.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await check
            response = run.response(error="agent_timeout")
            self.assertEqual(response["status"], "uncertain")
            self.assertNotIn("没有启动", response["answer"])
        finally:
            release.set()
