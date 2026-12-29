# LHPOJ production rollout, 1 January 2027

The approved cutover starts at **00:00 on 1 January 2027, Asia/Ho_Chi_Minh (UTC+07)**. This is **17:00 UTC on 31 December 2026**. All operator times below use Vietnam time.

The application revision is pinned to **6f4273532db3d95f31bf118ceb42c07d83995f01**. The tooling is under [scripts/production](../scripts/production/). This document does not schedule an unattended deployment. The commands are for the supervised deployment session. Production has not been changed by preparing these files.

| Local time | Activity | Public traffic |
| --- | --- | --- |
| Before 31 December evening | Build the artifact, upload, audit, and stage the release | Existing site stays online |
| Target 18:00 on 31 December, earlier if needed | Run and verify the existing Google Drive backup | Existing site stays online |
| 23:45 on 31 December | Final operator checks, sudo availability, disk, contests and task activity | Existing site stays online |
| Not before 00:00 on 1 January | Maintenance, drain work, final SQL snapshot, migration and switch | Maintenance response for public requests |
| After automated and functional acceptance | Open public traffic and observe logs/Beat | New release online |
| After acceptance and reference checks | Remove only unused old virtualenvs | New release online |

The bulk backup streams roughly 21 GiB of source problem data and reads back the compressed upload. Its duration is not known in advance. Start it early enough that it finishes before midnight. If it fails or is still running, delay cutover rather than interrupting it. The final SQL-only snapshot closes the database-time gap after writes have been stopped.

1. **Prepare operator access and the artifact.** Use PowerShell 7 on Windows. The designated Windows Credential Manager **Generic Credential** target is `lhpoj.io.vn`, with username `lhpoj` and its sudo password. The launcher reads only that entry when a privileged phase actually runs. It sends the password through SSH standard input to sudo and never places it in arguments or a script file. The server's known SSH host key remains required.

   Build on a disposable Linux x86_64 workspace, such as the existing staging VM. Do not run the builder against the live production checkout. It downloads a specific Node 24 LTS version, verifies the distribution checksum, builds both frontend pipelines from the pinned Git revision, runs replay tests, and packages source, production Node dependencies, assets and the selected runtime.

   From the repository root on Windows, these commands use the existing staging alias.

   ```powershell
   scp scripts/production/build-artifact.sh lhpoj:/tmp/lhpoj-build-artifact-20270101.sh
   ssh lhpoj 'bash /tmp/lhpoj-build-artifact-20270101.sh "$HOME/lhpoj-staging/artifacts/20270101"'
   New-Item -ItemType Directory -Force .codex-attachments/production-artifacts | Out-Null
   scp lhpoj:lhpoj-staging/artifacts/20270101/lhpoj-frontend-6f427353.tar.gz .codex-attachments/production-artifacts/
   scp lhpoj:lhpoj-staging/artifacts/20270101/lhpoj-frontend-6f427353.tar.gz.sha256 .codex-attachments/production-artifacts/
   ```

   Compare the local SHA256 with the downloaded checksum before upload. Record artifact size, Node version and build results. Frontend compilation and replay tests do not replace backend regression or production functional testing.

2. **Upload, audit and stage before the maintenance window.** The launcher fixes the SSH destination to `lhpoj@lhpoj.io.vn`. A `-WhatIf` run must not connect, read a password, or modify production.

   ```powershell
   $artifact = (Resolve-Path .codex-attachments/production-artifacts/lhpoj-frontend-6f427353.tar.gz).Path
   ./scripts/production/Invoke-Production.ps1 -Phase Upload -Artifact $artifact -WhatIf
   ./scripts/production/Invoke-Production.ps1 -Phase Upload -Artifact $artifact
   ./scripts/production/Invoke-Production.ps1 -Phase Audit
   ./scripts/production/Invoke-Production.ps1 -Phase Stage -Artifact $artifact
   ```

   Upload only places the tools and artifact under `/home/lhpoj/deploy-tools/rollout-20270101`. Stage verifies the artifact checksum and revision, creates `/home/lhpoj/releases/frontend-6f427353`, installs Node 24 alongside the existing system package, and creates a Python 3.12 environment. It copies production settings privately and overrides the release static directory, production host/debug/cookie settings, and obsolete compressor filters. It compiles translations and collects static files. It records the installed Python dependencies and does not start the release.

   Existing build prerequisites were present when inspected. If dependencies or staging checks fail, fix the isolated candidate while the old site remains online. A retry can reuse the same verified candidate and Node version. Do not retry Stage after making the release active.

   Recheck available disk space after staging. Cutover requires 1.5 GiB remaining reserve. Do not delete the old virtualenv to make a failed staging operation fit.

3. **Run the complete backup in advance.** Run as the existing `lhpoj` account, which owns the Google Drive configuration.

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase Backup
   ```

   The existing `/usr/local/bin/auto_backup_gdrive.sh` performs its own locking, upload and integrity checks. Output is saved privately under `/home/lhpoj/deploy-state/20270101/full-backup.log`. The success marker requires both MySQL and folder success records. The deployment does not change the weekly cron schedule or remove old backup files.

   To observe progress from another terminal, use the following command.

   ```powershell
   ssh lhpoj.io.vn 'tail -f /home/lhpoj/deploy-state/20270101/full-backup.log'
   ```

4. **Perform the 23:45 review.** Check the latest audit output, backup success records and disk reserve. Confirm the operator will remain present during cutover and recovery. Inspect open contests and queued/grading submissions again, since the earlier inspection is only a point-in-time observation.

   Review eligible expired-problem deletion and post-contest full-rejudge work before enabling Beat. The scheduler also runs daily queue statistics and monthly organization reset jobs. Read the application's effective Celery timezone rather than assuming Vietnam midnight is the Celery schedule boundary. Only one Beat instance may run.

   The launcher defaults to refusing open contests and nonempty destructive/rejudge backlogs during the relevant checks. `-AllowActiveContests` and `-AllowBeatBacklog` are explicit overrides for an operator who has reviewed the concrete affected work. Do not add them just to bypass a failed preflight.

5. **Start cutover at or after midnight.** The server checks the time independently. Supplying `-WhatIf` only describes the phase and never retrieves the credential.

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase Cutover -WhatIf
   # Run the following command at or after 00:00 Vietnam time on 1 January.
   ./scripts/production/Invoke-Production.ps1 -Phase Cutover
   ```

   Cutover saves the original nginx, Supervisor, uWSGI, restart utility, private settings and old Python dependency inventory. It installs an nginx maintenance guard, preserving TLS and existing routes. Localhost probes bypass maintenance. Public traffic receives 503.

   It waits up to ten minutes for queued/grading submissions to drain and checks active Celery jobs. If work remains, it stops before schema changes and retains maintenance for operator review. It stops only `site`, `celery`, `bridged`, and `wsevent`, then makes a verified final SQL-only streaming backup. The SQL is not stored locally.

   It applies migration `judge.0234`, assigns service read permissions to the new release, and points `/home/lhpoj/current` to it. The existing data paths and four judge engines remain unchanged. nginx switches only the static root. The bridge, event server, worker and web start before Beat activation. Beat's eligible work is recorded and checked before it is enabled.

   The new log configuration combines stdout/stderr per program in `/var/log/lhpoj`, limits each to 10 MB and three backups, and leaves rotation to Supervisor. It does not truncate `/tmp/*.log`, remove the seven old logs, or grant world-writable permissions.

   The event server and `/usr/local/bin/{node,npm,npx}` select the new Node 24 runtime. Existing unrelated local runtime links cause a review stop instead of being overwritten. The original apt-managed Node package is retained for this rollout.

6. **Verify and perform functional acceptance before removing maintenance.**

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase Verify
   ```

   Automated verification checks local HTTPS responses, service state, Redis, Django initialization and worker ping. It does not prove user workflows, grading correctness, or the success of a periodic task. Inspect the five new logs for fresh failures and confirm Beat is the only scheduler and that a due scan reaches the worker.

   Verify login, problem statements, Markdown samples/math, language selection, a controlled real submission, its live verdict, contest access and a harmless background task. Use an authorized test account and problem. Do not enable full rejudge on a real contest just to test the scheduler.

   During maintenance, use server-side probes or an SSH TLS tunnel for an isolated browser. One option is forwarding local port 8443 to the server's loopback 443, then launching a separate browser profile with a host mapping for `lhpoj.io.vn` to `127.0.0.1`. Browse `https://lhpoj.io.vn:8443/`; the hostname still matches the certificate. Keep this mapping out of the normal browser/system hosts file. Check callback-dependent authentication separately if the alternate port affects it.

   ```powershell
   ssh -N -L 127.0.0.1:8443:127.0.0.1:443 lhpoj.io.vn
   ```

   Only after completing the functional checks, explicitly record acceptance and remove the maintenance marker.

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase Accept -FunctionalTestsPassed
   ```

7. **Remove old environments after acceptance.** Keep the old environment until the new site, real grading, worker and scheduler have been checked and logs observed. Cleanup rechecks service health and scans process executable mappings, active service configuration, cron and operator scripts before removing only `/home/lhpoj/venv` and `/home/lhpoj/lhpojsite2`.

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase Cleanup -WhatIf
   ./scripts/production/Invoke-Production.ps1 -Phase Cleanup
   ```

   A remaining reference blocks deletion. The old source, original configuration snapshots and old dependency inventory are retained. Deleting an old virtualenv removes immediate interpreter-level rollback to it. Do not delete the new active environment, judge environments, uploads, test data, backups, Snap revisions, or the seven retained logs.

8. **Handle failures by inspecting the exact completed stage.** The scripts do not automatically restore SQL, reverse migrations or remove maintenance on failure. State files and original configuration are under `/home/lhpoj/deploy-state/20270101`. No password is stored there.

   If failure occurred before migrations ran, the old application may still be serving localhost behind maintenance. RestoreBaseline restores the saved application service/nginx configuration only if the database is still on `0233`. It starts the old services, checks their responses, and then restores public traffic. It does not reverse migrations or restore SQL.

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase RestoreBaseline
   ```

   If the new code/schema and core services are healthy but Beat activation or a late step stopped, resolve the reported condition and use Resume. It requires the expected active release, final SQL backup and `0234` schema.

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase Resume
   ./scripts/production/Invoke-Production.ps1 -Phase Verify
   ```

   For an Ink-specific failure, Classic selects the old interface on the new code/schema and stops Beat while recovery is reviewed. It does not remove maintenance or reverse the database migration.

   ```powershell
   ./scripts/production/Invoke-Production.ps1 -Phase Classic
   ```

   A full return to commit `888759af` needs a separate schema-compatibility decision. Migration `0234` adds non-null model fields, so simply restarting the old code against the new schema is not a complete rollback plan. Never restore an older SQL backup over newer submissions without an explicit data-recovery decision.

The replacement [restart.sh](../scripts/production/restart.sh) provides explicit `check`, `restart`, `assets`, `migrate`, `backup`, and `nginx` actions after rollout. It does not pull code, clear logs, delete environments or restart unrelated programs. Use the phased deployment launcher for the initial release switch.

Local validation commands are included below. They do not deploy anything.

```powershell
python -B -m unittest discover -s scripts/production/tests -v
./scripts/production/Invoke-Production.ps1 -Phase Cutover -WhatIf
```

The tooling has unit coverage for time boundaries, read-only inventory, nginx preservation and rollback on validation failure, log bounds, artifact checksum/path validation, non-execution defaults, and guarded environment deletion. No full production cutover has been executed during preparation.

Validation on the staging VM used application revision `6f4273532db3d95f31bf118ceb42c07d83995f01` and Node 24.24.0. The release build and all nine contest replay tests passed; Svelte reported zero errors and six warnings. All 27 rollout-tool tests and both shell syntax checks passed on Linux. The generated artifact is 70,990,588 bytes with SHA256 `bb5fa7136f36fb55949daad117b575c334f5c53acdc6984039c306622f67b553`; a matching local copy is under `.codex-attachments/production-artifacts/`.

The production Node dependencies and frontend dependency audit each reported zero vulnerabilities. The root development dependency audit still reported nine findings (two moderate, seven high); these development packages are omitted from the release artifact. These checks do not constitute a production migration or service-switch rehearsal.
