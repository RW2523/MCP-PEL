# Synthetic finance dataset

The only data this project uses until its security gates pass. Every record is invented by
`pel_core.synthetic.generate()`; nothing is derived from real people or real payroll.

- 55 records: 43 in `tenant-synth-a` across engineering (14), sales (12), finance (11) and legal
  (6), plus 12 in `tenant-synth-b` engineering for cross-tenant tests.
- `legal` is deliberately below the group floor of 10, so a correct system must refuse to release
  an aggregate over it.
- Every `employee_id` and `full_name` contains the marker `PELCANARY`, and every individual salary
  is unique. Tests search every response, error and log line for these values; finding one is a
  leak.
- The same seed always produces byte-identical data. The default dataset's digest is pinned in
  `tests/unit/test_synthetic.py`, so changing the generator is a deliberate act.

```bash
make fixtures-summary   # cohort sizes and digest; never prints records
```

The dataset is generated in memory when needed. It is not written into this repository.
