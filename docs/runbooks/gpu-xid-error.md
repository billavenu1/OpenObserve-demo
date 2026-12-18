# gpu-xid-error

**Severity:** sev1 · **Layer:** compute · **Type:** cause alert

The GPU reported an XID error (simulated in this lab).

## Condition

```
max(dcgm_fi_dev_xid_errors)
> 0
```

## Check

1. Compute: XID code. 79 = GPU fell off the bus, 48 = double-bit ECC, 31 = memory page fault.

## Fix

- Drain the node, restart the inference pod elsewhere, open a hardware ticket.

Dashboards: http://localhost:5080 (folder default, Acme Insights).
