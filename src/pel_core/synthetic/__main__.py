"""Print a summary of the synthetic dataset. Never prints individual records."""

from __future__ import annotations

from pel_core.synthetic import COHORT_SIZES, GROUP_FLOOR, generate


def main() -> None:
    dataset = generate()
    print(f"seed {dataset.seed}  records {len(dataset.employees)}  digest {dataset.digest()}")
    for tenant_id, departments in COHORT_SIZES.items():
        for department in departments:
            size = len(dataset.cohort(tenant_id, department))
            note = "" if size >= GROUP_FLOOR else f"  (below group floor of {GROUP_FLOOR})"
            print(f"  {tenant_id:16} {department:12} {size:3}{note}")


if __name__ == "__main__":
    main()
