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

# Facet sent with every query whose TargetCategory has use_facet=True.
# Queries with use_facet=False send no facet at all.
# Facet sets to only extract Target brand items.
FACET = "xmf9o"


@dataclass(frozen=True)
class TargetCategory:
    category_id: str
    use_facet: bool = False


# search_queries dictionary is set up as "query" : TargetCategory(category_id, use_facet)

search_queries = {
    "dips-spreads-chips-snacks-cookies-grocery": TargetCategory(
        "5xsy5", use_facet=True
    ),
    "salad-mixes-kits-packaged-prepared-produce-grocery": TargetCategory(
        "by5pi", use_facet=True
    ),
    "pasta-pantry-grocery": TargetCategory("h92hn", use_facet=True),
    "rice-grains-dried-beans-pantry-grocery": TargetCategory("5xsyc", use_facet=True),
    "flours-meals-baking-ingredients-pantry-grocery": TargetCategory(
        "4u9lu", use_facet=True
    ),
    "sugar-sweeteners-pantry-grocery": TargetCategory("5xt0u", use_facet=True),
    "nuts-seeds-snacks-grocery": TargetCategory("tc851", use_facet=True),
    "herbs-spices-seasonings-pantry-grocery": TargetCategory("5xszu", use_facet=True),
    "sugar-sweeteners-pantry-grocery": TargetCategory("5xt0u", use_facet=True),
    "cooking-oil-pantry-grocery": TargetCategory("4u9ly", use_facet=True),
    "spreads-jams-nut-butters-pantry-grocery": TargetCategory("5xszr", use_facet=True),
    "canned-packaged-goods-pantry-grocery": TargetCategory("5xt05", use_facet=True),
    "olives-pickles-peppers-canned-packaged-goods-pantry-grocery": TargetCategory(
        "40p8x", use_facet=True
    ),
    "dairy-eggs-cheese-grocery": TargetCategory("5xszm", use_facet=True),
    "coffee-beverages-grocery": TargetCategory("4yi5p", use_facet=True),
    "deli-grocery": TargetCategory("5hp74", use_facet=True),
    "fresh-fruit-produce-grocery": TargetCategory("4tglt", use_facet=False),
    "fresh-vegetables-produce-grocery": TargetCategory("4tglh", use_facet=False),
    "fresh-beef-meat-seafood-grocery": TargetCategory("4tgi8", use_facet=False),
    "fresh-chicken-meat-seafood-grocery": TargetCategory("4tgi7", use_facet=False),
    "fresh-pork-meat-seafood-grocery": TargetCategory("4tgi2", use_facet=False),
    "bacon-hot-dogs-sausage-fresh-meat-seafood-grocery": TargetCategory(
        "crmcy", use_facet=False
    ),
    "seafood-meat-grocery": TargetCategory("4tgi0", use_facet=False),
    "plant-based-meat-alternatives-fresh-seafood-grocery": TargetCategory(
        "4tgi3", use_facet=False
    ),
    "breads-bakery-bread-grocery": TargetCategory("5xt18", use_facet=False),
    "tortillas-flatbreads-wraps-bakery-bread-grocery": TargetCategory(
        "4ss7f", use_facet=False
    ),
    "rolls-buns-bakery-bread-grocery": TargetCategory("c51ff", use_facet=False),
    "milk-plant-based-dairy-eggs-cheese-grocery": TargetCategory(
        "5xszh", use_facet=False
    ),
    "juice-beverages-grocery": TargetCategory("5xt0o", use_facet=False),
    "wine-beer-liquor-beverages": TargetCategory("5n5q6", use_facet=False),
    "canned-powdered-milk-baking-ingredients-pantry-grocery": TargetCategory(
        "5xt03", use_facet=False
    ),
}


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
            max_pages=int(os.environ.get("MAX_PAGES", 75)),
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


class TargetSerpClient:

    def __init__(self, api_key, max_retries=3, max_pages=75):
        self._client = serpapi.Client(api_key=api_key)
        self._max_retries = max_retries
        self._max_pages = max_pages

    def search(self, query, store_id, category):
        all_results = []
        for page in range(1, self._max_pages + 1):
            response = self._search_page(query, store_id, page, category)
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
                category.category_id,
            )
        logger.info(
            "fetched %s results over %s page(s) (store_id=%s, q=%r, category_id=%s)",
            len(all_results),
            page,
            store_id,
            query,
            category.category_id,
        )
        return all_results

    @staticmethod
    def build_params(query, store_id, page, category):
        params = {
            "engine": "target",
            "q": query,
            "store_id": store_id,
            "category_id": category.category_id,
            "include_filters": "true",
            "page": page,
        }
        if category.use_facet:
            params["facet"] = FACET
        return params

    def _search_page(self, query, store_id, page, category):
        params = self.build_params(query, store_id, page, category)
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
        return f"{self._prefix}/{extract_date}_target.json"

    def write_json(self, key, payload):
        self._s3.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=json.dumps(payload).encode("utf-8"),
            ContentType="application/json",
        )
        return key


class TargetExtractor:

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
                pool.submit(self._client.search, query, self._store_id, category): query
                for query, category in self._queries.items()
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
            "source": "serpapi_target",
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
        _extractor = TargetExtractor(
            client=TargetSerpClient(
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
