# HospitalityScaleUp Local Hub (LAN)

The Local Hub is a separately hosted LAN service. It is designed to run on a
Windows or Linux computer that remains powered on at the business. It is
separate from the Render-hosted HospitalityScaleUp web application.

## Current service API

- `GET /health` — service health.
- `POST /api/v1/orders` — durable, idempotent local order intake.
- `GET /api/v1/orders?department=kitchen` — department-scoped order inbox.
- `PATCH /api/v1/orders/<order_id>/status` — update a department's local status.

All API operations except health require a bearer token. Every request is
checked against the hub's configured Business ID. Data is stored in SQLite
with WAL journaling so a process restart does not erase the local queue.

## Host setup

1. Install Python 3.11 or newer on the always-on business computer.
2. From this repository, install dependencies with `pip install -r requirements.txt`.
3. Create a long random token and configure:
   - `HS_HUB_TENANT_ID` — the exact Business ID.
   - `HS_HUB_TOKEN` — a private random token; do not expose it in public source code.
   - `HS_HUB_DB` — writable SQLite file path (default: `data/hospitalityscaleup-hub.sqlite3`).
   - `HS_HUB_HOST=0.0.0.0` and `HS_HUB_PORT=8765`.
   - `HS_HUB_TLS_CERT` and `HS_HUB_TLS_KEY` — certificate and private-key paths.
4. Use a certificate trusted by the phones/tablets/computers that will connect.
   A self-signed certificate is not sufficient for normal browser access.
5. Start with `python local_hub.py` and allow the chosen port through the
   computer firewall only on the private business network.

## Important integration boundary

This service establishes the durable, tenant-locked LAN inbox. It does not
silently intercept or redirect customer checkout yet. End-to-end operation
also requires the business to pair its hub URL and token through an authenticated
workspace setup flow, then the customer checkout and department dashboard
clients must use that pairing and reconcile order/status changes with the
cloud. Do not put the hub token in a public storefront page or commit it to Git.

The hub computer, router/Wi-Fi access point, and department devices all need
power. If the LAN itself is down, the hub cannot communicate with clients.
