#!/usr/bin/env python3
"""Subnet planner for AWS VPCs.

Slices a VPC CIDR into public/private subnet pairs across N availability
zones, printing a ready-to-use layout plus usable host counts.

Usage:
    python3 subnet_planner.py --cidr 10.0.0.0/16 --azs 2 --bits 24
    python3 subnet_planner.py --simulate   # IP exhaustion, NAT cost, AZ failure
"""

import argparse
import ipaddress
import math
import sys


def plan(vpc_cidr: str, azs: int, new_bits: int) -> list[dict]:
    """Return one public + one private subnet per AZ, in order."""
    if azs < 1:
        raise ValueError("--azs must be at least 1")
    vpc = ipaddress.ip_network(vpc_cidr, strict=True)
    # AWS limits: VPC CIDR /16-/28, subnet CIDR /16-/28.
    if not 16 <= vpc.prefixlen <= 28:
        raise ValueError("AWS VPC CIDR prefix must be between /16 and /28")
    if new_bits > 28:
        raise ValueError("--bits must be /28 or larger (AWS subnet minimum size)")
    if new_bits <= vpc.prefixlen:
        raise ValueError(f"--bits must be larger than VPC prefix /{vpc.prefixlen}")
    subnets = list(vpc.subnets(new_prefix=new_bits))
    needed = azs * 2
    if len(subnets) < needed:
        raise ValueError(
            f"/{new_bits} yields {len(subnets)} subnets, but {needed} are needed "
            f"({azs} AZs x public/private). Use a smaller --bits value."
        )
    plan_rows = []
    for az in range(azs):
        plan_rows.append({"az": az + 1, "type": "public", "cidr": str(subnets[az * 2])})
        plan_rows.append({"az": az + 1, "type": "private", "cidr": str(subnets[az * 2 + 1])})
    return plan_rows


def usable_hosts(prefix: int) -> int:
    # AWS reserves 5 addresses per subnet (network, VPC router, DNS, future use, broadcast)
    return max(2 ** (32 - prefix) - 5, 0)


# --- Simulation: the numbers behind the README findings -------------------
# Assumptions are explicit so you can change them: us-east-1-style list prices
# (NAT Gateway $0.045/hour + $0.045/GB processed, gateway VPC endpoint $0),
# 730 hours/month, and a workload tier that starts at 80 IPs and grows
# 10%/month (think EKS pods or autoscaling tasks quietly eating addresses).
NAT_HOURLY_USD = 0.045
NAT_PER_GB_USD = 0.045
HOURS_PER_MONTH = 730


def months_until_exhausted(prefix: int, start_ips: int = 80,
                           monthly_growth: float = 0.10) -> float:
    """Months until demand outgrows the usable IPs in one subnet."""
    return math.log(usable_hosts(prefix) / start_ips) / math.log(1 + monthly_growth)


def simulate() -> None:
    print("1) IP exhaustion: tier starting at 80 IPs, growing 10%/month")
    for prefix in (24, 23, 22, 20):
        print(f"   /{prefix}: {usable_hosts(prefix):>5} usable IPs -> "
              f"full in {months_until_exhausted(prefix):.1f} months")

    print("\n2) NAT Gateway cost by topology (hourly only, before data)")
    for count in (1, 2, 3):
        monthly = count * NAT_HOURLY_USD * HOURS_PER_MONTH
        print(f"   {count} NAT gateway(s): ${monthly:,.2f}/month")

    print("\n3) S3 traffic: through NAT vs free gateway VPC endpoint")
    for gb in (100, 1_000, 10_000):
        print(f"   {gb:>6,} GB/month -> NAT data processing "
              f"${gb * NAT_PER_GB_USD:,.2f}, gateway endpoint $0.00")

    print("\n4) One AZ fails in a 3-AZ design: who loses internet egress?")
    print("   single shared NAT : 3/3 private subnets (100%) lose egress,")
    print("                       even though app servers in 2 AZs are alive")
    print("   one NAT per AZ    : 1/3 private subnets (33%) lose egress")

    print("\n5) Address headroom in a /16 carved for 3 tiers x 2 AZs (6 subnets)")
    for prefix in (24, 22, 20):
        available = 2 ** (prefix - 16)
        print(f"   /{prefix}: {available:>3} subnets available, 6 used "
              f"({6 / available:.1%}), {usable_hosts(prefix):,} usable IPs each")


def main() -> int:
    parser = argparse.ArgumentParser(description="Plan AWS VPC subnets.")
    parser.add_argument("--cidr", default="10.0.0.0/16", help="VPC CIDR block")
    parser.add_argument("--azs", type=int, default=2, help="Number of AZs")
    parser.add_argument("--bits", type=int, default=24, help="Subnet prefix length")
    parser.add_argument("--simulate", action="store_true",
                        help="Print IP-exhaustion, NAT-cost and AZ-failure findings")
    args = parser.parse_args()

    if args.simulate:
        simulate()
        return 0

    try:
        rows = plan(args.cidr, args.azs, args.bits)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"VPC {args.cidr}  ->  {args.azs} AZs x (public + private) at /{args.bits}\n")
    for row in rows:
        hosts = usable_hosts(args.bits)
        print(f"  az-{row['az']}  {row['type']:<7} {row['cidr']:<16} ({hosts} usable IPs)")
    print("\nTip: route public subnets to the IGW, private subnets to the NAT Gateway.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
