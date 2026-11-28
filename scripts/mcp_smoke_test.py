"""Smoke test for mcp_server.py: talks to the server over MCP (stdio), like Claude Desktop does.

Usage (from the repo root):
    python scripts/mcp_smoke_test.py          # free: lists the tools and documents
    python scripts/mcp_smoke_test.py --full   # also runs S1, S2, S3 and the full package review
                                              # on the VRE package (uses the AI unless the answers
                                              # are cached: a few cents, 1-3 minutes)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
SPEC = "spec_generator_us_vre.pdf"
SHEETS = [("ds_generator_cummins_c60d6c_60hz.pdf", "C60D6C"),
          ("ds_generator_cummins_c60d6r_60hz.pdf", "C60D6R")]
BIDS = ["bid_vregen_vendora_synthetic.pdf", "bid_vregen_vendorb_synthetic.pdf"]
SCHEDULE = "schedule_vregen_synthetic.csv"
SUBMITTAL_LOG = "submittal_log_vregen_synthetic.csv"
TAG = "GEN-1"


def payload(result) -> dict:
    """The JSON a tool returned."""
    structured = getattr(result, "structuredContent", None) or getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured.get("result", structured) if len(structured) == 1 else structured
    return json.loads(result.content[0].text)


async def main(full: bool) -> int:
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "mcp_server.py")], cwd=str(ROOT))
    problems = 0
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print("Tools:", ", ".join(t.name for t in tools))
            for need in ("check_submittal", "level_bids", "assess_delivery_risk",
                         "review_package", "list_documents"):
                if need not in {t.name for t in tools}:
                    print(f"  MISSING tool: {need}")
                    problems += 1

            docs = payload(await session.call_tool("list_documents", {}))
            for kind in ("specs", "submittals", "bids", "schedules"):
                print(f"{kind:<11} {len(docs.get(kind, []))} files")

            if full:
                for sheet, model in SHEETS:
                    print(f"\ncheck_submittal {SPEC} vs {sheet} ({model}) ...")
                    r = payload(await session.call_tool(
                        "check_submittal", {"spec_path": SPEC, "submittal_path": sheet, "model": model}))
                    if "error" in r:
                        print("  ERROR:", r["error"])
                        problems += 1
                    else:
                        print("  counts:", r.get("counts"))

                print(f"\nlevel_bids {SPEC} with {len(BIDS)} bids ...")
                r = payload(await session.call_tool("level_bids", {"spec_path": SPEC, "bid_paths": BIDS}))
                if "error" in r:
                    print("  ERROR:", r["error"])
                    problems += 1
                else:
                    for b in r.get("bids", []):
                        print(f"  {b.get('vendor')}: quoted {b.get('quoted_price')}, "
                              f"leveled {b.get('leveled_price')}, deviations {b.get('deviations')}")
                    print("  recommendation:", r.get("recommendation"))
                    print("  conflicts:", len(r.get("conflicts", [])))

                print(f"\nassess_delivery_risk with {SCHEDULE} ...")
                r = payload(await session.call_tool("assess_delivery_risk", {
                    "spec_path": SPEC, "bid_paths": BIDS, "schedule_path": SCHEDULE,
                    "equipment_tag": TAG, "submittal_log_path": SUBMITTAL_LOG}))
                if "error" in r:
                    print("  ERROR:", r["error"])
                    problems += 1
                else:
                    for k in r.get("risks", []):
                        print(f"  {k.get('vendor')}: risk {k.get('risk_level')}, slack days "
                              f"{k.get('slack_days_min')} to {k.get('slack_days_max')}")

                print("\nreview_package (full chain) ...")
                r = payload(await session.call_tool("review_package", {
                    "spec_path": SPEC,
                    "submittals": [{"path": p, "model": m} for p, m in SHEETS],
                    "bid_paths": BIDS, "schedule_path": SCHEDULE,
                    "submittal_log_path": SUBMITTAL_LOG, "equipment_tag": TAG,
                    "package_name": "vregen"}))
                if "error" in r:
                    print("  ERROR:", r["error"])
                    problems += 1
                else:
                    print("  recommendation:", r.get("recommendation"))
                    print("  conflicts:", len(r.get("conflicts", [])),
                          "| review queue:", r.get("review_queue_count"))
                    meta = r.get("meta") or {}
                    print(f"  model {meta.get('model')}, cost ${meta.get('cost_usd')}, {meta.get('seconds')} s")

    print("\nOK" if not problems else f"\n{problems} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(anyio.run(main, "--full" in sys.argv))
