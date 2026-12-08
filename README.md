# Grocery Store Prices – Databricks AI

A data engineering pipeline that collects grocery prices from three local stores and uses Databricks Genie to answer plain-English questions about where your shopping list costs the least.

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Tech Stack](#tech-stack)
- [Data Sources](#data-sources)
- [Getting Started](#getting-started)
- [Lessons Learned](#lessons-learned)

## Overview

The pipeline uses SerpAPI to pull product and price data from three retailers:

- **Trader Joe's**
- **Walmart Neighborhood Market**
- **Target**

The raw data is ingested, cleaned and standardized so prices can be compared across stores. Users can then ask Databricks Genie questions about their grocery list and get answers based on the latest prices.

With this data pipeline, a user is able to find the cheapest single store by giving Genie a grocery list. It is able to calculate the total cost at each store allowing a user to see which one gives you the lowest overall price for one trip.

It is also able to get an item by item breakdown if a user asks for a per-item price comparison. This allows a user to see which store has the best price on each product. If saving money matters more than convenience, the Databricks Genie can split a grocery list across stores, for example buying some items at Trader Joe's and the rest at Walmart.

### Example Questions for Genie

- _"Where is the cheapest place to buy milk, eggs, bread, bananas and chicken breast?"_
- _"What's the total cost of my list at each store?"_
- _"Break down the price of each item by store."_
- _"Which items on my list are cheapest at Trader Joe's?"_

## Architecture

_Add a diagram here (e.g. `docs/architecture.png`) and describe each stage._

```
SerpApi ──► AWS Lambda (extract) ──► Amazon S3 (raw) ──► Databricks (transform) ──► _TBD_
```

| Stage     | Component                  | Description                                    |
| --------- | -------------------------- | ---------------------------------------------- |
| Extract   | AWS Lambda (one per store) | Pulls grocery price data from SerpApi          |
| Store     | Amazon S3                  | Raw JSON landed under the `raw/` prefix        |
| Transform | Databricks                 | _Describe bronze / silver / gold layers, etc._ |
| Serve     | _TBD_                      | _Dashboards, AI/ML, queries, etc._             |

### Project Structure

```
.
├── src/
│   └── aws/
│       └── extract/
│           ├── extract_target_grocery_prices/
│           ├── extract_trader_joes_grocery_prices/
│           └── extract_walmart_neighborhood_market_grocery_prices/
└── tests/
    └── aws/
        └── extract/
```

## Tech Stack

- AWS Lambda
- AWS S3 Buckets (Raw Data)
- AWS Secrets Manager
- Databricks
- Databricks Genie
- GitHub Actions (CI/CD)

## Data Sources

| Data                                       | Source                                                                         |
| ------------------------------------------ | ------------------------------------------------------------------------------ |
| Trader Joe's Grocery Prices                | [SerpApi - Trader Joes Search API](https://serpapi.com/trader-joes-search-api) |
| Target Grocery Prices                      | [SerpApi – Target Search API](https://serpapi.com/target-search-api)           |
| Walmart Neighborhood Market Grocery Prices | [SerpApi – Walmart Search API](https://serpapi.com/walmart-search-api)         |

## Getting Started

### Prerequisites

- Python _x.x_
- AWS account with access to Lambda, S3, and Secrets Manager
- SerpApi API key
- Databricks workspace
- _Other prerequisites_

### 1. Clone the repository

```bash
git clone <repo-url>
cd grocery-store-prices-databricks-ai
```

### 2. Install dependencies

```bash
pip install -r src/aws/extract/<function_name>/requirements.txt
```

### 3. Configure environment variables

| Variable              | Required | Default | Description                             |
| --------------------- | -------- | ------- | --------------------------------------- |
| `S3_BUCKET`           | Yes      | —       | Destination bucket for raw data         |
| `STORE_ID`            | Yes      | —       | Store identifier to search              |
| `SERPAPI_SECRET_NAME` | _?_      | —       | Secrets Manager secret holding the key  |
| `SERPAPI_API_KEY`     | _?_      | —       | API key (local development alternative) |
| `S3_PREFIX`           | No       | `raw`   | Key prefix for written objects          |
| `MAX_WORKERS`         | No       | `5`     | Concurrent request threads              |
| `MAX_RETRIES`         | No       | `3`     | Retry attempts per request              |
| `MAX_PAGES`           | No       | `50`    | Max pages fetched per search query      |

### 4. Run the tests

```bash
pytest tests/
```

### 5. Deploy the Lambda functions

_Describe how to package and deploy (console, AWS CLI, SAM, Terraform, etc.)._

### 6. Run the Databricks pipeline

_Describe how to run the notebooks / jobs / workflows._

---

## Lessons Learned

_Reflect on challenges, decisions, and takeaways._

- **Challenge:** _What was hard?_
  **Solution:** _How did you solve it?_
- **Challenge:** _..._
  **Solution:** _..._
- **What I'd do differently:** _..._
- **Next steps:** _..._
