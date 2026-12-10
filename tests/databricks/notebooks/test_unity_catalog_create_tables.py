import os
import re

import pytest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
NOTEBOOK_PATH = os.path.join(
    REPO_ROOT,
    "src",
    "databricks",
    "notebooks",
    "unity_catalog_create_tables.sql",
)

CATALOG_SCHEMA = "grocery_prices_s3_raw_data.default"

# table name -> notebook parameter that holds the S3 path
EXPECTED_TABLES = {
    "trader_joes_raw_data": "trader_joes_raw_s3_database",
    "target_raw_data": "target_raw_s3_database",
    "walmart_neighborhood_market_raw_data": "walmart_neighborhood_market_raw_s3_database",
}


@pytest.fixture(scope="module")
def notebook_source():
    with open(NOTEBOOK_PATH, encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def sql_cells(notebook_source):
    cells = notebook_source.split("-- COMMAND ----------")
    sql = []
    for cell in cells:
        lines = [
            line
            for line in cell.splitlines()
            if line.strip()
            and not line.startswith("-- MAGIC")
            and line.strip() != "-- Databricks notebook source"
        ]
        if lines:
            sql.append("\n".join(lines))
    return sql


@pytest.fixture(scope="module")
def statements_by_table(sql_cells):
    by_table = {}
    for cell in sql_cells:
        match = re.search(r"CREATE TABLE\s+([\w.]+)", cell, re.IGNORECASE)
        if match:
            by_table[match.group(1)] = cell
    return by_table


def test_notebook_header(notebook_source):
    assert notebook_source.startswith("-- Databricks notebook source")


def test_creates_exactly_the_expected_tables(statements_by_table):
    expected = {f"{CATALOG_SCHEMA}.{name}" for name in EXPECTED_TABLES}
    assert set(statements_by_table) == expected


@pytest.mark.parametrize("table, parameter", EXPECTED_TABLES.items())
def test_table_reads_json_from_its_s3_parameter(statements_by_table, table, parameter):
    statement = statements_by_table[f"{CATALOG_SCHEMA}.{table}"]
    assert re.search(r"SELECT \* FROM read_files\(", statement)
    assert f":{parameter}," in statement
    assert "format => 'json'" in statement
    assert statement.rstrip().endswith(";")


def test_walmart_table_enables_column_mapping(statements_by_table):
    # Walmart's JSON keys contain spaces, which Delta only allows with column mapping.
    statement = statements_by_table[
        f"{CATALOG_SCHEMA}.walmart_neighborhood_market_raw_data"
    ]
    assert "TBLPROPERTIES ('delta.columnMapping.mode' = 'name')" in statement


@pytest.mark.parametrize("table", ["trader_joes_raw_data", "target_raw_data"])
def test_other_tables_do_not_set_tblproperties(statements_by_table, table):
    statement = statements_by_table[f"{CATALOG_SCHEMA}.{table}"]
    assert "TBLPROPERTIES" not in statement


def test_parentheses_are_balanced(sql_cells):
    for cell in sql_cells:
        assert cell.count("(") == cell.count(")"), cell
