# CLAUDE.md

## Project overview

A data engineering pipeline that collects grocery prices from three local stores and uses Databricks Genie to answer plain-English questions about where your shopping list costs the least.

- **Stack:** AWS Lambda, AWS S3, AWS Secrets Manager, Databricks, Unity Catalog, Databricks Genie, Github Actions
- **Package manager:** pip
- **Runtime / versions:** Python 3.15.2

## Common commands

```bash
pip install             # Install dependencies
pytest                  # Run all tests
pytest path/to/file     # Run a single test
```

## Repository layout

```
.github         # CI/CD workflow for AWS Lambda Functions
src/
  aws/          # AWS Lambda Extract Handlers
  databricks/   # Databricks Notebooks and Transformation/Load Handlers
tests/          # Test files mirror src/ structure
```

## Code style and conventions

### General

- Use Unity Catalog three-part names (`catalog.schema.table`). Never hardcode
  the catalog or environment. Pass it in as a job/bundle parameter or widget.
- Keep notebooks thin: put logic in importable `.py` modules under `src/databricks/notebooks/` so it can be unit tested.
- Secrets come from `dbutils.secrets.get()`. Never hardcode tokens or keys.

### Python / PySpark

- Type hints on all function signatures; docstrings on public functions.
- Import PySpark functions as `from pyspark.sql import functions as F`,
  types as `from pyspark.sql import types as T`.
- Prefer built-in Spark functions over Python UDFs. If a UDF is unavoidable,
  use a pandas UDF.
- No `.collect()`, `.toPandas()` or `.count()` on large DataFrames except in
  tests or deliberate small lookups.
- Define explicit schemas for ingested data; don't rely on schema inference
  in production.
- Transformation functions take a DataFrame and return a DataFrame
  (no side effects) so they can be chained with `.transform()` and tested.
- Chain DataFrame operations in parentheses, one operation per line.

### SQL

- Uppercase keywords, snake_case lowercase identifiers.
- Use CTEs instead of nested subqueries; one CTE per logical step.
- No `SELECT *` in production queries; list columns explicitly.
- Always alias joined tables and qualify columns in joins.
- Use `MERGE INTO` for upserts into Delta tables, not delete-then-insert.
- Name tables by layer: `bronze_*`, `silver_*`, `gold_*`
  (or use separate schemas per layer; pick one and stay consistent).

### Testing

- Unit tests use pytest with a local SparkSession (or Databricks Connect)
  in `tests/`, mirroring `src/`.
- Test transformation functions with small, hand-built DataFrames.
