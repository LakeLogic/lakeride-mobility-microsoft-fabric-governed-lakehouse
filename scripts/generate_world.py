#!/usr/bin/env python
"""Generate a realistic LakeRide world: UK, Ireland, France and the Netherlands.

    python scripts/generate_world.py --out ./_world --start 2026-09-01 --months 3

Writes landing files for the reference, marketplace, payments and marketing systems, in the
folders and partition layout the bronze contracts read:

    <out>/<domain>/landing/<system>/<entity>/[y_YYYY/m_MM/d_DD/h_HH/]<entity>_<date>.csv

The world reconciles by construction, which independently generated tables cannot:

* Demand follows population: London is many times busier than Basildon; the UK is the home
  market (about 70% of trips); neighbourhood zones inside each town carry their own weight.
* Time has shape: month-on-month growth, a weekly cycle (Friday and Saturday nights, weekday
  commutes), an hour-of-day curve and a December lift.
* Every trip starts as a request; most complete, some are cancelled (with a reason), a few
  find no driver. Each completed trip has exactly one Stripe charge (fare + tip, in the
  country's currency); about 3% of charges are refunded, never above the charge; drivers are
  paid weekly the sum of their charges less 25% commission and refunds, in their currency.
* Ratings skew high (4.7 to 5.0); a few weak drivers rate low and attract refunds.
* Campaigns (Google Ads, Meta Ads, HubSpot email) spend daily and acquire riders; a rider who
  signs up in the window is attributed to one campaign, and the ads' conversions are those
  sign-ups. GA sessions carry the campaign that brought the rider in.
* Campaigns reach more than riders: driver recruitment emails go to drivers and to prospects who
  are in no profile, rider email campaigns also send push notifications to riders with the app,
  and people who click an ad without signing up leave anonymous sessions (no user_id).
* Deliberate mess: about 1.5% of trip and charge rows break a rule (a missing key, a negative
  fare, an unknown city), and about 5% of completed trips and charges arrive again as a later
  version (a tip added, a pending charge that succeeded), for deduplication to resolve.

Seeded, so the same arguments give the same world. Needs numpy and pandas.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

# ── geography ──────────────────────────────────────────────────────────────────────────────
# (city_code, name, country, region, county, lat, lng, population, timezone)
PLACES = [
    ("LON", "London", "GB", "London", "Greater London", 51.5074, -0.1278, 8_900_000, "Europe/London"),
    ("MAN", "Manchester", "GB", "North West", "Greater Manchester", 53.4808, -2.2426, 2_800_000, "Europe/London"),
    ("BHM", "Birmingham", "GB", "West Midlands", "West Midlands", 52.4862, -1.8904, 2_600_000, "Europe/London"),
    ("LDS", "Leeds", "GB", "Yorkshire and the Humber", "West Yorkshire", 53.8008, -1.5491, 1_900_000, "Europe/London"),
    ("GLA", "Glasgow", "GB", "Scotland", "Glasgow City", 55.8642, -4.2518, 1_700_000, "Europe/London"),
    ("LIV", "Liverpool", "GB", "North West", "Merseyside", 53.4084, -2.9916, 900_000, "Europe/London"),
    ("NCL", "Newcastle", "GB", "North East", "Tyne and Wear", 54.9783, -1.6178, 800_000, "Europe/London"),
    ("BRS", "Bristol", "GB", "South West", "Bristol", 51.4545, -2.5879, 700_000, "Europe/London"),
    ("EDI", "Edinburgh", "GB", "Scotland", "City of Edinburgh", 55.9533, -3.1883, 530_000, "Europe/London"),
    ("CDF", "Cardiff", "GB", "Wales", "Cardiff", 51.4816, -3.1791, 480_000, "Europe/London"),
    ("BTN", "Brighton", "GB", "South East", "East Sussex", 50.8225, -0.1372, 290_000, "Europe/London"),
    ("RDG", "Reading", "GB", "South East", "Berkshire", 51.4543, -0.9781, 230_000, "Europe/London"),
    ("MKN", "Milton Keynes", "GB", "South East", "Buckinghamshire", 52.0406, -0.7594, 230_000, "Europe/London"),
    ("SOS", "Southend-on-Sea", "GB", "East of England", "Essex", 51.5459, 0.7077, 180_000, "Europe/London"),
    ("CBG", "Cambridge", "GB", "East of England", "Cambridgeshire", 52.2053, 0.1218, 150_000, "Europe/London"),
    ("OXF", "Oxford", "GB", "South East", "Oxfordshire", 51.7520, -1.2577, 150_000, "Europe/London"),
    ("CHM", "Chelmsford", "GB", "East of England", "Essex", 51.7356, 0.4685, 120_000, "Europe/London"),
    ("BSL", "Basildon", "GB", "East of England", "Essex", 51.5761, 0.4886, 110_000, "Europe/London"),
    ("DUB", "Dublin", "IE", "Eastern and Midland", "County Dublin", 53.3498, -6.2603, 1_400_000, "Europe/Dublin"),
    ("ORK", "Cork", "IE", "Southern", "County Cork", 51.8985, -8.4756, 210_000, "Europe/Dublin"),
    ("GWY", "Galway", "IE", "Northern and Western", "County Galway", 53.2707, -9.0568, 85_000, "Europe/Dublin"),
    ("PAR", "Paris", "FR", "Île-de-France", "Paris", 48.8566, 2.3522, 2_100_000, "Europe/Paris"),
    ("LYS", "Lyon", "FR", "Auvergne-Rhône-Alpes", "Rhône", 45.7640, 4.8357, 520_000, "Europe/Paris"),
    ("MRS", "Marseille", "FR", "Provence-Alpes-Côte d'Azur", "Bouches-du-Rhône", 43.2965, 5.3698, 870_000, "Europe/Paris"),
    ("BOD", "Bordeaux", "FR", "Nouvelle-Aquitaine", "Gironde", 44.8378, -0.5792, 260_000, "Europe/Paris"),
    ("AMS", "Amsterdam", "NL", "North Holland", "Noord-Holland", 52.3676, 4.9041, 880_000, "Europe/Amsterdam"),
    ("RTM", "Rotterdam", "NL", "South Holland", "Zuid-Holland", 51.9244, 4.4777, 650_000, "Europe/Amsterdam"),
    ("HAG", "The Hague", "NL", "South Holland", "Zuid-Holland", 52.0705, 4.3007, 550_000, "Europe/Amsterdam"),
    ("UTC", "Utrecht", "NL", "Utrecht", "Utrecht", 52.0907, 5.1214, 360_000, "Europe/Amsterdam"),
]
COUNTRY_SHARE = {"GB": 0.70, "FR": 0.15, "NL": 0.09, "IE": 0.06}
CURRENCY = {"GB": "GBP", "IE": "EUR", "FR": "EUR", "NL": "EUR"}
GEO_COUNTRY = {"GB": "United Kingdom", "IE": "Ireland", "FR": "France", "NL": "Netherlands"}
LONDON_ZONES = ["Westminster", "Camden", "Islington", "Hackney", "Tower Hamlets", "Southwark", "Lambeth",
                "Kensington and Chelsea", "Hammersmith and Fulham", "Wandsworth", "Greenwich", "Croydon"]
ZONE_SUFFIXES = ["Centre", "North", "South", "East", "West", "University Quarter", "Station", "Airport"]
# fare = (base + per_km * km + per_min * min) * surge, in local currency
FARE = {"GB": (2.50, 1.25, 0.20), "IE": (3.80, 1.30, 0.25), "FR": (3.00, 1.10, 0.30), "NL": (3.50, 1.40, 0.25)}

PAY_METHODS = ["credit_card", "debit_card", "apple_pay", "google_pay", "paypal", "bank_transfer"]
PAY_WEIGHTS = [0.32, 0.30, 0.18, 0.12, 0.06, 0.02]
VEHICLE_TYPES = [("standard", "Standard", 4, "standard", False), ("premium", "Premium", 4, "premium", True),
                 ("basic", "Basic", 4, "basic", False), ("pro", "XL", 6, "pro", True),
                 ("enterprise", "Executive", 4, "enterprise", True)]
VEHICLE_WEIGHTS = [0.62, 0.14, 0.12, 0.08, 0.04]
CANCEL_REASONS = [  # code, label, actor, charges fee, counts against driver, severity, weight
    ("RIDER_CHANGED_MIND", "Rider changed their mind", "rider", False, False, "low", 0.34),
    ("RIDER_LATE_CANCEL", "Rider cancelled after driver arrived", "rider", True, False, "medium", 0.16),
    ("DRIVER_TOO_FAR", "Driver too far away", "rider", False, True, "medium", 0.18),
    ("DRIVER_NO_SHOW", "Driver did not arrive", "driver", False, True, "high", 0.10),
    ("DRIVER_DECLINED", "Driver declined the trip", "driver", False, True, "medium", 0.14),
    ("PAYMENT_FAILED", "Payment could not be taken", "system", False, False, "high", 0.05),
    ("SAFETY_CONCERN", "Safety concern reported", "driver", False, False, "high", 0.03),
]
PAYMENT_SEED = [("credit_card", "Credit card", "card", True, False), ("debit_card", "Debit card", "card", True, False),
                ("apple_pay", "Apple Pay", "wallet", False, True), ("google_pay", "Google Pay", "wallet", False, True),
                ("paypal", "PayPal", "wallet", True, False), ("bank_transfer", "Bank transfer", "bank", True, False)]
FIRST = ["Oliver", "Amelia", "George", "Isla", "Harry", "Ava", "Noah", "Mia", "Jack", "Sophia", "Liam", "Emma",
         "Lucas", "Chloé", "Sean", "Aoife", "Daan", "Sanne", "Hugo", "Léa", "Mohammed", "Priya", "Tom", "Grace"]
LAST = ["Smith", "Jones", "Taylor", "Brown", "Williams", "Wilson", "Murphy", "Kelly", "Martin", "Bernard",
        "de Jong", "Jansen", "Patel", "Khan", "Evans", "Thomas", "Dubois", "Visser", "O'Brien", "Walsh"]


def build_geography(rng):
    cities = pd.DataFrame(PLACES, columns=["city_code", "city_name", "country_code", "region", "county",
                                           "centre_lat", "centre_lng", "population", "timezone"])
    cities["default_currency"] = cities["country_code"].map(CURRENCY)
    # Demand: the country's share split by population (bigger towns a little more than linear).
    w = cities["population"] ** 1.1
    cities["demand"] = cities["country_code"].map(COUNTRY_SHARE) * w / w.groupby(cities["country_code"]).transform("sum")
    zones = []
    for c in cities.itertuples():
        names = LONDON_ZONES if c.city_code == "LON" else [f"{c.city_name} {s}" for s in
                                                           ZONE_SUFFIXES[: 6 if c.population > 500_000 else 3]]
        raw = np.array([3.0] + [1.0] * (len(names) - 1)) * rng.uniform(0.7, 1.3, len(names))
        raw = raw / raw.sum()
        for i, (n, wt) in enumerate(zip(names, raw)):
            ang, rad = rng.uniform(0, 2 * np.pi), (0 if i == 0 else rng.uniform(0.02, 0.07))
            zones.append((f"{c.city_code}-{i + 1:02d}", n, c.city_code, c.country_code,
                          round(c.centre_lat + rad * np.sin(ang), 5), round(c.centre_lng + rad * np.cos(ang) * 1.6, 5),
                          round(float(wt), 4)))
    zones = pd.DataFrame(zones, columns=["zone_code", "zone_name", "city_code", "country_code",
                                         "centre_lat", "centre_lng", "demand_weight"])
    return cities, zones


def people(rng, n, cities, prefix, start, signup_back_days):
    city = rng.choice(cities["city_code"].to_numpy(), size=n, p=(cities["demand"] / cities["demand"].sum()).to_numpy())
    cc = cities.set_index("city_code")["country_code"].reindex(city).to_numpy()
    first, last = rng.choice(FIRST, n), rng.choice(LAST, n)
    ids = np.array([f"{prefix}{i:06d}" for i in range(1, n + 1)])
    names = np.char.add(np.char.add(first.astype(str), " "), last.astype(str))
    emails = np.char.lower(np.char.add(np.char.add(np.char.replace(names, " ", "."), "."), np.char.add(ids, "@example.com")))
    signup = pd.to_datetime(start) - pd.to_timedelta(rng.integers(1, signup_back_days, n), unit="D")
    dob = pd.to_datetime("2004-01-01") - pd.to_timedelta(rng.integers(0, 365 * 45, n), unit="D")
    return pd.DataFrame({"id": ids, "name": names, "email": emails, "city_code": city, "country_code": cc,
                         "signup_date": signup.date, "date_of_birth": dob.date})


def day_volume(days, base, rng):
    d = pd.Series(pd.to_datetime(days))
    growth = 1.0 + 0.04 * (np.arange(len(d)) / 30.0)           # about 4% a month
    dow = d.dt.dayofweek.map({0: 0.86, 1: 0.88, 2: 0.92, 3: 1.0, 4: 1.24, 5: 1.30, 6: 0.98}).to_numpy()
    season = np.where(d.dt.month == 12, 1.18, np.where(d.dt.month.isin([7, 8]), 0.93, 1.0))
    return np.maximum(1, (base * growth * dow * season * rng.normal(1, 0.04, len(d))).astype(int))


HOUR_CURVE = np.array([0.9, 0.6, 0.45, 0.3, 0.25, 0.35, 0.8, 1.6, 2.0, 1.4, 1.1, 1.15,
                       1.3, 1.25, 1.2, 1.35, 1.6, 2.0, 2.1, 1.8, 1.6, 1.7, 1.9, 1.5])


def campaign_contacts(rng, rider_emails, sess, camps, rid, drv, start_d, n_days):
    """Who else a campaign reaches: drivers, prospects (in no profile) and riders reached by push.

    Called after every other draw, so the same seed still gives the same riders, trips, ads,
    rider emails and sign-up sessions. Takes the rider email frames (one per campaign), the
    sign-up sessions, the campaigns and the profiles; returns (driver/prospect email frames,
    push notifications, anonymous sessions). Works on any world's frames, so an existing
    world can be extended without regenerating it.
    """
    em = list(rider_emails)
    drv_camps = []
    for j, cc in enumerate(["GB", "GB", "IE", "FR", "NL", "GB"]):    # names unique: (2025+j//4, j%4)
        drv_camps.append((f"CMP{41 + j:03d}", f"Drive with us {cc} {2025 + j // 4}Q{1 + j % 4}", "hubspot", cc))
    for cid, cname, _, cc in drv_camps:
        pool = drv[(drv["country_code"] == cc) & drv["status"].isin(["active", "pending", "inactive"])]
        tgt = pool.sample(min(len(pool), 400), random_state=int(rng.integers(1e9)))
        n_pro = int(rng.integers(300, 900))                   # recruitment lists are mostly prospects
        pro_ids = [f"P{cid[3:]}{k:05d}" for k in range(n_pro)]
        pro = pd.DataFrame({"email": [f"prospect.{p.lower()}@example.net" for p in pro_ids],
                            "name": np.char.add(np.char.add(rng.choice(FIRST, n_pro), " "), rng.choice(LAST, n_pro))})
        to = pd.concat([tgt[["email", "name"]], pro], ignore_index=True)
        sent = start_d + pd.Timedelta(days=int(rng.integers(0, n_days))) + pd.Timedelta(hours=10)
        opened = rng.random(len(to)) < 0.27
        clicked = opened & (rng.random(len(to)) < 0.22)
        em.append(pd.DataFrame({"campaign_id": cid, "recipient_email": to["email"].to_numpy(),
                                "recipient_name": to["name"].to_numpy(), "campaign_name": cname,
                                "subject_line": "Earn on your own schedule",
                                "sent_at": sent.strftime("%Y-%m-%d %H:%M:%S"),
                                "opened_at": np.where(opened, (sent + pd.Timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"), None),
                                "clicked_at": np.where(clicked, (sent + pd.Timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"), None),
                                "bounced": rng.random(len(to)) < 0.04, "unsubscribed": rng.random(len(to)) < 0.01}))
    drv_em = em[len(rider_emails):]
    # Push: each rider email campaign also pushes to a share of its recipients who have the app.
    push = []
    rid_by_email = rid.set_index("email")["id"]
    for frame in rider_emails:
        cname, cid = frame["campaign_name"].iloc[0], frame["campaign_id"].iloc[0]
        ids = frame["recipient_email"].map(rid_by_email).dropna()
        ids = ids.sample(frac=0.45, random_state=int(rng.integers(1e9))).to_numpy()
        sent = pd.Timestamp(frame["sent_at"].iloc[0]) + pd.Timedelta(days=1, hours=8)
        got = rng.random(len(ids)) < 0.93
        opened = got & (rng.random(len(ids)) < 0.12)
        push.append(pd.DataFrame({
            # From the campaign ID, not its name: names repeat across campaigns.
            "notification_id": [f"PN{cid}{k:06d}" for k in range(len(ids))],
            "rider_id": ids, "device_token": [f"tok_{x.lower()}" for x in ids], "campaign_name": cname,
            "sent_at": sent.strftime("%Y-%m-%d %H:%M:%S"),
            "delivered_at": np.where(got, (sent + pd.Timedelta(seconds=40)).strftime("%Y-%m-%d %H:%M:%S"), None),
            "opened_at": np.where(opened, (sent + pd.Timedelta(minutes=25)).strftime("%Y-%m-%d %H:%M:%S"), None),
            "platform": rng.choice(["ios", "android"], len(ids), p=[0.55, 0.45])}))
    # Prospects who clicked an ad and browsed without signing up: anonymous sessions.
    ad_camps = camps[camps["channel"] != "hubspot"]
    n_anon = 6000
    pick_c = ad_camps.iloc[rng.integers(0, len(ad_camps), n_anon)].reset_index(drop=True)
    asrc = pick_c["channel"].map({"google_ads": ("paid", "cpc"), "meta_ads": ("social", "social")})
    anon = pd.DataFrame({
        "session_id": [f"S{i:09d}" for i in range(len(sess) + 1, len(sess) + n_anon + 1)],
        "user_pseudo_id": [f"GA{i:09d}" for i in range(len(sess) + 1, len(sess) + n_anon + 1)],
        "user_id": None, "ip_address": None,
        "session_start": (start_d + pd.to_timedelta(rng.integers(0, n_days * 24, n_anon), unit="h")).strftime("%Y-%m-%d %H:%M:%S"),
        "session_duration_seconds": rng.integers(5, 300, n_anon), "page_views": rng.integers(1, 4, n_anon),
        "traffic_source": [s[0] for s in asrc], "traffic_medium": [s[1] for s in asrc],
        "traffic_campaign": pick_c["campaign_name"].to_numpy(),
        "device_category": rng.choice(["mobile", "desktop", "tablet"], n_anon, p=[0.7, 0.25, 0.05]),
        "geo_country": pick_c["country_code"].map(GEO_COUNTRY).to_numpy(), "landing_page": "/"})

    push = pd.concat(push, ignore_index=True) if push else pd.DataFrame()
    return drv_em, push, anon


def generate(out: Path, start: str, months: int, drivers_n: int, riders_n: int, base_trips: int, seed: int):
    rng = np.random.default_rng(seed)
    start_d = pd.Timestamp(start)
    end_d = start_d + pd.DateOffset(months=months)
    days = pd.date_range(start_d, end_d - pd.Timedelta(days=1), freq="D")
    cities, zones = build_geography(rng)
    city_ix = cities.set_index("city_code")
    zones_by_city = {c: g for c, g in zones.groupby("city_code")}
    written = {}

    def w(domain, system, entity, df, part_by=None, part_fmt="y_%Y/m_%m/d_%d/h_%H"):
        base = out / domain / "landing" / system / entity
        if part_by is None:
            base.mkdir(parents=True, exist_ok=True)
            df.to_csv(base / f"{entity}.csv", index=False)
        else:
            keys = pd.to_datetime(df[part_by]).dt.floor("D")
            for k, g in df.groupby(keys):
                p = base / pd.Timestamp(k).strftime(part_fmt)
                p.mkdir(parents=True, exist_ok=True)
                g.to_csv(p / f"{entity}_{pd.Timestamp(k):%Y%m%d}.csv", index=False)
        written[f"{domain}/{system}/{entity}"] = len(df)

    ts = lambda s: pd.to_datetime(s).dt.strftime("%Y-%m-%d %H:%M:%S")

    # ── reference ──────────────────────────────────────────────────────────────────────────
    cm = cities.assign(geofence_wkt=None, launched_at="2023-01-01 00:00:00", sunset_at=None)
    w("reference", "internal", "city_master", cm[["city_code", "city_name", "country_code", "region", "county",
                                                   "centre_lat", "centre_lng", "population", "timezone",
                                                   "default_currency", "geofence_wkt", "launched_at", "sunset_at"]])
    w("reference", "internal", "zones", zones)
    w("reference", "internal", "dim_vehicle_type_seed", pd.DataFrame(VEHICLE_TYPES, columns=[
        "vehicle_type_code", "vehicle_type_name", "passenger_capacity", "product_tier", "requires_inspection"]))
    w("reference", "internal", "dim_cancellation_reason_seed", pd.DataFrame([r[:6] for r in CANCEL_REASONS], columns=[
        "reason_code", "reason_label", "actor", "charge_cancellation_fee", "counts_against_driver_rating", "severity"]))
    w("reference", "internal", "dim_payment_method_seed", pd.DataFrame(PAYMENT_SEED, columns=[
        "payment_method_code", "payment_method_name", "rail", "requires_strong_auth", "settles_instantly"]))
    # Rates run two weeks past the window: payouts arrive up to a few days after the last trip
    # and are converted at their arrival day's rate.
    fx_days = pd.date_range(start_d, end_d + pd.Timedelta(days=13), freq="D")
    eur_gbp = 0.85 * np.exp(np.cumsum(rng.normal(0, 0.003, len(fx_days))))
    fx = pd.concat([
        pd.DataFrame({"rate_date": fx_days.date, "base_currency": "EUR", "quote_currency": "GBP", "rate": eur_gbp.round(6)}),
        pd.DataFrame({"rate_date": fx_days.date, "base_currency": "GBP", "quote_currency": "EUR", "rate": (1 / eur_gbp).round(6)}),
        pd.DataFrame({"rate_date": fx_days.date, "base_currency": "GBP", "quote_currency": "GBP", "rate": 1.0}),
        pd.DataFrame({"rate_date": fx_days.date, "base_currency": "EUR", "quote_currency": "EUR", "rate": 1.0}),
    ]).assign(source_feed="ecb_reference")
    w("reference", "internal", "fx_rates_daily", fx)

    # ── people ─────────────────────────────────────────────────────────────────────────────
    drv = people(rng, drivers_n, cities, "DRV", start_d, 900)
    drv["vehicle_type"] = rng.choice([v[0] for v in VEHICLE_TYPES], drivers_n, p=VEHICLE_WEIGHTS)
    weak = rng.random(drivers_n) < 0.04                                   # a few weak drivers
    drv["rating"] = np.where(weak, rng.uniform(3.6, 4.4, drivers_n), 5 - rng.beta(1.2, 9, drivers_n) * 1.2).round(2)
    drv["status"] = rng.choice(["active", "inactive", "suspended", "pending"], drivers_n, p=[0.86, 0.08, 0.02, 0.04])
    rid = people(rng, riders_n, cities, "RDR", start_d, 1400)
    rid["preferred_payment_method"] = rng.choice(PAY_METHODS, riders_n, p=PAY_WEIGHTS)
    rid["status"] = rng.choice(["active", "inactive", "deleted"], riders_n, p=[0.93, 0.06, 0.01])
    # Riders acquired by campaigns sign up inside the window (about 12% of the base).
    new = rng.random(riders_n) < 0.12
    rid.loc[new, "signup_date"] = (start_d + pd.to_timedelta(rng.integers(0, len(days), new.sum()), unit="D")).date
    # Long tail: a rider's share of their city's trips.
    rid["activity"] = rng.pareto(1.6, riders_n) + 0.2

    # ── campaigns ──────────────────────────────────────────────────────────────────────────
    camps = []
    for i in range(40):
        ch = rng.choice(["google_ads", "meta_ads", "hubspot"], p=[0.45, 0.35, 0.20])
        cc = rng.choice(list(COUNTRY_SHARE), p=list(COUNTRY_SHARE.values()))
        theme = rng.choice(["Commute", "Night Out", "Airport", "First Ride", "Eats", "Weekend", "Students", "Win-back"])
        cpa = float(rng.choice([6, 9, 14, 22, 40], p=[0.15, 0.3, 0.3, 0.15, 0.1]))   # cost per acquisition
        camps.append((f"CMP{i + 1:03d}", f"{theme} {cc} {2026 + (i % 2)}Q{1 + i % 4}", ch, cc, cpa))
    camps = pd.DataFrame(camps, columns=["campaign_id", "campaign_name", "channel", "country_code", "cpa"])
    newr = rid[new].copy()
    pick = []
    for r in newr.itertuples():
        cand = camps[camps["country_code"] == r.country_code]
        pick.append(cand.sample(1, random_state=int(rng.integers(1e9)))["campaign_id"].iloc[0] if len(cand) else None)
    newr["campaign_id"] = pick
    signups = newr.dropna(subset=["campaign_id"]).groupby(["campaign_id", "signup_date"]).size().rename("signups").reset_index()

    # Profiles (with acquisition campaign known only to marketing).
    now = ts(pd.Series([end_d - pd.Timedelta(hours=1)] * 1)).iloc[0]
    w("marketplace", "lakeride", "driver_profiles", pd.DataFrame({
        "driver_id": drv["id"], "name": drv["name"], "email": drv["email"],
        "phone": [f"+44 7{rng.integers(100, 999)} {rng.integers(100000, 999999)}" for _ in range(drivers_n)],
        "date_of_birth": drv["date_of_birth"], "home_address": drv["city_code"].map(city_ix["city_name"]),
        "licence_number": [f"LIC{rng.integers(10**7, 10**8)}" for _ in range(drivers_n)],
        "licence_plate": [f"RF{rng.integers(10, 99)} {''.join(rng.choice(list('ABCDEFGHJKLMNPRSTUVWXYZ'), 3))}" for _ in range(drivers_n)],
        "vehicle_type": drv["vehicle_type"], "bank_account_last_four": rng.integers(1000, 9999, drivers_n).astype(str),
        "city_code": drv["city_code"], "country_code": drv["country_code"], "signup_date": drv["signup_date"],
        "status": drv["status"], "rating": drv["rating"], "updated_at": now}), part_by="updated_at")
    w("marketplace", "lakeride", "rider_profiles", pd.DataFrame({
        "rider_id": rid["id"], "name": rid["name"], "email": rid["email"],
        "phone": [f"+44 7{rng.integers(100, 999)} {rng.integers(100000, 999999)}" for _ in range(riders_n)],
        "date_of_birth": rid["date_of_birth"], "home_address": rid["city_code"].map(city_ix["city_name"]),
        "city_code": rid["city_code"], "country_code": rid["country_code"], "signup_date": rid["signup_date"],
        "status": rid["status"], "preferred_payment_method": rid["preferred_payment_method"], "updated_at": now}),
      part_by="updated_at")

    # ── trips ──────────────────────────────────────────────────────────────────────────────
    vol = day_volume(days, base_trips, rng)
    drv_by_city = {c: g["id"].to_numpy() for c, g in drv[drv["status"] == "active"].groupby("city_code")}
    rid_by_city = {c: (g["id"].to_numpy(), (g["activity"] / g["activity"].sum()).to_numpy())
                   for c, g in rid[rid["status"] == "active"].groupby("city_code")}
    # Trips only where a place has active drivers AND riders: at small sizes (a quick test run) a
    # small town can get none, and a trip there had nobody to assign. At full size it is every place.
    served = cities["city_code"].isin(drv_by_city.keys() & rid_by_city.keys()).to_numpy()
    demand = cities["demand"].where(served, 0)
    city_p = (demand / demand.sum()).to_numpy()
    drv_weak = dict(zip(drv["id"], weak))
    rows = []
    for d, n in zip(days, vol):
        city = rng.choice(cities["city_code"].to_numpy(), n, p=city_p)
        hour = rng.choice(24, n, p=HOUR_CURVE / HOUR_CURVE.sum())
        req_at = d + pd.to_timedelta(hour, unit="h") + pd.to_timedelta(rng.integers(0, 3600, n), unit="s")
        rows.append(pd.DataFrame({"city_code": city, "requested_at": req_at}))
    req = pd.concat(rows, ignore_index=True)
    n = len(req)
    req["request_id"] = [f"REQ{i:08d}" for i in range(1, n + 1)]
    req["country_code"] = req["city_code"].map(city_ix["country_code"])
    req["trip_type"] = rng.choice(["ride", "eats_delivery"], n, p=[0.86, 0.14])
    pz, rids, drvs = [], [], []
    for c, g in req.groupby("city_code"):
        z = zones_by_city[c]
        pz.append(pd.Series(rng.choice(z["zone_code"].to_numpy(), len(g), p=z["demand_weight"].to_numpy() / z["demand_weight"].sum()), index=g.index))
        ids, p = rid_by_city[c]
        rids.append(pd.Series(rng.choice(ids, len(g), p=p), index=g.index))
        drvs.append(pd.Series(rng.choice(drv_by_city[c], len(g)), index=g.index))
    req["pickup_zone_code"] = pd.concat(pz)
    req["rider_id"] = pd.concat(rids)
    req["driver_id"] = pd.concat(drvs)
    same_zone = rng.random(n) < 0.35
    zone_list = {c: g["zone_code"].to_numpy() for c, g in zones.groupby("city_code")}
    req["dropoff_zone_code"] = [p if s else rng.choice(zone_list[c]) for p, s, c in
                                zip(req["pickup_zone_code"], same_zone, req["city_code"])]
    zc = zones.set_index("zone_code")
    jitter = lambda k: rng.normal(0, 0.006, k)
    req["pickup_lat"] = (req["pickup_zone_code"].map(zc["centre_lat"]) + jitter(n)).round(6)
    req["pickup_lng"] = (req["pickup_zone_code"].map(zc["centre_lng"]) + jitter(n)).round(6)
    req["dropoff_lat"] = (req["dropoff_zone_code"].map(zc["centre_lat"]) + jitter(n)).round(6)
    req["dropoff_lng"] = (req["dropoff_zone_code"].map(zc["centre_lng"]) + jitter(n)).round(6)
    big = req["city_code"].map(city_ix["population"]).to_numpy() > 1_000_000
    req["distance_km"] = np.clip(rng.lognormal(np.where(big, 1.75, 1.45), 0.55), 0.6, 80).round(2)
    hr = req["requested_at"].dt.hour.to_numpy()
    dow = req["requested_at"].dt.dayofweek.to_numpy()
    peak = ((hr >= 17) & (hr <= 19)) | ((hr >= 7) & (hr <= 9)) | (((dow == 4) | (dow == 5)) & ((hr >= 22) | (hr <= 2)))
    centre = req["pickup_zone_code"].str.endswith("-01").to_numpy()
    surge = np.where(peak & (big | centre) & (rng.random(n) < 0.55), rng.choice([1.2, 1.4, 1.6, 1.9, 2.3], n,
                     p=[0.35, 0.3, 0.18, 0.12, 0.05]), 1.0)
    req["surge_multiplier"] = surge
    speed = np.where(big, 18, 26)
    req["duration_minutes"] = np.maximum(3, (req["distance_km"] / speed * 60 * rng.normal(1, 0.15, n))).astype(int)
    fb = np.array([FARE[c] for c in req["country_code"]])
    req["fare_amount"] = ((fb[:, 0] + fb[:, 1] * req["distance_km"] + fb[:, 2] * req["duration_minutes"]) * surge).round(2)
    req["estimated_fare"] = (req["fare_amount"] * rng.normal(1, 0.08, n)).round(2)
    req["estimated_eta_minutes"] = np.clip(rng.gamma(2.2, 2.3, n) * np.where(big, 1.0, 1.4), 1, 45).astype(int)
    outcome = rng.choice(["completed", "cancelled", "no_driver"], n, p=[0.86, 0.10, 0.04])
    req["trip_id"] = np.where(outcome == "no_driver", None, [f"TRP{i:08d}" for i in range(1, n + 1)])

    w("marketplace", "lakeride", "trip_requests", pd.DataFrame({
        "request_id": req["request_id"], "rider_id": req["rider_id"], "trip_type": req["trip_type"],
        "pickup_lat": req["pickup_lat"], "pickup_lng": req["pickup_lng"], "dropoff_lat": req["dropoff_lat"],
        "dropoff_lng": req["dropoff_lng"], "city_code": req["city_code"], "country_code": req["country_code"],
        "pickup_zone_code": req["pickup_zone_code"], "dropoff_zone_code": req["dropoff_zone_code"],
        "requested_at": ts(req["requested_at"]), "estimated_fare": req["estimated_fare"],
        "estimated_eta_minutes": req["estimated_eta_minutes"], "surge_multiplier": req["surge_multiplier"]}),
      part_by="requested_at")

    done = req[outcome == "completed"].copy()
    m = len(done)
    done["pickup_at"] = done["requested_at"] + pd.to_timedelta(done["estimated_eta_minutes"] * rng.normal(1, 0.2, m), unit="m")
    done["dropoff_at"] = done["pickup_at"] + pd.to_timedelta(done["duration_minutes"], unit="m")
    done["tip_amount"] = np.where(rng.random(m) < 0.22, (done["fare_amount"] * rng.uniform(0.05, 0.2, m)).round(2), 0.0)
    done["payment_method"] = done["rider_id"].map(rid.set_index("id")["preferred_payment_method"])
    weak_trip = done["driver_id"].map(drv_weak).to_numpy()
    done["driver_rating"] = np.where(weak_trip, rng.choice([2, 3, 4, 5], m, p=[0.15, 0.3, 0.35, 0.2]),
                                     rng.choice([3, 4, 5], m, p=[0.03, 0.12, 0.85])).astype(float)
    done["rider_rating"] = rng.choice([3, 4, 5], m, p=[0.03, 0.15, 0.82]).astype(float)
    trips = pd.DataFrame({
        "trip_id": done["trip_id"], "rider_id": done["rider_id"], "driver_id": done["driver_id"],
        "trip_type": done["trip_type"], "pickup_lat": done["pickup_lat"], "pickup_lng": done["pickup_lng"],
        "dropoff_lat": done["dropoff_lat"], "dropoff_lng": done["dropoff_lng"], "city_code": done["city_code"],
        "country_code": done["country_code"], "pickup_zone_code": done["pickup_zone_code"],
        "dropoff_zone_code": done["dropoff_zone_code"], "requested_at": ts(done["requested_at"]),
        "pickup_at": ts(done["pickup_at"]), "dropoff_at": ts(done["dropoff_at"]), "distance_km": done["distance_km"],
        "duration_minutes": done["duration_minutes"], "fare_amount": done["fare_amount"],
        "surge_multiplier": done["surge_multiplier"], "tip_amount": done["tip_amount"],
        "payment_method": done["payment_method"], "rider_rating": done["rider_rating"],
        "driver_rating": done["driver_rating"], "notes": None})
    # Later versions: about 5% get a tip added after the trip, arriving again with a later dropoff stamp.
    again = trips.sample(frac=0.05, random_state=seed).copy()
    again["tip_amount"] = (again["fare_amount"] * 0.1).round(2)
    again["dropoff_at"] = ts(pd.to_datetime(again["dropoff_at"]) + pd.Timedelta(seconds=1))
    # Deliberate mess: about 1.5% break a rule.
    bad = trips.sample(frac=0.015, random_state=seed + 1).copy()
    kind = rng.choice(["no_key", "negative", "unknown_city"], len(bad))
    bad.loc[kind == "no_key", "trip_id"] = None
    bad.loc[kind == "negative", "fare_amount"] = -bad.loc[kind == "negative", "fare_amount"]
    bad.loc[kind == "unknown_city", "city_code"] = "XXX"
    bad["trip_id"] = bad["trip_id"].where(kind != "negative", bad["trip_id"] + "B")
    bad["trip_id"] = bad["trip_id"].where(kind != "unknown_city", bad["trip_id"] + "C")
    w("marketplace", "lakeride", "trip_completed", pd.concat([trips, again, bad], ignore_index=True), part_by="dropoff_at")

    canc = req[outcome == "cancelled"].copy()
    k = len(canc)
    rc = rng.choice(len(CANCEL_REASONS), k, p=[r[6] for r in CANCEL_REASONS])
    fee_ok = np.array([CANCEL_REASONS[i][3] for i in rc])
    w("marketplace", "lakeride", "trip_cancellations", pd.DataFrame({
        "cancellation_id": [f"CXL{i:08d}" for i in range(1, k + 1)], "trip_id": canc["trip_id"],
        "rider_id": canc["rider_id"], "driver_id": canc["driver_id"],
        "cancelled_by": [CANCEL_REASONS[i][2] for i in rc], "cancel_reason_code": [CANCEL_REASONS[i][0] for i in rc],
        "city_code": canc["city_code"], "country_code": canc["country_code"], "requested_at": ts(canc["requested_at"]),
        "cancelled_at": ts(canc["requested_at"] + pd.to_timedelta(rng.integers(30, 900, k), unit="s")),
        "cancellation_fee": np.where(fee_ok, np.where(canc["country_code"] == "GB", 5.0, 6.0), 0.0)}), part_by="cancelled_at")

    # ── Stripe ─────────────────────────────────────────────────────────────────────────────
    ch = done[["trip_id", "rider_id", "driver_id", "country_code", "fare_amount", "tip_amount", "payment_method", "dropoff_at"]].copy()
    ch["charge_id"] = [f"ch_{i:010d}" for i in range(1, len(ch) + 1)]
    ch["amount"] = (ch["fare_amount"] + ch["tip_amount"]).round(2)
    ch["currency"] = ch["country_code"].map(CURRENCY)
    ch["status"] = rng.choice(["succeeded", "failed", "pending"], len(ch), p=[0.98, 0.015, 0.005])
    ch["created_at"] = ch["dropoff_at"] + pd.to_timedelta(rng.integers(5, 120, len(ch)), unit="s")
    ch["billing_email"] = ch["rider_id"].map(rid.set_index("id")["email"])
    charges = pd.DataFrame({
        "charge_id": ch["charge_id"], "rider_id": ch["rider_id"], "trip_id": ch["trip_id"], "amount": ch["amount"],
        "currency": ch["currency"], "country_code": ch["country_code"], "status": ch["status"],
        "payment_method_type": ch["payment_method"], "card_last_four": rng.integers(1000, 9999, len(ch)).astype(str),
        "billing_email": ch["billing_email"], "billing_address": ch["country_code"].map(GEO_COUNTRY),
        "created_at": ts(ch["created_at"]), "metadata_json": [json.dumps({"trip_id": t}) for t in ch["trip_id"]]})
    # A pending charge that later succeeded arrives again with a later timestamp.
    pend = charges[charges["status"] == "pending"].copy()
    pend["status"] = "succeeded"
    pend["created_at"] = ts(pd.to_datetime(pend["created_at"]) + pd.Timedelta(minutes=10))
    w("payments", "stripe", "charges", pd.concat([charges, pend], ignore_index=True), part_by="created_at", part_fmt="y_%Y/m_%m/d_%d")
    ch.loc[ch["charge_id"].isin(pend["charge_id"]), "status"] = "succeeded"

    ok = ch[ch["status"] == "succeeded"].copy()
    risk = np.where(ok["driver_id"].map(drv_weak).to_numpy(), 0.12, 0.025)
    rf = ok[rng.random(len(ok)) < risk].copy()
    full = rng.random(len(rf)) < 0.6
    rf["refund_amount"] = np.where(full, rf["amount"], (rf["amount"] * rng.uniform(0.2, 0.6, len(rf))).round(2))
    rf["refunded_at"] = rf["created_at"] + pd.to_timedelta(rng.integers(3600, 3 * 86400, len(rf)), unit="s")
    w("payments", "stripe", "refunds", pd.DataFrame({
        "refund_id": [f"re_{i:010d}" for i in range(1, len(rf) + 1)], "charge_id": rf["charge_id"],
        "rider_id": rf["rider_id"], "amount": rf["refund_amount"], "currency": rf["currency"],
        "country_code": rf["country_code"], "status": "succeeded",
        "reason": rng.choice(["requested_by_customer", "duplicate", "fraudulent"], len(rf), p=[0.85, 0.1, 0.05]),
        "refund_reason": rng.choice(["Driver took a long route", "Driver was rude", "Charged twice",
                                     "Trip did not happen", "Car was not clean"], len(rf)),
        "created_at": ts(rf["refunded_at"])}), part_by="created_at", part_fmt="y_%Y/m_%m/d_%d")

    # Weekly payouts: a driver's succeeded charges less 25% commission and their refunds.
    ok["week"] = ok["created_at"].dt.to_period("W-SUN").dt.end_time.dt.normalize() + pd.Timedelta(days=1)
    earn = ok.groupby(["driver_id", "week", "currency", "country_code"])["amount"].sum() * 0.75
    rf["week"] = rf["refunded_at"].dt.to_period("W-SUN").dt.end_time.dt.normalize() + pd.Timedelta(days=1)
    clawback = rf.groupby(["driver_id", "week", "currency", "country_code"])["refund_amount"].sum() * 0.75
    pay = (earn.sub(clawback, fill_value=0).clip(lower=0).round(2)).rename("amount").reset_index()
    pay = pay[pay["week"] < end_d]
    pay["status"] = np.where(rng.random(len(pay)) < 0.97, "paid", "in_transit")
    pay["created_at"] = pay["week"] + pd.Timedelta(hours=6)
    w("payments", "stripe", "payouts", pd.DataFrame({
        "payout_id": [f"po_{i:09d}" for i in range(1, len(pay) + 1)], "driver_id": pay["driver_id"],
        "amount": pay["amount"], "currency": pay["currency"], "country_code": pay["country_code"], "status": pay["status"],
        "payout_email": pay["driver_id"].map(drv.set_index("id")["email"]),
        "bank_account_last_four": pay["driver_id"].map(drv.set_index("id").index.to_series().str[-4:]),
        "arrival_date": np.where(pay["status"] == "paid", (pay["week"] + pd.Timedelta(days=2)).dt.strftime("%Y-%m-%d"), None),
        "created_at": ts(pay["created_at"])}), part_by="created_at", part_fmt="y_%Y/m_%m/d_%d")

    # ── marketing ──────────────────────────────────────────────────────────────────────────
    su = signups.set_index(["campaign_id", "signup_date"])["signups"]
    for chn, entity, idcol, namecol, spendcol in (("google_ads", "campaigns", "ad_group_id", "ad_group_name", "cost"),
                                                  ("meta_ads", "campaigns", "adset_id", "adset_name", "spend")):
        out_rows = []
        for c in camps[camps["channel"] == chn].itertuples():
            for d in days:
                conv = int(su.get((c.campaign_id, d.date()), 0))
                spend = round(max(conv, rng.poisson(1.5)) * c.cpa * rng.uniform(0.8, 1.2), 2)
                clicks = int(spend / rng.uniform(0.4, 1.2)) + conv
                row = {"campaign_id": c.campaign_id, "campaign_name": c.campaign_name, idcol: f"{c.campaign_id}-AG1",
                       namecol: f"{c.campaign_name} — core", "date": d.strftime("%Y-%m-%d"),
                       "impressions": clicks * int(rng.integers(25, 60)), "clicks": clicks, spendcol: spend,
                       "conversions": conv, "currency": CURRENCY[c.country_code]}
                if chn == "google_ads":
                    row["conversion_value"] = round(conv * 18.0, 2)
                else:
                    row["actions_json"] = json.dumps([{"action_type": "complete_registration", "value": conv}])
                out_rows.append(row)
        if out_rows:
            df = pd.DataFrame(out_rows)
            df["_ts"] = df["date"]
            w("marketing", chn, entity, df.drop(columns="_ts"), part_by="date")
    hs = camps[camps["channel"] == "hubspot"]
    em = []
    for c in hs.itertuples():
        pool = rid[(rid["country_code"] == c.country_code) & (rid["status"] == "active")]
        tgt = pool.sample(min(len(pool), 3000), random_state=int(rng.integers(1e9)))
        sent = start_d + pd.Timedelta(days=int(rng.integers(0, len(days)))) + pd.Timedelta(hours=9)
        opened = rng.random(len(tgt)) < 0.32
        clicked = opened & (rng.random(len(tgt)) < 0.18)
        em.append(pd.DataFrame({"campaign_id": c.campaign_id, "recipient_email": tgt["email"].to_numpy(),
                                "recipient_name": tgt["name"].to_numpy(), "campaign_name": c.campaign_name,
                                "subject_line": f"{c.campaign_name.split(' ')[0]}: 20% off your next ride",
                                "sent_at": sent.strftime("%Y-%m-%d %H:%M:%S"),
                                "opened_at": np.where(opened, (sent + pd.Timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"), None),
                                "clicked_at": np.where(clicked, (sent + pd.Timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"), None),
                                "bounced": rng.random(len(tgt)) < 0.02, "unsubscribed": rng.random(len(tgt)) < 0.004}))
    acq = newr.dropna(subset=["campaign_id"]).merge(camps, on="campaign_id", suffixes=("", "_c"))
    src = acq["channel"].map({"google_ads": ("paid", "cpc"), "meta_ads": ("social", "social"), "hubspot": ("email", "email")})
    sess = pd.DataFrame({
        "session_id": [f"S{i:09d}" for i in range(1, len(acq) + 1)], "user_pseudo_id": [f"GA{i:09d}" for i in range(1, len(acq) + 1)],
        "user_id": acq["id"].to_numpy(), "ip_address": None,
        "session_start": (pd.to_datetime(acq["signup_date"]) + pd.to_timedelta(rng.integers(8, 22, len(acq)), unit="h")).dt.strftime("%Y-%m-%d %H:%M:%S"),
        "session_duration_seconds": rng.integers(40, 900, len(acq)), "page_views": rng.integers(1, 9, len(acq)),
        "traffic_source": [s[0] for s in src], "traffic_medium": [s[1] for s in src], "traffic_campaign": acq["campaign_name"].to_numpy(),
        "device_category": rng.choice(["mobile", "desktop", "tablet"], len(acq), p=[0.78, 0.17, 0.05]),
        "geo_country": acq["country_code"].map(GEO_COUNTRY).to_numpy(), "landing_page": "/signup"})

    drv_em, push, anon = campaign_contacts(rng, em, sess, camps, rid, drv, start_d, len(days))
    em = em + drv_em

    if em:
        w("marketing", "hubspot", "email_campaigns", pd.concat(em, ignore_index=True), part_by="sent_at")
    if len(push):
        w("marketing", "hubspot", "push_notifications", push, part_by="sent_at")
    w("marketing", "google_analytics", "sessions", pd.concat([sess, anon], ignore_index=True), part_by="session_start")

    # ── summary ────────────────────────────────────────────────────────────────────────────
    summary = {"start": str(start_d.date()), "end": str((end_d - pd.Timedelta(days=1)).date()), "files": written,
               "trips_by_country": done["country_code"].value_counts().to_dict(),
               "top_cities": done["city_code"].value_counts().head(5).to_dict(),
               "basildon_trips": int((done["city_code"] == "BSL").sum())}
    (out / "world_summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--start", default="2026-09-01")
    ap.add_argument("--months", type=int, default=3)
    ap.add_argument("--drivers", type=int, default=5000)
    ap.add_argument("--riders", type=int, default=100_000)
    ap.add_argument("--trips-per-day", type=int, default=2000, help="average requests a day at the start")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    s = generate(a.out, a.start, a.months, a.drivers, a.riders, a.trips_per_day, a.seed)
    print(json.dumps(s, indent=2, default=str))


if __name__ == "__main__":
    main()
