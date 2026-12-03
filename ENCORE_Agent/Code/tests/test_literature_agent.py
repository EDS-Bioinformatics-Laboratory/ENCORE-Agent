"""Current structured decision interface; network calls are mocked elsewhere."""

import unittest

from encore_agent.agents.literature_agent import _available_tools


class ActionSelectionTests(unittest.TestCase):
    def test_only_state_allowed_tools_are_exposed(self):
        tools = _available_tools({"allowed_actions": {"analyze_pdf": {}},
                                  "allowed_submissions": ["tool", "paper_identity"]})
        names = {tool["function"]["name"] for tool in tools}
        self.assertEqual(names, {"analyze_pdf", "submit_paper_identity"})
        self.assertNotIn("submit_doi_comparison", names)

    def test_identity_submission_is_withheld_when_not_allowed(self):
        tools = _available_tools({"allowed_actions": {"finish": {}},
                                  "allowed_submissions": ["tool"]})
        self.assertEqual([tool["function"]["name"] for tool in tools], ["finish"])


if __name__ == "__main__":
    unittest.main()
