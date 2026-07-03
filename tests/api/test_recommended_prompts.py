from hello_agents.api.recommended_prompts import get_recommended_prompts


def test_all_when_no_filter():
    assert len(get_recommended_prompts()) >= 3


def test_filter_when_not_connected():
    p = get_recommended_prompts(connected=False)
    assert all(not x.get("balance_relevant") for x in p)
