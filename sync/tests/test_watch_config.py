import pytest

from app.config import load_watch_config


def test_everything_is_off_by_default():
    w = load_watch_config({"TEAMS_PR_WEBHOOK_URL": "", "AI_REVIEW": ""})
    assert not w.prs_on and not w.comments_on and not w.ai_review and not w.ai_post
    assert w.reviewers == 2 and w.away == []


def test_settings():
    w = load_watch_config({"TEAMS_PR_WEBHOOK_URL": "https://pr", "TEAMS_COMMENT_WEBHOOK_URL": "https://c", "REVIEWERS_PER_PR": "3", "REVIEWERS_AWAY": "Ann, Bo",
                           "COMMENT_TYPES": "Bug", "COMMENT_PROJECTS": "P", "COMMENT_TAGS": "urgent", "COMMENT_TICKETS": "12, #13"})
    assert w.prs_on and w.comments_on and w.reviewers == 3 and w.away == ["Ann", "Bo"]
    assert w.comment_filter.tickets == {12, 13}
    assert "https://" not in repr(w)


def test_ai_review_alone_also_watches_prs():
    assert load_watch_config({"AI_REVIEW": "1"}).prs_on


def test_posting_to_azure_needs_both_the_switch_and_a_write_token():
    assert not load_watch_config({"AI_REVIEW": "1", "AZURE_DEVOPS_WRITE_PAT": "w"}).ai_post
    assert load_watch_config({"AI_REVIEW": "1", "AI_REVIEW_POST": "1", "AZURE_DEVOPS_WRITE_PAT": "w"}).ai_post
    with pytest.raises(ValueError, match="AZURE_DEVOPS_WRITE_PAT"):
        load_watch_config({"AI_REVIEW": "1", "AI_REVIEW_POST": "1"})
    with pytest.raises(ValueError, match="AI_REVIEW"):
        load_watch_config({"AI_REVIEW": "maybe"})


def matches(env, **ticket):
    return load_watch_config(env).comment_filter.matches(**{"id": 1, "type": "Task", "project": "Shop", "tags": ["api"], **ticket})


def test_comment_filter_every_filter_that_is_set_must_match():
    assert matches({})
    assert matches({"COMMENT_TYPES": "bug,task", "COMMENT_TAGS": "API"})
    assert not matches({"COMMENT_TYPES": "Task", "COMMENT_PROJECTS": "Other"})
    assert not matches({"COMMENT_TAGS": "db"})


def test_listed_tickets_always_match():
    assert matches({"COMMENT_TICKETS": "1", "COMMENT_TYPES": "Bug"})
    assert not matches({"COMMENT_TICKETS": "2"})  # only tickets listed: nothing else passes
    assert matches({"COMMENT_TICKETS": "2", "COMMENT_TYPES": "Task"})


def test_ai_settings():
    from app.config import load_ai_config
    off = load_ai_config({})
    assert not off.review and not off.grading
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        load_ai_config({"AI_REVIEW": "1"})
    on = load_ai_config({"AI_REVIEW": "1", "ANTHROPIC_API_KEY": "k"})
    assert (on.model, on.effort, on.max_per_day, on.max_tokens) == ("anthropic:claude-opus-5-6", "high", 30, 3_000_000) and on.grading_model == on.model
    assert load_ai_config({"AI_GRADING": "1", "AI_GRADING_MODEL": "anthropic:claude-haiku-5-5", "ANTHROPIC_API_KEY": "k"}).grading_model.endswith("haiku-5-5")


@pytest.mark.parametrize("key,value", [("REVIEWERS_PER_PR", "two"), ("REVIEWERS_PER_PR", "-1"), ("REVIEWERS_PER_PR", "0"), ("COMMENT_TICKETS", "AB#12")])
def test_a_bad_number_names_its_setting(key, value):
    with pytest.raises(ValueError, match=key):
        load_watch_config({key: value})


def test_code_reviews_use_anthropic_only():
    from app.config import load_ai_config
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        load_ai_config({"AI_REVIEW": "1", "GROQ_API_KEY": "g"})
    for model in ("groq:openai/gpt-oss-120b", "gpt-4", "anthropic:"):
        with pytest.raises(ValueError, match="AI_MODEL.*anthropic"):
            load_ai_config({"AI_REVIEW": "1", "AI_MODEL": model, "ANTHROPIC_API_KEY": "a", "GROQ_API_KEY": "g"})


def test_grading_falls_back_to_groq_without_an_anthropic_key():
    from app.config import load_ai_config
    def grading(**env): return load_ai_config({"AI_GRADING": "1", **env}).grading_model
    assert grading(ANTHROPIC_API_KEY="a", GROQ_API_KEY="g") == "anthropic:claude-opus-5-6"
    assert grading(ANTHROPIC_API_KEY="", GROQ_API_KEY="g") == "groq:openai/gpt-oss-120b"
    assert grading(AI_GRADING_MODEL="anthropic:claude-haiku-5-5", GROQ_API_KEY="g") == "groq:openai/gpt-oss-120b"
    assert grading(AI_GRADING_MODEL="groq:openai/gpt-oss-20b", ANTHROPIC_API_KEY="a", GROQ_API_KEY="g") == "groq:openai/gpt-oss-20b"
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        grading()
    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        grading(AI_GRADING_MODEL="groq:openai/gpt-oss-20b", ANTHROPIC_API_KEY="a")
    with pytest.raises(ValueError, match="AI_GRADING_MODEL"):
        grading(AI_GRADING_MODEL="gpt-4", ANTHROPIC_API_KEY="a")
