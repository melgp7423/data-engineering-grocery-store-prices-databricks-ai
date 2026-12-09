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

# Every query is prefixed so only Great Value items are extracted.
BRAND = "Great Value"

# walmart.com is the United States Walmart domain.
WALMART_DOMAIN = "walmart.com"

# SerpAPI caps Walmart pagination at page 100
WALMART_MAX_PAGE = 100

# search_queries is a list of query strings; BRAND is prepended automatically.

search_queries = [
    "fresh produce",
    "meat seafood",
    "bakery bread",
    "pantry",
    "lunch meats",
    "dips & spreads",
    "sausages",
    "hot dogs",
    "dairy eggs",
    "baking",
    "juice",
    "coffee",
]


@dataclass(frozen=True)
class ExtractConfig:
    api_key: str
    s3_bucket: str
    store_id: str
    s3_prefix: str = "raw"
    max_workers: int = 5
    max_retries: int = 3
    max_pages: int = 75

    @classmethod
    def from_env(cls, secrets_client=None):
        missing = [k for k in ("S3_BUCKET", "STORE_ID") if not os.environ.get(k)]
        if missing:
            raise EnvironmentError(f"missing required environment variables: {missing}")
        store_id = os.environ["STORE_ID"].strip()
        if not store_id.isdigit():
            raise EnvironmentError(
                f"STORE_ID must be a whole number, got {os.environ['STORE_ID']!r}"
            )
        return cls(
            api_key=resolve_api_key(secrets_client),
            s3_bucket=os.environ["S3_BUCKET"],
            store_id=store_id,
            s3_prefix=os.environ.get("S3_PREFIX", "raw").strip("/"),
            max_workers=int(os.environ.get("MAX_WORKERS", 5)),
            max_retries=int(os.environ.get("MAX_RETRIES", 3)),
            max_pages=min(int(os.environ.get("MAX_PAGES", 75)), WALMART_MAX_PAGE),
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


def branded_query(query):
    return f"{BRAND} {query}"


class WalmartSerpClient:

    def __init__(self, api_key, max_retries=3, max_pages=75):
        self._client = serpapi.Client(api_key=api_key)
        self._max_retries = max_retries
        self._max_pages = max_pages

    def search(self, query, store_id):
        all_results = []
        for page in range(1, self._max_pages + 1):
            response = self._search_page(query, store_id, page)
            page_results = response.get("organic_results", [])
            all_results.extend(page_results)
            has_next = bool(response.get("serpapi_pagination", {}).get("next"))
            if not page_results or not has_next:
                break
        else:
            logger.warning(
                "hit MAX_PAGES=%s (store_id=%s, query=%r); results may be incomplete",
                self._max_pages,
                store_id,
                branded_query(query),
            )
        logger.info(
            "fetched %s results over %s page(s) (store_id=%s, query=%r)",
            len(all_results),
            page,
            store_id,
            branded_query(query),
        )
        return all_results

    @staticmethod
    def build_params(query, store_id, page):
        return {
            "engine": "walmart",
            "query": branded_query(query),
            "walmart_domain": WALMART_DOMAIN,
            "store_id": store_id,
            "page": page,
        }

    def _search_page(self, query, store_id, page):
        params = self.build_params(query, store_id, page)
        for attempt in range(1, self._max_retries + 1):
            try:
                return self._client.search(params)
            except Exception as error:
                if attempt == self._max_retries:
                    raise RuntimeError(redact(error)) from None
                wait_seconds = 2**attempt
                logger.warning(
                    "search failed (store_id=%s, query=%r, page=%s, attempt=%s): %s; retrying in %ss",
                    store_id,
                    params["query"],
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
        return f"{self._prefix}/{extract_date}_walmart_neighborhood_market.json"

    def write_json(self, key, payload):
        self._s3.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=json.dumps(payload).encode("utf-8"),
            ContentType="application/json",
        )
        return key


class WalmartExtractor:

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
                pool.submit(self._client.search, query, self._store_id): query
                for query in self._queries
            }
            for future in as_completed(futures):
                query = futures[future]
                try:
                    results[query] = future.result()
                except Exception as error:
                    logger.error(
                        "query failed (store_id=%s, query=%r): %s",
                        self._store_id,
                        branded_query(query),
                        redact(error),
                    )
                    errors[query] = redact(error)

        payload = {
            "extract_date": extract_date,
            "store_id": self._store_id,
            "source": "serpapi_walmart",
            "brand": BRAND,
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
        _extractor = WalmartExtractor(
            client=WalmartSerpClient(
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
