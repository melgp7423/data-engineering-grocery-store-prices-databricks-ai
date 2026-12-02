import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone

import boto3
import serpapi

logger = logging.getLogger()
logger.setLevel(logging.INFO)

trader_joes_stores = {
    "Surprise": 92,
    "Goodyear": 289,
    "Phoenix": 320,
}

search_queries = [
    "fresh fruits veggies",
    "meat seafood plant based"
]


@dataclass(frozen=True)
class ExtractConfig:
    api_key: str
    s3_bucket: str
    s3_prefix: str = "raw"
    max_workers: int = 5
    max_retries: int = 3

    @classmethod
    def from_env(cls, secrets_client=None):
        if not os.environ.get("S3_BUCKET"):
            raise EnvironmentError("missing required environment variable: S3_BUCKET")
        return cls(
            api_key=resolve_api_key(secrets_client),
            s3_bucket=os.environ["S3_BUCKET"],
            s3_prefix=os.environ.get("S3_PREFIX", "raw").strip("/"),
            max_workers=int(os.environ.get("MAX_WORKERS", 5)),
            max_retries=int(os.environ.get("MAX_RETRIES", 3)),
        )


# Field names a JSON (key/value) secret might store the key under.
SECRET_JSON_KEYS = ("SERPAPI_API_KEY", "serpapi_api_key", "api_key", "SerpAPIKey")


def resolve_api_key(secrets_client=None):
    """Return the SerpApi key.

    In Lambda, set SERPAPI_SECRET_NAME to the Secrets Manager secret name and the
    key is read from there. SERPAPI_API_KEY (the raw key) is a fallback for local runs.
    """
    secret_name = os.environ.get("SERPAPI_SECRET_NAME")
    if secret_name:
        client = secrets_client or boto3.client("secretsmanager")
        secret = client.get_secret_value(SecretId=secret_name)["SecretString"].strip()
        try:
            parsed = json.loads(secret)
        except json.JSONDecodeError:
            return secret  # plaintext secret: the value is the key itself
        if isinstance(parsed, dict):
            for field in SECRET_JSON_KEYS:
                if parsed.get(field):
                    return parsed[field]
            if len(parsed) == 1:
                return next(iter(parsed.values()))
            raise ValueError(
                f"secret {secret_name!r} is JSON but has none of the fields {SECRET_JSON_KEYS}"
            )
        return str(parsed)

    api_key = os.environ.get("SERPAPI_API_KEY")
    if api_key:
        return api_key
    raise EnvironmentError("set SERPAPI_SECRET_NAME (or SERPAPI_API_KEY for local runs)")


_API_KEY_PATTERN = re.compile(r"(api_key=)[^&\s]+")


def redact(message):
    """Hide the api_key query parameter that SerpApi puts in its error URLs."""
    return _API_KEY_PATTERN.sub(r"\1REDACTED", str(message))


class TraderJoesSerpClient:

    def __init__(self, api_key, max_retries=3):
        self._client = serpapi.Client(api_key=api_key)
        self._max_retries = max_retries

    def search(self, query, store_id):
        params = {"engine": "trader_joes", "q": query, "store_id": store_id}
        for attempt in range(1, self._max_retries + 1):
            try:
                results = self._client.search(params)
                return results.get("organic_results", [])
            except Exception as error:
                if attempt == self._max_retries:
                    raise RuntimeError(redact(error)) from None
                wait_seconds = 2 ** attempt
                logger.warning(
                    "search failed (store_id=%s, q=%r, attempt=%s): %s; retrying in %ss",
                    store_id, query, attempt, redact(error), wait_seconds,
                )
                time.sleep(wait_seconds)


class S3Writer:

    def __init__(self, bucket, prefix, s3_client=None):
        self._bucket = bucket
        self._prefix = prefix
        self._s3 = s3_client or boto3.client("s3")

    def build_key(self, extract_date, city):
        city_slug = city.strip().lower().replace(" ", "_")
        file_name = f"{extract_date}_trader_joes_{city_slug}.json"
        return f"{self._prefix}/{file_name}"

    def write_json(self, key, payload):
        self._s3.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=json.dumps(payload).encode("utf-8"),
            ContentType="application/json",
        )
        return key


class TraderJoesExtractor:

    def __init__(self, client, writer, stores, queries, max_workers=5):
        self._client = client
        self._writer = writer
        self._stores = stores
        self._queries = queries
        self._max_workers = max_workers

    def extract_store(self, city, store_id, extract_date):
        results, errors = {}, {}
        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            futures = {
                pool.submit(self._client.search, query, store_id): query
                for query in self._queries
            }
            for future in as_completed(futures):
                query = futures[future]
                try:
                    results[query] = future.result()
                except Exception as error:
                    logger.error("query failed (city=%s, q=%r): %s", city, query, redact(error))
                    errors[query] = redact(error)

        payload = {
            "extract_date": extract_date,
            "city": city,
            "store_id": store_id,
            "source": "serpapi_trader_joes",
            "results": results,
            "errors": errors,
        }
        key = self._writer.write_json(self._writer.build_key(extract_date, city), payload)
        logger.info("wrote %s (%s ok, %s failed)", key, len(results), len(errors))
        return {"city": city, "s3_key": key, "queries_ok": len(results), "queries_failed": len(errors)}

    def run(self):
        extract_date = datetime.now(timezone.utc).strftime("%Y_%m_%d")
        return [
            self.extract_store(city, store_id, extract_date)
            for city, store_id in self._stores.items()
        ]


_extractor = None


def get_extractor():
    global _extractor
    if _extractor is None:
        config = ExtractConfig.from_env()
        _extractor = TraderJoesExtractor(
            client=TraderJoesSerpClient(config.api_key, config.max_retries),
            writer=S3Writer(config.s3_bucket, config.s3_prefix),
            stores=trader_joes_stores,
            queries=search_queries,
            max_workers=config.max_workers,
        )
    return _extractor


def lambda_handler(event, context):
    summary = get_extractor().run()
    failed = sum(item["queries_failed"] for item in summary)
    return {
        "statusCode": 200 if failed == 0 else 207,
        "body": json.dumps({"files": summary, "failed_queries": failed}),
    }

