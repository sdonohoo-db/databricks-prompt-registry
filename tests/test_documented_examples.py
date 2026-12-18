from __future__ import annotations

from mlflow.entities.model_registry import PromptModelConfig, PromptVersion
from pydantic import BaseModel

from databricks_prompt_management import genai


def test_databricks_beta_quick_start(client):
    prompt = client.register_prompt(
        name="docs.default.customer_support",
        template="You are a helpful assistant. Answer this question: {{question}}",
        commit_message="Initial customer support prompt",
    )
    assert prompt.version == 1
    client.set_prompt_alias(name="docs.default.customer_support", alias="production", version=1)
    prompt = client.load_prompt(
        "prompts:/docs.default.customer_support@production", cache_ttl_seconds=0
    )
    assert prompt.format(question="How do I reset my password?").endswith(
        "How do I reset my password?"
    )


def test_genai_namespace_uses_configured_backend(client, monkeypatch):
    import databricks_prompt_management

    monkeypatch.setattr(databricks_prompt_management, "_default_client", client)
    created = genai.register_prompt("namespace-test", "Hello {{name}}")
    loaded = genai.load_prompt("prompts:/namespace-test/1", cache_ttl_seconds=0)
    assert loaded.version == created.version
    assert loaded.format(name="Ada") == "Hello Ada"


def test_simple_and_conversation_prompts(client):
    simple = client.register_prompt(
        name="mycatalog.myschema.greeting",
        template="Hello {{name}}, how can I help you today?",
        commit_message="Simple greeting",
    )
    assert simple.format(name="Ada") == "Hello Ada, how can I help you today?"

    complex_prompt = client.register_prompt(
        name="mycatalog.myschema.analysis",
        template=[
            {"role": "system", "content": "You are a helpful {{style}} assistant."},
            {"role": "user", "content": "{{question}}"},
        ],
        commit_message="Multi-variable analysis template",
    )
    assert complex_prompt.format(style="edgy", question="Costume?") == [
        {"role": "system", "content": "You are a helpful edgy assistant."},
        {"role": "user", "content": "Costume?"},
    ]


def test_oss_versions_aliases_and_search(client):
    first = client.register_prompt(
        name="summarization-prompt",
        template="Summarize {{sentences}} in {{num_sentences}} sentences.",
        commit_message="Initial commit",
        tags={"author": "author@example.com", "task": "summarization"},
    )
    second = client.register_prompt(
        name="summarization-prompt",
        template="Condense {{sentences}} into exactly {{num_sentences}} sentences.",
        commit_message="Improvement",
        tags={"author": "author@example.com"},
    )
    assert (first.version, second.version) == (1, 2)
    client.set_prompt_alias("summarization-prompt", "production", 2)
    loaded = client.load_prompt("prompts:/summarization-prompt@production", cache_ttl_seconds=0)
    assert isinstance(loaded, PromptVersion)
    assert loaded.version == 2
    assert loaded.format(sentences="A. B.", num_sentences=1).startswith("Condense")
    assert [prompt.name for prompt in client.search_prompts("task='summarization'")] == [
        "summarization-prompt"
    ]


def test_single_brace_and_jinja(client):
    prompt = client.register_prompt("single-brace", "Hello {{name}}")
    assert prompt.to_single_brace_format() == "Hello {name}"

    jinja = client.register_prompt(
        "greeting-prompt",
        """Hello {% if name %}{{ name }}{% else %}Guest{% endif %}!
{% for item in items %}- {{ item }}\n{% endfor %}""",
    )
    rendered = jinja.format(name="Alice", items=["Book", "Pen"])
    assert "Hello Alice!" in rendered
    assert "- Book" in rendered


class SummaryResponse(BaseModel):
    summary: str
    key_points: list[str]
    word_count: int


def test_response_format_and_model_config(client):
    config = PromptModelConfig(
        model_name="gpt-4-turbo",
        temperature=0.5,
        max_tokens=2000,
        top_p=0.95,
        extra_params={"seed": 42},
    )
    created = client.register_prompt(
        "structured-summary",
        "Summarize {{content}}",
        response_format=SummaryResponse,
        model_config=config,
    )
    assert created.response_format["properties"]["summary"]["type"] == "string"
    assert created.model_config["model_name"] == "gpt-4-turbo"
    assert created.model_config["seed"] == 42

    client.set_prompt_model_config(
        "structured-summary", 1, {"model_name": "gpt-4", "temperature": 0.7}
    )
    updated = client.load_prompt("structured-summary", version=1, cache_ttl_seconds=0)
    assert updated.model_config["temperature"] == 0.7
    client.delete_prompt_model_config("structured-summary", 1)
    assert (
        client.load_prompt("structured-summary", version=1, cache_ttl_seconds=0).model_config
        is None
    )


def test_prompt_and_version_tags(client):
    client.register_prompt("tagged", "Hello")
    client.set_prompt_tag("tagged", "language", "en")
    assert client.get_prompt_tags("tagged") == {"language": "en"}
    client.set_prompt_version_tag("tagged", 1, "author", "alice")
    assert client.load_prompt("prompts:/tagged/1", cache_ttl_seconds=0).tags == {"author": "alice"}
    client.delete_prompt_version_tag("tagged", 1, "author")
    client.delete_prompt_tag("tagged", "language")
    assert client.get_prompt_tags("tagged") == {}


def test_latest_alias_and_cache_semantics(app, client):
    from tests.conftest import client_for

    client.register_prompt("cached", "Version one")
    client.set_prompt_alias("cached", "production", 1)
    assert client.load_prompt("cached").version == 1
    cached = client.load_prompt("prompts:/cached@production")

    other = client_for(app, "other-admin@example.com", "admin")
    other.register_prompt("cached", "Version two")
    other.set_prompt_alias("cached", "production", 2)

    assert client.load_prompt("prompts:/cached@production").version == cached.version == 1
    assert client.load_prompt("prompts:/cached@production", cache_ttl_seconds=0).version == 2
    assert client.load_prompt("prompts:/cached@latest", cache_ttl_seconds=0).version == 2


def test_allow_missing_and_delete(client):
    assert client.load_prompt("missing", allow_missing=True, cache_ttl_seconds=0) is None
    client.register_prompt("disposable", "v1")
    client.register_prompt("disposable", "v2")
    client.delete_prompt_version("disposable", 2)
    assert (
        client.load_prompt("prompts:/disposable/2", allow_missing=True, cache_ttl_seconds=0) is None
    )
    replacement = client.register_prompt("disposable", "v3")
    assert replacement.version == 3


def test_documented_mlflow_genai_calls_can_run_unchanged(client):
    import mlflow

    from databricks_prompt_management import enable_mlflow_compat

    original = mlflow.genai.register_prompt
    with enable_mlflow_compat(client):
        prompt = mlflow.genai.register_prompt(
            name="mlflow-native-look",
            template="Answer {{question}}",
            commit_message="Created through mlflow.genai",
            tags={"task": "qa"},
        )
        mlflow.genai.set_prompt_alias(
            name="mlflow-native-look", alias="production", version=prompt.version
        )
        loaded = mlflow.genai.load_prompt(
            "prompts:/mlflow-native-look@production", cache_ttl_seconds=0
        )
        assert loaded.format(question="Why?") == "Answer Why?"

        tracking_client = mlflow.MlflowClient()
        page = tracking_client.search_prompts(filter_string="task='qa'", max_results=50)
        assert [item.name for item in page] == ["mlflow-native-look"]
        assert page.token is None

    assert mlflow.genai.register_prompt is original


def test_loaded_prompt_is_linked_to_active_mlflow_span(client):
    import mlflow
    from mlflow.tracing.constant import SpanAttributeKey

    client.register_prompt("traced-prompt", "Hello {{name}}")
    with mlflow.start_span("prompt-resolution") as span:
        client.load_prompt("prompts:/traced-prompt/1")
        linked = span.attributes.get(SpanAttributeKey.LINKED_PROMPTS)
    assert "traced-prompt" in linked
    assert '"version": "1"' in linked
