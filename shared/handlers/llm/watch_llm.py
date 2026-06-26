"""2025-12-23T00:00:00+00:00

LLM Watcher - Summarizes LLM_SUMMARY logs from standard output or log files.
Usage: python shared/handlers/llm/watch_llm.py [log_file]
"""
import sys
import re
from collections import defaultdict
from datetime import datetime

def parse_line(line):
    # Example: 2025-12-23 14:02:01,123 | INFO | shared.handlers.llm.gemini_provider | LLM_SUMMARY | ✅ | gemini-2.5-pro | 5234ms | in:120 out:450 | req:abc-123
    match = re.search(r'LLM_SUMMARY \| (.*?) \| (.*?) \| (.*?)ms \| (.*?) \| req:(.*)', line)
    if match:
        return {
            "status": match.group(1).strip(),
            "model": match.group(2).strip(),
            "latency": int(match.group(3)),
            "tokens": match.group(4).strip(),
            "req_id": match.group(5).strip()
        }
    return None

def summarize(lines):
    stats = defaultdict(lambda: {"count": 0, "success": 0, "timeout": 0, "error": 0, "latencies": [], "tokens_in": 0, "tokens_out": 0})
    
    for line in lines:
        data = parse_line(line)
        if not data:
            continue
            
        model = data["model"]
        s = stats[model]
        s["count"] += 1
        s["latencies"].append(data["latency"])
        
        if "✅" in data["status"]:
            s["success"] += 1
            # Parse tokens: in:120 out:450
            t_match = re.search(r'in:(\d+) out:(\d+)', data["tokens"])
            if t_match:
                s["tokens_in"] += int(t_match.group(1))
                s["tokens_out"] += int(t_match.group(2))
        elif "⏱️" in data["status"]:
            s["timeout"] += 1
        elif "❌" in data["status"]:
            s["error"] += 1

    if not stats:
        print("No LLM_SUMMARY logs found.")
        return

    print(f"\n🚀 LLM Performance Summary ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')})")
    print("-" * 100)
    print(f"{'Model':<25} | {'Calls':<6} | {'Success':<8} | {'Errors':<7} | {'Avg Latency':<12} | {'Tokens (In/Out)':<20}")
    print("-" * 100)
    
    for model, s in stats.items():
        avg_lat = sum(s["latencies"]) / len(s["latencies"]) if s["latencies"] else 0
        tokens = f"{s['tokens_in']}/{s['tokens_out']}"
        success_rate = (s['success'] / s['count']) * 100
        print(f"{model:<25} | {s['count']:<6} | {success_rate:>6.1f}% | {s['error']+s['timeout']:<7} | {avg_lat:>10.0f}ms | {tokens:<20}")
    print("-" * 100)

if __name__ == "__main__":
    if len(sys.argv) > 1:
        with open(sys.argv[1], 'r') as f:
            summarize(f.readlines())
    else:
        print("Please provide a log file path or pipe logs to this script.")

