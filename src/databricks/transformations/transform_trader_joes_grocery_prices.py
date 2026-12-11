from pyspark.sql import functions as F
from pyspark.sql.types import (
    StructType,
    StructField,
    StringType,
    DoubleType,
    ArrayType,
    MapType,
)

SOURCE_TABLE = dbutils.widgets.get("source_table")
TARGET_TABLE = dbutils.widgets.get("target_table")

product_schema = StructType(
    [
        StructField(
            "product_id", StringType()
        ),  # string keeps leading zeros ("011364")
        StructField("title", StringType()),
        StructField("extracted_price", DoubleType()),
    ]
)
results_schema = MapType(StringType(), ArrayType(product_schema))


raw_df = spark.read.table(SOURCE_TABLE)


products_df = (
    raw_df
    # struct -> map<query_name, array<product>>, keeping only the 3 product fields
    .withColumn("results", F.from_json(F.to_json("results"), results_schema))
    # one row per search query
    .select(
        "extract_date",
        "store_id",
        "source",
        F.explode("results").alias("search_query", "products"),
    )
    # one row per product
    .select(
        "extract_date",
        "store_id",
        "source",
        "search_query",
        F.explode("products").alias("product"),
    )
    .select(
        F.to_date("extract_date", "yyyy_MM_dd").alias("extract_date"),
        F.col("store_id").cast("int").alias("store_id"),
        F.col("source"),
        F.col("search_query"),
        F.col("product.product_id").alias("product_id"),
        F.trim(F.regexp_replace("product.title", r"\s+", " ")).alias("title"),
        F.col("product.extracted_price").alias("extracted_price"),
    )
    .dropDuplicates(["search_query", "product_id"])
)

(
    products_df.write.format("delta")
    .mode("overwrite")
    .option("overwriteSchema", "true")
    .saveAsTable(TARGET_TABLE)
)
