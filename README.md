# AWS VPC Networking — A Mini-Research Study

[![AWS](https://img.shields.io/badge/AWS-VPC-FF9900?logo=amazonaws&logoColor=white)](https://aws.amazon.com/vpc/)
[![Python](https://img.shields.io/badge/Python-3.x-3776AB?logo=python&logoColor=white)](subnet_planner.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **TL;DR** — Think of a VPC as your own fenced neighbourhood inside AWS: subnets are the streets, route tables are the road signs, and gateways are the gates. This study asks three practical questions — *how big should subnets be, how many NAT gateways do you really need, and what breaks when one Availability Zone fails?* — and answers them with a runnable simulation (`subnet_planner.py --simulate`) instead of rules of thumb. Headline findings: a `/24` tier starting at 80 IPs and growing 10%/month runs out of addresses in **12.0 months**; sending 1 TB/month to S3 through a NAT gateway costs **$45.00/month** in data processing that a free gateway endpoint avoids entirely; and one shared NAT gateway turns a single-AZ failure into a **100% egress outage** for private subnets, versus 33% with one NAT per AZ.

---

## Architecture

![VPC architecture: users reach an Application Load Balancer in public subnets across two Availability Zones; app servers sit in private subnets with NAT gateways for outbound traffic; the database tier is isolated; gateway endpoints reach S3 and DynamoDB privately](architecture.svg)

Traffic flows top to bottom: users → Internet Gateway → load balancer (public subnets) → app servers (private subnets) → database (isolated subnets). Private subnets reach the internet outbound only, through NAT gateways. S3 and DynamoDB are reached through gateway VPC endpoints, which never touch the internet or the NAT bill.

## The research questions

1. **Subnet sizing:** if a tier's IP demand grows steadily (EKS pods and autoscaling tasks are classic address-eaters), how long until a given subnet size is full?
2. **NAT topology:** what does one shared NAT gateway save versus one per AZ — and what does it cost you when an AZ fails?
3. **Endpoint economics:** how much money leaks when AWS-service traffic (S3, DynamoDB) is routed through NAT instead of a gateway endpoint?

## Background, in plain words

A **VPC** (Virtual Private Cloud) is an isolated virtual network with its own IP range, e.g. `10.0.0.0/16` — 65,536 addresses. A **subnet** is a slice of that range tied to one **Availability Zone** (AZ), a physically separate data-centre cluster. A subnet is *public* if its route table sends internet traffic to an **Internet Gateway** (the front door), and *private* if it does not. Private resources that still need outbound internet (software updates, API calls) use a **NAT Gateway** — a back door that lets them call out while nobody can call in. Two firewall layers guard everything: **security groups** (stateful, attached to instances — return traffic is auto-allowed) and **network ACLs** (stateless, attached to subnets — you must allow both directions explicitly). Finally, **VPC endpoints** are private tunnels to AWS services: *gateway* endpoints (S3, DynamoDB) are free; *interface* endpoints (most other services) are billed per AZ-hour.

| Concept | One-liner |
|---|---|
| **VPC** | Your fenced neighbourhood: an isolated network, e.g. `10.0.0.0/16` |
| **Subnet** | One street in one AZ (public = route to IGW, private = not) |
| **Route table** | The road signs: destination CIDR → target (IGW, NAT, endpoint…) |
| **Internet Gateway** | Front door for inbound traffic to public subnets |
| **NAT Gateway** | Back door: private subnets initiate outbound, nobody reaches in |
| **Security group** | Stateful firewall on the instance/ENI — allow rules only |
| **Network ACL** | Stateless firewall on the subnet — allow *and* deny, numbered |
| **VPC endpoint** | Private tunnel to AWS services, bypassing NAT charges |

## Method

All numbers come from `subnet_planner.py --simulate`, with assumptions stated in the code so you can change them:

- **IP exhaustion:** a tier starting at 80 IPs, growing 10%/month; usable IPs = `2^(32−prefix) − 5` (AWS reserves 5 addresses per subnet: network, VPC router, DNS, future use, broadcast). Months to full = `ln(usable/80) / ln(1.10)`.
- **NAT cost:** us-east-1-style list prices — $0.045/hour per NAT gateway plus $0.045/GB processed, 730 hours/month. Gateway VPC endpoints: $0.
- **AZ failure:** a 3-AZ design; count private subnets whose egress route points at a NAT gateway in the failed AZ.
- **Headroom:** a `/16` carved into 3 tiers × 2 AZs = 6 subnets at `/24`, `/22`, or `/20`.

## Findings

### 1. A `/24` fills up faster than intuition says

| Subnet | Usable IPs | Months until full (80 IPs, +10%/month) |
|---|---:|---:|
| `/24` | 251 | **12.0** |
| `/23` | 507 | 19.4 |
| `/22` | 1,019 | 26.7 |
| `/20` | 4,091 | 41.3 |

Each step up in size buys roughly 7–15 extra months, not a proportional lifetime — growth is exponential, capacity is not. Subnet CIDRs cannot be resized after creation, so the cheap moment to buy headroom is at design time. In a `/16`, six `/22` subnets use only 9.4% of the 64 available blocks, so generous private subnets rarely starve the address plan.

### 2. One shared NAT gateway is a hidden single point of failure

| Topology | Hourly cost/month | Private subnets losing egress when 1 of 3 AZs fails |
|---|---:|---:|
| 1 shared NAT | $32.85 | **3/3 (100%)** |
| 1 NAT per AZ (3) | $98.55 | 1/3 (33%) |

The shared NAT saves $65.70/month, but its AZ failing cuts internet egress for *every* private subnet — including the two AZs whose app servers are perfectly healthy. They keep serving inbound traffic via the load balancer, yet cannot call external APIs, pull images, or fetch updates. For dev environments that trade is often fine; for production it quietly negates the point of running multi-AZ.

### 3. S3/DynamoDB traffic through NAT is a pure tax

| S3 traffic | NAT data processing | Gateway endpoint |
|---:|---:|---:|
| 100 GB/month | $4.50 | $0.00 |
| 1,000 GB/month | $45.00 | $0.00 |
| 10,000 GB/month | $450.00 | $0.00 |

Gateway endpoints for S3 and DynamoDB are free and take one route-table entry. At 1 TB/month the saving alone ($45.00) exceeds the hourly cost of a whole NAT gateway ($32.85).

## Quick start

```bash
# Plan subnets for a /16 VPC across 2 AZs
python3 subnet_planner.py --cidr 10.0.0.0/16 --azs 2 --bits 24

# Reproduce every number in the findings above
python3 subnet_planner.py --simulate
```

Planner output:

```text
VPC 10.0.0.0/16  ->  2 AZs x (public + private) at /24

  az-1  public  10.0.0.0/24      (251 usable IPs)
  az-1  private 10.0.1.0/24      (251 usable IPs)
  az-2  public  10.0.2.0/24      (251 usable IPs)
  az-2  private 10.0.3.0/24      (251 usable IPs)
```

## Security groups vs network ACLs

| | Security group | Network ACL |
|---|---|---|
| Level | Instance / ENI | Subnet |
| Stateful? | Yes — return traffic auto-allowed | No — allow both directions (incl. ephemeral ports) |
| Rules | Allow only | Allow **and** deny |
| Evaluation | All rules evaluated | Numbered order, first match wins |
| Default | Deny-all inbound, allow-all outbound | Allow-all (custom NACLs default to deny-all) |

**Rule of thumb:** security groups for fine-grained control, NACLs for subnet-wide guardrails (e.g. blocking a bad IP range across everything).

## Best practices

- **Size private subnets generously** (`/22`–`/20` in a `/16`): you cannot grow a subnet later, and IP exhaustion is a slow-motion outage.
- **One NAT gateway per AZ in production**; share a single NAT only where an egress outage is acceptable (dev/test).
- **Always add gateway endpoints for S3 and DynamoDB** — free, and they remove both cost and an internet dependency.
- **Keep databases in isolated subnets** with no NAT route at all; if they never call out, remove the path.
- **Reserve address space** for future tiers, peering, and secondary CIDRs; overlapping ranges make VPC peering and Transit Gateway attachments painful later.

## Troubleshooting

| Symptom | Check in this order |
|---|---|
| Private instance has no internet | Route table (0.0.0.0/0 → NAT?) → NAT gateway state/EIP → security group outbound → NACL both directions |
| Public instance unreachable | Public IP assigned? → route to IGW? → security group inbound → NACL ephemeral ports |
| S3 slow or NAT bill spiking | Missing gateway endpoint — S3 traffic is hair-pinning through NAT |
| New pods/tasks fail to start | Subnet IP exhaustion — count free IPs per subnet before blaming the orchestrator |
| One AZ down, everything "up" but broken | Shared NAT in the failed AZ: egress is gone even though compute survived |

## Limitations

- Prices are us-east-1-style list prices at the time of writing and exclude data-transfer-out charges, interface-endpoint fees, and cross-AZ traffic; check current regional pricing before budgeting.
- The exhaustion model assumes smooth 10%/month growth from 80 IPs; real workloads grow in steps (deploys, scaling events), so treat the months as planning estimates, not predictions.
- The AZ-failure analysis covers egress routing only; it does not model load-balancer behaviour, DNS failover, or database replication.

## References

- [Amazon VPC documentation](https://docs.aws.amazon.com/vpc/) — subnets, route tables, NAT gateways, endpoints
- [NAT gateway pricing](https://aws.amazon.com/vpc/pricing/) — hourly and per-GB charges
- [Gateway VPC endpoints](https://docs.aws.amazon.com/vpc/latest/privatelink/gateway-endpoints.html) — S3 and DynamoDB
- [Subnet sizing and IP addressing](https://docs.aws.amazon.com/vpc/latest/userguide/configure-subnets.html) — reserved addresses and CIDR limits

## Contents

| File | What it is |
|---|---|
| `README.md` | This study |
| `architecture.svg` | Two-AZ reference architecture diagram |
| `subnet_planner.py` | CIDR subnet planner + `--simulate` findings engine |

---

Built as part of a daily cloud-engineering series. Star it if it saved you a debugging session. ⭐
