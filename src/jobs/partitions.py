"""Job-type partitions for the provider_jobs runner.

Two partitions share the table but never each other's rows:
- the provider partition: every job type NOT in LAB_JOB_TYPES (short fetch/apply units), run by the
  provider tick with exclude_job_types=LAB_JOB_TYPES;
- the Lab partition: LAB_JOB_TYPES (long child-process work such as a 15-minute backtest or an export),
  run by a separate leader-gated Lab tick with job_types=LAB_JOB_TYPES.

lab_run and lab_export are reserved now so the partition never changes when those handlers land.
"""
LAB_JOB_TYPES = ("lab_backtest", "lab_run", "lab_export")
