# 6. Step Functions for the clock, not for checkout

**Options:** a workflow for every purchase; a workflow only for the drop's clock; no workflows.

**Chosen:** clock only.

**Why:** a workflow can wait 5 seconds without occupying a Lambda. Paying and issuing a ticket must be all-or-nothing, which one database transaction gives directly.

**Trade-off:** the purchase path has no visual workflow, so it relies on good logs. A real payment provider with slow confirmations would change this.
