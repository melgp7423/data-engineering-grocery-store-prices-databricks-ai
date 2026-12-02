import json
import logging
import os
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
    def from_env(cls):
        missing = [k for k in ("SERPAPI_API_KEY", "S3_BUCKET") if not os.environ.get(k)]
        if missing:
            raise EnvironmentError(f"missing required environment variables: {missing}")
        return cls(
            api_key=os.environ["SERPAPI_API_KEY"],
            s3_bucket=os.environ["S3_BUCKET"],
            s3_prefix=os.environ.get("S3_PREFIX").strip("/"),
            max_workers=int(os.environ.get("MAX_WORKERS", 5)),
            max_retries=int(os.environ.get("MAX_RETRIES", 3)),
        )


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
                    raise
                wait_seconds = 2 ** attempt
                logger.warning(
                    "search failed (store_id=%s, q=%r, attempt=%s): %s; retrying in %ss",
                    store_id, query, attempt, error, wait_seconds,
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
                    logger.error("query failed (city=%s, q=%r): %s", city, query, error)
                    errors[query] = str(error)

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


# Built on first invocation and reused on warm starts (clients and
# connections are not recreated on every invoke).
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

