"""
Copy this laptop's saved AI answers (.cache/llm) into data/llm_cache, which is committed to git.
llm.py reads data/llm_cache FIRST, so everyone (teammate, judges) gets identical results for the
same documents and prompts, without calling the AI.

Usage:  python scripts/share_cache.py
Run it after a full dev run and the demo package run. Never after the held-out run until its score is recorded.
"""
import shutil
from pathlib import Path

src, dst = Path(".cache/llm"), Path("data/llm_cache")
dst.mkdir(parents=True, exist_ok=True)
new = 0
for f in src.glob("*.json"):
    if not (dst / f.name).exists():
        shutil.copy2(f, dst / f.name)
        new += 1
size = sum(f.stat().st_size for f in dst.glob("*.json")) / 1e6
print(f"Copied {new} new answers. data/llm_cache now holds {len(list(dst.glob('*.json')))} files ({size:.1f} MB).")