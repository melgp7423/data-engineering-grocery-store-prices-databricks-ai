import importlib.util
import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
HANDLER_PATH = os.path.join(
    REPO_ROOT, "src", "aws", "extract", "extract_target_grocery_prices", "handler.py"
)

# Every Lambda has its own "handler.py", so load this one under a unique module name;
# a plain "import handler" would reuse whichever handler pytest imported first.
_spec = importlib.util.spec_from_file_location("target_handler", HANDLER_PATH)
handler = importlib.util.module_from_spec(_spec)
sys.modules["target_handler"] = handler
_spec.loader.exec_module(handler)

ExtractConfig = handler.ExtractConfig
S3Writer = handler.S3Writer
TargetCategory = handler.TargetCategory
TargetExtractor = handler.TargetExtractor
TargetSerpClient = handler.TargetSerpClient
lambda_handler = handler.lambda_handler

WITH_FACET = TargetCategory("tc851", use_facet=True)
WITHOUT_FACET = TargetCategory("tc999")


# ---------- ExtractConfig ----------


@pytest.fixture(autouse=True)
def clear_secret_env(monkeypatch):
    monkeypatch.delenv("SERPAPI_SECRET_NAME", raising=False)
    monkeypatch.setenv("STORE_ID", "1335")


def fake_secrets_client(secret_string):
    client = MagicMock()
    client.get_secret_value.return_value = {"SecretString": secret_string}
    return client


def test_config_reads_plaintext_key_from_secrets_manager(monkeypatch):
    monkeypatch.setenv(
        "SERPAPI_SECRET_NAME", "prod/groceryStoreDatabricksApp/SerpAPIKey"
    )
    monkeypatch.setenv("SERPAPI_API_KEY", "should_not_be_used")
    monkeypatch.setenv("S3_BUCKET", "test_bucket")
    secrets = fake_secrets_client("real_key\n")

    config = ExtractConfig.from_env(secrets_client=secrets)

    assert config.api_key == "real_key"
    secrets.get_secret_value.assert_called_once_with(
        SecretId="prod/groceryStoreDatabricksApp/SerpAPIKey"
    )


@pytest.mark.parametrize(
    "secret_string",
    [
        '{"SerpAPIKey": "real_key"}',
        '{"api_key": "real_key", "other": "x"}',
        '{"anything": "real_key"}',
    ],
)
def test_config_reads_json_key_from_secrets_manager(monkeypatch, secret_string):
    monkeypatch.setenv("SERPAPI_SECRET_NAME", "my-secret")
    monkeypatch.setenv("S3_BUCKET", "test_bucket")

    config = ExtractConfig.from_env(secrets_client=fake_secrets_client(secret_string))

    assert config.api_key == "real_key"


def test_config_raises_when_json_secret_has_no_known_field(monkeypatch):
    monkeypatch.setenv("SERPAPI_SECRET_NAME", "my-secret")
    monkeypatch.setenv("S3_BUCKET", "test_bucket")

    with pytest.raises(ValueError):
        ExtractConfig.from_env(
            secrets_client=fake_secrets_client('{"a": "1", "b": "2"}')
        )


def test_config_from_env_reads_values(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test_key")
    monkeypatch.setenv("S3_BUCKET", "test_bucket")
    monkeypatch.setenv("S3_PREFIX", "/raw/")
    monkeypatch.setenv("MAX_WORKERS", "2")

    config = ExtractConfig.from_env()

    assert config.api_key == "test_key"
    assert config.s3_bucket == "test_bucket"
    assert config.s3_prefix == "raw"
    assert config.max_workers == 2
    assert config.max_retries == 3  # default
    assert config.max_pages == 75  # default
    assert config.store_id == "1335"


def test_config_raises_when_store_id_missing(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test_key")
    monkeypatch.setenv("S3_BUCKET", "test_bucket")
    monkeypatch.delenv("STORE_ID")

    with pytest.raises(EnvironmentError, match="STORE_ID"):
        ExtractConfig.from_env()


def test_config_raises_when_store_id_not_a_number(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test_key")
    monkeypatch.setenv("S3_BUCKET", "test_bucket")
    monkeypatch.setenv("STORE_ID", "surprise")

    with pytest.raises(EnvironmentError, match="whole number"):
        ExtractConfig.from_env()


def test_config_raises_when_required_env_missing(monkeypatch):
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    monkeypatch.delenv("S3_BUCKET", raising=False)

    with pytest.raises(EnvironmentError):
        ExtractConfig.from_env()


def test_get_extractor_searches_only_the_configured_store(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test_key")
    monkeypatch.setenv("S3_BUCKET", "test_bucket")
    monkeypatch.setattr(handler, "_extractor", None)

    with patch.object(handler.serpapi, "Client"), patch.object(handler.boto3, "client"):
        extractor = handler.get_extractor()

    assert extractor._store_id == "1335"


# ---------- TargetSerpClient ----------


def build_client(search_mock, max_retries=3, max_pages=50):
    with patch.object(handler.serpapi, "Client") as client_cls:
        client_cls.return_value.search = search_mock
        return TargetSerpClient(
            "test_key", max_retries=max_retries, max_pages=max_pages
        )


def page_response(results, has_next):
    response = {"organic_results": results}
    if has_next:
        response["serpapi_pagination"] = {
            "next": "https://serpapi.com/search.json?page=next"
        }
    return response


def test_search_sends_facet_when_category_uses_it():
    search_mock = MagicMock(return_value={"organic_results": [{"title": "almonds"}]})
    client = build_client(search_mock)

    assert client.search("nuts-seeds-snacks-grocery", "1335", WITH_FACET) == [
        {"title": "almonds"}
    ]
    search_mock.assert_called_once_with(
        {
            "engine": "target",
            "q": "nuts-seeds-snacks-grocery",
            "store_id": "1335",
            "category_id": "tc851",
            "include_filters": "true",
            "facet": "xmf9o",
            "page": 1,
        }
    )


def test_search_omits_facet_when_category_does_not_use_it():
    search_mock = MagicMock(return_value={"organic_results": []})
    client = build_client(search_mock)

    client.search("coffee", "1335", WITHOUT_FACET)

    params = search_mock.call_args.args[0]
    assert "facet" not in params
    assert params["category_id"] == "tc999"
    assert params["include_filters"] == "true"


def test_search_sends_same_params_on_every_page():
    search_mock = MagicMock(
        side_effect=[
            page_response([1], has_next=True),
            page_response([2], has_next=False),
        ]
    )
    client = build_client(search_mock)

    assert client.search("nuts-seeds-snacks-grocery", "1335", WITH_FACET) == [1, 2]
    for call in search_mock.call_args_list:
        params = call.args[0]
        assert params["category_id"] == "tc851"
        assert params["facet"] == "xmf9o"
        assert params["include_filters"] == "true"


def test_search_follows_pagination_until_no_next_page():
    search_mock = MagicMock(
        side_effect=[
            page_response([1, 2], has_next=True),
            page_response([3, 4], has_next=True),
            page_response([5], has_next=False),
        ]
    )
    client = build_client(search_mock)

    assert client.search("coffee", "1335", WITHOUT_FACET) == [1, 2, 3, 4, 5]
    pages = [call.args[0]["page"] for call in search_mock.call_args_list]
    assert pages == [1, 2, 3]


def test_search_stops_on_empty_page_even_if_next_present():
    search_mock = MagicMock(
        side_effect=[
            page_response([1], has_next=True),
            page_response([], has_next=True),
        ]
    )
    client = build_client(search_mock)

    assert client.search("coffee", "1335", WITHOUT_FACET) == [1]
    assert search_mock.call_count == 2


def test_search_stops_at_max_pages():
    search_mock = MagicMock(return_value=page_response([1], has_next=True))
    client = build_client(search_mock, max_pages=3)

    assert client.search("coffee", "1335", WITHOUT_FACET) == [1, 1, 1]
    assert search_mock.call_count == 3


def test_search_retries_failed_page_without_restarting():
    search_mock = MagicMock(
        side_effect=[
            page_response([1], has_next=True),
            RuntimeError("boom"),
            page_response([2], has_next=False),
        ]
    )
    client = build_client(search_mock)

    with patch.object(handler.time, "sleep"):
        assert client.search("coffee", "1335", WITHOUT_FACET) == [1, 2]

    pages = [call.args[0]["page"] for call in search_mock.call_args_list]
    assert pages == [1, 2, 2]


def test_search_returns_empty_list_when_no_organic_results():
    client = build_client(MagicMock(return_value={}))
    assert client.search("coffee", "1335", WITHOUT_FACET) == []


def test_search_raises_after_max_retries():
    search_mock = MagicMock(side_effect=RuntimeError("boom"))
    client = build_client(search_mock, max_retries=2)

    with patch.object(handler.time, "sleep"), pytest.raises(RuntimeError):
        client.search("coffee", "1335", WITHOUT_FACET)

    assert search_mock.call_count == 2


def test_search_error_does_not_leak_api_key():
    search_mock = MagicMock(
        side_effect=RuntimeError(
            "401 Unauthorized for url: https://serpapi.com/search?engine=target&api_key=secret123&q=x"
        )
    )
    client = build_client(search_mock, max_retries=1)

    with pytest.raises(RuntimeError) as exc_info:
        client.search("coffee", "1335", WITHOUT_FACET)

    assert "secret123" not in str(exc_info.value)
    assert "api_key=REDACTED" in str(exc_info.value)


# ---------- S3Writer ----------


def test_build_key_uses_date_only():
    writer = S3Writer("bucket", "raw", s3_client=MagicMock())
    assert writer.build_key("2026_12_08") == "raw/2026_12_08_target.json"


def test_write_json_puts_object_to_s3():
    s3_mock = MagicMock()
    writer = S3Writer("bucket", "raw", s3_client=s3_mock)

    key = writer.write_json("raw/file.json", {"a": 1})

    assert key == "raw/file.json"
    s3_mock.put_object.assert_called_once_with(
        Bucket="bucket",
        Key="raw/file.json",
        Body=json.dumps({"a": 1}).encode("utf-8"),
        ContentType="application/json",
    )


# ---------- TargetExtractor ----------


def test_run_writes_results_and_records_errors():
    def fake_search(query, store_id, category):
        if query == "bad query":
            raise RuntimeError("boom")
        return [{"title": query}]

    client = MagicMock()
    client.search.side_effect = fake_search
    writer = MagicMock()
    writer.build_key.return_value = "raw/key.json"
    writer.write_json.return_value = "raw/key.json"

    queries = {"coffee": WITHOUT_FACET, "bad query": WITH_FACET}
    summary = TargetExtractor(client, writer, "1335", queries).run()

    assert summary == {
        "store_id": "1335",
        "s3_key": "raw/key.json",
        "queries_ok": 1,
        "queries_failed": 1,
    }
    payload = writer.write_json.call_args.args[1]
    assert payload["source"] == "serpapi_target"
    assert payload["results"] == {"coffee": [{"title": "coffee"}]}
    assert payload["errors"] == {"bad query": "boom"}
    sent = {call.args[0]: call.args[1:] for call in client.search.call_args_list}
    assert sent == {
        "coffee": ("1335", WITHOUT_FACET),
        "bad query": ("1335", WITH_FACET),
    }


def test_search_queries_map_text_to_string_category():
    assert handler.search_queries["nuts-seeds-snacks-grocery"] == WITH_FACET
    for query, category in handler.search_queries.items():
        assert isinstance(query, str)
        assert isinstance(category, TargetCategory)
        assert isinstance(category.category_id, str) and category.category_id
        assert isinstance(category.use_facet, bool)


# ---------- lambda_handler ----------


@pytest.mark.parametrize("failed, expected_status", [(0, 200), (2, 207)])
def test_lambda_handler_status_code(failed, expected_status):
    extractor = MagicMock()
    extractor.run.return_value = {
        "store_id": "1335",
        "s3_key": "k",
        "queries_ok": 1,
        "queries_failed": failed,
    }

    with patch.object(handler, "get_extractor", return_value=extractor):
        response = lambda_handler({}, None)

    assert response["statusCode"] == expected_status
    assert json.loads(response["body"])["queries_failed"] == failed
