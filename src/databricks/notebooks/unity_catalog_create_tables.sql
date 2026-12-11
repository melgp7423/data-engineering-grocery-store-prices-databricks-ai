-- Databricks notebook source
-- MAGIC %md 
-- MAGIC **Create a catalog table for Trader Joes Grocery Prices from the raw S3 bucket**

-- COMMAND ----------

CREATE OR REPLACE TABLE grocery_prices_s3_raw_data.default.trader_joes_raw_data AS
SELECT * FROM read_files(
  :trader_joes_raw_s3_database,
  format => 'json'
);

-- COMMAND ----------

-- MAGIC %md 
-- MAGIC **Create catalog table for Target Grocery Prices from the raw S3 bucket**

-- COMMAND ----------

CREATE OR REPLACE TABLE grocery_prices_s3_raw_data.default.target_raw_data AS
SELECT * FROM read_files(
  :target_raw_s3_database,
  format => 'json'
);

-- COMMAND ----------

-- MAGIC %md 
-- MAGIC **Create catalog table for Walmart Neighborhood Market Grocery Prices from the raw S3 bucket**

-- MAGIC TBLEPROPERTIES is required for this query because there were spaces within the lambda functions search queries. Lambda function search queries don't extract data as well with dashes between words

-- COMMAND ----------

CREATE OR REPLACE TABLE grocery_prices_s3_raw_data.default.walmart_neighborhood_market_raw_data 
TBLPROPERTIES ('delta.columnMapping.mode' = 'name')
AS
SELECT * FROM read_files(
  :walmart_neighborhood_market_raw_s3_database,
  format => 'json'
);
-- COMMAND ----------
