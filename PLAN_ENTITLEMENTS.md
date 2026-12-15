# HospitalityScaleUp plan entitlements

The YOUR SaaS LORD website is the source of truth for plan assignments. In the website product editor, the administrator lists the capabilities HospitalityScaleUp offers, then selects the included capabilities separately on each subscription plan. Each selection is saved in that workspace's `entitlements.feature_codes` and delivered through the authenticated product connection API.

HospitalityScaleUp does not infer permissions from a plan name and does not contain a table assigning features to Standard, Premium, or any other plan. The app checks the exact feature code configured by the website administrator. The small set of identifiers referenced by HospitalityScaleUp corresponds to its own gated modules and server endpoints; it does not determine which plan receives them.

## HospitalityScaleUp capability identifiers

Use these exact feature labels in the website product feature catalogue so the website generates the identifiers the app uses:

| Website feature label | Generated identifier | What the app protects |
|---|---|---|
| Advanced Reports | `advanced_reports` | AI Reports navigation and the `/ai_report` endpoint. |
| Offline Mode | `offline_mode` | Offline queueing, synchronization, Local Hub, and offline scope endpoints. |
| Backup and Restore | `backup_and_restore` | Backup and Restore navigation, download, and restore endpoints. |

The website administrator chooses which of these capabilities each plan includes. Changing a plan's selections on the website changes the entitlement values supplied for workspaces assigned that plan; HospitalityScaleUp does not assign features based on the plan's display name.

## Desktop installation

The website's separate **Desktop installation included** plan toggle controls `entitlements.desktop_install`. When false, the app omits the Install App control and tenant PWA manifest. When true, the authenticated business administrator can see the Install App control. The browser still decides whether installation is available on that device.

## Core workspace features

The standard workspace modules remain the product's core functionality: Home, Menu and ordering, Business Operators, Zones, Departments, Logo Settings, Stock, Documentation, and Documentation Store. The optional capabilities above are controlled by the website plan selections.

## Enforcement

- The website connection response must report `subscription.active: true`; otherwise workspace access is denied.
- Optional module controls are omitted from the admin navigation when the website entitlement is not included.
- Matching server endpoints independently check the same entitlement; hiding a button is not the security boundary.
- If the website connection cannot be verified, optional features fail closed.
- Backup files include the tenant's JSON records and uploaded assets. Restore accepts only a backup for the same Business ID and replaces that workspace's stored records and assets.
