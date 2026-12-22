# Sellence

**Sell Smart. Serve Better. Grow Faster.**

Sellence is a multi-tenant business operations platform designed to help hospitality and service businesses manage customer orders, sales, inventory, departments, and day-to-day operations from one workspace.

## What Sellence does

- Customer-facing digital menus and ordering.
- Order handling across business departments.
- Sales and business operations dashboards.
- Inventory and stock management.
- Tenant-isolated workspaces and business data.
- Offline-capable workflows with synchronization when connectivity returns.
- Optional local hub for order sharing across devices on a business LAN.
- Installable Progressive Web App (PWA).

## Platform architecture

- Flask application in `app.py`.
- PostgreSQL-backed tenant workspaces provisioned and connected through the YOUR SaaS LORD platform.
- Browser offline storage and synchronization using IndexedDB and a service worker.
- Optional LAN local hub implemented in `local_hub.py`.

## Deployment

The application is deployed on Render. See [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md) for deployment configuration and [LOCAL_HUB_SETUP.md](LOCAL_HUB_SETUP.md) for local hub installation.

Plan capability configuration is documented in [PLAN_ENTITLEMENTS.md](PLAN_ENTITLEMENTS.md).

## Product identity

Sellence is the customer-facing product brand. Existing environment-variable names, website product slug, database table names, offline storage identifiers, and service URLs are retained for compatibility with existing deployments and tenant data.
