# HospitalityScaleUp plan entitlements

HospitalityScaleUp reads each workspace's current plan from the YOUR SaaS LORD product connection API. The app does not infer permissions from a plan name. It uses the returned `entitlements.feature_codes` and `entitlements.desktop_install`.

## Feature codes configured in YOUR SaaS LORD

The product editor converts feature labels into lowercase underscore codes. Use these labels/codes in the HospitalityScaleUp product feature catalogue:

| Website feature label | Generated code | App behaviour when included |
|---|---|---|
| Advanced Reports | `advanced_reports` | Shows the AI Reports module and permits the `/ai_report` endpoint. |
| Offline Mode | `offline_mode` | Enables offline order queueing/cache/synchronization and Local Hub pairing/API. |
| Backup and Restore | `backup_and_restore` | Shows Backup and Restore and permits workspace backup downloads and restore uploads. |

For compatibility, the app also recognises the aliases `ai_reports`, `offline_orders`, `backup_restore`, and related legacy spellings.

## Desktop installation

The separate **Desktop installation included** plan toggle controls `entitlements.desktop_install`. When false, the app omits the Install App control and manifest link and denies the tenant PWA manifest endpoint. When true, the authenticated business administrator sees the Install App control. The browser still decides whether installation is available on that device.

## Core workspace features

The standard workspace modules remain available as the product's core functionality: Home, Menu and ordering, Business Operators, Zones, Departments, Logo Settings, Stock, Documentation, and Documentation Store. Optional modules listed above are controlled by the plan.

## Enforcement

- The website connection response must report `subscription.active: true`; otherwise the app denies workspace access.
- Optional module controls are omitted from the admin navigation when their feature is not included.
- The matching server endpoints independently check the entitlement, so hiding a button is not the security boundary.
- If the website connection cannot be verified, optional features fail closed.
- Backup files include the tenant's JSON records and uploaded assets. Restore accepts only a backup for the same Business ID and replaces that workspace's stored records and assets.
