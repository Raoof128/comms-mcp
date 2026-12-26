# Audit integrity degraded

An anchor refresh failure or a retention root that fails verification can set the audit
latch. Reads remain available and work already in progress can record its outcome. Workers
recheck the latch before starting queued work that would cause an external effect. If the
latch trips during a campaign, the remaining deliveries stay pending.

1. See why.

   ```bash
   comms doctor
   comms audit verify --all
   ```

2. Repair. Repair refuses unless the anchor authenticates, names a retained ancestor of the head, and every link, seal, checkpoint and the lineage verify. Only then does it advance the anchor and clear the latch.

   ```bash
   comms audit repair
   ```

After a successful repair the running daemon resumes its workers automatically. Check the
recorded outcomes and let the daemon continue pending deliveries without resubmitting them.

If repair refuses, keep the database and the anchor as they are and restore the anchor from
its last good copy, or escalate.
