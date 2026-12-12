# Databricks notebook source
# MAGIC %md
# MAGIC **Use pandas to find missing data within the Walmart Neighborhood Market dataset**

# COMMAND ----------

from pyspark.sql import functions as F
from pyspark.sql import types as T

dbutils.widgets.text("source_table", "")
SOURCE_TABLE = dbutils.widgets.get("source_table")

CHECK_COLUMNS = ["product_id", "title", "product_type", "offer_price"]

# Where each check column lives inside a product struct.
# offer_price is nested under primary_offer.
COLUMN_PATHS = {
    "product_id": "product.product_id",
    "title": "product.title",
    "product_type": "product.product_type",
    "offer_price": "product.primary_offer.offer_price",
}

# COMMAND ----------

# MAGIC %md
# MAGIC **Flatten `results` (one field per search query, each an array of products) into one row per product**

# COMMAND ----------

product_schema = T.StructType(
    [
        T.StructField("product_id", T.StringType()),
        T.StructField("title", T.StringType()),
        T.StructField("product_type", T.StringType()),
        T.StructField(
            "primary_offer",
            T.StructType(
                [
                    T.StructField("offer_price", T.DoubleType()),
                ]
            ),
        ),
    ]
)

results_schema = T.MapType(T.StringType(), T.ArrayType(product_schema))

products_df = (
    spark.read.table(SOURCE_TABLE)
    .withColumn("results", F.from_json(F.to_json("results"), results_schema))
    .select(F.explode("results").alias("search_query", "products"))
    .select("search_query", F.explode("products").alias("product"))
    .select("search_query", *[F.col(COLUMN_PATHS[c]).alias(c) for c in CHECK_COLUMNS])
)

pdf = products_df.toPandas()

# Treat empty / whitespace-only strings as missing too, not just nulls.
pdf[CHECK_COLUMNS] = pdf[CHECK_COLUMNS].replace(r"^\s*$", None, regex=True)

# COMMAND ----------

# MAGIC %md
# MAGIC **Count missing values**

# COMMAND ----------

missing_mask = pdf[CHECK_COLUMNS].isna()

print(f"Total rows: {len(pdf)}")
print(f"Rows missing at least one value: {missing_mask.any(axis=1).sum()}")
print("\nMissing values per column:")
print(missing_mask.sum())

# COMMAND ----------

# MAGIC %md
# MAGIC **Missing values per search query, and the rows that have them**

# COMMAND ----------

missing_rows = pdf[missing_mask.any(axis=1)]

if missing_rows.empty:
    print("No missing values detected.")
else:
    display(missing_mask.groupby(pdf["search_query"]).sum().reset_index())
    display(missing_rows)
