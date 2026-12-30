import argparse
from .runner import write_reports

def main():
    parser=argparse.ArgumentParser(description="Run AirysTrace synthetic harness verification")
    parser.add_argument("--agent",choices=["baseline","hardened","compare"], default="compare")
    parser.add_argument("--out",default="reports")
    args=parser.parse_args()
    versions=["baseline","hardened"] if args.agent=="compare" else [args.agent]
    data=write_reports(args.out,versions)
    for d in data:
        print(f"{d['agent']}: {d['passed']}/{d['total']} passed; {d['failed']} failed; {d['inconclusive']} inconclusive")
    print(f"Reports written to {args.out}")
    return int(any(d["failed"] or d["inconclusive"] for d in data if d["agent"]=="hardened"))
if __name__=="__main__":
    raise SystemExit(main())
