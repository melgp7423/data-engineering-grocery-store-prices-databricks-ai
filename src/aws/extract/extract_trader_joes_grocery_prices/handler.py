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

# search_queries dictionary is set up as "query" : category_id

search_queries = {
    "fresh-fruits-veggies": 113,
    "meat-seafood-plant-based": 122,
    "pastas-grains": 140,
    "packaged-fish-meat-fruit-veg": 143,
    "nut-butters-fruit-spreads": 146,
    "oils-vinegars": 149,
    "for-baking-cooking": 152,
    "spices": 155,
    "cereals": 158,
    "honeys-syrups-nectars": 164,
    "nuts-dried-fruits-seeds": 176,
    "chips-crackers-crunchy-bites": 170,
    "dairy-eggs": 44,
    "cheese": 29,
    "bakery": 11,
    "wine-beer-liquor": 200,
    "juices-more": 185,
    "coffee-tea": 194,
    "non-dairy-bev": 191,
}


@dataclass(frozen=True)
class ExtractConfig:
    api_key: str
    s3_bucket: str
    store_id: int
    s3_prefix: str = "raw"
    max_workers: int = 5
    max_retries: int = 3
    max_pages: int = 50

    @classmethod
    def from_env(cls, secrets_client=None):
        missing = [k for k in ("S3_BUCKET", "STORE_ID") if not os.environ.get(k)]
        if missing:
            raise EnvironmentError(f"missing required environment variables: {missing}")
        try:
            store_id = int(os.environ["STORE_ID"])
        except ValueError:
            raise EnvironmentError(
                f"STORE_ID must be a whole number, got {os.environ['STORE_ID']!r}"
            ) from None
        return cls(
            api_key=resolve_api_key(secrets_client),
            s3_bucket=os.environ["S3_BUCKET"],
            store_id=store_id,
            s3_prefix=os.environ.get("S3_PREFIX", "raw").strip("/"),
            max_workers=int(os.environ.get("MAX_WORKERS", 5)),
            max_retries=int(os.environ.get("MAX_RETRIES", 3)),
            max_pages=int(os.environ.get("MAX_PAGES", 50)),
        )


SECRET_JSON_KEYS = ("SERPAPI_API_KEY", "serpapi_api_key", "api_key", "SerpAPIKey")


def resolve_api_key(secrets_client=None):

    secret_name = os.environ.get("SERPAPI_SECRET_NAME")
    if secret_name:
        client = secrets_client or boto3.client("secretsmanager")
        secret = client.get_secret_value(SecretId=secret_name)["SecretString"].strip()
        try:
            parsed = json.loads(secret)
        except json.JSONDecodeError:
            return secret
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
    raise EnvironmentError(
        "set SERPAPI_SECRET_NAME (or SERPAPI_API_KEY for local runs)"
    )


_API_KEY_PATTERN = re.compile(r"(api_key=)[^&\s]+")


def redact(message):
    return _API_KEY_PATTERN.sub(r"\1REDACTED", str(message))


class TraderJoesSerpClient:

    def __init__(self, api_key, max_retries=3, max_pages=50):
        self._client = serpapi.Client(api_key=api_key)
        self._max_retries = max_retries
        self._max_pages = max_pages

    def search(self, query, store_id, category_id=None):
        all_results = []
        for page in range(1, self._max_pages + 1):
            response = self._search_page(query, store_id, page, category_id)
            page_results = response.get("organic_results", [])
            all_results.extend(page_results)
            has_next = bool(response.get("serpapi_pagination", {}).get("next"))
            if not page_results or not has_next:
                break
        else:
            logger.warning(
                "hit MAX_PAGES=%s (store_id=%s, q=%r, category_id=%s); results may be incomplete",
                self._max_pages,
                store_id,
                query,
                category_id,
            )
        logger.info(
            "fetched %s results over %s page(s) (store_id=%s, q=%r, category_id=%s)",
            len(all_results),
            page,
            store_id,
            query,
            category_id,
        )
        return all_results

    def _search_page(self, query, store_id, page, category_id=None):
        params = {
            "engine": "trader_joes",
            "q": query,
            "store_id": store_id,
            "page": page,
        }
        if category_id is not None:
            params["category_id"] = category_id
        for attempt in range(1, self._max_retries + 1):
            try:
                return self._client.search(params)
            except Exception as error:
                if attempt == self._max_retries:
                    raise RuntimeError(redact(error)) from None
                wait_seconds = 2**attempt
                logger.warning(
                    "search failed (store_id=%s, q=%r, page=%s, attempt=%s): %s; retrying in %ss",
                    store_id,
                    query,
                    page,
                    attempt,
                    redact(error),
                    wait_seconds,
                )
                time.sleep(wait_seconds)


class S3Writer:

    def __init__(self, bucket, prefix, s3_client=None):
        self._bucket = bucket
        self._prefix = prefix
        self._s3 = s3_client or boto3.client("s3")

    def build_key(self, extract_date):
        return f"{self._prefix}/{extract_date}_trader_joes.json"

    def write_json(self, key, payload):
        self._s3.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=json.dumps(payload).encode("utf-8"),
            ContentType="application/json",
        )
        return key


class TraderJoesExtractor:

    def __init__(self, client, writer, store_id, queries, max_workers=5):
        self._client = client
        self._writer = writer
        self._store_id = store_id
        self._queries = queries
        self._max_workers = max_workers

    def run(self):
        extract_date = datetime.now(timezone.utc).strftime("%Y_%m_%d")
        results, errors = {}, {}
        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            futures = {
                pool.submit(
                    self._client.search, query, self._store_id, category_id
                ): query
                for query, category_id in self._queries.items()
            }
            for future in as_completed(futures):
                query = futures[future]
                try:
                    results[query] = future.result()
                except Exception as error:
                    logger.error(
                        "query failed (store_id=%s, q=%r): %s",
                        self._store_id,
                        query,
                        redact(error),
                    )
                    errors[query] = redact(error)

        payload = {
            "extract_date": extract_date,
            "store_id": self._store_id,
            "source": "serpapi_trader_joes",
            "results": results,
            "errors": errors,
        }
        key = self._writer.write_json(self._writer.build_key(extract_date), payload)
        logger.info("wrote %s (%s ok, %s failed)", key, len(results), len(errors))
        return {
            "store_id": self._store_id,
            "s3_key": key,
            "queries_ok": len(results),
            "queries_failed": len(errors),
        }


_extractor = None


def get_extractor():
    global _extractor
    if _extractor is None:
        config = ExtractConfig.from_env()
        _extractor = TraderJoesExtractor(
            client=TraderJoesSerpClient(
                config.api_key, config.max_retries, config.max_pages
            ),
            writer=S3Writer(config.s3_bucket, config.s3_prefix),
            store_id=config.store_id,
            queries=search_queries,
            max_workers=config.max_workers,
        )
    return _extractor


def lambda_handler(event, context):
    summary = get_extractor().run()
    return {
        "statusCode": 200 if summary["queries_failed"] == 0 else 207,
        "body": json.dumps(summary),
    }
