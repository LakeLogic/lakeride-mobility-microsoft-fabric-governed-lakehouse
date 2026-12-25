# LakeRide: a governed mobility lakehouse on Microsoft Fabric

**Can you trust yesterday's ride revenue?**

A payment arrives before the completed trip it belongs to. The pipeline finishes successfully.
Does that payment appear in yesterday's revenue?

LakeRide is a fictional ride-hailing business built with synthetic data. Follow a trip from booking
to payment and see how data contracts govern what reaches a report.

[Run on Microsoft Fabric](#quick-start) · [Trace the revenue figure](#how-ride-revenue-is-calculated) · [Browse the contracts](contracts/)

## The business in one picture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lakeride_ontology_dark.svg">
  <img alt="LakeRide business ontology: 11 core concepts. Riders take trips, drivers carry them out, charges bill them, and refunds come off net revenue" src="docs/images/lakeride_ontology_light.svg" width="760">
</picture>

*The core concepts and how they relate. Circle size shows how many Silver contracts hold each one.
The [business case](docs/business-case.md#business-ontology) lists every concept, its owner and the columns that join them.*

## Architecture

| Domains | Source systems | Data contracts | Source pipelines |
| ---: | ---: | ---: | ---: |
| 7 | 14 | 163 | 14 |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/lakeride_architecture_dark.png">
  <img alt="Domains publish data products into per-domain OneLake lakehouses, governed by contracts as code" src="docs/images/lakeride_architecture_light.png">
</picture>

Each domain has its own OneLake lakehouse. Fabric pipelines run shared Spark notebooks. Shared products combine data across domains.
The [Open Lakehouse Contract](https://github.com/LakeLogic/open-lakehouse-contract) defines the
specification. [LakeLogic Core](https://github.com/LakeLogic/LakeLogic) executes the pipelines.

## How ride revenue is calculated

1. **Marketplace** validates [completed trips](contracts/marketplace/lakeride/contracts/silver/silver_lakeride_trip_completed.yaml).
   For example, a negative fare fails the minimum fare check.
2. **Payments** supplies [charges](contracts/payments/stripe/contracts/silver/silver_stripe_charges.yaml), linked to trips by `trip_id`.
3. **Shared** joins succeeded charges to completed trips in the [daily revenue contract](contracts/shared/shared/contracts/gold/gold_fact_revenue_daily.yaml),
   converts them to GBP and takes off refunds, by city, vehicle type and day.

**The unmatched payment is excluded.** The join requires a matching completed trip.
Before signing off the figure, reconcile unmatched charges and check for late or quarantined trips.
A row with a missing exchange rate fails the `revenue_fx_complete` check and is held in quarantine, not published short.

![Quarantined completed trips in Fabric, each row with the rule it broke](docs/images/fabric_quarantine_rows.png)

Quarantine explains configured row failures. A missing match in a join is a separate issue.
The [business case](docs/business-case.md) walks through the wider story.

## Quick start

Running this uses paid compute. The input is synthetic, so you do not need credentials for live
ride-hailing or payment systems.

**Before deploying**

- An isolated demo workspace on a Fabric capacity (a trial works), with permission to create items.
- An authenticated Azure CLI (`az login`).
- Your workspace and lakehouse names in the [deployment target](platform/fabric/deploy/deployment_targets.json).
- Some pipelines reset layers or overwrite outputs. Keep them away from production tables.

From the repository root:

```bash
python platform/fabric/deploy.py --workspace lakeride_dev --lakehouse lakeride
```

Then run **`pl_data_00_mesh_orchestrator`** in the workspace. The seed pipeline makes the synthetic input.

### Verify the run

- Inspect accepted rows in the destination tables and rejected rows in the quarantine tables.
- Check run status and quality results in the run log.
- Query the revenue figure. In the `lakeride_shared` SQL endpoint, with default naming:

```sql
SELECT kpi_date, city_code, vehicle_type,
       gross_revenue_amount, refund_amount, net_revenue_amount
FROM gold.gold_fact_revenue_daily
ORDER BY kpi_date DESC, city_code;
```

## Business definitions and AI agents

**Your team and AI agents work from the same contracts.**

For example, [Marketplace](contracts/marketplace/_domain.yaml) describes business relationships,
ownership and service levels. System registries define dependencies. Table contracts specify
fields, transformations and validation rules. Together they give a catalogue or an AI agent
context for interpreting a metric and tracing its inputs.

LakeLogic Platform agents can propose changes through pull requests for human review.
The agents are separate from this repository. See [an example change in the Databricks project](https://github.com/LakeLogic/lakeride-mobility-databricks-governed-lakehouse/pull/74)
and the [agent metadata guide](docs/implementation-guide.md#how-ai-agents-work-from-it).

## Documentation

| Goal | Guide |
| --- | --- |
| Understand the business, its owners and every concept | [Business case](docs/business-case.md) |
| Deploy, run again and see what is untested | [Implementation guide](docs/implementation-guide.md) |
| Add a source or adapt the architecture | [Architecture reference](docs/architecture.md) |
| Publish the five Power BI reports | [Report guide](docs/implementation-guide.md#sample-reports) · [Report files](platform/reports/) |

Synthetic runs demonstrate the design. Before production use, validate permissions, recovery,
performance and business rules in your environment. Review the [limitations](docs/implementation-guide.md#evidence-and-limitations).

<sub>A community reference from the LakeLogic team, not an official Microsoft product. The same contracts also run on [Databricks](https://github.com/LakeLogic/lakeride-mobility-databricks-governed-lakehouse). [Apache 2.0 licensed](LICENSE).</sub>
