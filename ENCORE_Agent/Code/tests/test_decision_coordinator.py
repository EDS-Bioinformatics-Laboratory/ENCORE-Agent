from unittest.mock import patch

from encore_agent.agents import literature_agent as agent


def test_valid_decision():
    expected = {
        "kind": "paper_identity",
        "data": {"title": "Example"},
    }

    with (
        patch.object(agent, "_available_tools", return_value=[{"function": {"name": "submit_paper_identity"}}]),
        patch.object(agent, "_request_decision", return_value={"usage": {"total_tokens": 10}}),
        patch.object(agent, "_validate_decision", return_value=expected),
        patch.dict("os.environ", {"NEBIUS_API_KEY": "fake-key"}),
    ):
        result = agent.choose_structured_decision({})

    assert result == expected

if __name__ == "__main__":
    test_valid_decision()
    print("Test passed!")